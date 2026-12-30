"""Every ticket move goes through ONE service, ``TaskMoves`` — and only it.

Real ``LocalAwareTaskStateService`` (the class kato wires), real
``LocalTaskStore`` on disk, real ``TaskDataAccess``, and the real callers
(``AgentService``, ``WaitPlanningService``, ``TaskFailureHandler``,
``TrackerStepLauncher``); only the tracker's HTTP client is an in-memory board
that keeps each ticket's state, and a live chat is a plain stand-in with the
attributes a session has. No mocks.

``SingleMoverGateTests`` reads the source: a move made anywhere but
``task_moves.py`` fails the build, so a new feature cannot grow its own copy.
"""

from __future__ import annotations

import ast
import logging
import tempfile
import types
import unittest
from pathlib import Path

from kato_core_lib.data_layers.data.task import Task
from kato_core_lib.data_layers.data_access.task_data_access import TaskDataAccess
from kato_core_lib.data_layers.service.agent_service import AgentService
from kato_core_lib.data_layers.service.done_announcements import DoneAnnouncements
from kato_core_lib.data_layers.service.local_task_routing import (
    LocalAwareTaskService,
    LocalAwareTaskStateService,
    NoTrackerClient,
)
from kato_core_lib.data_layers.service.plan_queue.tracker_launcher import TrackerStepLauncher
from kato_core_lib.data_layers.service.restart_resume.running_agents import (
    is_mid_turn,
    running_task_ids,
)
from kato_core_lib.data_layers.service.task_failure_handler import TaskFailureHandler
from kato_core_lib.data_layers.service.task_moves import (
    AGENT_IS_WORKING,
    CHAT_OPENED_FOR_IT,
    COUNTED_DONE_ON_ITS_PLAN,
    DONE,
    HANDED_OVER,
    IN_PROGRESS,
    IN_REVIEW,
    ITS_PULL_REQUESTS_ARE_OPEN,
    ITS_RUN_FAILED,
    KATO_STARTED_IT,
    OPEN,
    OPERATOR_CHANGED_STATUS,
    OPERATOR_MARKED_IT_DONE,
    OPERATOR_PRESSED_DONE,
    TaskMoves,
)
from kato_core_lib.data_layers.service.wait_planning_service import WaitPlanningService
from local_task_core_lib.local_task_core_lib.data.local_task import LocalTaskState
from local_task_core_lib.local_task_core_lib.store import LocalTaskStore
from provider_client_base.provider_client_base.data.subtask import IssueStatus
from tests.chaos_lib import build_real_workspace_service
from tests.utils import build_task

TRACKER_OPEN, TRACKER_PROGRESS, TRACKER_REVIEW, TRACKER_DONE = (
    'Open', 'In Progress', 'Pull Request', 'Done',
)
REPO_ROOT = Path(__file__).resolve().parent.parent


class _Board(object):
    """A tracker in memory: each ticket has a state, and a move changes it."""

    supports_subtasks = True

    def __init__(self, tickets: dict[str, str], *, refuses: str = '') -> None:
        self.states = dict(tickets)
        self.refuses = refuses
        self.during_read = None

    def get_issues_status(self, issue_ids, state_field):
        snapshot = {key: IssueStatus(key, state=self.states[key]) for key in issue_ids}
        if self.during_read:
            self.during_read()
        return snapshot

    def move_issue_to_state(self, issue_id, field, state):
        if self.refuses:
            raise RuntimeError(self.refuses)
        self.states[issue_id] = state


class _DoneHeard(object):
    def __init__(self) -> None:
        self.tasks: list[str] = []

    def task_done(self, task_id) -> None:
        self.tasks.append(task_id)


class _Comments(object):
    def __init__(self) -> None:
        self.added: list[tuple[str, str]] = []

    def add_comment(self, task_id, body) -> None:
        self.added.append((task_id, body))


class _Chat(object):
    def __init__(self, *, alive=True, working=False, asking='') -> None:
        self.is_alive = alive
        self.is_working = working
        self._asking = asking

    def pending_control_request_tool(self):
        return self._asking


