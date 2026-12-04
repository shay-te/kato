"""Keep Converse requests within a bounded window without deleting chat history."""

from base64 import b64encode
import json

from botocore.exceptions import ClientError

from sandbox_core_lib.sandbox_core_lib.workspace_delimiter import wrap_untrusted_workspace_content


_REQUEST_BYTES = 160 * 1024
_MAX_RECOVERY_BYTES = 24 * 1024
_CONTEXT_ERRORS = ('prompt is too long', 'input is too long', 'too many input tokens',
                   'maximum context length', 'context window')


def _wire_size(value):
    return len(json.dumps(
        value, ensure_ascii=False, default=lambda blob: b64encode(blob).decode('ascii'),
    ).encode('utf-8'))


def _excerpt(text, byte_limit):
    data = text.encode('utf-8')
    if len(data) <= byte_limit:
        return text
    half = max(1, byte_limit // 2)
    return (
        data[:half].decode('utf-8', errors='ignore')
        + '\n[Earlier content shortened]\n'
        + data[-half:].decode('utf-8', errors='ignore')
    )


def _is_context_error(exc):
    error = exc.response.get('Error', {})
    return error.get('Code') == 'ValidationException' and any(
        hint in error.get('Message', '').lower() for hint in _CONTEXT_ERRORS
    )


class ConverseContext(object):
    """Project the saved transcript into a fresh API context when it grows too large."""

    def __init__(self, messages, checkpoint):
        self._messages = messages
        self._checkpoint = checkpoint

    def request(self, client, model, options):
        summary = self._checkpoint.get('summary')
        request = self._messages[self._checkpoint.get('after', 0):]
        if summary:
            prefix = {'role': 'user', 'content': [{'text': summary}]}
            if request and request[0]['role'] == 'user':
                prefix['content'].extend(request[0]['content'])
                request = request[1:]
            request = [prefix, *request]
        size = _wire_size(request)
        if size > _REQUEST_BYTES:
            request = self._compact(_MAX_RECOVERY_BYTES)
            size = _wire_size(request)
        try:
            return client.converse(modelId=model, messages=request, **options)
        except ClientError as exc:
            if not _is_context_error(exc):
                raise
            compacted = self._compact(min(_MAX_RECOVERY_BYTES, size // 2))
            if _wire_size(compacted) >= size:
                raise
            return client.converse(modelId=model, messages=compacted, **options)

    def prepare_resume(self):
        """Start the next request from a summary of the paused tool exchange."""
        self._compact(_MAX_RECOVERY_BYTES)

    def _compact(self, budget):
        user_prompts = []
        replies = []
        tools = {}
        results = []
        for message in self._messages:
            for block in message['content']:
                if 'toolUse' in block:
                    call = block['toolUse']
                    path = call.get('input', {}).get('path', '')
                    tools[call['toolUseId']] = f"{call['name']} {path}"
                elif 'toolResult' in block:
                    result = block['toolResult']
                    label = tools.get(result['toolUseId'], 'Workspace tool')
                    output = '\n'.join(item.get('text', '') for item in result['content'])
                    results.append((label, output))
                elif 'text' in block:
                    (user_prompts if message['role'] == 'user' else replies).append(block['text'])

        sections = ['Continue this task. Older context was shortened. '
                    'Check the current workspace before repeating any edits.']
        if len(user_prompts) > 1:
            sections.append('Original user request:\n' + _excerpt(user_prompts[0], budget // 8))
        if replies:
            sections.append(wrap_untrusted_workspace_content(
                _excerpt('\n'.join(replies[-3:]), budget // 8), source_path='Prior assistant messages',
            ))
        if results:
            recent = '\n'.join(f'{label}: {_excerpt(result, 512)}' for label, result in results[-12:])
            sections.append(wrap_untrusted_workspace_content(
                _excerpt(recent, budget // 4), source_path='Prior workspace tool results',
            ))
        if user_prompts:
            sections.append('Latest user request:\n' + user_prompts[-1])
        summary = '\n\n'.join(sections)
        self._checkpoint.update(after=len(self._messages), summary=summary)
        return [{'role': 'user', 'content': [{'text': summary}]}]
