"""Coverage for the schema-driven ``/api/all-settings`` route.

GET returns the full section schema + each field's resolved value
and source. POST writes only schema-declared keys to
``~/.kato/settings.json`` (the schema IS the whitelist) — kato's ONLY
config file (``.env`` support was removed; kato must never read or
write one).

The settings path is redirected to a tmpfile per-test so nothing hits
the real ``~/.kato``.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from kato_webserver.app import create_app
from kato_core_lib.data_layers.service.planning_session_runner import PlanningSessionRunner
from kato_core_lib.helpers.claude_model_settings_utils import CLAUDE_MODEL_KEY
from kato_core_lib.helpers.kato_settings_schema_utils import all_settings_keys
from kato_core_lib.helpers.lessons_path_utils import AUTO_PUSH_SKILLS_KEY, SHARED_SKILLS_KEY
from kato_core_lib.kato_core_lib import KatoCoreLib


class _FakeManager:
    def list_records(self):
        return []
    def get_record(self, task_id):  # noqa: ARG002
        return None
    def get_session(self, task_id):  # noqa: ARG002
        return None


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.env_path = self.tmp / '.env'
        self.settings_path = self.tmp / 'settings.json'

    def _env(self, extra=None):
        base = {
            'KATO_SETTINGS_FILE': str(self.settings_path),
        }
        if extra:
            base.update(extra)
        return base

    def _client(self):
        return create_app(session_manager=_FakeManager()).test_client()

    def _saved(self):
        if not self.settings_path.is_file():
            return {}
        return json.loads(self.settings_path.read_text(encoding='utf-8'))


class AllSettingsGetTests(_Base):

    def test_each_setting_has_one_location_in_the_drawer(self) -> None:
        with patch.dict(os.environ, self._env({'OPENHANDS_LLM_MODEL': 'openrouter/example/model'})):
            response = self._client().get('/api/all-settings')
        self.assertEqual(response.status_code, 200)
        fields = [
            (section['id'], field)
            for section in response.get_json()['sections']
            for field in section['fields']
        ]
        keys = [field['key'] for _, field in fields]
        self.assertCountEqual(keys, set(keys), 'A setting should appear in only one section')
        [(section_id, model)] = [
            (section_id, field) for section_id, field in fields
            if field['key'] == 'OPENHANDS_LLM_MODEL'
        ]
        self.assertEqual(section_id, 'openrouter')
        self.assertEqual(model['value'], 'openrouter/example/model')
        self.assertEqual(model['datalist'], 'openrouter')
        self.assertEqual(model['group'], 'Model and connection')
        groups = {field['key']: field.get('group') for _, field in fields}
        self.assertEqual(groups['OPENHANDS_LLM_TIMEOUT'], 'Request options')
        self.assertEqual(groups['OPENHANDS_TESTING_PORT'], 'Testing container')
        self.assertEqual(groups['AWS_ACCESS_KEY_ID'], 'AWS connection')
        self.assertEqual(groups['EMAIL_CORE_LIB_SEND_IN_BLUE_API_KEY'], 'Email delivery (Brevo)')
        self.assertEqual(groups['KATO_FAILURE_EMAIL_TEMPLATE_ID'], 'Failure emails')
        self.assertEqual(groups['KATO_COMPLETION_EMAIL_TEMPLATE_ID'], 'Completion emails')
        self.assertEqual(groups['SLACK_WEBHOOK_URL_ERRORS_EMAIL'], 'Slack notifications')

    def test_returns_sections_with_fields(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().get('/api/all-settings')
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        ids = {s['id'] for s in body['sections']}
        # The headline sections must be present.
        for expected in (
            'general', 'claude_agent', 'sandbox',
            'security_scanner', 'email_slack', 'openhands', 'aws',
        ):
            self.assertIn(expected, ids)
        # Every field carries the resolver fields the UI needs.
        sample = body['sections'][0]['fields'][0]
        for k in ('key', 'type', 'label', 'value', 'source'):
            self.assertIn(k, sample)

    def test_bedrock_settings_group_contains_chat_and_connection_fields(self) -> None:
        with patch.dict(os.environ, self._env()):
            response = self._client().get('/api/all-settings')
        sections = response.get_json()['sections']
        section = next(section for section in sections if section['label'] == 'Amazon Bedrock')
        keys = {field['key'] for field in section['fields']}
        self.assertTrue({
            'KATO_BEDROCK_ENABLED', 'KATO_BEDROCK_MODEL',
            'AWS_REGION_NAME', 'AWS_BEARER_TOKEN_BEDROCK',
        } <= keys)
        self.assertEqual(sum(
            field['key'] == 'AWS_BEARER_TOKEN_BEDROCK'
            for section in sections for field in section['fields']
        ), 1)

    def test_default_chat_setting_offers_claude_bedrock_and_gpt(self) -> None:
        with patch.dict(os.environ, self._env()):
            sections = self._client().get('/api/all-settings').get_json()['sections']
        general = next(section for section in sections if section['id'] == 'general')
        field = next(field for field in general['fields'] if field['key'] == 'KATO_CHAT_AGENT')
        self.assertTrue({'claude', 'bedrock', 'codex'} <= set(field['options']))
        self.assertEqual(field['option_labels']['codex'], 'GPT (Codex)')

    def test_action_guard_section_present_with_concrete_defaults(self) -> None:
        # No settings.json / .env values → every Action Guard picker must
        # still resolve to a CONCRETE block/ask/allow (never blank/"Auto").
        with patch.dict(os.environ, self._env(), clear=False):
            for key in list(os.environ):
                if key.startswith('KATO_ACTION_GUARD_'):
                    del os.environ[key]
            resp = self._client().get('/api/all-settings')
        section = next(
            s for s in resp.get_json()['sections'] if s['id'] == 'action_guard'
        )
        selects = [f for f in section['fields'] if f['type'] == 'select']
        self.assertTrue(selects)
        for field in selects:
            self.assertIn(field['value'], ('block', 'ask', 'allow'))
            self.assertEqual(field['source'], 'action_guard_secure_default')
        cred = next(
            f for f in selects if f['key'] == 'KATO_ACTION_GUARD_CREDENTIAL_READ'
        )
        self.assertEqual(cred['value'], 'block')

    def test_action_guard_keys_are_in_the_write_whitelist(self) -> None:
        keys = all_settings_keys()
        self.assertIn('KATO_ACTION_GUARD_ENABLED', keys)
        self.assertIn('KATO_ACTION_GUARD_CREDENTIAL_READ', keys)

    def test_sandbox_section_carries_danger_metadata(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().get('/api/all-settings')
        sandbox = next(
            s for s in resp.get_json()['sections'] if s['id'] == 'sandbox'
        )
        bypass = next(
            f for f in sandbox['fields']
            if f['key'] == 'KATO_CLAUDE_BYPASS_PERMISSIONS'
        )
        self.assertTrue(bypass.get('danger'))

    def test_general_section_exposes_lessons_path(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().get('/api/all-settings')
        general = next(
            s for s in resp.get_json()['sections'] if s['id'] == 'general'
        )
        lessons = next(
            f for f in general['fields']
            if f['key'] == 'KATO_LESSONS_PATH'
        )

        self.assertEqual(lessons['type'], 'text')
        self.assertIn('lessons', lessons['label'].lower())

    def test_value_resolves_from_settings_json(self) -> None:
        self.settings_path.write_text(
            json.dumps({'KATO_MAX_PARALLEL_TASKS': '4'}), encoding='utf-8',
        )
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('KATO_MAX_PARALLEL_TASKS', None)
            with patch.dict(os.environ, self._env()):
                resp = self._client().get('/api/all-settings')
        general = next(
            s for s in resp.get_json()['sections'] if s['id'] == 'general'
        )
        field = next(
            f for f in general['fields']
            if f['key'] == 'KATO_MAX_PARALLEL_TASKS'
        )
        self.assertEqual(field['value'], '4')
        self.assertEqual(field['source'], 'kato_settings')


class AllSettingsPostTests(_Base):

    def test_saving_the_claude_default_changes_next_spawns_without_a_restart(self) -> None:
        class SpawnRecorder(_FakeManager):
            def start_session(self, **kwargs):
                return SimpleNamespace(model=kwargs['model'])

        manager = SpawnRecorder()
        cfg = SimpleNamespace(
            agent_backend='claude', claude=SimpleNamespace(binary='claude', model='opus'),
            codex=SimpleNamespace(binary='codex', model='gpt-test'),
        )
        with patch.dict(os.environ, self._env({CLAUDE_MODEL_KEY: 'opus'})):
            runner = PlanningSessionRunner.from_config(cfg, 'claude', manager)
            headless = KatoCoreLib._build_agent_client(cfg, 1)
            app = create_app(session_manager=manager, planning_session_runner=runner)
            client = app.test_client()

            def spawn(task_id, **kwargs):
                return runner.start_session(task_id=task_id, task_summary='', initial_prompt='hi',
                                            cwd=str(self.tmp), **kwargs)

            self.assertEqual(headless.model, 'opus')
            already_open = spawn('MODEL-TEST-1')
            self.assertEqual(already_open.model, 'opus')
            response = client.post('/api/all-settings', json={'updates': {CLAUDE_MODEL_KEY: 'sonnet'}})
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.get_json()['restart_required'])
            self.assertEqual(spawn('MODEL-TEST-2').model, 'sonnet')
            self.assertEqual(spawn('MODEL-TEST-3', model='haiku').model, 'haiku')
            self.assertEqual(runner.defaults_for_backend('codex').model, 'gpt-test')
            self.assertEqual(already_open.model, 'opus')
            argv = headless._build_command(additional_dirs=[], agent_session_id='', resolve_binary=False)
            self.assertEqual(argv[argv.index('--model') + 1], 'sonnet')

            response = client.post('/api/all-settings', json={'updates': {CLAUDE_MODEL_KEY: ''}})
            self.assertFalse(response.get_json()['restart_required'])
            field = next(f for s in client.get('/api/all-settings').get_json()['sections']
                         for f in s['fields'] if f['key'] == CLAUDE_MODEL_KEY)
            self.assertEqual(field['value'], '')
            self.assertEqual(spawn('MODEL-TEST-4').model, '')
            argv = headless._build_command(additional_dirs=[], agent_session_id='', resolve_binary=False)
            self.assertNotIn('--model', argv)

    def test_writes_whitelisted_keys_to_settings_json(self) -> None:
        self.env_path.write_text('# keep\nX=1\n', encoding='utf-8')
        env_before = self.env_path.read_text(encoding='utf-8')
        with patch.dict(os.environ, self._env()):
            resp = self._client().post(
                '/api/all-settings',
                json={'updates': {
                    'KATO_LOG_LEVEL': 'debug',
                    'KATO_SECURITY_SCANNER_ENABLED': True,
                }},
            )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()['restart_required'])
        saved = self._saved()
        self.assertEqual(saved['KATO_LOG_LEVEL'], 'debug')
        # Bool coerced to the settings.json string form.
        self.assertEqual(saved['KATO_SECURITY_SCANNER_ENABLED'], 'true')
        # .env untouched.
        self.assertEqual(self.env_path.read_text(encoding='utf-8'), env_before)

    def test_writes_lessons_path_to_settings_json(self) -> None:
        target = '/Users/shaytessler/Desktop/dev_kato/lessons.md'
        with patch.dict(os.environ, self._env()):
            resp = self._client().post(
                '/api/all-settings',
                json={'updates': {'KATO_LESSONS_PATH': target}},
            )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._saved()['KATO_LESSONS_PATH'], target)

    def test_shared_skills_folder_is_editable_in_general_settings(self) -> None:
        target = '/work/shared-skills'
        with patch.dict(os.environ, self._env()):
            client = self._client()
            response = client.post('/api/all-settings', json={'updates': {'KATO_SKILLS_DIR': target}})
            general = next(s for s in client.get('/api/all-settings').get_json()['sections']
                           if s['id'] == 'general')
            field = next(f for f in general['fields'] if f['key'] == 'KATO_SKILLS_DIR')

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()['restart_required'])
        self.assertEqual(self._saved()['KATO_SKILLS_DIR'], target)
        self.assertEqual(field['type'], 'text')
        self.assertEqual(field['value'], target)

    def test_skills_auto_push_is_available_only_for_a_git_checkout(self) -> None:
        target = self.tmp / 'skills'
        with patch.dict(os.environ, self._env({SHARED_SKILLS_KEY: '', AUTO_PUSH_SKILLS_KEY: ''})):
            client = self._client()

            def field():
                return next(f for s in client.get('/api/all-settings').get_json()['sections']
                            for f in s['fields'] if f['key'] == AUTO_PUSH_SKILLS_KEY)

            self.assertTrue(field()['disabled_reason'])
            target.mkdir()
            updates = {SHARED_SKILLS_KEY: str(target), AUTO_PUSH_SKILLS_KEY: True}
            response = client.post('/api/all-settings', json={'updates': updates})
            self.assertEqual(response.status_code, 400)
            self.assertNotIn(AUTO_PUSH_SKILLS_KEY, self._saved())
            subprocess.run(['git', '-C', str(target), 'init', '--quiet'], check=True)
            response = client.post('/api/all-settings', json={'updates': updates})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(field()['disabled_reason'], '')
            self.assertEqual(self._saved()[AUTO_PUSH_SKILLS_KEY], 'true')

    def test_unknown_key_is_dropped(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().post(
                '/api/all-settings',
                json={'updates': {
                    'KATO_LOG_LEVEL': 'info',
                    'TOTALLY_MADE_UP_KEY': 'x',
                    # A provider key is owned by another tab — the
                    # schema whitelist must NOT accept it here.
                    'YOUTRACK_API_TOKEN': 'leak',
                }},
            )
        self.assertEqual(resp.status_code, 200)
        saved = self._saved()
        self.assertIn('KATO_LOG_LEVEL', saved)
        self.assertNotIn('TOTALLY_MADE_UP_KEY', saved)
        self.assertNotIn('YOUTRACK_API_TOKEN', saved)

    def test_empty_updates_rejected(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().post('/api/all-settings', json={'updates': {}})
        self.assertEqual(resp.status_code, 400)

    def test_non_object_updates_rejected(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().post(
                '/api/all-settings', json={'updates': 'nope'},
            )
        self.assertEqual(resp.status_code, 400)

    def test_schema_whitelist_excludes_provider_and_repo_keys(self) -> None:
        # Guard the architectural boundary: provider + repo-root keys
        # have dedicated tabs and must NOT be in the generic whitelist.
        keys = all_settings_keys()
        for owned_elsewhere in (
            'REPOSITORY_ROOT_PATH', 'KATO_ISSUE_PLATFORM',
            'YOUTRACK_API_TOKEN', 'BITBUCKET_API_TOKEN',
        ):
            self.assertNotIn(owned_elsewhere, keys)


if __name__ == '__main__':
    unittest.main()


class ReleaseNotesSettingsRouteTests(_Base):
    """Release notes live in Settings, apply without a restart, and refuse a bad path."""

    def _section(self):
        with patch.dict(os.environ, self._env()):
            resp = self._client().get('/api/all-settings')
        return next(s for s in resp.get_json()['sections'] if s['id'] == 'release_notes')

    def test_the_release_notes_group_offers_every_setting(self) -> None:
        fields = {f['key']: f for f in self._section()['fields']}
        self.assertEqual(set(fields), {
            'KATO_RELEASE_NOTES_ENABLED', 'KATO_RELEASE_NOTES_PATH',
            'KATO_RELEASE_NOTES_DESTINATION', 'KATO_RELEASE_NOTES_GOOGLE_DOC_URL',
            'KATO_RELEASE_NOTES_GOOGLE_CREDENTIALS_PATH',
        })
        self.assertEqual(fields['KATO_RELEASE_NOTES_DESTINATION']['options'], ['file', 'file_and_google_doc'])
        self.assertEqual(fields['KATO_RELEASE_NOTES_ENABLED']['type'], 'bool')

    def test_saving_them_applies_without_a_restart(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().post('/api/all-settings', json={'updates': {
                'KATO_RELEASE_NOTES_PATH': str(self.tmp / 'notes' / 'release-notes.md'),
                'KATO_RELEASE_NOTES_DESTINATION': 'file',
            }})
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertFalse(body['restart_required'])
        self.assertIn('Release notes', body['message'])
        self.assertEqual(self._saved()['KATO_RELEASE_NOTES_DESTINATION'], 'file')

    def test_a_path_inside_the_workspaces_folder_is_refused(self) -> None:
        workspaces = self.tmp / 'workspaces'
        with patch.dict(os.environ, self._env({'KATO_WORKSPACES_ROOT': str(workspaces)})):
            resp = self._client().post('/api/all-settings', json={'updates': {
                'KATO_RELEASE_NOTES_PATH': str(workspaces / 'UNA-1' / 'notes.md'),
            }})
        self.assertEqual(resp.status_code, 400)
        self.assertIn('inside the workspaces folder', json.dumps(resp.get_json()))
        self.assertNotIn('KATO_RELEASE_NOTES_PATH', self._saved())

    def test_an_unknown_destination_is_refused(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().post('/api/all-settings', json={'updates': {
                'KATO_RELEASE_NOTES_DESTINATION': 'carrier-pigeon',
            }})
        self.assertEqual(resp.status_code, 400)

    def test_mixed_with_a_restart_setting_still_asks_for_a_restart(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().post('/api/all-settings', json={'updates': {
                'KATO_RELEASE_NOTES_ENABLED': 'false',
                'KATO_LOG_LEVEL': 'debug',
            }})
        self.assertTrue(resp.get_json()['restart_required'])
