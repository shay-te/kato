import tempfile
import unittest
from pathlib import Path

import boto3
from botocore.stub import Stubber

from bedrock_core_lib.bedrock_core_lib.runtime import BedrockRuntime, WorkspaceTools
from bedrock_core_lib.bedrock_core_lib.session.history import (
    load_history_events, read_conversation, save_conversation,
)


def reply(content, *, reason='end_turn'):
    return {
        'output': {'message': {'role': 'assistant', 'content': content}},
        'stopReason': reason,
        'usage': {'inputTokens': 2, 'outputTokens': 3, 'totalTokens': 5},
        'metrics': {'latencyMs': 1},
    }


class BedrockFlowTests(unittest.TestCase):
    def test_converse_writes_file_and_preserves_transcript(self):
        client = boto3.client(
            'bedrock-runtime', region_name='us-east-1',
            aws_access_key_id='test', aws_secret_access_key='test',
        )
        user = {'role': 'user', 'content': [{'text': 'Create hello.txt'}]}
        tool = {
            'toolUseId': 'tool-1', 'name': 'write_file',
            'input': {'path': 'hello.txt', 'content': 'Hello'},
        }
        first = reply([{'toolUse': tool}], reason='tool_use')
        result = {'role': 'user', 'content': [{'toolResult': {
            'toolUseId': 'tool-1', 'content': [{'text': 'File written'}],
        }}]}
        with tempfile.TemporaryDirectory() as root, Stubber(client) as stub:
            workspace = WorkspaceTools(root, (), read_only=False)
            request = {'modelId': 'test-model', 'toolConfig': workspace.spec()}
            stub.add_response('converse', first, {**request, 'messages': [user]})
            stub.add_response('converse', reply([
                {'text': 'Done'}, {'reasoningContent': {'redactedContent': b'reasoning'}},
            ]), {
                **request, 'messages': [user, first['output']['message'], result],
            })
            messages = [user]
            text, usage = BedrockRuntime(client).run(
                model='test-model', messages=messages, workspace=workspace,
            )
            stub.assert_no_pending_responses()
            self.assertEqual(Path(root, 'hello.txt').read_text(), 'Hello')
            self.assertEqual((text, usage['output_tokens']), ('Done', 6))
            session_id = 'f' * 32
            save_conversation(session_id, {'messages': messages}, sessions_root=root)
            self.assertEqual(read_conversation(session_id, sessions_root=root)['messages'], messages)
            events = load_history_events(session_id, sessions_root=root)
            self.assertEqual([event['raw']['type'] for event in events], ['user', 'item.completed'])

    def test_read_only_and_outside_paths_are_denied(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as outside:
            private = Path(outside, 'private.txt')
            private.write_text('private')
            Path(root, 'link').symlink_to(private)
            public = Path(root, 'public.txt')
            public.write_text('public')
            external_alias = Path(outside, 'alias')
            external_alias.symlink_to(public)
            Path(root, '.env').write_text('private')
            workspace = WorkspaceTools(root, (), read_only=True)
            for path in ('link', '.env', str(private), str(external_alias)):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    workspace.execute('read_file', {'path': path})
            with self.assertRaises(ValueError):
                workspace.execute('write_file', {'path': 'out.txt', 'content': 'new'})
            self.assertFalse(Path(root, 'out.txt').exists())

    def test_worker_launch_ignores_shadow_packages_in_workspace(self):
        import subprocess

        from bedrock_core_lib.bedrock_core_lib.session.wire_protocol import worker_arguments

        with tempfile.TemporaryDirectory(prefix='workspace with spaces ') as root:
            shadow = Path(root, 'bedrock_core_lib')
            shadow.mkdir()
            (shadow / '__init__.py').write_text(
                'raise ModuleNotFoundError("workspace cannot provide Bedrock")',
                encoding='utf-8',
            )
            command = worker_arguments(model='test-model', additional_dirs=[], resume_id='')
            result = subprocess.run(
                [*command, '--help'], cwd=root, capture_output=True, text=True,
                timeout=15, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('--model', result.stdout)

    def test_worker_preserves_an_existing_conversation(self):
        import io
        import json
        import os
        from contextlib import redirect_stdout
        from unittest.mock import patch

        from bedrock_core_lib.bedrock_core_lib import worker

        client = boto3.client(
            'bedrock-runtime', region_name='us-east-1',
            aws_access_key_id='test', aws_secret_access_key='test',
        )
        with tempfile.TemporaryDirectory() as root, Stubber(client) as stub:
            first = reply([{'text': 'First reply'}])
            stub.add_response('converse', first)
            stub.add_response('converse', reply([{'text': 'Second reply'}]), {
                'modelId': 'test-model',
                'toolConfig': WorkspaceTools(os.getcwd(), (), read_only=False).spec(),
                'messages': [
                    {'role': 'user', 'content': [{'text': 'First prompt'}]},
                    first['output']['message'],
                    {'role': 'user', 'content': [{'text': 'Second prompt'}]},
                ],
            })
            argv = ['bedrock-worker', '--model', 'bedrock/test-model', '--max-turns', '2']
            with patch.dict(os.environ, {'BEDROCK_SESSIONS_ROOT': root}):
                with patch.object(worker, 'runtime_client', return_value=client):
                    with patch('sys.argv', argv), patch('sys.stdin', io.StringIO('First prompt')):
                        with redirect_stdout(io.StringIO()) as output:
                            worker.main()
                    events = [json.loads(line) for line in output.getvalue().splitlines()]
                    self.assertEqual(events[-1]['type'], 'turn.completed')
                    session_id = events[-2]['thread_id']
                    argv[2] = 'test-model'
                    with patch('sys.argv', argv + ['--resume', session_id]):
                        with patch('sys.stdin', io.StringIO('Second prompt')):
                            with redirect_stdout(io.StringIO()) as output:
                                worker.main()
                conversation = read_conversation(session_id)
                self.assertEqual(conversation['model'], 'test-model')
                self.assertEqual(len(conversation['messages']), 4)
            stub.assert_no_pending_responses()

    def test_tool_protocol_surfaces_failures_as_results(self):
        client = boto3.client(
            'bedrock-runtime', region_name='us-east-1',
            aws_access_key_id='test', aws_secret_access_key='test',
        )
        call = {
            'toolUseId': 'tool-1', 'name': 'read_file',
            'input': {'path': 'missing.txt'},
        }
        with tempfile.TemporaryDirectory() as root, Stubber(client) as stub:
            workspace = WorkspaceTools(root, (), read_only=True)
            stub.add_response('converse', reply([{'toolUse': call}], reason='tool_use'))
            stub.add_response('converse', reply([{'text': 'Missing'}]))
            messages = [{'role': 'user', 'content': [{'text': 'Read a missing file'}]}]
            BedrockRuntime(client).run(model='model', messages=messages, workspace=workspace)
            failure = messages[2]['content'][0]['toolResult']
            self.assertTrue(failure['content'][0]['text'].startswith('Tool error:'))
            self.assertIn('missing.txt', failure['content'][0]['text'])

    def test_incomplete_turns_raise(self):
        client = boto3.client(
            'bedrock-runtime', region_name='us-east-1',
            aws_access_key_id='test', aws_secret_access_key='test',
        )
        with tempfile.TemporaryDirectory() as root:
            workspace = WorkspaceTools(root, (), read_only=False)
            for reason, content, error in (
                ('max_tokens', [{'text': 'Cut off'}], 'max_tokens'),
                ('tool_use', [{'text': 'Missing tool call'}], 'without providing'),
                ('tool_use', [{'toolUse': {
                    'toolUseId': 'id', 'name': 'list_directory', 'input': {'path': '.'},
                }}], 'maximum tool rounds'),
            ):
                with self.subTest(error=error), Stubber(client) as stub:
                    stub.add_response('converse', reply(content, reason=reason))
                    with self.assertRaisesRegex(RuntimeError, error):
                        BedrockRuntime(client).run(
                            model='model', messages=[], workspace=workspace, max_turns=1,
                        )

    def test_workspace_tools_read_and_list_additional_roots(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as additional:
            target = Path(additional, 'example.txt')
            target.write_text('Hello')
            workspace = WorkspaceTools(root, (additional,), read_only=False)
            self.assertIn('Hello', workspace.execute('read_file', {'path': str(target)}))
            self.assertEqual(workspace.execute('list_directory', {'path': additional}), 'example.txt')
            with self.assertRaises(ValueError):
                workspace.execute('read_file', {'path': additional})
            with self.assertRaises(ValueError):
                workspace.execute('write_file', {'path': str(target), 'content': 'x' * 300_000})
            target.write_text('x' * 300_000)
            with self.assertRaises(ValueError):
                workspace.execute('read_file', {'path': str(target)})

    def test_runtime_probes_and_emits_coding_events(self):
        import os
        from unittest.mock import patch

        from bedrock_core_lib.bedrock_core_lib.runtime import runtime_client

        with patch.dict(os.environ, {
            'AWS_REGION': 'us-east-1',
            'AWS_ACCESS_KEY_ID': 'test',
            'AWS_SECRET_ACCESS_KEY': 'test',
        }):
            client = runtime_client()
        with tempfile.TemporaryDirectory() as root, Stubber(client) as stub:
            events = []
            runtime = BedrockRuntime(client)
            with self.assertRaises(ValueError):
                runtime.run(model='', messages=[])
            stub.add_response('converse', reply([{'text': 'Ready'}], reason='stop_sequence'))
            self.assertEqual(runtime.run(model='model', messages=[])[0], 'Ready')
            stub.add_response('converse', reply([], reason='tool_use'))
            with self.assertRaisesRegex(RuntimeError, 'tool_use'):
                runtime.run(model='model', messages=[])
            stub.add_response('converse', reply([{'toolUse': {
                'toolUseId': 'id', 'name': 'write_file',
                'input': {'path': 'new.txt', 'content': 'new'},
            }}], reason='tool_use'))
            stub.add_response('converse', reply([{'text': 'Complete'}]))
            runtime.run(
                model='model', messages=[], workspace=WorkspaceTools(root, (), read_only=False),
                emit=events.append,
            )
            self.assertEqual([event['item']['type'] for event in events], ['file_change', 'agent_message'])
