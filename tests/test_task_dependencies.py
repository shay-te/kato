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
