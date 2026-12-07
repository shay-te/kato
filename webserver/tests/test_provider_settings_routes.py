"""Coverage for the task-provider + git-provider settings routes.

Two distinct concepts share the same settings.json backing store:

* ``/api/task-providers`` — where tickets live + which platform
  kato polls. Has an "active" selector that writes
  ``KATO_ISSUE_PLATFORM``. Full per-platform field set.
* ``/api/git-providers`` — credentials kato uses to clone / push /
  open PRs. NO active selector (host inferred from repo URLs).
  Connection-level keys only; never touches KATO_ISSUE_PLATFORM.

The settings path is overridden per-test via ``KATO_SETTINGS_FILE``
so nothing touches the real ``~/.kato/settings.json``.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kato_webserver.app import create_app


class _FakeManager:
    def list_records(self):
        return []
    def get_record(self, task_id):  # noqa: ARG002
        return None
    def get_session(self, task_id):  # noqa: ARG002
        return None


class _ProviderRouteTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.env_path = Path(self._tmp.name) / '.env'  # must never be created
        self.settings_path = Path(self._tmp.name) / 'settings.json'  # the ONLY store

    def _client(self):
        app = create_app(session_manager=_FakeManager())
        return app.test_client()

    def _env(self, extra=None):
        base = {
            'KATO_SETTINGS_FILE': str(self.settings_path),
        }
        if extra:
            base.update(extra)
        return base

    def _saved(self):
        """Parsed settings.json after a POST (the new write target)."""
        import json
        if not self.settings_path.is_file():
            return {}
        return json.loads(self.settings_path.read_text(encoding='utf-8'))


class TaskProvidersGetTests(_ProviderRouteTestBase):

    def test_lists_all_task_platforms(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('KATO_ISSUE_PLATFORM', None)
            with patch.dict(os.environ, self._env()):
                resp = self._client().get('/api/task-providers')
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        for name in ('youtrack', 'jira', 'github', 'gitlab', 'bitbucket'):
            self.assertIn(name, body['providers'])
        # Default active is youtrack when nothing is set.
        self.assertEqual(body['active'], 'youtrack')

    def test_active_reflects_env_var(self) -> None:
        with patch.dict(os.environ, self._env({'KATO_ISSUE_PLATFORM': 'jira'})):
            resp = self._client().get('/api/task-providers')
        self.assertEqual(resp.get_json()['active'], 'jira')

    def test_shared_git_credentials_have_a_single_editor_without_changing_setup_fields(self) -> None:
        with patch.dict(os.environ, self._env({'GITHUB_API_TOKEN': 'stored-token'})):
            client = self._client()
            trackers = client.get('/api/task-providers').get_json()['providers']
            git_hosts = client.get('/api/git-providers').get_json()['providers']

        for name in ('github', 'gitlab', 'bitbucket'):
            with self.subTest(provider=name):
                shared = trackers[name]['shared_git_fields']
                self.assertEqual(set(shared), trackers[name]['fields'].keys() & git_hosts[name]['fields'].keys())
        self.assertNotIn('shared_git_fields', trackers['jira'])
        self.assertIn('GITHUB_API_TOKEN', trackers['github']['fields'])

    def test_each_provider_says_its_order_and_each_field_its_real_default(self) -> None:
        with patch.dict(os.environ, self._env({'KATO_ISSUE_PLATFORM': 'jira'})):
            jira = self._client().get('/api/task-providers').get_json()['providers']['jira']
        # JSON sorts the fields: the order is how the form shows them.
        self.assertEqual(jira['order'][:3], ['JIRA_API_BASE_URL', 'JIRA_EMAIL', 'JIRA_API_TOKEN'])
        self.assertEqual(sorted(jira['order']), sorted(jira['fields']))
        # Jira's own defaults, read from the config files (never YouTrack's).
        self.assertEqual(jira['fields']['JIRA_DONE_STATE_FIELD']['default'], 'status')
        self.assertEqual(jira['fields']['JIRA_REVIEW_STATE']['default'], 'In Review')
        self.assertEqual(jira['fields']['JIRA_API_TOKEN']['default'], '')


class TaskProvidersPostTests(_ProviderRouteTestBase):

    def test_switching_active_writes_platform_key(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().post(
                '/api/task-providers',
                json={'active': 'jira'},
            )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()['restart_required'])
        saved = self._saved()
        self.assertEqual(saved.get('KATO_ISSUE_PLATFORM'), 'jira')
        # The operator's .env is never touched.
        self.assertFalse(self.env_path.exists())

    def test_writes_only_whitelisted_fields(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().post(
                '/api/task-providers',
                json={
                    'provider': 'jira',
                    'fields': {
                        'JIRA_API_TOKEN': 'tok-123',
                        'KATO_CLAUDE_BYPASS_PERMISSIONS': 'true',  # must be ignored
                    },
                },
            )
        self.assertEqual(resp.status_code, 200)
        saved = self._saved()
        self.assertEqual(saved.get('JIRA_API_TOKEN'), 'tok-123')
        self.assertNotIn('KATO_CLAUDE_BYPASS_PERMISSIONS', saved)

    def test_no_tracker_is_a_provider_with_nothing_to_fill(self) -> None:
        # Tasks can be created in kato itself: choosing "no tracker" is the
        # whole setting — no token, project or assignee.
        with patch.dict(os.environ, self._env()):
            listed = self._client().get('/api/task-providers').get_json()
            resp = self._client().post('/api/task-providers', json={'active': 'local'})
        self.assertIn('local', listed['supported'])
        self.assertEqual(listed['providers']['local'], {'fields': {}, 'order': []})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._saved().get('KATO_ISSUE_PLATFORM'), 'local')

    def test_unknown_provider_rejected(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().post(
                '/api/task-providers',
                json={'active': 'subversion'},
            )
        self.assertEqual(resp.status_code, 400)

    def test_empty_payload_rejected(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().post('/api/task-providers', json={})
        self.assertEqual(resp.status_code, 400)


class GitProvidersGetTests(_ProviderRouteTestBase):

    def test_only_git_hosts_no_active_selector(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().get('/api/git-providers')
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(
            sorted(body['providers'].keys()),
            ['azure', 'bitbucket', 'github', 'gitlab'],
        )
        # No task trackers here.
        self.assertNotIn('youtrack', body['providers'])
        self.assertNotIn('jira', body['providers'])
        # And crucially: no "active" field — git host is inferred.
        self.assertNotIn('active', body)

    def test_says_which_hosts_are_set_up(self) -> None:
        # Report: the tab always opened on Bitbucket though Azure was the one set up.
        import json
        self.settings_path.write_text(json.dumps({'AZURE_API_TOKEN': 'pat-1'}), encoding='utf-8')
        env = {key: value for key, value in os.environ.items()
               if not key.endswith('_API_TOKEN') and not key.endswith('_API_TOKEN_SOURCE')}
        env.update(self._env({'GITHUB_API_TOKEN_SOURCE': 'gh_cli'}))
        with patch.dict(os.environ, env, clear=True):
            body = self._client().get('/api/git-providers').get_json()
        set_up = {name: entry['set_up'] for name, entry in body['providers'].items()}
        self.assertEqual(set_up, {'azure': True, 'github': True, 'bitbucket': False, 'gitlab': False})
        # Only whether — the token itself is still the field's own value, as before.
        self.assertIs(type(body['providers']['azure']['set_up']), bool)


class GitProvidersPostTests(_ProviderRouteTestBase):

    def test_writes_host_creds_without_touching_platform(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().post(
                '/api/git-providers',
                json={
                    'provider': 'github',
                    'fields': {'GITHUB_API_TOKEN': 'ghp_abc'},
                },
            )
        self.assertEqual(resp.status_code, 200)
        saved = self._saved()
        self.assertEqual(saved.get('GITHUB_API_TOKEN'), 'ghp_abc')
        # The git-providers route must NEVER write the platform key.
        self.assertNotIn('KATO_ISSUE_PLATFORM', saved)

    def test_writes_azure_devops_creds(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().post(
                '/api/git-providers',
                json={
                    'provider': 'azure',
                    'fields': {
                        'AZURE_API_TOKEN': 'az-pat',
                        'AZURE_USERNAME': 'bot@example.com',
                        'GITHUB_API_TOKEN': 'smuggled',
                    },
                },
            )
        self.assertEqual(resp.status_code, 200)
        saved = self._saved()
        self.assertEqual(saved.get('AZURE_API_TOKEN'), 'az-pat')
        self.assertEqual(saved.get('AZURE_USERNAME'), 'bot@example.com')
        self.assertNotIn('GITHUB_API_TOKEN', saved)

    def test_an_azure_base_url_must_be_a_url(self) -> None:
        with patch.dict(os.environ, self._env()):
            resp = self._client().post(
                '/api/git-providers',
                json={'provider': 'azure', 'fields': {'AZURE_API_BASE_URL': 'dev.azure.com'}},
            )
        self.assertEqual(resp.status_code, 400)

    def test_rejects_a_tracker_as_git_host(self) -> None:
        # YouTrack / Jira are not git hosts — must 400.
        with patch.dict(os.environ, self._env()):
            resp = self._client().post(
                '/api/git-providers',
                json={'provider': 'youtrack', 'fields': {'X': 'y'}},
            )
        self.assertEqual(resp.status_code, 400)

    def test_issue_only_fields_not_writable_via_git_route(self) -> None:
        # ``GITHUB_ISSUE_STATES`` is a task-provider field, not a
        # git-host connection key — the git route must drop it.
        with patch.dict(os.environ, self._env()):
            resp = self._client().post(
                '/api/git-providers',
                json={
                    'provider': 'github',
                    'fields': {
                        'GITHUB_API_TOKEN': 'ghp_ok',
                        'GITHUB_ISSUE_STATES': 'open',
                    },
                },
            )
        self.assertEqual(resp.status_code, 200)
        saved = self._saved()
        self.assertEqual(saved.get('GITHUB_API_TOKEN'), 'ghp_ok')
        self.assertNotIn('GITHUB_ISSUE_STATES', saved)


if __name__ == '__main__':
    unittest.main()
