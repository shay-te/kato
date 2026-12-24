import tempfile
import unittest
from pathlib import Path

import boto3
from botocore.stub import ANY, Stubber

from bedrock_core_lib.bedrock_core_lib.runtime import BedrockRuntime, ToolRoundLimit, WorkspaceTools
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
            request = {'modelId': 'test-model', 'toolConfig': workspace.spec(), 'system': ANY}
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
            self.assertEqual([event['type'] for event in events], ['user', 'item.completed'])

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
            first = reply([{'text': 'First reply'}, {'reasoningContent': {'redactedContent': b'old-model'}}])
            stub.add_response('converse', first)
            stub.add_response('converse', reply([{'text': 'Second reply'}]), {
                'modelId': 'test-model',
                'toolConfig': WorkspaceTools(os.getcwd(), (), read_only=False).spec(),
                'system': ANY,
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

    def test_worker_changes_models_in_place_without_replaying_signed_reasoning(self):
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
        session_id = 'b' * 32
        call = {'toolUse': {'toolUseId': 'read-id', 'name': 'read_file', 'input': {'path': 'file.txt'}}}
        user = {'role': 'user', 'content': [{'text': 'Inspect file.txt.'}]}
        result = {'toolResult': {'toolUseId': 'read-id', 'content': [{'text': 'File contents'}]}}
        previous = [
            user,
            {'role': 'assistant', 'content': [{'reasoningContent': {'redactedContent': b'old'}}]},
            {'role': 'user', 'content': [{'text': 'Keep its formatting.'}]},
            {'role': 'assistant', 'content': [{'reasoningContent': {'redactedContent': b'old'}}, call]},
            {'role': 'user', 'content': [result]},
        ]
        argv = ['bedrock-worker', '--model', 'bedrock/new-model', '--max-turns', '1', '--resume', session_id]
        with tempfile.TemporaryDirectory() as root, Stubber(client) as stub:
            save_conversation(session_id, {'cwd': os.getcwd(), 'model': 'old-model', 'messages': previous},
                              sessions_root=root)
            message = reply([{'text': 'Ready'}, {'reasoningContent': {'redactedContent': b'new'}}])
            request = {
                'modelId': 'new-model', 'system': ANY,
                'toolConfig': WorkspaceTools(os.getcwd(), (), read_only=False).spec(),
            }
            history = [
                {'role': 'user', 'content': [*user['content'], *previous[2]['content']]},
                {'role': 'assistant', 'content': [call]},
                {'role': 'user', 'content': [result, {'text': 'Continue.'}]},
            ]
            stub.add_response('converse', message, {**request, 'messages': history})
            stub.add_response('converse', reply([{'text': 'Done'}]), {
                **request, 'messages': [*history, message['output']['message'],
                                        {'role': 'user', 'content': [{'text': 'Finish.'}]}],
            })
            with patch.dict(os.environ, {'BEDROCK_SESSIONS_ROOT': root}), patch('sys.argv', argv):
                with patch.object(worker, 'runtime_client', return_value=client):
                    for prompt in ('Continue.', 'Finish.'):
                        with patch('sys.stdin', io.StringIO(prompt)), redirect_stdout(io.StringIO()) as output:
                            worker.main()
                        events = [json.loads(line) for line in output.getvalue().splitlines()]
                        self.assertEqual(events[-1]['type'], 'turn.completed')
                        self.assertEqual(events[-2]['thread_id'], session_id)
                saved = read_conversation(session_id)
                self.assertEqual(saved['model'], 'new-model')
                self.assertEqual(saved['messages'][:len(previous)], previous)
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
                }}], 'limit of 1 model rounds'),
            ):
                with self.subTest(error=error), Stubber(client) as stub:
                    stub.add_response('converse', reply(content, reason=reason))
                    with self.assertRaisesRegex(RuntimeError, error):
                        BedrockRuntime(client).run(
                            model='model', messages=[], workspace=workspace, max_turns=1,
                        )

    def test_a_one_shot_out_of_rounds_answers_from_what_it_read(self):
        # Grok 4.7 read files for all 60 rounds of a consultation and left no answer.
        client = boto3.client(
            'bedrock-runtime', region_name='us-east-1',
            aws_access_key_id='test', aws_secret_access_key='test',
        )
        tool_call = reply([{'toolUse': {
            'toolUseId': 'id', 'name': 'list_directory', 'input': {'path': '.'},
        }}], reason='tool_use')
        with tempfile.TemporaryDirectory() as root:
            workspace = WorkspaceTools(root, (), read_only=True)
            for final, expected in (
                (reply([{'text': 'Answer from what I read.'}]), 'Answer from what I read.'),
                (tool_call, None),  # A tool call anyway still fails.
                (reply([]), None),  # So does an empty answer.
            ):
                with self.subTest(expected=expected), Stubber(client) as stub:
                    stub.add_response('converse', tool_call)
                    stub.add_response('converse', final)
                    messages = [{'role': 'user', 'content': [{'text': 'Review.'}]}]
                    events = []
                    run = lambda: BedrockRuntime(client).run(  # noqa: E731
                        model='model', messages=messages, workspace=workspace, max_turns=1,
                        answer_at_limit=True, emit=events.append,
                    )
                    if expected is None:
                        with self.assertRaisesRegex(ToolRoundLimit, 'limit of 1 model rounds'):
                            run()
                        continue
                    text, usage = run()
                    self.assertEqual(text, expected)
                    self.assertEqual(usage['input_tokens'], 4)
                    self.assertIn('Do not call any more tools', messages[2]['content'][-1]['text'])
                    self.assertEqual(messages[-1]['content'], [{'text': expected}])
                    self.assertEqual(events[-1]['item']['text'], expected)
            with Stubber(client) as stub:  # Without the flag, the limit still fails.
                stub.add_response('converse', tool_call)
                with self.assertRaisesRegex(ToolRoundLimit, 'limit of 1 model rounds'):
                    BedrockRuntime(client).run(
                        model='model', messages=[{'role': 'user', 'content': [{'text': 'Go.'}]}],
                        workspace=workspace, max_turns=1,
                    )

    def test_a_one_shot_out_of_time_answers_from_what_it_read(self):
        # Grok 4.7 read for the whole 600s a consultation allows and was killed with nothing.
        client = boto3.client(
            'bedrock-runtime', region_name='us-east-1',
            aws_access_key_id='test', aws_secret_access_key='test',
        )
        tool_call = reply([{'toolUse': {
            'toolUseId': 'id', 'name': 'list_directory', 'input': {'path': '.'},
        }}], reason='tool_use')
        with tempfile.TemporaryDirectory() as root:
            workspace = WorkspaceTools(root, (), read_only=True)
            for final, expected in (
                (reply([{'text': 'In time.'}]), 'In time.'),
                (reply([]), None),
            ):
                with self.subTest(expected=expected), Stubber(client) as stub:
                    ticks = iter([0, 500])  # start, then after round 1 read the files
                    stub.add_response('converse', tool_call)
                    stub.add_response('converse', final)
                    messages = [{'role': 'user', 'content': [{'text': 'Review.'}]}]
                    run = lambda: BedrockRuntime(client).run(  # noqa: E731
                        model='model', messages=messages, workspace=workspace, max_turns=60,
                        answer_within=450, clock=lambda: next(ticks),
                    )
                    if expected is None:
                        with self.assertRaisesRegex(ToolRoundLimit, 'ran out of time after 450 seconds'):
                            run()
                        continue
                    self.assertEqual(run()[0], expected)
                    self.assertIn('Do not call any more tools', messages[2]['content'][-1]['text'])
            with Stubber(client) as stub:  # Within the time, it keeps reading as before.
                stub.add_response('converse', tool_call)
                stub.add_response('converse', reply([{'text': 'Done.'}]))
                text, _ = BedrockRuntime(client).run(
                    model='model', messages=[{'role': 'user', 'content': [{'text': 'Go.'}]}],
                    workspace=workspace, max_turns=60, answer_within=450, clock=lambda: 10,
                )
                self.assertEqual(text, 'Done.')

    def test_a_one_shot_deadline_leaves_time_to_answer(self):
        from unittest import mock

        from bedrock_core_lib.bedrock_core_lib.cli_client import BedrockCliClient
        from bedrock_core_lib.bedrock_core_lib.session.wire_protocol import answer_deadline, worker_arguments

        self.assertEqual(answer_deadline(600), 450)
        self.assertEqual(answer_deadline(7200), 7020)
        self.assertEqual(answer_deadline(100), 50)
        self.assertIsNone(answer_deadline(0))
        args = worker_arguments(model='m', additional_dirs=[], resume_id='', answer_within=450)
        self.assertEqual(args[args.index('--answer-within') + 1], '450')
        self.assertNotIn('--answer-within', worker_arguments(model='m', additional_dirs=[], resume_id=''))
        client = BedrockCliClient(model='example.model')
        for sandbox, expected in (('read-only', 450), ('', None)):
            with self.subTest(sandbox=sandbox), mock.patch.object(client, '_invoke') as invoke:
                client._run_prompt(prompt='p', cwd='', additional_dirs=[], sandbox_override=sandbox,
                                   timeout_seconds=600)
                self.assertEqual(invoke.call_args.kwargs['answer_within'], expected)

    def test_only_a_read_only_one_shot_answers_at_the_limit(self):
        from unittest import mock

        from bedrock_core_lib.bedrock_core_lib.cli_client import BedrockCliClient
        from bedrock_core_lib.bedrock_core_lib.session.wire_protocol import worker_arguments

        self.assertIn('--answer-at-limit', worker_arguments(
            model='m', additional_dirs=[], resume_id='', answer_at_limit=True))
        self.assertNotIn('--answer-at-limit', worker_arguments(model='m', additional_dirs=[], resume_id=''))
        client = BedrockCliClient(model='example.model')
        for sandbox, expected in (('read-only', True), ('', False)):
            with self.subTest(sandbox=sandbox), mock.patch.object(client, '_invoke') as invoke:
                client._run_prompt(prompt='p', cwd='', additional_dirs=[], sandbox_override=sandbox)
                self.assertIs(invoke.call_args.kwargs['answer_at_limit'], expected)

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
            self.assertIn('Call read_file with offset=', workspace.execute('read_file', {'path': str(target)}))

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
            stub.add_response('converse', reply([{'text': 'Ready'}], reason='stop_sequence'), {
                'modelId': 'model', 'messages': [], 'inferenceConfig': {'maxTokens': 16},
            })
            self.assertEqual(runtime.run(model='model', messages=[], max_output_tokens=16)[0], 'Ready')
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

    def test_coding_turns_enable_supported_caching_and_report_cache_usage(self):
        client = boto3.client(
            'bedrock-runtime', region_name='us-east-1',
            aws_access_key_id='test', aws_secret_access_key='test',
        )
        for model in ('us.anthropic.claude-sonnet-4-6', 'anthropic.claude-sonnet-4-6'):
            with self.subTest(model=model), tempfile.TemporaryDirectory() as root, Stubber(client) as stub:
                messages = [{'role': 'user', 'content': [{'text': 'Update the greeting.'}]}]
                workspace = WorkspaceTools(root, (), read_only=False)
                response = reply([{'text': 'Done'}])
                response['usage'].update(cacheReadInputTokens=1500, cacheWriteInputTokens=50)
                stub.add_response('converse', response, {
                    'modelId': model, 'messages': messages.copy(), 'system': ANY,
                    'toolConfig': workspace.spec(), 'additionalModelRequestFields': {
                        'cache_control': {'type': 'ephemeral'},
                    },
                })
                _, usage = BedrockRuntime(client).run(model=model, messages=messages, workspace=workspace)
                self.assertEqual(usage['cache_read_input_tokens'], 1500)
                self.assertEqual(usage['cache_creation_input_tokens'], 50)
                self.assertEqual(usage['input_tokens'], 2)
                stub.assert_no_pending_responses()

    def test_repeated_tool_rounds_pause_early_but_changed_results_keep_running(self):
        class RuntimeEndpoint(object):
            def __init__(self, path, changing):
                self.path = path
                self.changing = changing
                self.calls = 0

            def converse(self, **request):
                self.calls += 1
                if self.changing:
                    self.path.write_text(f'Version {self.calls}', encoding='utf-8')
                    if self.calls == 6:
                        return reply([{'text': 'Read all versions.'}])
                return reply([{'toolUse': {
                    'toolUseId': f'read-{self.calls}', 'name': 'read_file',
                    'input': {'path': self.path.name},
                }}], reason='tool_use')

        with tempfile.TemporaryDirectory() as root:
            path = Path(root, 'note.txt')
            path.write_text('The workspace is unchanged.', encoding='utf-8')
            workspace = WorkspaceTools(root, (), read_only=True)
            messages = [{'role': 'user', 'content': [{'text': 'Read the file.'}]}]
            endpoint = RuntimeEndpoint(path, changing=False)
            with self.assertRaisesRegex(ToolRoundLimit, 'repeated tool calls'):
                BedrockRuntime(endpoint).run(model='model', messages=messages, workspace=workspace)
            self.assertEqual(endpoint.calls, 4)
            self.assertEqual(messages[-1]['content'][0]['toolResult']['toolUseId'], 'read-4')
            endpoint = RuntimeEndpoint(path, changing=True)
            response, _ = BedrockRuntime(endpoint).run(
                model='model', messages=messages[:1], workspace=workspace,
            )
            self.assertEqual((response, endpoint.calls), ('Read all versions.', 6))

    def test_large_locale_edit_recovers_from_context_limit_without_repeating_the_write(self):
        from copy import deepcopy
        from botocore.exceptions import ClientError

        class RuntimeEndpoint(object):
            def __init__(self):
                self.requests = []

            def converse(self, **request):
                self.requests.append(deepcopy(request['messages']))
                if len(self.requests) == 1:
                    return reply([{'toolUse': {
                        'toolUseId': 'edit-1', 'name': 'replace_text',
                        'input': {'path': 'locale.json', 'old_text': '"Hello"', 'new_text': '"Welcome"'},
                    }}], reason='tool_use')
                if len(self.requests) == 2:
                    raise ClientError({'Error': {
                        'Code': 'ValidationException',
                        'Message': 'prompt is too long: 238033 tokens > 200000 maximum',
                    }}, 'Converse')
                return reply([{'text': 'Locale updated.'}])

        with tempfile.TemporaryDirectory() as root:
            path = Path(root, 'locale.json')
            original = '{"first":"' + 'é' * 150_000 + '","greeting":"Hello"}'
            path.write_text(original, encoding='utf-8')
            endpoint = RuntimeEndpoint()
            workspace = WorkspaceTools(root, (), read_only=False)
            found = workspace.execute('search_file', {'path': path.name, 'text': '"greeting"'})
            self.assertIn('"greeting":"Hello"', found)
            self.assertIn('offset=300', found)
            messages = [{'role': 'user', 'content': [{'text': 'Update the locale greeting.'}]}]
            checkpoint = {}
            events = []
            response, _ = BedrockRuntime(endpoint).run(
                model='model', messages=messages, workspace=workspace,
                checkpoint=checkpoint, emit=events.append,
            )
            self.assertEqual(response, 'Locale updated.')
            self.assertEqual(path.read_text(encoding='utf-8'), original.replace('"Hello"', '"Welcome"'))
            self.assertEqual([event['item']['type'] for event in events], ['file_change', 'agent_message'])
            self.assertEqual(len(endpoint.requests), 3)
            compacted = endpoint.requests[-1]
            self.assertEqual(len(compacted), 1)
            self.assertIn('replace_text locale.json: File written', compacted[0]['content'][0]['text'])
            self.assertIn('Update the locale greeting.', checkpoint['summary'])
            self.assertEqual(checkpoint['after'], 3)
            self.assertIn('toolUse', messages[1]['content'][0])

    def test_overlong_saved_context_is_compacted_before_it_is_sent(self):
        from copy import deepcopy

        class RuntimeEndpoint(object):
            def converse(self, **request):
                self.messages = deepcopy(request['messages'])
                return reply([{'text': 'Ready'}])

        endpoint = RuntimeEndpoint()
        runtime = BedrockRuntime(endpoint)
        messages = [
            {'role': 'user', 'content': [{'text': 'Inspect the locale files.'}]},
            {'role': 'assistant', 'content': [{'toolUse': {
                'toolUseId': 'read-1', 'name': 'read_file', 'input': {'path': 'locale.json'},
            }}, {'reasoningContent': {'redactedContent': b'reasoning'}}]},
            {'role': 'user', 'content': [{'toolResult': {
                'toolUseId': 'read-1', 'content': [{'text': 'old source contents ' * 15_000}],
            }}]},
            {'role': 'assistant', 'content': [{'text': 'I found the key.'}]},
            {'role': 'user', 'content': [{'text': 'Update that key now.'}]},
        ]
        previous = deepcopy(messages)
        checkpoint = {}
        runtime.run(model='model', messages=messages, checkpoint=checkpoint)
        compacted = endpoint.messages[0]['content'][0]['text']
        self.assertIn('Inspect the locale files.', compacted)
        self.assertEqual(endpoint.messages[1:], previous[-2:])
        self.assertLess(len(compacted), 10_000)
        self.assertEqual(messages[:-1], previous)
        messages.append({'role': 'user', 'content': [{'text': 'Thanks'}]})
        runtime.run(model='model', messages=messages, checkpoint=checkpoint)
        self.assertEqual([message['role'] for message in endpoint.messages],
                         ['user', 'assistant', 'user', 'assistant', 'user'])
        self.assertEqual(endpoint.messages[0]['content'][0]['text'], compacted)

    def test_context_limit_response_retries_once_with_an_intact_recent_tool_exchange(self):
        from copy import deepcopy

        class RuntimeEndpoint(object):
            def __init__(self):
                self.requests = []

            def converse(self, **request):
                self.requests.append(deepcopy(request['messages']))
                if len(self.requests) == 1:
                    return reply([], reason='model_context_window_exceeded')
                return reply([{'text': 'Verified the latest edit.'}])

        endpoint = RuntimeEndpoint()
        messages = [
            {'role': 'user', 'content': [{'text': 'Implement the change.'}]},
            {'role': 'assistant', 'content': [{'text': 'I will inspect the workspace.'}]},
            {'role': 'user', 'content': [{'text': 'Keep translations in locale files.'}]},
            {'role': 'assistant', 'content': [{'text': 'Understood.'}]},
            {'role': 'user', 'content': [{'text': 'Preserve formatting.'}]},
            {'role': 'assistant', 'content': [{'text': 'Old log data. ' * 5000}]},
            {'role': 'user', 'content': [{'text': 'Keep the existing API.'}]},
            {'role': 'assistant', 'content': [{'toolUse': {
                'toolUseId': 'latest', 'name': 'read_file', 'input': {'path': 'file.txt'},
            }}]},
            {'role': 'user', 'content': [{'toolResult': {
                'toolUseId': 'latest', 'content': [{'text': 'Current source.'}],
            }}]},
        ]
        tail = messages[-3:]
        response, _ = BedrockRuntime(endpoint).run(model='test-model', messages=messages)
        self.assertEqual(response, 'Verified the latest edit.')
        self.assertEqual(len(endpoint.requests), 2)
        self.assertIn('Keep translations in locale files.', endpoint.requests[1][0]['content'][0]['text'])
        self.assertEqual(endpoint.requests[1][0]['content'][-1], tail[0]['content'][0])
        self.assertEqual(endpoint.requests[1][1:], tail[1:])

    def test_context_limit_response_without_a_smaller_request_is_not_retried(self):
        client = boto3.client(
            'bedrock-runtime', region_name='us-east-1',
            aws_access_key_id='test', aws_secret_access_key='test',
        )
        with Stubber(client) as stub:
            stub.add_response('converse', reply([], reason='model_context_window_exceeded'))
            with self.assertRaisesRegex(RuntimeError, 'model_context_window_exceeded'):
                BedrockRuntime(client).run(model='test-model', messages=[])
            stub.assert_no_pending_responses()

    def test_compaction_can_recover_saved_output_without_a_user_message(self):
        client = boto3.client(
            'bedrock-runtime', region_name='us-east-1',
            aws_access_key_id='test', aws_secret_access_key='test',
        )
        messages = [{'role': 'assistant', 'content': [{'text': 'Previous output. ' * 11_000}]}]
        checkpoint = {}
        with Stubber(client) as stub:
            stub.add_response('converse', reply([{'text': 'Recovered.'}]), {
                'modelId': 'test-model', 'messages': ANY,
            })
            BedrockRuntime(client).run(model='test-model', messages=messages, checkpoint=checkpoint)
        self.assertIn('Previous output.', checkpoint['summary'])
        self.assertNotIn('user request:', checkpoint['summary'])

    def test_read_paging_keeps_utf8_and_ambiguous_edits_leave_the_file_alone(self):
        import re

        with tempfile.TemporaryDirectory() as root:
            path = Path(root, 'locale.json')
            original = 'a' * (12 * 1024 - 1) + 'éTAIL'
            path.write_text(original, encoding='utf-8')
            workspace = WorkspaceTools(root, (), read_only=False)
            page = workspace.execute('read_file', {'path': path.name})
            offset = int(re.search(r'offset=(\d+)', page)[1])
            self.assertEqual(offset, 12 * 1024 - 1)
            self.assertIn('éTAIL', workspace.execute('read_file', {'path': path.name, 'offset': offset}))
            with self.assertRaisesRegex(ValueError, 'matched more than once'):
                workspace.execute('replace_text', {'path': path.name, 'old_text': 'aaa', 'new_text': 'b'})
            self.assertEqual(path.read_text(encoding='utf-8'), original)

    def test_search_and_edit_reject_invalid_or_stale_input(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, 'locale.json')
            original = 'translation ' * 11
            path.write_text(original, encoding='utf-8')
            workspace = WorkspaceTools(root, (), read_only=False)
            for name, arguments, error in (
                ('read_file', {'offset': -1}, 'non-negative byte offset'),
                ('replace_text', {'old_text': '', 'new_text': 'x'}, 'must be non-empty'),
                ('replace_text', {'old_text': 'translation', 'new_text': 'x' * 13_000}, 'smaller replacement'),
                ('replace_text', {'old_text': 'stale', 'new_text': 'x'}, 'was not found'),
                ('search_file', {'text': ''}, 'between 1 and 512'),
            ):
                with self.subTest(name=name, error=error), self.assertRaisesRegex(ValueError, error):
                    workspace.execute(name, {'path': path.name, **arguments})
            self.assertEqual(path.read_text(encoding='utf-8'), original)
            self.assertEqual(workspace.execute('search_file', {'path': path.name, 'text': 'no such key'}), 'No matches')
            self.assertIn('More matches exist', workspace.execute(
                'search_file', {'path': path.name, 'text': 'translation'},
            ))
            with path.open('ab') as handle:
                handle.truncate(9 * 1024 * 1024)
            with self.assertRaisesRegex(ValueError, 'maximum size for search'):
                workspace.execute('search_file', {'path': path.name, 'text': 'translation'})

    def test_errors_without_a_smaller_context_are_returned_without_retry(self):
        from botocore.exceptions import ClientError

        client = boto3.client(
            'bedrock-runtime', region_name='us-east-1',
            aws_access_key_id='test', aws_secret_access_key='test',
        )
        for code, message, history in (
            ('AccessDeniedException', 'Access denied', []),
            ('ValidationException', 'The model identifier is invalid', []),
            ('ValidationException', 'prompt is too long', [
                {'role': 'user', 'content': [{'text': 'Keep this complete request.'}]},
            ]),
            ('ValidationException', 'prompt is too long', []),
        ):
            with self.subTest(code=code, message=message, history=history), Stubber(client) as stub:
                stub.add_client_error('converse', service_error_code=code, service_message=message)
                with self.assertRaisesRegex(ClientError, message):
                    BedrockRuntime(client).run(model='model', messages=history)
                stub.assert_no_pending_responses()

    def test_paused_worker_saves_the_first_session_and_resumes_without_replaying_an_edit(self):
        import io
        import json
        import os
        import runpy
        from contextlib import redirect_stdout
        from unittest.mock import patch

        from bedrock_core_lib.bedrock_core_lib import runtime, worker

        client = boto3.client(
            'bedrock-runtime', region_name='us-east-1',
            aws_access_key_id='test', aws_secret_access_key='test',
        )

        def run(argv, prompt):
            with patch('sys.argv', argv), patch('sys.stdin', io.StringIO(prompt)):
                with redirect_stdout(io.StringIO()) as output:
                    runpy.run_path(worker.__file__, run_name='__main__')
            return [json.loads(line) for line in output.getvalue().splitlines()]

        with tempfile.TemporaryDirectory() as root, Stubber(client) as stub:
            path = Path(root, 'locales.json')
            path.write_text('{"welcome":"Hello"}', encoding='utf-8')
            argv = ['bedrock-worker', '--model', 'test-model', '--max-turns', '1', '--directory', root]
            edit = {'toolUse': {
                'toolUseId': 'edit-1', 'name': 'replace_text',
                'input': {'path': str(path), 'old_text': 'Hello', 'new_text': 'Welcome'},
            }}
            with patch.dict(os.environ, {'BEDROCK_SESSIONS_ROOT': root}):
                with patch.object(runtime, 'runtime_client', return_value=client):
                    stub.add_response('converse', reply([edit], reason='tool_use'))
                    paused = run(argv, 'Update the welcome key.')
                    session_id = paused[-2]['thread_id']
                    self.assertEqual(paused[-1]['subtype'], 'tool_round_limit')
                    self.assertTrue(paused[-1]['is_error'])
                    self.assertIn('Progress is saved', paused[-1]['result'])
                    saved = read_conversation(session_id)
                    self.assertEqual(saved['checkpoint'], {})
                    self.assertEqual(saved['messages'][1]['content'], [edit])
                    stub.add_response('converse', reply([{'text': 'Updated.'}]), {
                        'modelId': 'test-model',
                        'toolConfig': WorkspaceTools(os.getcwd(), (root,), read_only=False).spec(),
                        'system': ANY,
                        'messages': [
                            *saved['messages'][:2],
                            {'role': 'user', 'content': [
                                *saved['messages'][2]['content'], {'text': 'continue'},
                            ]},
                        ],
                    })
                    resumed = run(argv + ['--resume', session_id], 'continue')
                    self.assertEqual(resumed[-2]['thread_id'], session_id)
                    self.assertEqual(resumed[-1]['type'], 'turn.completed')
                    self.assertEqual(path.read_text(encoding='utf-8'), '{"welcome":"Welcome"}')
                    self.assertEqual(len(read_conversation(session_id)['messages']), 5)

                    path.write_text('{"welcome":"Hello"}', encoding='utf-8')
                    argv[4] = '2'
                    stub.add_response('converse', reply([edit], reason='tool_use'))
                    stub.add_client_error('converse', service_error_code='ThrottlingException')
                    interrupted = run(argv, 'Update the welcome key.')
                    self.assertEqual(interrupted[-1]['type'], 'turn.failed')
                    self.assertIn('Progress is saved', interrupted[-1]['error']['message'])
                    self.assertEqual(read_conversation(interrupted[-2]['thread_id'])['messages'],
                                     saved['messages'])
                    self.assertEqual(path.read_text(encoding='utf-8'), '{"welcome":"Welcome"}')

                    stub.add_response('converse', reply([{'text': 'ok'}]), {
                        'modelId': 'test-model',
                        'inferenceConfig': {'maxTokens': 16},
                        'messages': [{'role': 'user', 'content': [{'text': 'Check model access.'}]}],
                    })
                    probe = run(argv + ['--probe'], 'Check model access.')
                    self.assertEqual(probe[-1]['type'], 'turn.completed')
                    with self.assertRaises(FileNotFoundError):
                        read_conversation(probe[-2]['thread_id'])

                    # A model that reasons first (Grok 4.7) spends the probe's 16 tokens
                    # thinking and is cut off for length: it answered, so access works.
                    stub.add_response('converse', reply([], reason='max_tokens'))
                    cut_off = run(argv + ['--probe'], 'Check model access.')
                    self.assertEqual(cut_off[-1]['type'], 'turn.completed')
                    # Any other stop is still a failed probe.
                    stub.add_response('converse', reply([], reason='guardrail_intervened'))
                    stopped = run(argv + ['--probe'], 'Check model access.')
                    self.assertEqual(stopped[-1]['type'], 'turn.failed')
                    self.assertIn('guardrail_intervened', stopped[-1]['error']['message'])

                    stub.add_client_error('converse', service_error_code='AccessDeniedException')
                    rejected = run(argv + ['--probe'], 'Check model access.')
                    self.assertEqual([event['type'] for event in rejected], ['turn.started', 'turn.failed'])
                    self.assertNotIn('Progress is saved', rejected[-1]['error']['message'])

                    different_workspace = read_conversation(session_id)
                    for cwd in (root, ''):
                        different_workspace['cwd'] = cwd
                        save_conversation(session_id, different_workspace)
                        rejected = run(argv + ['--resume', session_id], 'Continue.')
                        self.assertIn('different workspace', rejected[-1]['error']['message'])
                        self.assertEqual(read_conversation(session_id), different_workspace)
            stub.assert_no_pending_responses()

    def test_search_returns_a_read_offset_with_complete_edit_context(self):
        import re

        with tempfile.TemporaryDirectory() as root:
            path = Path(root, 'locales.json')
            entry = '"welcome":"' + ('prefix ' * 35) + 'target"'
            path.write_text('é' * 10_000 + '\n' + entry, encoding='utf-8')
            workspace = WorkspaceTools(root, (), read_only=True)
            preview = workspace.execute('search_file', {'path': path.name, 'text': 'target'})
            self.assertNotIn(entry, preview)
            read_offset = int(re.search(r'read_offset=(\d+)', preview)[1])
            page = workspace.execute('read_file', {'path': path.name, 'offset': read_offset})
            self.assertIn(entry, page)