class _Chats(object):
    """What the session manager answers: the task's live chat, if any."""

    def __init__(self, chats: dict[str, _Chat] | None = None) -> None:
        self._chats = dict(chats or {})

    def get_session(self, task_id):
        return self._chats.get(task_id)

    def list_records(self):
        return [types.SimpleNamespace(task_id=task_id) for task_id in self._chats]


class _Unreadable(object):
    def get_session(self, task_id):
        raise OSError('the session registry is unreadable')

    def list_records(self):
        raise OSError('the session registry is unreadable')


class _MustNotRun(object):
    """A collaborator the flow under test must never reach."""

    def __init__(self, name: str) -> None:
        self._name = name

    def __getattr__(self, attribute):
        raise AssertionError(f'{self._name}.{attribute} was used')


def _config():
    return types.SimpleNamespace(
        project='PROJ', assignee='me', issue_states=[TRACKER_OPEN],
        open_state=TRACKER_OPEN, progress_state=TRACKER_PROGRESS,
        review_state=TRACKER_REVIEW, done_state=TRACKER_DONE,
        progress_state_field='State', review_state_field='State',
        done_state_field='State', open_state_field='State',
    )


class _Setup(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = LocalTaskStore(Path(tmp.name) / 'local_tasks.json')
        self.board = _Board({'UNA-1': TRACKER_OPEN, 'UNA-2': TRACKER_OPEN})
        self.done_heard = _DoneHeard()
        self.slack = _DoneHeard()
        self.states = self._states(self.board)
        self.logger = logging.getLogger(f'test_task_moves.{self.id()}')
        self.moves = TaskMoves(self.states, logger=self.logger)

    def _states(self, client):
        return LocalAwareTaskStateService(
            _config(), TaskDataAccess(_config(), client), self.store,
            done_observer=DoneAnnouncements([self.done_heard], slack=self.slack),
        )

    def _refusing(self, why: str) -> TaskMoves:
        return TaskMoves(self._states(_Board({'UNA-1': TRACKER_OPEN}, refuses=why)), logger=self.logger)

    def local_task(self, state=LocalTaskState.OPEN) -> str:
        return self.store.create('local', 'details', state=state).id


class MoveTests(_Setup):
    def test_header_offers_the_same_open_state_as_the_queue_move(self) -> None:
        config = _config()
        config.open_state = ''
        states = LocalAwareTaskStateService(config, TaskDataAccess(config, self.board), self.store)
        for queue, label in [(['Backlog', 'New'], 'Backlog'), ([], TRACKER_OPEN)]:
            config.issue_states = queue
            moves = TaskMoves(states, logger=self.logger)
            moves.move('UNA-1', states.move_targets('UNA-1')[label], OPERATOR_CHANGED_STATUS)
            self.assertEqual(self.board.states['UNA-1'], label)

    def test_each_move_puts_a_tracker_ticket_in_its_configured_state(self) -> None:
        for state, tracker_state in (
            (IN_PROGRESS, TRACKER_PROGRESS), (IN_REVIEW, TRACKER_REVIEW),
            (DONE, TRACKER_DONE), (OPEN, TRACKER_OPEN),
        ):
            with self.subTest(state=state):
                self.moves.move('UNA-1', state, 'a test')
                self.assertEqual(self.board.states['UNA-1'], tracker_state)
        self.assertEqual(self.board.states['UNA-2'], TRACKER_OPEN)

    def test_each_move_puts_a_local_task_in_its_state_never_on_the_tracker(self) -> None:
        task_id = self.local_task()
        for state, local_state in (
            (IN_PROGRESS, LocalTaskState.IN_PROGRESS), (IN_REVIEW, LocalTaskState.REVIEW),
            (DONE, LocalTaskState.DONE), (OPEN, LocalTaskState.OPEN),
        ):
            with self.subTest(state=state):
                self.moves.move(task_id, state, 'a test')
                self.assertEqual(self.store.get(task_id).state, local_state)
        self.assertEqual(self.board.states, {'UNA-1': TRACKER_OPEN, 'UNA-2': TRACKER_OPEN})

    def test_the_log_says_where_and_why(self) -> None:
        with self.assertLogs(self.logger, level='INFO') as logs:
            self.moves.move('UNA-1', IN_PROGRESS, KATO_STARTED_IT)
        self.assertIn('task UNA-1 moved to in progress: kato started working on it', logs.output[0])

    def test_done_is_heard_by_the_done_observers_and_only_done(self) -> None:
        self.moves.move('UNA-1', IN_REVIEW, OPERATOR_PRESSED_DONE)
        self.assertEqual(self.done_heard.tasks, [])
        self.moves.move('UNA-1', DONE, OPERATOR_MARKED_IT_DONE)
        self.assertEqual(self.done_heard.tasks, ['UNA-1'])

    def test_a_refused_done_is_heard_by_no_one(self) -> None:
        with self.assertRaisesRegex(RuntimeError, 'closed project'):
            self._refusing('closed project').move('UNA-1', DONE, OPERATOR_MARKED_IT_DONE)
        self.assertEqual(self.done_heard.tasks, [])

    def test_a_refusing_tracker_is_raised_to_the_caller(self) -> None:
        with self.assertRaisesRegex(RuntimeError, 'no such state'):
            self._refusing('no such state').move('UNA-1', IN_PROGRESS, KATO_STARTED_IT)

    def test_a_state_kato_does_not_know_is_refused_before_the_tracker(self) -> None:
        with self.assertRaisesRegex(ValueError, "cannot be moved to 'archived'"):
            self.moves.move('UNA-1', 'archived', 'a test')
        self.assertEqual(self.board.states['UNA-1'], TRACKER_OPEN)

    def test_a_tracker_state_the_workflow_does_not_name_is_moved_to_by_name(self) -> None:
        with self.assertLogs(self.logger, level='INFO') as logs:
            self.moves.move_to_tracker_state('UNA-1', ' Waiting Deploy ', OPERATOR_CHANGED_STATUS)
        self.assertEqual(self.board.states['UNA-1'], 'Waiting Deploy')
        self.assertIn('task UNA-1 moved to Waiting Deploy: the operator changed the task status', logs.output[0])
        self.assertEqual(self.done_heard.tasks, [])

    def test_a_tracker_state_move_refuses_a_blank_name_a_local_task_and_reports_the_tracker(self) -> None:
        with self.assertRaisesRegex(ValueError, 'blank state'):
            self.moves.move_to_tracker_state('UNA-1', '  ', OPERATOR_CHANGED_STATUS)
        task_id = self.local_task()
        with self.assertRaisesRegex(ValueError, 'is a local task'):
            self.moves.move_to_tracker_state(task_id, 'Waiting Deploy', OPERATOR_CHANGED_STATUS)
        self.assertEqual(self.store.get(task_id).state, LocalTaskState.OPEN)
        with self.assertRaisesRegex(RuntimeError, 'Transition denied'):
            self._refusing('Transition denied').move_to_tracker_state('UNA-1', 'Waiting Deploy', 'a test')
        self.assertEqual(self.board.states, {'UNA-1': TRACKER_OPEN, 'UNA-2': TRACKER_OPEN})

    def test_no_tracker_refuses_a_ticket_but_moves_a_local_task(self) -> None:
        states = self._states(NoTrackerClient())
        moves = TaskMoves(states, logger=self.logger)
        task_id = self.local_task()
        self.assertEqual(states.move_targets('UNA-1'), {})
        self.assertEqual(states.move_targets(task_id)['Done'], DONE)
        moves.move(task_id, IN_PROGRESS, CHAT_OPENED_FOR_IT)
        self.assertEqual(self.store.get(task_id).state, LocalTaskState.IN_PROGRESS)
        with self.assertRaisesRegex(ValueError, 'this install has no issue tracker'):
            moves.move('UNA-1', IN_PROGRESS, CHAT_OPENED_FOR_IT)

    def test_a_default_logger_is_made_when_none_is_given(self) -> None:
        self.assertIsNotNone(TaskMoves(self.states).logger)


class TryMoveTests(_Setup):
    def test_true_once_moved(self) -> None:
        self.assertTrue(self.moves.try_move('UNA-1', IN_PROGRESS, CHAT_OPENED_FOR_IT))
        self.assertEqual(self.board.states['UNA-1'], TRACKER_PROGRESS)

    def test_false_and_logged_when_the_tracker_refuses_never_raised(self) -> None:
        moves = self._refusing('the workflow forbids it')
        with self.assertLogs(self.logger, level='ERROR') as logs:
            self.assertFalse(moves.try_move('UNA-1', IN_PROGRESS, CHAT_OPENED_FOR_IT))
        self.assertIn('could not move task UNA-1 to in progress (kato opened its chat)', logs.output[0])

    def test_an_unknown_state_is_false_too(self) -> None:
        with self.assertLogs(self.logger, level='ERROR'):
            self.assertFalse(self.moves.try_move('UNA-1', 'archived', 'a test'))


class MoveIfAgentWorkingTests(_Setup):
    def test_a_working_agent_moves_its_ticket(self) -> None:
        chats = _Chats({'UNA-1': _Chat(working=True)})
        self.assertTrue(self.moves.move_if_agent_working('UNA-1', chats))
        self.assertEqual(self.board.states, {'UNA-1': TRACKER_PROGRESS, 'UNA-2': TRACKER_OPEN})

    def test_an_agent_waiting_for_the_operator_inside_its_turn_counts_as_working(self) -> None:
        chats = _Chats({'UNA-1': _Chat(working=False, asking='Bash')})
        self.assertTrue(self.moves.move_if_agent_working('UNA-1', chats))
        self.assertEqual(self.board.states['UNA-1'], TRACKER_PROGRESS)

    def test_an_idle_chat_moves_nothing(self) -> None:
        # A run that failed moved the ticket back to Open on purpose, and its
        # chat stays alive afterwards: only WORK moves it forward again.
        chats = _Chats({'UNA-1': _Chat(working=False)})
        self.assertFalse(self.moves.move_if_agent_working('UNA-1', chats))
        self.assertEqual(self.board.states['UNA-1'], TRACKER_OPEN)

    def test_a_dead_chat_moves_nothing(self) -> None:
        chats = _Chats({'UNA-1': _Chat(alive=False, working=True)})
        self.assertFalse(self.moves.move_if_agent_working('UNA-1', chats))

    def test_no_chat_no_manager_or_an_unreadable_one_moves_nothing(self) -> None:
        for chats in (_Chats(), None, _Unreadable()):
            with self.subTest(chats=chats):
                self.assertFalse(self.moves.move_if_agent_working('UNA-1', chats))
        self.assertEqual(self.board.states['UNA-1'], TRACKER_OPEN)

    def test_working_but_the_tracker_refuses_is_still_working(self) -> None:
        moves = self._refusing('offline')
        with self.assertLogs(self.logger, level='ERROR') as logs:
            self.assertTrue(moves.move_if_agent_working('UNA-1', _Chats({'UNA-1': _Chat(working=True)})))
        self.assertIn(AGENT_IS_WORKING, logs.output[0])

    def test_a_local_task_s_working_agent_moves_it_in_the_store(self) -> None:
        task_id = self.local_task()
        self.assertTrue(self.moves.move_if_agent_working(task_id, _Chats({task_id: _Chat(working=True)})))
        self.assertEqual(self.store.get(task_id).state, LocalTaskState.IN_PROGRESS)


class FailedRunThenContinueTests(_Setup):
    """The report: autopilot tasks kato was working on, still in Open."""

    def test_open_after_the_failed_run_in_progress_once_the_agent_works_again(self) -> None:
        handler = TaskFailureHandler(
            _MustNotRun('task_service'), self.states, _MustNotRun('repository_service'),
            _MustNotRun('notification_service'), logger=self.logger,
        )
        self.moves.move('UNA-1', IN_PROGRESS, KATO_STARTED_IT)
        self.assertTrue(handler._move_task_to_open('UNA-1'))  # the failed run's way back
        self.assertEqual(self.board.states['UNA-1'], TRACKER_OPEN)
        self.assertFalse(self.moves.move_if_agent_working('UNA-1', _Chats({'UNA-1': _Chat()})))
        self.assertEqual(self.board.states['UNA-1'], TRACKER_OPEN)
        # The operator types "continue": the agent works again.
        self.assertTrue(self.moves.move_if_agent_working('UNA-1', _Chats({'UNA-1': _Chat(working=True)})))
        self.assertEqual(self.board.states['UNA-1'], TRACKER_PROGRESS)


class CallersMoveThroughTheServiceTests(_Setup):
    """Each real caller, with the real state service: the move and its why."""

    def _agent(self, chats=None, *, workspaces=None) -> AgentService:
        return AgentService(
            task_service=LocalAwareTaskService(_config(), TaskDataAccess(_config(), self.board), self.store),
            task_state_service=self.states,
            implementation_service=_MustNotRun('implementation_service'),
            testing_service=_MustNotRun('testing_service'),
            repository_service=_MustNotRun('repository_service'),
            notification_service=_MustNotRun('notification_service'),
            session_manager=chats,
            workspace_manager=workspaces,
            logger=self.logger,
        )

    def _says(self, logs, why: str) -> None:
        self.assertTrue(any(why in line for line in logs.output), logs.output)

    def _header(self, task_id='UNA-1', others=()):
        from kato_webserver.app import create_app
        workspaces = build_real_workspace_service(self.root / 'workspaces')
        for each in (task_id, *others):
            workspaces.create(task_id=each, task_summary='Header', repository_ids=['api'])
        agent = self._agent(workspaces=workspaces)
        agent.ticket_states.refresh()
        self.tickets = agent.ticket_states
        self.app = create_app(agent_service=agent, workspace_manager=workspaces, session_manager=_Chats({}))
        self.url = f'/api/sessions/{task_id}/ticket-state'
        return self.app.test_client()

    def test_header_changes_the_ticket_and_list_without_deleting_the_workspace(self) -> None:
        client = self._header()
        data = client.get(self.url).get_json()
        self.assertEqual(data['choices'], [TRACKER_OPEN, TRACKER_PROGRESS, TRACKER_REVIEW, TRACKER_DONE])
        self.assertEqual(data['targets'], {
            TRACKER_OPEN: OPEN, TRACKER_PROGRESS: IN_PROGRESS, TRACKER_REVIEW: IN_REVIEW, TRACKER_DONE: DONE,
        })
        for state in (TRACKER_PROGRESS, TRACKER_REVIEW, TRACKER_DONE, TRACKER_OPEN):
            with self.assertLogs(self.logger, level='INFO') as logs:
                result = client.post(self.url, json={'state': state})
            self._says(logs, OPERATOR_CHANGED_STATUS)
            self.assertEqual(result.get_json(), {'ticket_state': state})
            self.assertEqual(self.board.states, {'UNA-1': state, 'UNA-2': TRACKER_OPEN})
            self.assertEqual(client.get('/api/sessions').get_json()[0]['ticket_state'], state)
        self.assertEqual(self.done_heard.tasks, ['UNA-1'])
        self.assertEqual(self.slack.tasks, [])

    def test_header_offers_and_moves_to_every_state_the_menu_filter_lists(self) -> None:
        # UNA-2 sits in a state kato's workflow does not name: the tasks menu's
        # filter lists it, so the header offers it too — and moves to it.
        self.board.states['UNA-2'] = 'Waiting Deploy'
        client = self._header(others=('UNA-2',))
        choices = client.get(self.url).get_json()['choices']
        self.assertEqual(choices, [TRACKER_OPEN, TRACKER_PROGRESS, TRACKER_REVIEW, TRACKER_DONE, 'Waiting Deploy'])
        filter_states = {row['ticket_state'] for row in client.get('/api/sessions').get_json()}
        self.assertLessEqual(filter_states, set(choices))
        with self.assertLogs(self.logger, level='INFO') as logs:
            result = client.post(self.url, json={'state': 'Waiting Deploy'})
        self._says(logs, OPERATOR_CHANGED_STATUS)
        self.assertEqual(result.get_json(), {'ticket_state': 'Waiting Deploy'})
        self.assertEqual(self.board.states, {'UNA-1': 'Waiting Deploy', 'UNA-2': 'Waiting Deploy'})
        self.assertEqual(self.tickets.states()['una-1'], 'Waiting Deploy')
        self.assertEqual(self.done_heard.tasks, [])
        self.assertEqual(client.post(self.url, json={'state': 'Verified'}).status_code, 400)

    def test_a_local_task_is_never_offered_a_tracker_state(self) -> None:
        self.board.states['UNA-2'] = 'Waiting Deploy'
        task_id = self.local_task()
        client = self._header(task_id, others=('UNA-2',))
        self.assertEqual(client.get(self.url).get_json()['choices'], ['Open', 'In Progress', 'In Review', 'Done'])
        self.assertEqual(client.post(self.url, json={'state': 'Waiting Deploy'}).status_code, 400)
        self.assertEqual(self.store.get(task_id).state, LocalTaskState.OPEN)

    def test_local_header_uses_local_names_and_store(self) -> None:
        task_id = self.local_task()
        client = self._header(task_id)
        data = client.get(self.url).get_json()
        choices = data['choices']
        self.assertEqual(choices, ['Open', 'In Progress', 'In Review', 'Done'])
        self.assertEqual([data['targets'][label] for label in choices], [OPEN, IN_PROGRESS, IN_REVIEW, DONE])
        for label, state in zip(choices, LocalTaskState):
            self.assertEqual(client.post(self.url, json={'state': label}).status_code, 200)
            self.assertEqual(self.store.get(task_id).state, state)
            self.assertEqual(self.tickets.states()[task_id.lower()], label)
        self.assertNotIn(task_id, self.board.states)
        self.assertEqual(self.done_heard.tasks, [task_id])
        self.assertEqual(self.slack.tasks, [])

    def test_header_rejects_bad_choices_and_unknown_tasks(self) -> None:
        client = self._header()
        for body in ([], {}, {'state': []}, {'state': ' '}, {'state': 'In Review'}):
            self.assertEqual(client.post(self.url, json=body).status_code, 400)
        self.assertEqual(client.post('/api/sessions/UNA-2/ticket-state', json={'state': TRACKER_DONE}).status_code, 404)
        self.app.config['AGENT_SERVICE'] = None
        self.assertEqual(client.get(self.url).status_code, 503)
        self.assertEqual(self.board.states, {'UNA-1': TRACKER_OPEN, 'UNA-2': TRACKER_OPEN})

    def test_header_retains_the_last_state_on_refusal(self) -> None:
        client = self._header()
        self.board.refuses = 'Transition denied'
        with self.assertLogs(self.app.logger, level='ERROR'):
            result = client.post(self.url, json={'state': TRACKER_DONE})
        self.assertEqual(result.status_code, 502)
        self.assertEqual(result.get_json()['error'], self.board.refuses)
        self.assertEqual(self.tickets.states()['una-1'], TRACKER_OPEN)
        self.assertEqual(self.done_heard.tasks, [])
        self.assertEqual(self.slack.tasks, [])

    def test_a_refresh_started_before_a_header_change_cannot_undo_it(self) -> None:
        client = self._header()
        self.board.during_read = lambda: client.post(self.url, json={'state': TRACKER_DONE})
        self.tickets.refresh()
        self.assertEqual(self.tickets.states()['una-1'], TRACKER_DONE)
        self.board.during_read = None
        self.board.states['UNA-1'] = TRACKER_REVIEW
        self.tickets.refresh()
        self.assertEqual(self.tickets.states()['una-1'], TRACKER_REVIEW)

    def test_the_queue_scan_moves_a_ticket_whose_agent_works_and_starts_nothing(self) -> None:
        agent = self._agent(_Chats({'UNA-1': _Chat(working=True)}))
        with self.assertLogs(self.logger, level='INFO') as logs:
            result = agent.process_assigned_task(Task(id='UNA-1', summary='x'))
        self.assertEqual(self.board.states['UNA-1'], TRACKER_PROGRESS)
        self.assertIsNotNone(result)  # a skip: no implementation, no testing, no publish
        self._says(logs, AGENT_IS_WORKING)

    def test_kato_s_own_start(self) -> None:
        agent = self._agent()
        agent._task_publisher = types.SimpleNamespace(comment_task_started=lambda *a: None)
        with self.assertLogs(self.logger, level='INFO') as logs:
            self.assertTrue(agent._start_task_processing(
                Task(id='UNA-2'), types.SimpleNamespace(repositories=[]),
            ))
        self.assertEqual(self.board.states['UNA-2'], TRACKER_PROGRESS)
        self._says(logs, KATO_STARTED_IT)

    def test_the_operator_marking_it_done(self) -> None:
        agent = self._agent()
        with self.assertLogs(self.logger, level='INFO') as logs:
            agent.mark_task_done(' UNA-1 ')
        self.assertEqual(self.board.states['UNA-1'], TRACKER_DONE)
        self.assertEqual(self.done_heard.tasks, ['UNA-1'])
        self._says(logs, OPERATOR_MARKED_IT_DONE)
        self.assertEqual(self.slack.tasks, ['UNA-1'])
        with self.assertRaisesRegex(ValueError, 'task id is required'):
            agent.mark_task_done('  ')

    def test_a_planning_chat_whose_chat_already_runs(self) -> None:
        planning = WaitPlanningService(
            session_manager=_Chats({'UNA-1': _Chat()}),
            repository_service=_MustNotRun('repository_service'),
            task_state_service=self.states,
        )
        planning.logger = self.logger
        with self.assertLogs(self.logger, level='INFO') as logs:
            self.assertIsNotNone(
                planning.handle_task(build_task(task_id='UNA-1', tags=['kato:wait-planning'])),
            )
        self.assertEqual(self.board.states['UNA-1'], TRACKER_PROGRESS)
        self._says(logs, CHAT_OPENED_FOR_IT)

    def test_a_failed_run_back_to_open_never_raises(self) -> None:
        handler = TaskFailureHandler(
            _MustNotRun('task_service'), self._states(_Board({}, refuses='offline')),
            _MustNotRun('repository_service'), _MustNotRun('notification_service'),
            logger=self.logger,
        )
        with self.assertLogs(self.logger, level='ERROR') as logs:
            self.assertFalse(handler._move_task_to_open('UNA-1'))
        self._says(logs, ITS_RUN_FAILED)

    def test_a_plan_step_counted_as_done(self) -> None:
        comments = _Comments()
        launcher = TrackerStepLauncher(
            task_service=comments, task_state_service=self.states,
            repository_service=_MustNotRun('repository_service'), ownership=None,
        )
        launcher.counted_done('UNA-2')
        self.assertEqual(self.board.states['UNA-2'], TRACKER_DONE)
        self.assertEqual(self.done_heard.tasks, ['UNA-2'])
        self.assertEqual(self.slack.tasks, ['UNA-2'])
        self.assertEqual([task for task, _body in comments.added], ['UNA-2'])

    def test_every_why_is_its_own_words(self) -> None:
        whys = [
            KATO_STARTED_IT, CHAT_OPENED_FOR_IT, AGENT_IS_WORKING, ITS_RUN_FAILED,
            ITS_PULL_REQUESTS_ARE_OPEN, OPERATOR_PRESSED_DONE, OPERATOR_MARKED_IT_DONE,
            COUNTED_DONE_ON_ITS_PLAN, HANDED_OVER, OPERATOR_CHANGED_STATUS,
        ]
        self.assertEqual(len(set(whys)), len(whys))


class RunningAgentsTests(unittest.TestCase):
    def test_is_mid_turn_without_a_manager_is_false(self) -> None:
        self.assertFalse(is_mid_turn(None, 'UNA-1'))

    def test_running_task_ids_lists_working_and_asking_chats_only(self) -> None:
        chats = _Chats({
            'UNA-1': _Chat(working=True), 'UNA-2': _Chat(asking='Edit'), 'UNA-3': _Chat(),
            'UNA-4': _Chat(alive=False, working=True),
        })
        self.assertEqual(running_task_ids(chats), ['UNA-1', 'UNA-2'])

    def test_running_task_ids_without_a_manager_or_an_unreadable_one_is_empty(self) -> None:
        self.assertEqual(running_task_ids(None), [])
        self.assertEqual(running_task_ids(_Unreadable()), [])


#: The state service's moves, and the data access / client calls beneath them.
_MOVE_CALLS = frozenset({
    'move_task_to_in_progress', 'move_task_to_review', 'move_task_to_open',
    'move_task_to_done', 'move_task_to_tracker_state', 'move_task_to_state', 'move_issue_to_state',
    'finish_task_planning_session', '_press_done', '_start_review_loop', 'parked_task_listener',
})
#: The ONLY files allowed to call them — the mover, and the layers beneath it.
_ALLOWED = {
    # Automatic Done must pass the split-parent check before it reaches the publisher.
    'kato_core_lib/data_layers/service/agent_service.py': {'finish_task_planning_session', 'parked_task_listener'},
    'kato_core_lib/data_layers/service/autopilot_finish.py': {'_press_done', '_start_review_loop'},
    'kato_core_lib/data_layers/service/task_moves.py': {
        'move_task_to_in_progress', 'move_task_to_review', 'move_task_to_open', 'move_task_to_done',
        'move_task_to_tracker_state',
    },
    'kato_core_lib/data_layers/service/task_state_service.py': {'move_task_to_state'},
    'kato_core_lib/data_layers/data_access/task_data_access.py': {'move_issue_to_state'},
}
_SCANNED = ('kato_core_lib', 'webserver/kato_webserver')


def _move_calls_outside_the_mover(root_dir: Path = REPO_ROOT) -> list[str]:
    found = []
    for root in _SCANNED:
        for path in sorted((root_dir / root).rglob('*.py')):
            relative = path.relative_to(root_dir).as_posix()
            if '/tests/' in f'/{relative}':
                continue
            tree = ast.parse(path.read_text(encoding='utf-8'), filename=relative)
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                    continue
                name = node.func.attr
                if name not in _MOVE_CALLS or name in _ALLOWED.get(relative, ()):
                    continue
                if _is_super_call(node.func.value):
                    continue  # an override handing the move on (local tasks), not a caller
                found.append(f'{relative}:{node.lineno} {name}')
    return found


def _is_super_call(node) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == 'super')


