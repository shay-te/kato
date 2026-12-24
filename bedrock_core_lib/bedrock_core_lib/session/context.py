"""Keep Converse requests within a bounded window without deleting chat history."""

from base64 import b64encode
import json

from botocore.exceptions import ClientError

from sandbox_core_lib.sandbox_core_lib.workspace_delimiter import wrap_untrusted_workspace_content


_REQUEST_BYTES = 160 * 1024
_SUMMARY_BYTES = 24 * 1024
_CONTEXT_ERRORS = ('prompt is too long', 'input is too long', 'too many input tokens',
                   'maximum context length', 'context window')
_AUTOMATIC_CACHE_MODELS = frozenset({
    'anthropic.claude-haiku-4-5-20251001-v1:0',
    'anthropic.claude-haiku-5-5',
    'anthropic.claude-opus-4-7',
    'anthropic.claude-opus-4-8',
    'anthropic.claude-opus-5',
    'anthropic.claude-opus-5-5',
    'anthropic.claude-opus-5-6',
    'anthropic.claude-sonnet-4-6',
    'anthropic.claude-sonnet-5',
    'anthropic.claude-sonnet-5-5',
    'anthropic.claude-sonnet-5-6',
})


def _automatic_cache(model):
    identifier = model.rsplit('/', 1)[-1]
    if not identifier.startswith('anthropic.'):
        identifier = identifier.partition('.')[2]
    return identifier in _AUTOMATIC_CACHE_MODELS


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

    def _project(self, checkpoint):
        request = []
        summary = checkpoint.get('summary')
        if summary:
            request.append({'role': 'user', 'content': [{'text': summary}]})
        start = checkpoint.get('after', 0)
        reasoning_after = checkpoint.get('reasoning_after', 0)
        for index in range(start, len(self._messages)):
            message = self._messages[index]
            if index < reasoning_after:
                # A different model cannot reuse signed reasoning from the previous one.
                content = [block for block in message['content'] if 'reasoningContent' not in block]
                if not content:
                    continue
                message = {**message, 'content': content}
            if request and request[-1]['role'] == message['role'] == 'user':
                request[-1] = {'role': 'user', 'content': [
                    *request[-1]['content'], *message['content'],
                ]}
            else:
                request.append(message)
        return request

    def request(self, client, model, options):
        if options.get('toolConfig') and _automatic_cache(model):
            options = {**options, 'additionalModelRequestFields': {
                'cache_control': {'type': 'ephemeral'},
            }}
        request = self._project(self._checkpoint)
        size = _wire_size(request)
        if size > _REQUEST_BYTES:
            request = self._compact(request, size, _REQUEST_BYTES * 3 // 4)
            size = _wire_size(request)
        try:
            response = client.converse(modelId=model, messages=request, **options)
        except ClientError as exc:
            if not _is_context_error(exc):
                raise
            compacted = self._compact(request, size, size // 2)
            if compacted is request:
                raise
        else:
            if response['stopReason'] != 'model_context_window_exceeded':
                return response
            compacted = self._compact(request, size, size // 2)
            if compacted is request:
                return response
        return client.converse(modelId=model, messages=compacted, **options)

    def _compact(self, request, size, budget):
        start = self._checkpoint.get('after', 0)
        cut = len(self._messages)
        summary_budget = max(2 * 1024, min(_SUMMARY_BYTES, budget // 3))
        remaining = budget - summary_budget
        for index in range(len(self._messages) - 1, start - 1, -1):
            message = self._messages[index]
            remaining -= _wire_size(message)
            # Signed reasoning requires the original message prefix.
            if remaining < 0 or any('reasoningContent' in block for block in message['content']):
                break
            if not any('toolResult' in block for block in message['content']):
                cut = index
        if cut <= start:
            return request
        checkpoint = {**self._checkpoint, 'after': cut,
                      'summary': self._summarize(self._messages[:cut], summary_budget)}
        compacted = self._project(checkpoint)
        if _wire_size(compacted) < size:
            self._checkpoint.update(checkpoint)
            return compacted
        return request

    @staticmethod
    def _summarize(messages, budget):
        user_prompts = []
        replies = []
        tools = {}
        results = []
        for message in messages:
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
            sections.append('Original user request:\n' + _excerpt(user_prompts[0], budget // 4))
        if len(user_prompts) > 2:
            sections.append('Recent user instructions:\n' + _excerpt(
                '\n\n'.join(user_prompts[1:-1][-4:]), budget // 4,
            ))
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
            sections.append('Last archived user request:\n' + user_prompts[-1])
        return '\n\n'.join(sections)
