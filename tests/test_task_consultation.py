import ast
import tempfile
import time
import unittest
from pathlib import Path

from kato_webserver.app import create_app
from workspace_core_lib.workspace_core_lib.data_layers.data_access.workspace_data_access import WorkspaceDataAccess
from workspace_core_lib.workspace_core_lib.data_layers.service.workspace_service import WorkspaceService

from kato_core_lib.data_layers.service.task_consultation import TaskConsultation
from kato_core_lib.helpers.plan_writer import plan_captured_mtime


class Providers(object):
    """Stand-in for the external agent processes."""

    def __init__(self):
        self.calls = []

    def build(self, platform, config):
        return Provider(platform.value, self.calls)


class Provider(object):
    def __init__(self, backend, calls):
        self.backend = backend
        self.calls = calls

    def investigate(self, prompt, **options):
        self.calls.append((self.backend, prompt, options))
        if 'Facilitate an anonymous Delphi round' in prompt:
            return '{"decisions":[{"proposal":"Add verification","against":"May need a separate fixture"}]}'
        if 'Independently assess' in prompt:
            return '{"votes":[{"id":1,"position":"support","reason":"Verification catches regressions."}]}'
        if 'Revise the draft' in prompt:
            return '# Revised plan\n<!-- consultation-changes -->\nAdded verification.'
        return '# Implementation plan\n\n## Progress\n- [ ] Verify the change' if 'Write one answer' in prompt else 'Independent reply.'


class AgentServiceWithConsultant(object):
    def __init__(self, consultant):
        self.task_consultation = consultant


