"""A resume refused because the chat was deleted says so, and stays refused."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_core_lib.agent_core_lib.session.chat_history_gone import ChatHistoryGoneError
from claude_core_lib.claude_core_lib.session.manager import ClaudeSessionManager

_CHAT = '11111111-aaaa-bbbb-cccc-deadbeef0001'


class ChatHistoryGoneTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.projects = self.root / 'projects'
        env = mock.patch.dict(os.environ, {'CLAUDE_SESSIONS_ROOT': str(self.projects)})
        env.start()
        self.addCleanup(env.stop)
        self.spawned = []
        self.manager = ClaudeSessionManager(
            state_dir=self.root / 'state', session_factory=self._rejects_resume,
        )

    def _rejects_resume(self, **kwargs):
        self.spawned.append(kwargs['resume_session_id'])
        return SimpleNamespace(
            is_alive=False, terminal_event=None, start=lambda initial_prompt='': None,
            terminate=lambda: None,
            stderr_snapshot=lambda: [f'No conversation found with session ID: {_CHAT}'],
        )

    def _refusal(self) -> RuntimeError:
        with self.assertRaises(RuntimeError) as caught:
            self.manager._spawn_with_resume_self_heal(
                normalized_task_id='T1', factory_kwargs={'cwd': str(self.root)},
                initial_prompt='go', resume_session_id=_CHAT,
            )
        self.assertEqual(self.spawned, [_CHAT])  # never a fresh one by itself
        return caught.exception

    def test_deleted_history_is_named_as_such(self) -> None:
        self.projects.mkdir()
        refusal = self._refusal()
        self.assertIsInstance(refusal, ChatHistoryGoneError)
        self.assertIn('start a new chat', str(refusal).lower())

    def test_history_still_on_disk_is_an_ordinary_refusal(self) -> None:
        folder = self.projects / 'elsewhere'
        folder.mkdir(parents=True)
        (folder / f'{_CHAT}.jsonl').write_text('{}\n', encoding='utf-8')
        self.assertNotIsInstance(self._refusal(), ChatHistoryGoneError)

    def test_a_missing_store_proves_nothing(self) -> None:
        self.assertNotIsInstance(self._refusal(), ChatHistoryGoneError)


if __name__ == '__main__':
    unittest.main()
