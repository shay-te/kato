"""Exercise the live agent map endpoints through the session's real control channel."""
import ast
import threading
import unittest
from pathlib import Path

from claude_core_lib.claude_core_lib.session.streaming import SessionEvent, StreamingClaudeSession
from claude_core_lib.claude_core_lib.tests.session.test_remote_control import _RespondingProc, _error, _success
from kato_webserver.app import create_app


class BackgroundJobControlTests(unittest.TestCase):
    base = '/api/sessions/T1/background-jobs/'

    def setUp(self):
        self.reply = {'output': 'building', 'total_bytes': 8}
        self.proc = _RespondingProc(self.respond)
        self.session = StreamingClaudeSession(task_id='T1', cwd='/tmp')
        self.session._agent_session_id = 'current'
        self.session._proc = self.proc
        reader = threading.Thread(target=self.session._stdout_reader_loop, daemon=True)
        reader.start()
        self.addCleanup(self.proc.stderr.close)
        self.addCleanup(self.proc.stdout.close)
        self.addCleanup(reader.join, 2)
        self.addCleanup(self.proc.close_stdout)
        self.session._publish_event(SessionEvent(raw={
            'type': 'system', 'subtype': 'task_started', 'task_id': 'build',
            'is_backgrounded': True, 'tool_use_id': 'tool',
        }))
        self.client = create_app(session_manager=self).test_client()

    def get_session(self, task_id):
        return self.session if task_id == 'T1' else None

    def respond(self, envelope):
        if isinstance(self.reply, str):
            return _error(envelope['request_id'], self.reply)
        return _success(envelope['request_id'], self.reply)

    def test_output_and_stop_only_address_the_named_job(self):
        response = self.client.get(self.base + 'build/output?agent_session_id=current')
        self.assertEqual(response.get_json(), {**self.reply, 'truncated': False})
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.reply = None
        self.assertEqual(self.client.post(self.base + 'build/stop').get_json(), {'ok': True})
        self.assertEqual([row['request'] for row in self.proc.written], [
            {'subtype': 'get_task_output', 'task_id': 'build'},
            {'subtype': 'stop_task', 'task_id': 'build'},
        ])
        self.assertTrue(self.session.is_alive)
        self.assertEqual(len(self.session.recent_events()), 1)
        self.session._publish_event(SessionEvent(raw={
            'type': 'system', 'subtype': 'task_notification', 'task_id': 'build',
        }))
        self.assertEqual(self.client.post(self.base + 'build/stop').status_code, 409)
        self.assertEqual(len(self.proc.written), 2)

    def test_stale_session_unknown_job_and_wrong_method_never_send_controls(self):
        for endpoint in ('missing/stop', 'tool/stop', 'build/stop?agent_session_id=old'):
            self.assertEqual(self.client.post(self.base + endpoint).status_code, 409)
        self.assertEqual(self.client.get(self.base.replace('T1', 'T2') + 'build/output').status_code, 409)
        self.assertEqual(self.client.get(self.base + 'build/stop').status_code, 405)
        self.assertEqual(self.client.post(self.base + 'build/output').status_code, 405)
        self.assertEqual(self.proc.written, [])

    def test_unsupported_agent(self):
        self.session.background_job = None
        self.assertEqual(self.client.get(self.base + 'build/output').status_code, 409)

    def test_output_is_bounded_even_with_multibyte_characters(self):
        self.reply = {'output': 'א' * 10000 + '!', 'total_bytes': 20001}
        result = self.client.get(self.base + 'build/output').get_json()
        self.assertTrue(result['truncated'])
        self.assertEqual(result['total_bytes'], 20001)
        self.assertEqual(result['output'], 'א' * 8191 + '!')
        self.reply = {'output': 'end', 'total_bytes': 123456}
        self.assertTrue(self.client.get(self.base + 'build/output').get_json()['truncated'])

    def test_failed_output_can_be_retried_and_stop_refusal_is_reported(self):
        for bad in ({}, {'output': '', 'total_bytes': -1}, {'output': '', 'total_bytes': True}):
            self.reply = bad
            self.assertEqual(self.client.get(self.base + 'build/output').status_code, 502)
        self.reply = {'output': '', 'total_bytes': 0}
        self.assertEqual(self.client.get(self.base + 'build/output').status_code, 200)
        self.reply = 'Task cannot be stopped'
        response = self.client.post(self.base + 'build/stop')
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.get_json()['error'], self.reply)


class BackgroundJobGateTests(unittest.TestCase):
    def test_only_background_jobs_builds_cli_job_controls(self):
        root = Path(__file__).resolve().parents[1]
        owner = root / 'claude_core_lib/claude_core_lib/session/background_jobs.py'
        violations = []
        for package in ('claude_core_lib', 'kato_core_lib', 'webserver/kato_webserver'):
            for path in (root / package).rglob('*.py'):
                if path == owner or 'tests' in path.parts:
                    continue
                source = path.read_text(encoding='utf-8')
                for node in ast.walk(ast.parse(source, filename=str(path))):
                    if isinstance(node, ast.Constant) and node.value in ('stop_task', 'get_task_output'):
                        violations.append(f'{path.relative_to(root)}:{node.lineno} {node.value}')
        self.assertEqual(violations, [], 'Use BackgroundJobs.control_request for background tasks')
