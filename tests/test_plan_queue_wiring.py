"""The plan queue inside kato: built by AgentService, paused and started at boot."""

from __future__ import annotations

import inspect
import logging
import os
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from local_task_core_lib.local_task_core_lib.store import LocalTaskStore
from plan_queue_core_lib.plan_queue_core_lib.data.plan import Plan, PlanMode, PlanStatus, Step, StepStatus
from plan_queue_core_lib.plan_queue_core_lib.service import PlanQueueService
from plan_queue_core_lib.plan_queue_core_lib.store import PlanQueueStore
from plan_queue_core_lib.plan_queue_core_lib.tests.fakes import (
    FakeProbe,
    FakeProgress,
    FakeProposer,
    FakeWording,
)
from workspace_core_lib.workspace_core_lib import WorkspaceCoreLib

from kato_core_lib import main as main_module
from kato_core_lib.data_layers.data_access.task_data_access import TaskDataAccess
from kato_core_lib.data_layers.service.agent_service import AgentService
from kato_core_lib.data_layers.service.local_task_routing import LocalAwareTaskService, LocalAwareTaskStateService
from kato_core_lib.data_layers.service.plan_queue.parent_question import ParentQuestions
from kato_core_lib.data_layers.service.plan_queue.merge_target import PlanMergeTarget
from kato_core_lib.data_layers.service.plan_queue.wiring import PLAN_QUEUES_DIR_ENV
from kato_core_lib.data_layers.service.workspace_manager import WORKSPACE_STATUS_DONE, WORKSPACE_STATUS_TERMINATED
from tests.test_plan_queue_tracker import FakeSubtaskTracker


class _Tracker(FakeSubtaskTracker):
    def get_assigned_tasks(self, project, assignee, states):
        return []

    def move_issue_to_state(self, issue_id, field_name, state_name):
        self.issue(issue_id, state=state_name)


def _agent_service(test: unittest.TestCase, *, local: bool, tracker=None) -> AgentService:
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    root = Path(tmp.name)
    env = patch.dict(os.environ, {
        'KATO_WORKSPACES_ROOT': str(root / 'ws'), 'AGENT_WORKSPACES_ROOT': str(root / 'ws'),
        PLAN_QUEUES_DIR_ENV: str(root / 'plans'),
    })
    env.start()
    test.addCleanup(env.stop)
    workspaces = WorkspaceCoreLib(
        root=str(root / 'ws'), max_parallel_tasks=1,
        metadata_filename='.kato-meta.json', preflight_log_filename='.kato-preflight.log',
    ).workspaces
    task_service = object()
    task_states = object()
    if local:
        config = types.SimpleNamespace(
            project='P', assignee='me', issue_states=['Open'], progress_state='In Progress',
            review_state='In Review', done_state='Done', progress_state_field='State',
            review_state_field='State', done_state_field='State', open_state_field='State',
        )
        access = TaskDataAccess(config, tracker or _Tracker())
        store = LocalTaskStore(root / 'local.json')
        task_service = LocalAwareTaskService(config, access, store)
        task_states = LocalAwareTaskStateService(config, access, store)
    service = AgentService(
        task_service=task_service, task_state_service=task_states, repository_service=object(),
        notification_service=object(),
        implementation_service=SimpleNamespace(stop_all_conversations=lambda: None),
        testing_service=SimpleNamespace(stop_all_conversations=lambda: None), workspace_manager=workspaces,
        wait_planning_service=SimpleNamespace(resolve_planning_context=lambda task: None) if local else None,
        logger=logging.getLogger('test.plan_queue.wiring'),
    )
    test.addCleanup(service.review_loops.shutdown, 'test over')
    return service


def agent_with_finished_plan(test: unittest.TestCase, task_id: str) -> AgentService:
    agent = _agent_service(test, local=True)
    plan = Plan.new(task_id, plan_markdown='split', repository_ids=['api'], now=1.0)
    plan.status = PlanStatus.FINISHED
    agent.plan_queue._registry.add(plan)
    return agent


