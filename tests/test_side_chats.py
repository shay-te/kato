"""Side chats: another chat on a task, beside its own, in the task's folder.

Real session managers, the real chat runner and the real HTTP routes; only the
agent subprocess is faked.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from claude_core_lib.claude_core_lib import ClaudeSessionManager
from kato_core_lib.data_layers.service.lid_awake.agents import agents_are_working
from kato_core_lib.data_layers.service.planning_session_runner import (
    PlanningSessionRunner,
    StreamingSessionDefaults,
)
from kato_core_lib.data_layers.service.side_chats import SessionsWithSideChats, side_records
from kato_core_lib.helpers.side_chat_utils import is_side_chat, owning_task
from kato_webserver.agent_git_busy import agent_git_busy_reason
from kato_webserver.app import create_app

_CHAT = 'UNA-1~chat1'


class _FakeSession(object):
    """The agent subprocess."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.task_id = kwargs.get('task_id', '')
        self.cwd = kwargs.get('cwd', '')
        self.agent_session_id = f'session-of-{self.task_id}'
        self.is_alive = True
        self.is_working = False
        self.git_access = 'local'
        self.permission_mode = kwargs.get('permission_mode', '')
        self.model = kwargs.get('model', '')
        self.effort = kwargs.get('effort', '')
        self.asks = []
        self.sent = []

    def start(self, initial_prompt: str = ''):
        self.sent.append(initial_prompt)

    def send_user_message(self, text, images=None):
        self.sent.append(text)

    def terminate(self, *args, **kwargs):
        self.is_alive = False

    def pending_control_requests(self):
        return list(self.asks)

    def pending_control_request_tool(self):
        return ''

    def recent_events(self, *args, **kwargs):
        return []


class _Workspaces(object):
    """One task, UNA-1, with one repository clone."""

    def __init__(self, root: Path):
        self.folder = root / 'UNA-1'
        (self.folder / 'repo').mkdir(parents=True)

    def get(self, task_id):
        if task_id != 'UNA-1':
            return None
        fields = {
            'task_id': 'UNA-1', 'task_summary': 'Ship it', 'task_description': 'All of it.',
            'cwd': str(self.folder / 'repo'), 'repository_ids': ['repo'], 'status': 'active',
        }
        return SimpleNamespace(to_dict=lambda: dict(fields), **fields)

    def workspace_path(self, task_id):
        return self.folder.parent / task_id

    def repository_path(self, task_id, repository_id):
        return self.folder.parent / task_id / repository_id

    def list_workspaces(self):
        return [self.get('UNA-1')]


class SideChatTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.spawned = {}

        def spawn(**kwargs):
            session = _FakeSession(**kwargs)
            self.spawned[session.task_id] = session
            return session

        self.tasks = ClaudeSessionManager(state_dir=root / 'sessions', session_factory=spawn)
        self.sessions = SessionsWithSideChats(
            self.tasks,
            ClaudeSessionManager(state_dir=root / 'side', session_factory=spawn),
        )
        self.workspaces = _Workspaces(root)
        runner = PlanningSessionRunner(self.sessions, StreamingSessionDefaults(binary='claude'))
        self.app = create_app(
            session_manager=self.sessions, planning_session_runner=runner,
            workspace_manager=self.workspaces, fallback_state_dir=str(root / 'fallback'),
        )
        self.client = self.app.test_client()

    def send(self, chat_id, text='hello'):
        return self.client.post(f'/api/sessions/{chat_id}/messages', json={'text': text})

    def test_the_id_names_its_task(self):
        self.assertTrue(is_side_chat(_CHAT))
        self.assertFalse(is_side_chat('UNA-1'))
        self.assertEqual(owning_task(_CHAT), 'UNA-1')

    def test_a_first_message_starts_a_chat_of_its_own_in_the_task_folder(self):
        self.send('UNA-1', 'main')
        response = self.send(_CHAT, 'side question')
        self.assertLess(response.status_code, 300, response.get_json())
        side = self.spawned[_CHAT]
        self.assertEqual(side.cwd, str(self.workspaces.folder / 'repo'))
        self.assertIn('side question', side.sent[0])
        self.assertIn('Ship it', side.sent[0])
        self.assertEqual(side.kwargs.get('sandbox_root'), str(self.workspaces.folder))
        self.assertTrue(self.spawned['UNA-1'].is_alive)
        self.assertNotEqual(side.agent_session_id, self.spawned['UNA-1'].agent_session_id)

    def test_a_side_chat_is_never_a_task(self):
        self.send(_CHAT)
        self.assertEqual(self.sessions.list_records(), [])
        self.assertEqual([record.task_id for record in side_records(self.sessions, 'una-1')], [_CHAT])
        listed = [row['task_id'] for row in self.client.get('/api/sessions').get_json()]
        self.assertEqual(listed, ['UNA-1'])

    def test_a_chat_that_has_not_started_streams_instead_of_reading_as_missing(self):
        body = self.client.get(f'/api/sessions/{_CHAT}/events').get_data(as_text=True)
        self.assertNotIn('session_missing', body)
        gone = self.client.get('/api/sessions/UNA-9~chat1/events').get_data(as_text=True)
        self.assertIn('session_missing', gone)

    def test_its_approval_asks_are_offered_and_it_counts_as_working(self):
        self.send(_CHAT)
        side = self.spawned[_CHAT]
        side.asks = [{'request_id': 'r1', 'tool_name': 'Bash', 'request': {}}]
        pending = self.client.get('/api/permissions/pending').get_json()
        self.assertIn(_CHAT, str(pending))
        side.is_working = True
        self.assertTrue(agents_are_working(self.sessions))
        self.assertTrue(agent_git_busy_reason(self.sessions, 'UNA-1'))

    def test_its_draft_never_overwrites_the_task_draft(self):
        self.client.post('/api/sessions/UNA-1/draft', json={'text': 'mine'})
        self.client.post(f'/api/sessions/{_CHAT}/draft', json={'text': 'theirs'})
        self.assertEqual(self.client.get('/api/sessions/UNA-1/draft').get_json()['text'], 'mine')
        self.assertFalse((self.workspaces.folder.parent / _CHAT).exists())

    def test_removing_the_task_removes_its_side_chats(self):
        self.send('UNA-1')
        self.send(_CHAT)
        self.sessions.terminate_session('UNA-1', remove_record=True)
        self.assertEqual(side_records(self.sessions), [])
        self.assertFalse(self.spawned[_CHAT].is_alive)

    def test_stopping_the_task_leaves_its_side_chat_and_shutdown_ends_both(self):
        self.send('UNA-1')
        self.send(_CHAT)
        self.sessions.terminate_session('UNA-1')
        self.assertTrue(self.spawned[_CHAT].is_alive)
        self.sessions.shutdown()
        self.assertFalse(self.spawned[_CHAT].is_alive)


if __name__ == '__main__':
    unittest.main()
