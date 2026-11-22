"""``GET /api/sessions/<task>/chat-image`` — a prompt's thumbnail, from a real transcript.

Real transcript files in a temp ``projects`` store (Claude Code's layout), real
session records, the real route. The chat's replay drops every image's bytes,
so this is the only way a replayed prompt can draw its images.
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from flask import Flask

from agent_core_lib.agent_core_lib.session.record import AgentSessionRecord
from kato_webserver.chat_image_routes import register_chat_image_routes

PNG = b'\x89PNG\r\n\x1a\nthe-screenshot'
RECORD = 'f54ce4d7-fe7c-4922-b18a-cca493da3d6b'


def _prompt(uuid: str, *images: tuple[str, bytes]) -> str:
    return json.dumps({'type': 'user', 'uuid': uuid, 'message': {'role': 'user', 'content': [
        {'type': 'text', 'text': 'look'},
        *({'type': 'image', 'source': {
            'type': 'base64', 'media_type': media_type, 'data': base64.b64encode(data).decode('ascii'),
        }} for media_type, data in images),
    ]}}) + '\n'


class ChatImageRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix='kato-chat-image-')
        self.addCleanup(self._tmp.cleanup)
        self.projects = Path(self._tmp.name) / 'projects'
        (self.projects / '-work-T1').mkdir(parents=True)
        env = patch.dict(os.environ, {'CLAUDE_SESSIONS_ROOT': str(self.projects)})
        env.start()
        self.addCleanup(env.stop)
        self.sessions = MagicMock()
        self.workspaces = MagicMock()
        self.workspaces.get.return_value = None

    def _transcript(self, session_id: str, *lines: str) -> None:
        (self.projects / '-work-T1' / f'{session_id}.jsonl').write_text(''.join(lines), encoding='utf-8')

    def _client(self, **config):
        app = Flask(__name__)
        app.config.update({'SESSION_MANAGER': self.sessions, 'WORKSPACE_MANAGER': self.workspaces, **config})
        register_chat_image_routes(app)
        return app.test_client()

    def _get(self, client, task='T1', **query):
        return client.get(f'/api/sessions/{task}/chat-image', query_string=query)

    def test_the_image_comes_back_typed_and_kept_by_the_browser(self) -> None:
        self._transcript('aaaa1111', _prompt(RECORD, ('image/png', PNG), ('image/jpeg', b'\xff\xd8jpeg')))
        self.sessions.get_record.return_value = AgentSessionRecord(task_id='T1', agent_session_id='aaaa1111')

        first = self._get(self._client(), record=RECORD, index=0)
        second = self._get(self._client(), record=RECORD, index=1)

        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.data, PNG)
        self.assertEqual(first.mimetype, 'image/png')
        self.assertIn('immutable', first.headers['Cache-Control'])
        self.assertEqual(first.headers['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(second.mimetype, 'image/jpeg')

    def test_an_image_from_an_earlier_chat_of_the_task_is_found(self) -> None:
        self._transcript('old11111', _prompt(RECORD, ('image/png', PNG)))
        self._transcript('new22222', _prompt('bbbbbbbb-2222'))
        self.sessions.get_record.return_value = AgentSessionRecord(
            task_id='T1', agent_session_id='new22222', previous_session_ids=['old11111'],
        )

        self.assertEqual(self._get(self._client(), record=RECORD, index=0).data, PNG)

    def test_the_workspace_s_chat_counts_when_the_session_record_is_gone(self) -> None:
        self._transcript('ws333333', _prompt(RECORD, ('image/png', PNG)))
        self.sessions.get_record.return_value = None
        self.workspaces.get.return_value = SimpleNamespace(agent_session_id='ws333333')

        self.assertEqual(self._get(self._client(), record=RECORD, index=0).data, PNG)

    def test_another_task_s_image_is_not_served(self) -> None:
        self._transcript('aaaa1111', _prompt(RECORD, ('image/png', PNG)))
        self.sessions.get_record.side_effect = lambda task_id: (
            AgentSessionRecord(task_id='T1', agent_session_id='aaaa1111') if task_id == 'T1' else None
        )

        self.assertEqual(self._get(self._client(), task='T2', record=RECORD, index=0).status_code, 404)

    def test_no_such_image_is_404(self) -> None:
        self._transcript('aaaa1111', _prompt(RECORD, ('image/png', PNG)))
        self.sessions.get_record.return_value = AgentSessionRecord(task_id='T1', agent_session_id='aaaa1111')
        client = self._client()

        self.assertEqual(self._get(client, record=RECORD, index=1).status_code, 404)
        self.assertEqual(self._get(client, record='cccccccc-3333', index=0).status_code, 404)
        self.assertEqual(self._get(client, record='../../etc/passwd', index=0).status_code, 404)

    def test_a_request_that_cannot_name_an_image_is_400(self) -> None:
        client = self._client()

        self.assertEqual(self._get(client, record=RECORD, index='first').status_code, 400)
        self.assertEqual(self._get(client, record=RECORD, index=-1).status_code, 400)
        self.assertEqual(self._get(client, index=0).status_code, 400)

    def test_a_missing_or_failing_service_is_no_image_never_a_500(self) -> None:
        self.sessions.get_record.side_effect = RuntimeError('records unreadable')
        self.workspaces.get.side_effect = RuntimeError('workspaces unreadable')

        self.assertEqual(self._get(self._client(), record=RECORD, index=0).status_code, 404)
        self.assertEqual(
            self._get(self._client(SESSION_MANAGER=None, WORKSPACE_MANAGER=None), record=RECORD, index=0).status_code,
            404,
        )


class ChatImageThroughTheRealAppTests(unittest.TestCase):
    """The real app: registered, and behind the CSRF guard like every route."""

    def setUp(self) -> None:
        from kato_webserver.app import create_app
        self.client = create_app().test_client()

    def test_registered(self) -> None:
        response = self.client.get(f'/api/sessions/T1/chat-image?record={RECORD}&index=0')
        self.assertEqual(response.status_code, 404)  # no such task here — the route answered

    def test_another_site_cannot_load_it(self) -> None:
        response = self.client.get(
            f'/api/sessions/T1/chat-image?record={RECORD}&index=0',
            headers={'Sec-Fetch-Site': 'cross-site'},
        )
        self.assertEqual(response.status_code, 403)

    def test_the_ui_s_own_img_tag_can(self) -> None:
        response = self.client.get(
            f'/api/sessions/T1/chat-image?record={RECORD}&index=0',
            headers={'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-Dest': 'image', 'Referer': 'http://localhost/'},
        )
        self.assertNotEqual(response.status_code, 403)


if __name__ == '__main__':
    unittest.main()