class SingleMoverGateTests(unittest.TestCase):
    """A ticket is moved by ``TaskMoves`` and nothing else — read from the source."""

    def test_no_code_moves_a_ticket_but_the_mover(self) -> None:
        self.assertEqual(
            _move_calls_outside_the_mover(), [],
            'move tickets through TaskMoves (task_moves.py), never the state service directly',
        )

    def test_the_gate_sees_a_direct_move(self) -> None:
        tree = ast.parse('self._task_state_service.move_task_to_review(task.id)')
        call = tree.body[0].value
        self.assertIn(call.func.attr, _MOVE_CALLS)
        self.assertFalse(_is_super_call(call.func.value))
        self.assertTrue(_is_super_call(ast.parse('super().move_task_to_open(x)').body[0].value.func.value))

    def test_a_plan_cannot_press_done_directly_when_the_last_step_finishes(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'kato_core_lib' / 'plan.py'
            path.parent.mkdir()
            path.write_text('def finished(parent):\n    publish.finish_task_planning_session(parent)\n')
            self.assertEqual(_move_calls_outside_the_mover(root), [
                'kato_core_lib/plan.py:2 finish_task_planning_session',
            ])

    def test_chat_cannot_bypass_the_initial_review_check(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'kato_core_lib' / 'chat.py'
            path.parent.mkdir()
            path.write_text('agent._start_review_loop(task, 5)\nagent.parked_task_listener(task, 5)\n')
            self.assertEqual(_move_calls_outside_the_mover(root), [
                'kato_core_lib/chat.py:1 _start_review_loop',
                'kato_core_lib/chat.py:2 parked_task_listener',
            ])

    def test_the_gate_scans_real_files(self) -> None:
        for relative in _ALLOWED:
            self.assertTrue((REPO_ROOT / relative).is_file(), relative)


if __name__ == '__main__':
    unittest.main()