class TaskConsultationTests(unittest.TestCase):
    URL = '/api/sessions/TASK-1/consultation'
    CONFIG = {'participants': [{'backend': 'claude', 'model': 'opus'}, {'backend': 'codex', 'model': 'gpt'}], 'master': 1}

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = WorkspaceService(WorkspaceDataAccess(root=self.root / 'workspaces'))
        self.providers = Providers()

    def app(self):
        consultation = TaskConsultation(
            config=None, workspace_manager=self.workspace, docker_mode_on=False, state_dir=self.root / 'state',
        )
        consultation._factory = self.providers
        self.addCleanup(consultation.shutdown)
        return create_app(
            fallback_state_dir=str(self.root / 'sessions'), workspace_manager=self.workspace,
            agent_service=AgentServiceWithConsultant(consultation),
        )

    def completed(self, client):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            state = client.get(self.URL).json['consultation']
            if not state['running']:
                break
            time.sleep(0.005)
        self.assertFalse(state['running'])
        return state

    def test_configure_consult_save_plan_and_reload(self):
        client = self.app().test_client()
        self.assertEqual(client.get(self.URL).json['consultation']['turns'], [])
        self.assertEqual(client.put(self.URL, json=[]).status_code, 400)
        self.assertEqual(client.put(self.URL, json=self.CONFIG).status_code, 200)
        self.assertEqual(client.post(self.URL, json={'question': 'Request a plan'}).status_code, 409)
        self.workspace.create(task_id='TASK-1', task_summary='The task title', repository_ids=['repo'])
        root = self.workspace.workspace_path('TASK-1')
        clone = self.workspace.repository_path('TASK-1', 'repo')
        clone.mkdir()
        self.assertEqual(client.post(self.URL, json={'question': 'Request a plan'}).status_code, 202)
        state = self.completed(client)
        turn = state['turns'][0]
        self.assertIn('Implementation plan', turn['answer'])
        self.assertEqual([name for name, _, _ in self.providers.calls][-1], 'codex')
        self.assertEqual(len(self.providers.calls), 3)
        for _, prompt, options in self.providers.calls:
            self.assertIn('The task title', prompt)
            self.assertEqual(options['cwd'], str(clone))
            self.assertEqual(options['sandbox_root'], str(root))
        self.assertEqual(client.delete(self.URL).status_code, 200)
        self.assertEqual(client.post(self.URL + '/plan', json={'turn_id': 'absent'}).status_code, 400)
        plan = root / 'plan.md'
        self.assertEqual(client.post(self.URL + '/plan', json={'turn_id': turn['id']}).status_code, 200)
        self.assertEqual(plan.read_text(), turn['answer'])
        self.assertGreater(plan_captured_mtime(root), 0)
        plan.write_text('Existing plan')
        self.assertEqual(client.post(self.URL + '/plan', json={'turn_id': turn['id']}).status_code, 409)
        self.assertEqual(plan.read_text(), 'Existing plan')
        self.assertEqual(client.post(self.URL + '/plan', json={'turn_id': turn['id'], 'replace': True}).status_code, 200)
        self.assertEqual(plan.read_text(), turn['answer'])
        self.assertEqual(client.post(self.URL + '/plan', json={'turn_id': turn['id']}).status_code, 200)
        self.assertEqual(self.app().test_client().get(self.URL).json['consultation'], state)

    def test_review_endpoint_keeps_original_and_only_saves_revision_on_request(self):
        client = self.app().test_client()
        self.workspace.create(task_id='TASK-1')
        client.put(self.URL, json=self.CONFIG)
        self.assertEqual(client.post(self.URL, json={'review_of': 'unknown'}).status_code, 400)
        client.post(self.URL, json={'question': 'Plan a change'})
        original = self.completed(client)['turns'][0]
        self.assertEqual(client.post(self.URL, json={'review_of': original['id']}).status_code, 202)
        old, new = self.completed(client)['turns']
        self.assertEqual(original, old)
        self.assertEqual(new['review_of'], old['id'])
        self.assertEqual(new['changes'], 'Added verification.')
        self.assertEqual(new['decisions'][0]['status'], 'consensus')
        plan = self.workspace.workspace_path('TASK-1') / 'plan.md'
        self.assertFalse(plan.exists())
        self.assertEqual(client.post(self.URL + '/plan', json={'turn_id': new['id']}).status_code, 200)
        self.assertIn('# Revised plan', plan.read_text())
        self.assertIn('**Consensus** — Add verification (2 support', plan.read_text())
        self.assertNotIn('Added verification.', plan.read_text())

    def test_plan_limits_route_says_what_each_agent_can_tell(self):
        client = create_app(fallback_state_dir=str(self.root / 'sessions')).test_client()
        grok = client.get('/api/agents/grok/plan-limits')
        self.assertEqual(grok.status_code, 200)
        self.assertIsNone(grok.json['limits'])
        self.assertIn('/usage', grok.json['note'])

    def test_unconfigured_server_explains_unavailable(self):
        client = create_app(fallback_state_dir=str(self.root / 'sessions')).test_client()
        self.assertEqual(client.get(self.URL).status_code, 503)

    def test_name_is_normalized_and_survives_reload_and_reconfiguration(self):
        client = self.app().test_client()
        self.assertEqual(client.patch(self.URL, json={'name': 'Draft'}).status_code, 400)
        client.put(self.URL, json=self.CONFIG)
        self.assertEqual(client.patch(self.URL, json={}).status_code, 400)
        result = client.patch(self.URL, json={'name': '  Migration\n review \t'})
        self.assertEqual(result.json['consultation']['name'], 'Migration review')
        reloaded = self.app().test_client()
        self.assertEqual(reloaded.get(self.URL).json['consultation']['name'], 'Migration review')
        self.assertEqual(reloaded.put(self.URL, json=self.CONFIG).json['consultation']['name'], 'Migration review')
        self.assertEqual(reloaded.patch(self.URL, json={'name': ''}).json['consultation']['name'], '')


class ReadOnlyInvestigationGateTests(unittest.TestCase):
    def test_investigation_calls_go_through_shared_service(self):
        root = Path(__file__).resolve().parents[1]
        services = root / 'kato_core_lib' / 'data_layers' / 'service'
        allowed = {services / 'read_only_investigation.py', services / 'implementation_service.py'}
        violations = []
        for folder in (root / 'kato_core_lib', root / 'webserver' / 'kato_webserver'):
            for path in folder.rglob('*.py'):
                if path in allowed or 'tests' in path.parts:
                    continue
                for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'investigate':
                        violations.append(f'{path.relative_to(root)}:{node.lineno}')
        self.assertEqual(violations, [], 'Use read_only_task_investigation for task-scoped agent calls.')
