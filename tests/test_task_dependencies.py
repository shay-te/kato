import ast
import tempfile
import unittest
from pathlib import Path

from kato_core_lib.data_layers.service.agent_service import AgentService
from kato_core_lib.data_layers.service.plan_queue.local_progress import LocalTaskProgress
from kato_core_lib.data_layers.service.plan_queue.tracker_progress import RoutedTaskProgress, TrackerTaskProgress
from kato_core_lib.data_layers.service.task_dependencies import TaskDependencies
from local_task_core_lib.local_task_core_lib.data.local_task import LocalTaskState
from local_task_core_lib.local_task_core_lib.store import LocalTaskStore
from plan_queue_core_lib.plan_queue_core_lib.ports import PullRequestFact
from plan_queue_core_lib.plan_queue_core_lib.service import PlanQueueService
from plan_queue_core_lib.plan_queue_core_lib.store import PlanQueueStore
from kato_core_lib.helpers.kato_tag_utils import build_repository_tag
from youtrack_core_lib.youtrack_core_lib.data.task import Task as YouTrackTask
from tests.chaos_lib import build_real_workspace_service
from tests.test_plan_queue_tracker import FakeSubtaskTracker, Services


class PullRequests(object):
    def __init__(self):
        self.states = {}

    def pull_requests(self, task_id, repository_id):
        return [PullRequestFact(self.states.get(task_id, 'open'))]


class TaskDependencyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.path = root / 'dependencies.json'
        self.workspace = build_real_workspace_service(root / 'work')
        self.store = LocalTaskStore(root / 'tasks.json')
        self.tasks = [self.store.create(name) for name in ('one', 'two', 'three')]
        for task in self.tasks:
            self.workspace.create(task_id=task.id, repository_ids=['api'])
        self.probe = PullRequests()
        self.tracker = FakeSubtaskTracker()
        services = Services(self.tracker)
        self.progress = RoutedTaskProgress(
            local=LocalTaskProgress(local_task_store=self.store, workspace_manager=self.workspace),
            tracker=TrackerTaskProgress(task_service=services.task_service,
                                        task_state_service=services.task_state_service,
                                        workspace_manager=self.workspace),
            is_local=self.store.owns,
        )
        self.queue = PlanQueueService(
            store=PlanQueueStore(root / 'plans'), proposer=None, wording=None,
            progress=self.progress,
            probe=self.probe,
        )
        self.deps = TaskDependencies(self.queue, self.workspace, self.path)
        self.a, self.b, self.c = [task.id for task in self.tasks]

    def test_waits_for_both_conditions_across_restart_and_starts_once(self):
        a, b, c = self.a, self.b, self.c
        self.deps.set_dependencies(c, [a, b, a], launch={'start_mode': 'plan'})
        deps = TaskDependencies(self.queue, self.workspace, self.path)
        calls = []
        deps.start(lambda key, **options: calls.append((key, options)))
        deps.stop()
        self.probe.states[a] = 'merged'
        self.store.set_state(b, LocalTaskState.DONE)
        deps.tick()
        self.assertEqual(deps.snapshot()[c]['waiting_for'], [a, b])
        self.store.set_state(a, LocalTaskState.DONE)
        deps.tick()
        self.assertEqual(deps.reason(c), 'Waiting for ' + b)
        self.assertFalse(calls)
        self.probe.states[b] = 'merged'
        deps.tick()
        deps.tick()
        self.assertEqual(calls, [(c, {'start_mode': 'plan'})])
        self.assertFalse(TaskDependencies(self.queue, self.workspace, self.path).snapshot())

    def test_edits_validate_graph_and_block_preflight(self):
        a, b, c = self.a, self.b, self.c
        self.deps.set_dependencies(a, [b])
        self.deps.set_dependencies(b, [c])
        self.deps.tick()
        for invalid in (a, [None], ['missing'], [c], [a]):
            with self.assertRaises(ValueError):
                self.deps.set_dependencies(c, invalid)
        agent = AgentService.__new__(AgentService)
        agent.task_dependencies = self.deps
        agent._plan_queue_service = self.queue
        self.assertEqual(agent._live_plan_task_codes, {a.lower(), b.lower()})
        self.assertEqual(agent._plan_step_wait_reason(self.tasks[0]), 'Waiting for ' + b)
        self.deps.set_dependencies(a, [])
        self.assertFalse(agent._plan_step_wait_reason(self.tasks[0]))
        self.workspace.delete(b)
        self.deps.tick()
        self.assertFalse(self.deps.snapshot())

    def test_launch_failure_retries_without_holding_up_another_task(self):
        calls = []

        def launch(key, **options):
            calls.append(key)
            if len(calls) == 1:
                raise OSError('unavailable')

        self.deps.start(launch)
        self.deps.stop()
        for key in (self.b, self.c):
            self.deps.set_dependencies(key, [self.a], launch={'start_mode': 'plan'})
        self.store.set_state(self.a, LocalTaskState.DONE)
        self.probe.states[self.a] = 'merged'
        with self.assertLogs('kato_core_lib.data_layers.service.task_dependencies', level='ERROR'):
            self.deps.tick()
        self.assertEqual(list(self.deps.snapshot()), [self.b])
        self.deps.tick()
        self.assertEqual(calls, [self.b, self.c, self.b])

    def test_tracker_task_needs_confirmed_done_even_after_merge(self):
        key = 'PROJ-8'
        self.workspace.create(task_id=key, repository_ids=['api'])
        self.deps.set_dependencies(self.a, [key])
        self.probe.states[key] = 'merged'
        self.deps.tick()
        self.assertTrue(self.deps.reason(self.a))
        for state in ('In Progress', 'Done'):
            self.tracker.issue(key, state=state)
            self.progress.forget(key)
            self.deps.tick()
            self.assertEqual(bool(self.deps.reason(self.a)), state != 'Done')

    def test_assigned_issue_is_skipped_before_workspace_creation(self):
        from unittest.mock import patch
        from tests.test_plan_queue_wiring import _agent_service
        from youtrack_core_lib.youtrack_core_lib.client.youtrack_client import YouTrackClient
        from youtrack_core_lib.youtrack_core_lib.tests.utils import mock_response

        tracker = YouTrackClient('https://youtrack.example', 'token', max_retries=1)
        agent = _agent_service(self, local=True, tracker=tracker)
        issue = {
            'idReadable': 'PROJ-2', 'summary': 'Add reactions',
            'links': [
                {'direction': 'BOTH', 'linkType': {'sourceToTarget': 'relates to'},
                 'issues': [{'idReadable': 'PROJ-3'}]},
                {'direction': 'INWARD', 'linkType': {'targetToSource': 'depends on'},
                 'issues': [{'idReadable': 'PROJ-1'}]},
            ],
        }
        parent = {'idReadable': 'PROJ-1', 'customFields': [{'name': 'State', 'value': {'name': 'Open'}}]}
        responses = [mock_response(json_data=items) for items in ([issue], [], [], [], [parent])]
        with patch.object(tracker, '_get', side_effect=responses) as http:
            task, = agent.get_assigned_tasks()
            self.assertEqual(agent.process_assigned_task(task)['status'], 'skipped')
            self.assertEqual(http.call_args.kwargs['params']['query'], 'issue id: PROJ-1')
        self.assertIsNone(agent._workspace_manager.get(task.id))
        self.assertEqual(agent.task_dependencies.reason(task.id), 'Waiting for PROJ-1')

    def test_native_links_without_a_local_workspace_wait_for_all_done_and_merged(self):
        agent = AgentService.__new__(AgentService)
        agent.task_dependencies = self.deps
        task = YouTrackTask(id='PROJ-3')
        task.tracker_dependencies = {i: [build_repository_tag('api'), 'priority'] for i in ('PROJ-1', 'PROJ-2')}
        self.tracker.issue('PROJ-1', state='Open')
        self.tracker.issue('PROJ-2', state='Done')
        self.probe.states['PROJ-1'] = 'merged'
        self.assertEqual(agent._plan_step_wait_reason(task), 'Waiting for PROJ-1, PROJ-2')
        self.assertEqual(self.deps.snapshot()[task.id]['depends_on'], [])
        self.probe.states['PROJ-2'] = 'merged'
        self.assertEqual(agent._plan_step_wait_reason(task), 'Waiting for PROJ-1')
        self.tracker.issue('PROJ-1', state='Done')
        self.progress.forget('PROJ-1')
        self.assertEqual(agent._plan_step_wait_reason(task), '')
        self.assertFalse(self.deps.snapshot())

    def test_removing_tracker_links_preserves_local_selection(self):
        task = YouTrackTask(id='PROJ-4')
        self.workspace.create(task_id=task.id)
        self.deps.set_dependencies(task.id, [self.a])
        task.tracker_dependencies = {self.a: [], 'PROJ-5': []}
        self.assertEqual(self.deps.pickup_reason(task), f'Waiting for {self.a}, PROJ-5')
        task.tracker_dependencies = {}
        self.assertEqual(self.deps.pickup_reason(task), 'Waiting for ' + self.a)

    def test_new_scan_removes_a_link_during_merge_check(self):
        task = YouTrackTask(id='PROJ-7')
        task.tracker_dependencies = {'PROJ-5': [build_repository_tag('api')]}
        self.tracker.issue('PROJ-5', state='Done')

        def remove_link(task_id, repository_id):
            self.deps.pickup_reason(YouTrackTask(id=task.id))
            return []

        self.probe.pull_requests = remove_link
        self.assertFalse(self.deps.pickup_reason(task))

    def test_edit_during_probe_wins(self):
        self.deps.set_dependencies(self.a, [self.b])
        self.store.set_state(self.b, LocalTaskState.DONE)

        def edit(task_id, repository_id):
            self.deps.set_dependencies(self.a, [self.c])
            return [PullRequestFact('merged')]

        self.probe.pull_requests = edit
        self.deps.tick()
        self.assertEqual(self.deps.snapshot()[self.a]['waiting_for'], [self.c])

    def test_only_dependencies_queries_completion(self):
        root = Path(__file__).resolve().parents[1]
        violations = []
        for source in ('kato_core_lib', 'webserver/kato_webserver'):
            for path in (root / source).rglob('*.py'):
                if path == root / 'kato_core_lib/data_layers/service/task_dependencies.py':
                    continue
                text = path.read_text(encoding='utf-8')
                if 'completed_tasks' in text:
                    for node in ast.walk(ast.parse(text)):
                        if isinstance(node, ast.Call) and getattr(node.func, 'attr', '') == 'completed_tasks':
                            violations.append(f'{path}:{node.lineno}')
        self.assertEqual(violations, [])
