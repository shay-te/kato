"""Tool output is loaded on expansion, scoped to one active chat."""
import ast
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_core_lib.agent_core_lib.session.record import AgentSessionRecord
from claude_core_lib.claude_core_lib.session.streaming import SessionEvent, StreamingClaudeSession
from kato_webserver.app import create_app


class ChatToolOutputTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        projects = Path(home.name)
        self.transcript = projects / '-work' / 'aaaa1111.jsonl'
        self.transcript.parent.mkdir()
        self.enterContext(patch.dict(os.environ, {'CLAUDE_SESSIONS_ROOT': home.name}))
        self.record = AgentSessionRecord(task_id='T1', agent_session_id='aaaa1111')
        self.session = None
        self.client = create_app(session_manager=self).test_client()

    def get_record(self, task_id):
        return self.record if task_id == 'T1' else None

    def get_session(self, task_id):
        return self.session if task_id == 'T1' else None

    def read(self, tool='build', task='T1'):
        return self.client.get(f'/api/sessions/{task}/tool-output/{tool}')

    def test_saved_result_returns_only_matching_text_and_no_binary_data(self):
        blocks = [
            {'type': 'tool_result', 'tool_use_id': 'other', 'content': 'private'},
            {'type': 'tool_result', 'tool_use_id': 'build', 'content': [
                {'type': 'text', 'text': 'line one'}, {'type': 'image', 'source': {'data': 'secret'}},
                {'type': 'text', 'text': 'line two'},
            ]},
        ]
        self.transcript.write_text('broken\n' + json.dumps({'type': 'user', 'message': {'content': blocks}}))
        response = self.read()
        self.assertEqual(response.get_json(), {'output': 'line one\nline two', 'truncated': False, 'total_bytes': 17})
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(self.read(task='T2').status_code, 404)
        self.assertEqual(self.read('missing').status_code, 404)
        self.record.agent_backend = 'codex'
        self.assertEqual(self.read().status_code, 404)

    def test_live_backlog_precedes_disk_and_can_fall_through_for_an_older_turn(self):
        self.session = StreamingClaudeSession(task_id='T1', cwd=str(self.transcript.parent))
        def result(tool, text):
            return {'type': 'user', 'message': {'content': [
                {'type': 'tool_result', 'tool_use_id': tool, 'content': text},
            ]}}
        self.transcript.write_text(json.dumps(result('older', 'saved')))
        self.session._publish_event(SessionEvent(raw=result('build', 'x' * 30000 + 'done')))
        self.session._publish_event(SessionEvent(raw={'type': 'assistant'}))
        self.session._publish_event(SessionEvent(raw={'type': 'user', 'message': 'odd'}))
        payload = self.read().get_json()
        self.assertEqual(payload['total_bytes'], 30004)
        self.assertTrue(payload['truncated'])
        self.assertTrue(payload['output'].endswith('done'))
        self.assertEqual(len(payload['output']), 16384)
        self.assertEqual(self.read('older').get_json()['output'], 'saved')


class ChatToolOutputGateTests(unittest.TestCase):
    def test_only_chat_tool_output_reads_saved_results(self):
        root = Path(__file__).resolve().parents[1]
        owner = root / 'webserver/kato_webserver/chat_tool_output.py'
        violations = []
        for folder in ('webserver/kato_webserver', 'kato_core_lib'):
            for path in (root / folder).rglob('*.py'):
                if path == owner or 'tests' in path.parts:
                    continue
                source = path.read_text(encoding='utf-8')
                if 'tool_use_id' not in source:
                    continue
                for node in ast.walk(ast.parse(source)):
                    if isinstance(node, ast.Call) and any(kw.arg == 'tool_use_id' for kw in node.keywords):
                        if getattr(node.func, 'id', getattr(node.func, 'attr', '')) == 'load_history_events':
                            violations.append(f'{path.relative_to(root)}:{node.lineno}')
        self.assertEqual(violations, [], 'Read saved tool results through ChatToolOutput')
