"""Run a conversation against the Amazon Bedrock Runtime API."""

from __future__ import annotations

import os
from pathlib import Path

import boto3
from botocore.config import Config

from agent_core_lib.agent_core_lib.session import turn_events
from sandbox_core_lib.sandbox_core_lib.workspace_delimiter import wrap_untrusted_workspace_content


def runtime_client():
    return boto3.client(
        'bedrock-runtime',
        region_name=os.environ.get('AWS_REGION') or os.environ.get('AWS_REGION_NAME'),
        config=Config(connect_timeout=10, read_timeout=120),
    )


_MAX_FILE_BYTES = 256 * 1024
_READ_TOOL = 'read_file'
_LIST_TOOL = 'list_directory'
_WRITE_TOOL = 'write_file'
_TOOL_DESCRIPTIONS = {
    _READ_TOOL: 'Read a UTF-8 text file in the workspace.',
    _LIST_TOOL: 'List entries in a workspace directory. Use "." for the working directory.',
    _WRITE_TOOL: 'Write the full UTF-8 content of a file in an existing workspace directory.',
}


class WorkspaceTools(object):
    """Expose scoped text-file operations to the model."""

    def __init__(self, cwd, additional_dirs, *, read_only):
        requested = [Path(path).absolute() for path in (cwd, *additional_dirs)]
        self.roots = [(root, root.resolve(strict=True)) for root in requested]
        self.root = self.roots[0][1]
        self.names = (_READ_TOOL, _LIST_TOOL) if read_only else tuple(_TOOL_DESCRIPTIONS)

    def spec(self):
        tools = []
        for name in self.names:
            properties = {'path': {'type': 'string'}}
            if name == _WRITE_TOOL:
                properties['content'] = {'type': 'string'}
            tools.append({'toolSpec': {
                'name': name,
                'description': _TOOL_DESCRIPTIONS[name],
                'inputSchema': {'json': {
                    'type': 'object', 'properties': properties,
                    'required': list(properties), 'additionalProperties': False,
                }},
            }})
        return {'tools': tools}

    def _path(self, value):
        candidate = self.root / value
        path = candidate.resolve()
        for requested, root in self.roots:
            if not path.is_relative_to(root):
                continue
            for prefix in (requested, root):
                if not candidate.is_relative_to(prefix):
                    continue
                parts = (*candidate.relative_to(prefix).parts, *path.relative_to(root).parts)
                if any(part.startswith('.') and part not in {'.github', '.gitignore'} for part in parts):
                    raise ValueError('Path belongs to a private directory')
                return path
        raise ValueError('Path is outside the workspace or belongs to a private directory')

    def execute(self, name, arguments):
        if name not in self.names:
            raise ValueError('Tool is unavailable in this mode')
        path = self._path(arguments['path'])
        if name == _LIST_TOOL:
            return '\n'.join(sorted(entry.name for entry in path.iterdir()
                                    if not entry.name.startswith('.')))[:_MAX_FILE_BYTES]
        if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
            raise ValueError('Only regular, singly linked files are supported')
        if name == _READ_TOOL:
            with path.open('rb') as handle:
                data = handle.read(_MAX_FILE_BYTES + 1)
            if len(data) > _MAX_FILE_BYTES:
                raise ValueError('File exceeds the maximum size')
            return wrap_untrusted_workspace_content(
                data.decode('utf-8'), source_path=str(path.relative_to(self.root))
                if path.is_relative_to(self.root) else path.name,
            )
        data = arguments['content'].encode('utf-8')
        if len(data) > _MAX_FILE_BYTES:
            raise ValueError('File exceeds the maximum size')
        path.write_bytes(data)
        return 'File written'


class BedrockRuntime(object):
    """Own the Converse request and client-side tool loop."""

    def __init__(self, client):
        self._client = client

    def run(self, *, model, messages, workspace=None, max_turns=25, emit=None):
        if not model:
            raise ValueError('A Bedrock model ID or inference profile is required')
        options = {'toolConfig': workspace.spec()} if workspace else {}
        usage = {'input_tokens': 0, 'output_tokens': 0}
        for _ in range(max_turns):
            response = self._client.converse(modelId=model, messages=messages, **options)
            for key, aws_key in (('input_tokens', 'inputTokens'), ('output_tokens', 'outputTokens')):
                usage[key] += response.get('usage', {}).get(aws_key, 0)
            message = response['output']['message']
            messages.append(message)
            text = '\n'.join(block['text'] for block in message['content'] if 'text' in block)
            if text and emit:
                emit(turn_events.agent_message(text))
            reason = response['stopReason']
            if reason in {'end_turn', 'stop_sequence'}:
                return text, usage
            if reason != 'tool_use' or workspace is None:
                raise RuntimeError(f'Bedrock stopped the turn: {reason}')
            results = [
                self._tool_result(workspace, block['toolUse'], emit)
                for block in message['content'] if 'toolUse' in block
            ]
            if not results:
                raise RuntimeError('Bedrock requested tool use without providing a tool call')
            messages.append({'role': 'user', 'content': results})
        raise RuntimeError('Bedrock exceeded the maximum tool rounds')

    @staticmethod
    def _tool_result(workspace, tool, emit):
        try:
            text = workspace.execute(tool['name'], tool['input'])
            if emit and tool['name'] == _WRITE_TOOL:
                emit(turn_events.file_change([tool['input']['path']]))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            text = f'Tool error: {exc}'
        return {'toolResult': {
            'toolUseId': tool['toolUseId'],
            'content': [{'text': text or '(empty)'}],
        }}