class AgentServiceWiringTests(unittest.TestCase):
    def test_finishing_the_last_step_leaves_the_parent_open_until_its_own_ticket_is_done(self) -> None:
        tracker = _Tracker()
        service = _agent_service(self, local=True, tracker=tracker)
        manager = service._workspace_manager
        parent = 'UNA-3401'
        manager.create(task_id=parent, task_summary='Main task', repository_ids=['api'])
        manager.update_status(parent, WORKSPACE_STATUS_TERMINATED)
        plan = Plan.new(parent, plan_markdown='split', repository_ids=['api'], now=1.0)
        plan.status = PlanStatus.RUNNING
        plan.steps = [Step('one', 'One', 'Change', task_id='UNA-3675', status=StepStatus.SATISFIED)]
        service.plan_queue._registry.add(plan)
        service.plan_queue.tick()
        self.assertEqual(service.plan_queue.get(plan.plan_id).status, PlanStatus.FINISHED)
        for state in ('', 'In Progress', 'In Review', 'Done'):
            with self.subTest(state=state):
                if state:
                    tracker.issue(parent, state=state)
                service.ticket_states.refresh()
                service.cleanup._cleanup_done_planning_sessions(set())
                expected = WORKSPACE_STATUS_DONE if state == 'Done' else WORKSPACE_STATUS_TERMINATED
                self.assertEqual(manager.get(parent).status, expected)

    def test_built_when_local_tasks_are_wired(self) -> None:
        service = _agent_service(self, local=True)
        self.assertIsInstance(service.plan_queue, PlanQueueService)
        self.assertIs(service.plan_queue, service.plan_queue)
        # The split's agent does not pick repositories: every sub-task starts
        # in all of the main task's, and the operator edits a sub-task's.
        self.assertFalse(service.plan_queue._proposals._per_step_repositories)
        # A sub-task's question goes to its plan's chat: asks THIS queue which plan.
        self.assertIsInstance(service.plan_questions, ParentQuestions)
        self.assertEqual(service.plan_questions.parent_of('T-404'), '')

    def test_absent_without_local_tasks(self) -> None:
        service = _agent_service(self, local=False)
        self.assertIsNone(service.plan_queue)
        self.assertIsNone(service.plan_questions)

    def test_the_merge_target_asks_this_queue_and_is_there_without_one(self) -> None:
        service = _agent_service(self, local=True)
        self.assertIsInstance(service.plan_merge_target, PlanMergeTarget)
        self.assertEqual(service.plan_step_source.source_of('T-404'), '')
        self.assertEqual(service._live_plan_sources, set())
        service.plan_queue._registry.add(Plan.new('UNA-1', plan_markdown='x', repository_ids=['api'], now=1.0))
        self.assertEqual(service._live_plan_sources, {'una-1'})
        # No queue: a tracker sub-task's footer still names its plan.
        headless = _agent_service(self, local=False)
        self.assertIsInstance(headless.plan_merge_target, PlanMergeTarget)
        self.assertEqual(headless._live_plan_sources, set())

    def test_shutdown_stops_the_queue_and_survives_its_failure(self) -> None:
        service = _agent_service(self, local=True)
        service.plan_queue.start()
        service.shutdown()
        self.assertFalse(service.plan_queue._thread.running)
        service._plan_questions = Mock()
        service.shutdown()
        service._plan_questions.shutdown.assert_called_once_with()
        service._plan_queue_service = Mock(shutdown=Mock(side_effect=RuntimeError('stuck')))
        with self.assertLogs('test.plan_queue.wiring', level='ERROR'):
            service.shutdown()


class BootHookTests(unittest.TestCase):
    def _queue(self) -> PlanQueueService:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = PlanQueueStore(tmp.name)
        running = Plan.new('T-1', plan_markdown='x', repository_ids=['api'], now=1.0)
        running.status = PlanStatus.RUNNING
        store.save(running)
        queue = PlanQueueService(store=store, proposer=FakeProposer(), wording=FakeWording(),
                                 progress=FakeProgress(), probe=FakeProbe())
        self.addCleanup(queue.shutdown)
        self.running_id = running.plan_id
        return queue

    def test_boot_pauses_a_running_plan(self) -> None:
        queue = self._queue()
        app = SimpleNamespace(service=SimpleNamespace(plan_queue=queue), logger=logging.getLogger('test.pq.boot'))
        main_module._mark_interrupted_plan_queues(app)
        self.assertEqual(queue.get(self.running_id).status, PlanStatus.PAUSED)

    def test_boot_steps_never_break_boot(self) -> None:
        for hook in (main_module._mark_interrupted_plan_queues, main_module._start_plan_queue):
            hook(SimpleNamespace(service=None, logger=logging.getLogger('test.pq.none')))
        broken = Mock(mark_interrupted=Mock(side_effect=OSError('unreadable')),
                      start=Mock(side_effect=RuntimeError('no thread')))
        app = SimpleNamespace(service=SimpleNamespace(plan_queue=broken), logger=logging.getLogger('test.pq.broken'))
        with self.assertLogs('test.pq.broken', level='ERROR'):
            main_module._mark_interrupted_plan_queues(app)
        with self.assertLogs('test.pq.broken', level='ERROR'):
            main_module._start_plan_queue(app)

    def test_start_binds_the_webserver_launcher_and_starts_ticking(self) -> None:
        queue = self._queue()
        flask_app = SimpleNamespace(config={})
        app = SimpleNamespace(service=SimpleNamespace(plan_queue=queue), planning_flask_app=flask_app,
                              logger=logging.getLogger('test.pq.start'))
        main_module._start_plan_queue(app)
        self.assertIs(queue._launchers[PlanMode.LOCAL]._app, flask_app)
        self.assertIsNone(queue._launchers[PlanMode.LOCAL]._announce_task)  # no merge target here
        self.assertTrue(queue._thread.running)

    def test_the_local_launcher_announces_its_tasks_to_the_merge_target(self) -> None:
        queue = self._queue()
        merge_target = Mock()
        app = SimpleNamespace(
            service=SimpleNamespace(plan_queue=queue, plan_step_source=merge_target),
            planning_flask_app=SimpleNamespace(config={}), logger=logging.getLogger('test.pq.announce'),
        )
        main_module._start_plan_queue(app)
        self.assertEqual(queue._launchers[PlanMode.LOCAL]._announce_task, merge_target.announce)

    def test_without_a_webserver_nothing_is_launched_but_the_queue_ticks(self) -> None:
        queue = self._queue()
        app = SimpleNamespace(service=SimpleNamespace(plan_queue=queue), logger=logging.getLogger('test.pq.headless'))
        main_module._start_plan_queue(app)
        self.assertNotIn(PlanMode.LOCAL, queue._launchers)
        self.assertTrue(queue._thread.running)

    def test_both_hooks_are_part_of_boot(self) -> None:
        self.assertIn('_mark_interrupted_plan_queues(app)', inspect.getsource(main_module._run_boot_reconciliation))
        self.assertIn('_start_plan_queue(app)', inspect.getsource(main_module._start_post_boot_workers))


if __name__ == '__main__':
    unittest.main()
