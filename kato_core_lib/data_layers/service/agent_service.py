from __future__ import annotations

import logging
import threading

from core_lib.data_layers.service.service import Service

from kato_core_lib.data_layers.service.agent_state_registry import AgentStateRegistry
from kato_core_lib.data_layers.service.connection_health import report_startup_step
from kato_core_lib.data_layers.service.task_failure_handler import TaskFailureHandler
from kato_core_lib.data_layers.service.review_comment_service import ReviewCommentService
from kato_core_lib.data_layers.service.task_publisher import TaskPublisher
from kato_core_lib.data_layers.service.task_handover import TaskHandover
from kato_core_lib.data_layers.service.task_moves import (
    DONE,
    IN_PROGRESS,
    KATO_STARTED_IT,
    OPERATOR_MARKED_IT_DONE,
    TaskMoves,
)
from kato_core_lib.data_layers.service.task_state_service import TaskStateService
from kato_core_lib.validation.repository_connections import (
    RepositoryConnectionsValidator,
)
from kato_core_lib.validation.startup_dependency_validator import (
    StartupDependencyValidator,
)
from kato_core_lib.helpers.automation_switches_utils import run_tests_enabled
from kato_core_lib.helpers.autopilot_store import is_auto_wait
from kato_core_lib.helpers.chat_agent_utils import chat_agent, start_on_chosen_agent
from kato_core_lib.helpers.kato_tag_utils import (
    is_review_loop_tag,
    review_rounds_from_tag,
)
from kato_core_lib.helpers.late_binding import call_later, later
from kato_core_lib.helpers.logging_utils import configure_logger
from kato_core_lib.helpers.mission_logging_utils import MissionStepLoggerMixin
from kato_core_lib.data_layers.data.task import Task
from kato_core_lib.data_layers.service.implementation_service import ImplementationService
from kato_core_lib.helpers.push_approval_gate_utils import (
    AUTO_PUSH_DISABLED_REASON,
    AUTO_PUSH_ENABLED_KEY,
    auto_push_enabled,
)
from kato_core_lib.helpers.task_context_utils import PreparedTaskContext, session_suffix
from kato_core_lib.helpers.planning_hold_store import (
    set_planning_hold,
)
from kato_core_lib.helpers.task_lookup_utils import find_assigned_or_review_task
from kato_core_lib.data_layers.service.notification_service import NotificationService
from kato_core_lib.data_layers.service.repository_service import RepositoryService
from kato_core_lib.data_layers.service.planning_session_runner import (
    SessionStoppedByUserError,
)
from kato_core_lib.data_layers.service.task_preflight_service import (
    TaskPreflightService,
)
from kato_core_lib.data_layers.service.task_service import TaskService
from kato_core_lib.data_layers.service.testing_service import TestingService
from kato_core_lib.data_layers.service.workspace_manager import (
    WORKSPACE_STATUS_ERRORED,
    WORKSPACE_STATUS_REVIEW,
)
from kato_core_lib.data_layers.data.fields import (
    ImplementationFields,
    StatusFields,
    TaskTags,
)
from kato_core_lib.validation.branch_publishability import (
    TaskBranchPublishabilityValidator,
)
from kato_core_lib.validation.branch_push import TaskBranchPushValidator
from kato_core_lib.validation.model_access import TaskModelAccessValidator
from kato_core_lib.helpers.task_execution_utils import (
    apply_testing_message,
    implementation_succeeded,
    skip_task_result,
    testing_failed_result,
    testing_succeeded,
)
# ``RepositoryHasNoChangesError`` is the "no work to publish" outcome
# from the publish path. With the per-repo ``branch_needs_push``
# pre-filter in ``push_task`` we shouldn't trip it normally, but a
# concurrent push or a workspace state change can still race us — log
# those one-liners and move on instead of dumping a full stack trace.

# How long a sent-but-unanswered user message may sit before the
# session is judged STALLED (alive, but no longer consuming stdin).
# Must comfortably exceed the normal "message sent, Claude warming
# up" window: a healthy turn flips ``is_working`` True (events
# flowing) or returns a ``result`` well inside this window, so only a
# subprocess that silently stopped reading stdin stays
# ``user_messages_sent > result_events_received`` past it. Read by
# ``_task_session_is_stalled``; the classic trigger is a post-restart
# ``--resume`` respawn that never picks up the piped message.
#
# This is the SAME budget the Claude transport's ``is_working`` uses to keep
# an unacked turn reading "working" during warm-up — imported as one value so
# the two can't drift: ``_task_session_is_stalled`` requires ``is_working`` to
# have already flipped False before it ages a stall out.
def _require_collaborators(**collaborators) -> None:
    """Fail fast when a required collaborator is missing, naming which one.

    Wiring mistakes surface at construction with the parameter's name rather
    than as an ``AttributeError`` on ``None`` somewhere deep in a scan tick.
    """
    for name, value in collaborators.items():
        if value is None:
            raise ValueError(f'{name} is required')


def _agreed_state_registry(state_registry, review_comment_service):
    """The one registry the agent and the review-comment service both use.

    Two registries would mean two views of what is running: the review path
    would mark a task busy where the scan loop cannot see it. Passing a
    registry that disagrees with the review service's is a wiring bug, so it
    raises rather than silently picking one.
    """
    if review_comment_service is None:
        return state_registry
    review_state_registry = review_comment_service.state_registry
    if state_registry is not None and review_state_registry is not state_registry:
        raise ValueError(
            'state_registry must match review_comment_service.state_registry'
        )
    return state_registry or review_state_registry


class AgentService(MissionStepLoggerMixin, Service):
    """Orchestrate the end-to-end task workflow and delegate specialized work to collaborators."""
    # NOTE: Task and review coordination state is kept in memory only.
    # It is not durable across process restarts.
    def __init__(
        self,
        task_service: TaskService,
        task_state_service: TaskStateService,
        implementation_service: ImplementationService,
        testing_service: TestingService,
        repository_service: RepositoryService,
        notification_service: NotificationService,
        state_registry: AgentStateRegistry | None = None,
        review_comment_service: ReviewCommentService | None = None,
        task_failure_handler: TaskFailureHandler | None = None,
        task_publisher: TaskPublisher | None = None,
        publish_conventions_writer=None,
        repository_connections_validator: RepositoryConnectionsValidator | None = None,
        startup_validator: StartupDependencyValidator | None = None,
        task_preflight_service: TaskPreflightService | None = None,
        skip_testing: bool = False,
        planning_session_runner=None,
        session_manager=None,
        workspace_manager=None,
        parallel_task_runner=None,
        wait_planning_service=None,
        triage_service=None,
        review_workspace_ttl_seconds: float = 3600.0,
        lessons_service=None,
        release_notes_watcher=None,
        task_consultation=None,
        logger: logging.Logger | None = None,
        *,
        shared_skills_publisher=None,
    ) -> None:
        self.logger = logger or configure_logger(self.__class__.__name__)
        _require_collaborators(
            task_service=task_service,
            task_state_service=task_state_service,
            implementation_service=implementation_service,
            testing_service=testing_service,
            repository_service=repository_service,
            notification_service=notification_service,
        )
        state_registry = _agreed_state_registry(state_registry, review_comment_service)
        self._task_service = task_service
        self._task_state_service = task_state_service
        self._implementation_service = implementation_service
        self._testing_service = testing_service
        self._repository_service = repository_service
        self._notification_service = notification_service
        self._skip_testing = bool(skip_testing)
        self._planning_session_runner = planning_session_runner
        self._session_manager = session_manager
        self._workspace_manager = workspace_manager
        self._parallel_task_runner = parallel_task_runner
        self._wait_planning_service = wait_planning_service
        self._triage_service = triage_service
        self._review_workspace_ttl_seconds = max(
            0.0, float(review_workspace_ttl_seconds or 0.0),
        )
        self._lessons_service = lessons_service
        self.task_consultation = task_consultation
        # Notices tickets closed in the tracker, once per cleanup sweep.
        self._release_notes_watcher = release_notes_watcher
        # Reshapes kato's own commit message / PR title / PR description to
        # follow a repository's CLAUDE.md/AGENTS.md — forwarded to the
        # publish service below; whether it's consulted is the operator's
        # own switch (publish_conventions_gate_utils), checked per publish.
        self._publish_conventions_writer = publish_conventions_writer
        # `kato:wait-before-git-push` plumbing. The dict stashes the
        # (task, prepared_task, execution) tuple after testing so the
        # operator-triggered ``approve_push`` can resume publish without
        # re-running the agent. In-memory only — a kato restart loses
        # pending approvals (the workspace branch + commits survive on
        # disk; operator can re-trigger by removing the tag and letting
        # the next scan re-process the task).
        # ``RLock`` rather than ``Lock`` so a future approve-flow callback
        # that re-enters ``is_awaiting_push_approval`` from inside another
        # critical section won't deadlock.
        self._pending_publish_lock = threading.RLock()
        self._pending_publish: dict[str, tuple] = {}
        # ``listener(task_id, rounds)``, called when a parked task asks for a
        # review loop. Set by the webserver, which alone can read a task's
        # diffs; None when no webserver runs.
        self.parked_task_listener = None
        self._build_default_collaborators(
            state_registry=state_registry,
            review_comment_service=review_comment_service,
            repository_connections_validator=repository_connections_validator,
            task_failure_handler=task_failure_handler,
            startup_validator=startup_validator,
            task_preflight_service=task_preflight_service,
            task_publisher=task_publisher,
        )
        self._build_subsystems(shared_skills_publisher=shared_skills_publisher)

    def _build_default_collaborators(
        self,
        *,
        state_registry,
        review_comment_service,
        repository_connections_validator,
        task_failure_handler,
        startup_validator,
        task_preflight_service,
        task_publisher,
    ) -> None:
        """Accept the collaborators the caller supplied; build the rest.

        Every one of these is injectable (tests and the setup-mode boot pass
        their own) and every one has an obvious default assembled from the
        services already stored. Kept out of ``__init__`` so the constructor
        reads as "check, store, build" rather than as an assembly line.
        """
        self._state_registry = state_registry or AgentStateRegistry()
        self._review_comment_service = review_comment_service or ReviewCommentService(
            self._task_service,
            self._implementation_service,
            self._repository_service,
            self._state_registry,
        )
        self._repository_connections_validator = (
            repository_connections_validator
            or RepositoryConnectionsValidator(self._repository_service)
        )
        self._task_failure_handler = task_failure_handler or TaskFailureHandler(
            self._task_service,
            self._task_state_service,
            self._repository_service,
            self._notification_service,
        )
        self._startup_validator = startup_validator or StartupDependencyValidator(
            self._repository_connections_validator,
            self._task_service,
            self._implementation_service,
            self._testing_service,
            self._skip_testing,
        )
        self._task_preflight_service = task_preflight_service or TaskPreflightService(
            task_model_access_validator=TaskModelAccessValidator(
                self._implementation_service,
            ),
            task_service=self._task_service,
            repository_service=self._repository_service,
            task_branch_push_validator=TaskBranchPushValidator(
                self._repository_service,
            ),
            task_branch_publishability_validator=TaskBranchPublishabilityValidator(
                self._repository_service,
            ),
            plan_step_gate=self._plan_step_wait_reason,
        )
        self._task_publisher = task_publisher or TaskPublisher(
            self._task_service,
            self._task_state_service,
            self._repository_service,
            self._notification_service,
            self._state_registry,
            self._task_failure_handler,
        )

    def _build_subsystems(self, *, shared_skills_publisher=None) -> None:
        """Build the sub-services this object is a facade over.

        Order matters: the lesson service is a collaborator of the comment and
        publish subsystems, and the repositories subsystem reconciles a task's
        repos before publish reads their metadata.
        """
        # Lesson capture (chat prompts, comments, finished tasks). Built
        # first: the comment and publish subsystems take it as a collaborator.
        from kato_core_lib.data_layers.service.task_lesson_service import (
            TaskLessonService,
        )
        self._task_lesson_service = TaskLessonService(
            lessons_service=later(self, '_lessons_service'),
            logger=later(self, 'logger'),
        )

        # Cleaning up after finished tasks: workspaces, planning sessions,
        # conversations. Built before the comment subsystem, which releases a
        # done task's conversation through it.
        from kato_core_lib.data_layers.service.task_cleanup_service import (
            TaskCleanupService,
        )
        self._task_cleanup_service = TaskCleanupService(
            task_service=later(self, '_task_service'),
            session_manager=later(self, '_session_manager'),
            workspace_manager=later(self, '_workspace_manager'),
            implementation_service=later(self, '_implementation_service'),
            state_registry=later(self, '_state_registry'),
            live_plan_task_codes=later(self, '_live_plan_task_codes'),
            done_watcher=later(self, '_release_notes_watcher'),
            review_workspace_ttl_seconds=later(self, '_review_workspace_ttl_seconds'),
            logger=later(self, 'logger'),
        )

        # Running an agent for a comment (queue → dispatch → completion) is
        # its own subsystem. It and the comment records are mutual
        # collaborators — the records trigger a run, a finished run marks a
        # record addressed — so each resolves the other lazily.
        from kato_core_lib.data_layers.service.task_comment_run_service import (
            TaskCommentRunService,
        )
        self._task_comment_run_service = TaskCommentRunService(
            comment_service=later(self, '_task_comment_service'),
            session_manager=later(self, '_session_manager'),
            workspace_manager=later(self, '_workspace_manager'),
            parallel_task_runner=later(self, '_parallel_task_runner'),
            planning_session_runner=later(self, '_planning_session_runner'),
            cleanup_service=self._task_cleanup_service,
            logger=later(self, 'logger'),
        )

        # The review loop: an independent reviewer over the task's whole
        # change, its findings posted into the chat, again and again until a
        # review is clean. The loop is ``review_loop_core_lib``; the adapters
        # wire it to kato — and to the comment runs' OWN chat sender, so the
        # two share one per-task lock.
        from kato_core_lib.data_layers.service.review_loop_adapters import (
            build_review_loop_service,
        )
        self._review_loop_service = build_review_loop_service(
            comment_runs=self._task_comment_run_service,
            session_manager=later(self, '_session_manager'),
            workspace_manager=later(self, '_workspace_manager'),
            implementation_service=later(self, '_implementation_service'),
            logger=later(self, 'logger'),
            on_finished=lambda task_id, status: self._autopilot.review_loop_finished(task_id, status),
        )

        # ``kato:autopilot``: once the work (and its review loop) is finished,
        # kato presses the operator's own Done — the same call as the button.
        from kato_core_lib.data_layers.service.autopilot_finish import AutopilotFinisher
        self._autopilot = AutopilotFinisher(
            press_done=lambda task_id: self.publish.finish_task_planning_session(
                task_id, by_operator=True,
            ),
            read_task=lambda task_id: self._task_service.get_task(task_id),
            review_rounds=lambda task: self._review_loop_rounds(task),
            start_review_loop=self._start_review_loop,
            already_reviewed=self._task_was_reviewed,
            holds_push=self._task_has_wait_before_push_tag,
            runner_in_flight=self._runner_in_flight,
            is_plan_source=self._is_plan_source,
            logger=later(self, 'logger'),
        )

        # Each task's state in its ticket system, for the tasks menu's status
        # filter: one batch read a minute, never on the tab list's own poll.
        from kato_core_lib.data_layers.service.ticket_states import TicketStates
        self.ticket_states = TicketStates(
            task_service=self._task_service,
            task_state_service=self._task_state_service,
            workspace_manager=later(self, '_workspace_manager'),
            logger=later(self, 'logger'),
        )

        # Tasks created in kato's own UI, no tracker. On only when the task
        # service routes local ids (``local_task_routing``); they are cloned
        # and branched through the same steps a ``kato:wait-planning`` ticket
        # takes.
        from kato_core_lib.data_layers.service.local_task_routing import (
            LocalAwareTaskService,
        )
        self._local_task_service = None
        if (
            isinstance(self._task_service, LocalAwareTaskService)
            and self._wait_planning_service is not None
        ):
            from kato_core_lib.data_layers.service.local_task_service import (
                LocalTaskService,
            )
            from kato_core_lib.data_layers.service.ticket_creation import TicketCreator
            self._local_task_service = LocalTaskService(
                task_service=self._task_service,
                repository_service=self._repository_service,
                workspace_manager=self._workspace_manager,
                prepare_workspace=self._wait_planning_service.resolve_planning_context,
                ticket_creator=TicketCreator(
                    task_service=self._task_service,
                    task_state_service=self._task_state_service,
                    project=self._task_service.project,
                ),
            )

        # The plan queue: an approved plan split into small steps, each
        # released once the steps it depends on are done and merged. The
        # queue is ``plan_queue_core_lib``; ``plan_queue/`` holds kato's
        # adapters, one capability per module. Its steps run as local tasks,
        # so without the local task service there is no plan queue.
        self.task_dependencies = None
        self._plan_queue_service = None
        self._plan_questions = None
        if self._local_task_service is not None:
            from kato_core_lib.data_layers.service.plan_queue.wiring import (
                build_parent_questions,
                build_plan_queue_service,
            )
            self._plan_queue_service = build_plan_queue_service(
                workspace_manager=later(self, '_workspace_manager'),
                repository_service=later(self, '_repository_service'),
                local_task_store=self._task_service.local_tasks,
                logger=later(self, 'logger'),
                comment_runs=self._task_comment_run_service,
                session_manager=later(self, '_session_manager'),
                task_service=later(self, '_task_service'),
                task_state_service=later(self, '_task_state_service'),
                # Nobody pressed this pull: a merge that conflicts is undone,
                # never left half-done in the main task's clone.
                pull_task=lambda task_id: self.publish.pull_task(task_id, keep_conflicts=False),
            )
            from kato_core_lib.data_layers.service.task_dependencies import TaskDependencies
            self.task_dependencies = TaskDependencies(self._plan_queue_service, later(self, '_workspace_manager'))
            # A plan sub-task's question, asked in the chat its plan was split in.
            self._plan_questions = build_parent_questions(
                queue=later(self, '_plan_queue_service'),
                comment_runs=self._task_comment_run_service,
                session_manager=later(self, '_session_manager'),
                workspace_manager=later(self, '_workspace_manager'),
            )
        # A plan's sub-task merges into the branch of the task it was split
        # from. Built even without a queue: a tracker sub-task's footer says
        # which plan it belongs to.
        from kato_core_lib.data_layers.service.plan_queue.merge_target import PlanMergeTarget
        from kato_core_lib.data_layers.service.plan_queue.step_source import PlanStepSource
        self._plan_step_source = PlanStepSource(
            queue=later(self, '_plan_queue_service'),
            workspace_manager=later(self, '_workspace_manager'),
        )
        self._plan_merge_target = PlanMergeTarget(
            step_source=self._plan_step_source,
            repository_service=later(self, '_repository_service'),
        )

        # Comments (operator diff comments + provider PR review comments) are
        # their own subsystem: one store, one queue, one scheduler. They were
        # 42% of this class; the logic lives in TaskCommentService now and
        # this object forwards to it.
        from kato_core_lib.data_layers.service.task_comment_service import (
            TaskCommentService,
        )
        # ``later``/``call_later`` resolve off this object at CALL time, so a
        # collaborator replaced afterwards (or patched by a test) is seen by
        # the sub-service — passing the objects directly would freeze whatever
        # existed at construction.
        self._task_comment_service = TaskCommentService(
            workspace_manager=later(self, '_workspace_manager'),
            session_manager=later(self, '_session_manager'),
            review_comment_service=later(self, '_review_comment_service'),
            repository_service=later(self, '_repository_service'),
            parallel_task_runner=later(self, '_parallel_task_runner'),
            planning_session_runner=later(self, '_planning_session_runner'),
            lesson_service=self._task_lesson_service,
            cleanup_service=self._task_cleanup_service,
            run_service=self._task_comment_run_service,
            logger=later(self, 'logger'),
        )

        # The repositories one task touches: the ticket's kato:repo: tags,
        # the workspace metadata, and the clones on disk. Built before the
        # publish service, which reconciles them before it reads metadata.
        from kato_core_lib.data_layers.service.task_repository_service import (
            TaskRepositoryService,
        )
        self._task_repository_service = TaskRepositoryService(
            repository_service=later(self, '_repository_service'),
            task_service=later(self, '_task_service'),
            workspace_manager=later(self, '_workspace_manager'),
            session_manager=later(self, '_session_manager'),
            logger=later(self, 'logger'),
            plan_queue=later(self, '_plan_queue_service'),
        )

        from kato_core_lib.data_layers.service.task_branch_rename_service import (
            TaskBranchRenameService,
        )
        self._task_branch_rename_service = TaskBranchRenameService(
            repository_service=later(self, '_repository_service'),
            workspace_manager=later(self, '_workspace_manager'),
            session_manager=later(self, '_session_manager'),
            live_plan_sources=later(self, '_live_plan_sources'),
        )

        # Publishing (push / pull / merge / PR / update-source) and the
        # push-approval hold: the second subsystem to get its own object.
        from kato_core_lib.data_layers.service.task_publish_service import (
            TaskPublishService,
        )
        self._task_publish_service = TaskPublishService(
            repository_service=later(self, '_repository_service'),
            task_service=later(self, '_task_service'),
            task_state_service=later(self, '_task_state_service'),
            task_publisher=later(self, '_task_publisher'),
            workspace_manager=later(self, '_workspace_manager'),
            lesson_service=self._task_lesson_service,
            # SHARED state, not a copy: the autonomous flow parks a finished
            # task in this dict and the UI's approve button resumes it.
            pending_publish=self._pending_publish,
            pending_publish_lock=self._pending_publish_lock,
            update_workspace_status_after_publish=call_later(
                self, '_update_workspace_status_after_publish',
            ),
            reconcile_task_repositories=call_later(
                self._task_repository_service, 'reconcile_task_repositories',
            ),
            is_plan_source=call_later(self, '_is_plan_source'),
            plan_parent_of=call_later(self._plan_step_source, 'source_of'),
            publish_conventions_writer=self._publish_conventions_writer,
            shared_skills_publisher=shared_skills_publisher,
            logger=later(self, 'logger'),
        )

    @property
    def repository_service(self):
        """Repositories: their git, branches and pull requests."""
        return self._repository_service

    @property
    def task_states(self):
        """The ticket workflow: its state names and the moves between them."""
        return self._task_state_service

    @property
    def review_loops(self):
        """Every task's review loops — start / stop / state / summaries.

        See ``review_loop_core_lib`` (the loop) and ``review_loop_adapters``
        (kato's chat, reviewer and rules behind it).
        """
        return self._review_loop_service

    @property
    def review_loop_default_model(self) -> str:
        """The model a review runs on when the operator picks none."""
        return str(getattr(self._implementation_service, 'investigation_model', '') or '')

    @property
    def _live_plan_task_codes(self) -> set[str]:
        """Keep a finished board's main task until its own ticket is done."""
        queue = getattr(self, '_plan_queue_service', None)
        if queue is None:
            return set()
        codes = queue.live_task_codes()
        dependencies = getattr(self, 'task_dependencies', None)
        if dependencies:
            codes.update(key.lower() for key in dependencies.snapshot())
        finished = set(queue.finished_sources())
        if finished:
            codes.update(self.ticket_states.without_confirmed_done(finished))
        return codes

    @property
    def plan_queue(self):
        """Plans split into steps run as a queue; None when not wired.

        See ``plan_queue_core_lib`` (the queue) and ``plan_queue/`` (kato's
        adapters behind it).
        """
        return self._plan_queue_service

    @property
    def plan_step_source(self):
        """Which task a plan's sub-task was split from (``plan_queue/step_source.py``)."""
        return self._plan_step_source

    @property
    def plan_merge_target(self):
        """Where a plan's sub-task merges (``plan_queue/merge_target.py``)."""
        return self._plan_merge_target

    def _is_plan_source(self, task_id: str) -> bool:
        """Whether a plan (in any state) was split from ``task_id``: its
        branch is where the plan's sub-tasks merge, so its Pull merges a
        branch that moved on both sides. A finished plan counts — its
        branch stays just as split."""
        queue = getattr(self, '_plan_queue_service', None)
        return queue is not None and queue.plan_for_source(task_id) is not None

    @property
    def _live_plan_sources(self) -> set[str]:
        """The tasks a live plan was split from, lower-cased."""
        queue = getattr(self, '_plan_queue_service', None)
        return {source.strip().lower() for source in queue.live_by_source()} if queue is not None else set()

    @property
    def plan_questions(self):
        """A plan sub-task's question put to its plan's chat; None when not
        wired (see ``plan_queue/parent_question.py``)."""
        return self._plan_questions

    @property
    def local_tasks(self):
        """Create / prepare tasks made in kato's own UI; None when not wired.

        See ``local_task_service`` (create, then clone + branch) and
        ``local_task_routing`` (how the rest of kato sees them).
        """
        return self._local_task_service

    def finish_from_done_marker(self, task_id: str):
        """The ``<KATO_TASK_DONE>`` callback: publish — unless a loop is mid-cycle.

        A review loop's fix turn is not the end of the task, and the fixer is
        told never to print the marker there. If it does anyway, publishing
        now would push a change the loop is about to review again, so it is
        ignored (loudly) while the task's loop runs. The operator's own Done
        button calls ``publish.finish_task_planning_session`` directly and is
        never held back by this.

        Publishing is still an operator action otherwise. Autopilot is the one
        case that presses it on the operator's behalf (its own tag is the
        opt-in); every other chat only reaches here because the agent BELIEVES
        it heard the operator sign off — a system-prompt instruction the model
        can misjudge, printing the token (and pushing + opening a PR with it)
        on its own say-so, go-ahead-to-start mistaken for a done confirmation.
        So a non-autopilot done token runs through the same push-approval gate
        the autonomous flow runs before publishing, instead of trusting the
        token alone.
        """
        if self._review_loop_service.is_running(str(task_id or '')):
            self.logger.warning(
                'task %s printed the done marker during a review loop — not '
                'publishing; the loop is still reviewing the change',
                task_id,
            )
            return None
        if self._autopilot.agent_said_done(task_id):
            return None
        if self._chat_done_marker_should_wait(task_id):
            return None
        return self.publish.finish_task_planning_session(task_id)

    def _chat_done_marker_should_wait(self, task_id: str) -> bool:
        """True when a chat's own done token must not publish by itself.

        Mirrors :meth:`_should_pause_for_push_approval` — the same default
        pause, the same ``kato:wait-before-git-push`` override — for a task
        whose "finished" signal came from a chat printing the sentinel
        rather than kato's own autonomous run reaching the end of testing.
        An unreadable task is held too: push/PR stay an operator action
        until the gate is proven to allow them, never the other way round.
        """
        try:
            task = self._task_service.get_task(task_id)
        except Exception:
            task = None
            self.logger.exception(
                'could not read task %s to check the push-approval gate for '
                'its done token — holding the push', task_id,
            )
        if task is not None and not self._should_pause_for_push_approval(task):
            return False
        self._log_task_step(
            task_id,
            'the agent printed <KATO_TASK_DONE>, but push and pull-request '
            'creation are an operator action — press Done in the planning UI '
            '(or set %s) to publish', AUTO_PUSH_ENABLED_KEY,
        )
        return True

    def _runner_in_flight(self, task_id: str) -> bool:
        """True while kato's own run of the task (implement, test, park) goes on."""
        runner = self._parallel_task_runner
        return runner is not None and bool(runner.is_in_flight(task_id))

    @property
    def comment_runs(self):
        """The comment run engine — ``agent_service.comment_runs.advance_finished_comment_runs()``.

        Queue → dispatch → completion for operator comments. The records
        themselves live on ``comments``. See TaskCommentRunService.
        """
        return self._task_comment_run_service

    @property
    def cleanup(self):
        """The cleanup subsystem — ``agent_service.cleanup.cleanup_done_tasks()``.

        Releasing what finished tasks left behind, without deleting anything.
        See TaskCleanupService.
        """
        return self._task_cleanup_service

    @property
    def lessons(self):
        """The lessons subsystem — ``agent_service.lessons.promote_candidates(…)``.

        Staging candidates, promoting them, and mining a finished task. Every
        entry point is best-effort and runs in the background. See
        TaskLessonService.
        """
        return self._task_lesson_service

    @property
    def handover(self) -> TaskHandover:
        """Hand a task over to a teammate (the header's "Hand over") — see
        ``TaskHandover``. Built per use: stateless, over the live services."""
        return TaskHandover(
            task_service=self._task_service,
            task_state_service=self._task_state_service,
            session_manager=self._session_manager,
            logger=self.logger,
        )

    @property
    def repositories(self):
        """The repositories subsystem — ``agent_service.repositories.sync_task_repositories(…)``.

        What repositories a task touches, and keeping the ticket tags, the
        workspace metadata, and the clones on disk agreeing. See
        TaskRepositoryService.
        """
        return self._task_repository_service

    @property
    def branches(self):
        """Renaming a task's branch — ``agent_service.branches.rename_task_branch(…)``."""
        return self._task_branch_rename_service

    @property
    def publish(self):
        """The publish subsystem — ``agent_service.publish.push_task(…)``.

        Push / pull / merge / pull requests / source sync, plus the
        push-approval hold. See TaskPublishService.
        """
        return self._task_publish_service

    @property
    def comments(self):
        """The task-comment subsystem — ``agent_service.comments.add_task_comment(…)``.

        Namespaced rather than forwarded: 24 one-line pass-throughs on this
        class hid where the logic lived, and made a patched method on this
        object silently ignored by the sub-service's own internal calls.
        """
        return self._task_comment_service

    @property
    def notification_service(self) -> NotificationService:
        return self._notification_service

    def validate_connections(self, *, agent_only: bool = False) -> None:
        """kato's own connection check; every step's outcome goes to the ONE
        connection status (connection_health) the banner reads."""
        self._startup_validator.validate(
            self.logger, on_step=self._report_startup_step, agent_only=agent_only,
        )

    def _report_startup_step(self, kind: str, service_name: str, error: Exception | None) -> None:
        report_startup_step(getattr(self, 'connection_health', None), kind, service_name, error)

    def warm_up_repository_inventory(self) -> None:
        """Trigger repository auto-discovery in the background.

        Without this, the disk walk that finds all .git folders under
        REPOSITORY_ROOT_PATH fires lazily on the *first task pickup*,
        blocking that task for however long the walk takes. Calling
        this right after startup means the walk runs in parallel with
        the first scan-interval sleep, so first-task latency is zero
        instead of "however large the project tree is".

        Errors are swallowed — the walk will re-run on first task pickup
        as before, so a transient failure here is non-fatal.
        """
        import threading
        repo_service = self._repository_service

        def _run() -> None:
            try:
                repo_service._ensure_repositories()
            except Exception:
                pass

        t = threading.Thread(target=_run, daemon=True, name='kato-repo-inventory-warmup')
        t.start()

    def shutdown(self) -> None:
        """Tear down everything kato owns: pool, sessions, conversations.

        Wired into the kato main process's signal handler. Each step is
        guarded so a single failure can't block the rest of the cleanup.
        Idempotent — safe to call twice.
        """
        # First: a running loop must stop before the sessions it is waiting
        # on go away, or it would record them as having crashed.
        try:
            from kato_core_lib.data_layers.service.review_loop_adapters import (
                shut_down_review_loops,
            )
            shut_down_review_loops(self._review_loop_service)
        except Exception:
            self.logger.exception('error stopping review loops')
        try:
            if getattr(self, 'task_dependencies', None):
                self.task_dependencies.stop()
            if self._plan_queue_service is not None:
                from kato_core_lib.data_layers.service.plan_queue.wiring import (
                    shut_down_plan_queues,
                )
                shut_down_plan_queues(self._plan_queue_service)
            if self._plan_questions is not None:
                self._plan_questions.shutdown()
        except Exception:
            self.logger.exception('error stopping the plan queue')
        try:
            consultation = getattr(self, 'task_consultation', None)
            if consultation is not None:
                consultation.shutdown()
        except Exception:
            self.logger.exception('error stopping task consultations')
        if self._parallel_task_runner is not None:
            try:
                # DO NOT WAIT. ``wait=True`` blocks until every in-flight scan
                # task finishes — a git clone, a provider call, a whole agent
                # run. That is unbounded, so shutdown reliably burned its
                # entire grace period and exited on the timeout instead of
                # completing: Ctrl+C took ~9 seconds and looked like it had
                # done nothing.
                #
                # Nothing is lost by not waiting: queued tasks are cancelled
                # (they never started) and a task interrupted mid-flight is
                # picked up again on the next scan — that is what the scan
                # loop is for.
                #
                # Not waiting is NOT the same as the process being able to
                # leave. ``ThreadPoolExecutor`` workers are non-daemon (Python
                # 3.9+) and ``concurrent.futures`` joins them at interpreter
                # exit, so a running task still holds the process open after
                # this returns. ``main._exit_now`` is what actually ends it.

                self._parallel_task_runner.shutdown(wait=False, cancel_futures=True)
            except Exception:
                self.logger.exception('error during parallel-runner shutdown')
        try:
            self._implementation_service.stop_all_conversations()
        except Exception:
            self.logger.exception('error stopping implementation conversations')
        try:
            self._testing_service.stop_all_conversations()
        except Exception:
            self.logger.exception('error stopping testing conversations')
        if self._session_manager is not None:
            try:
                self._session_manager.shutdown()
            except Exception:
                self.logger.exception('error tearing down planning sessions on shutdown')

    def get_assigned_tasks(self) -> list[Task]:
        return self._task_service.get_assigned_tasks()

    def sync_planning_holds(self) -> None:
        """Hold or release the tasks kato already started, by their planning tag.

        The queue scan reads only open tasks, and a planning hold moves its
        task to In Progress — so a ``kato:wait-planning`` tag removed there, or
        added to a task already running, was never seen. One tracker read per
        scan cycle. When it fails every hold stays as it is: Plan is the side
        to err on.
        """
        planning = self._wait_planning_service
        if planning is None or not getattr(planning, 'tracks_planning_holds', False):
            return
        try:
            tasks = self._task_service.get_started_tasks()
        except Exception:
            self.logger.exception(
                'could not read started tasks; every planning hold stays as it is',
            )
            return
        planning.sync_planning_holds(tasks)

    def release_planning_hold(self, task_id: str) -> dict:
        """Take ``kato:wait-planning`` off the TICKET, then drop the hold.

        The operator's way out of Plan without leaving kato for the tracker.

        The tag has to go, not just the local hold: the hold is kato's reading
        of the ticket, and the next scan re-reads it. Clearing only the local
        record would put the task back in Plan within one scan cycle — a mode
        picker that lies, which is exactly what the hold was built to stop.

        So the ticket is written FIRST and the hold is dropped only once that
        succeeded. A tracker that refuses the edit leaves the task held, and
        says so, rather than showing an unlocked picker every spawn ignores.
        """
        normalized = str(task_id or '').strip()
        if not normalized:
            return {'ok': False, 'error': 'no task id'}
        try:
            self._task_service.remove_tag(normalized, TaskTags.WAIT_PLANNING)
        except Exception as exc:
            self.logger.exception(
                'could not remove %s from task %s', TaskTags.WAIT_PLANNING, normalized,
            )
            return {
                'ok': False,
                'error': str(exc) or 'could not update the ticket',
            }
        set_planning_hold(normalized, False)
        self.logger.info(
            'task %s: %s removed by the operator — the agent mode is theirs again',
            normalized,
            TaskTags.WAIT_PLANNING,
        )
        return {'ok': True, 'released': True, 'tag': TaskTags.WAIT_PLANNING}


    @property
    def parallel_task_runner(self):
        """Worker pool used by the scan job to run tasks concurrently.

        ``None`` when the runner wasn't wired (legacy / test setups).
        Callers are expected to fall back to inline execution in that
        case so the same code path works with and without the runner.
        """
        return self._parallel_task_runner









    def mark_task_done(self, task_id: str) -> None:
        """Move ``task_id``'s ticket to the tracker's done column.

        Backs the "this task is done" checkbox on the forget dialog:
        the operator is deleting the local clone AND declaring the work
        finished, so the ticket moves to done (``<platform>_DONE_STATE``,
        e.g. YouTrack/Jira ``Done``, GitHub/GitLab ``closed``) instead of
        being left behind in whatever column kato last put it in.

        Raises on failure — the caller surfaces the error and (in the
        DELETE endpoint) refuses to wipe anything, so an operator never
        gets told "moved to done" when the ticket didn't move.
        """
        normalized = str(task_id or '').strip()
        if not normalized:
            raise ValueError('task id is required')
        self._task_moves().move(normalized, DONE, OPERATOR_MARKED_IT_DONE)


    def forget_task_state(self, task_id: str) -> None:
        """Drop the registry state for a task the operator deleted.

        Removes the task's PR contexts / task-map entries AND its PERSISTED
        processed-review-comment marks, so deleting a task also cleans
        ~/.kato/processed_review_comments.json instead of leaving marks for a
        task that no longer exists. Called by the DELETE workspace endpoint;
        the autonomous done-task sweep already calls the same registry hook.
        """
        self._state_registry.forget_task(task_id)








        # Intentionally a no-op — see ``_mark_workspace_done_silent``.

    def _update_workspace_status_after_publish(
        self,
        task_id: str,
        publish_result: dict[str, object] | None,
    ) -> None:
        if self._workspace_manager is None or not publish_result:
            return
        status = publish_result.get(StatusFields.STATUS)
        if status == StatusFields.READY_FOR_REVIEW:
            target = WORKSPACE_STATUS_REVIEW
        elif status == StatusFields.PARTIAL_FAILURE:
            target = WORKSPACE_STATUS_ERRORED
        else:
            return
        try:
            self._workspace_manager.update_status(str(task_id), target)
        except Exception:
            self.logger.exception(
                'failed to update workspace status for task %s to %s',
                task_id, target,
            )









    def process_assigned_task(self, task: Task) -> dict[str, object] | None:
        # Repository reconciliation can clone a new repository, so check prerequisites first.
        waiting = self._task_preflight_service.skip_if_waiting_its_turn(task)
        if waiting is not None:
            return waiting

        # The ticket's ``kato:repo:`` tags are the durable statement of
        # which repos this task touches, and this is where kato SEES them
        # change. Fold any newly-tagged repo into the workspace metadata
        # first — for a live chat task the scan stops at the short-circuit
        # below, so without this the tag would never reach
        # ``.kato-meta.json`` and the repo would be edited but never
        # pushed. The task object is already in hand, so no extra
        # ticket-platform call; a task with no workspace is a no-op.
        self.repositories.reconcile_task_repositories(str(task.id), task=task)

        # Its agent is working on it right now, yet its ticket is in the queue
        # (this list): a run that failed moved it back to Open and the operator
        # typed "continue". The work is in progress — the ticket says so — and
        # nothing else starts on it: a run is already going.
        if self._task_moves().move_if_agent_working(task.id, self._session_manager):
            return skip_task_result(task.id, [])

        # No in-memory "already processed" short-circuit. The ticket system
        # (state + comments) is the single source of truth: successful tasks
        # have already been moved out of the scanned states, and skipped/
        # failed tasks carry comments that the gate and preflight read fresh
        # on every scan. Remove the comment, the task is re-evaluated.

        # `kato:triage:investigate` short-circuits the orchestration too,
        # but for a different reason: instead of registering an
        # interactive chat, kato spends one Claude turn classifying the
        # task and writes back a kato:triage:<level> outcome tag. No
        # implementation, no testing, no PR. Runs *before* wait-planning
        # so a triage task that also carries the wait-planning tag
        # still gets classified rather than opened as a chat tab.
        if self._triage_service is not None:
            triage_result = self._triage_service.handle_task(task)
            if triage_result is not None:
                return triage_result

        # `kato:wait-planning` short-circuits the orchestration: register the
        # planning tab so the human can chat with the agent in the UI, but
        # do *no* implementation, testing, or publishing work. The user
        # controls the conversation; remove the tag whenever they want
        # autonomous execution to take over.
        if self._wait_planning_service is not None:
            planning_only_result = self._wait_planning_service.handle_task(task)
            if planning_only_result is not None:
                return planning_only_result

        prepared_task = self._task_preflight_service.prepare_task_execution_context(
            task,
            task_failure_handler=self._task_failure_handler.handle_task_failure,
            repository_resolution_failure_handler=(
                self._task_failure_handler.handle_repository_resolution_failure
            ),
            repository_preparation_failure_handler=self._task_failure_handler.handle_task_failure,
            task_definition_failure_handler=(
                self._task_failure_handler.handle_task_definition_failure
            ),
            branch_preparation_failure_handler=self._task_failure_handler.handle_task_failure,
            branch_push_failure_handler=self._task_failure_handler.handle_started_task_failure,
            manual_chat_ready=self._initialize_task_chat,
        )
        if prepared_task is None or isinstance(prepared_task, dict):
            return prepared_task

        if not self._start_task_processing(task, prepared_task):
            return None
        execution = self._run_task_implementation(task, prepared_task)
        if execution is None:
            return None
        testing_succeeded, testing_result, execution = self._run_task_testing_validation(
            task,
            prepared_task,
            execution,
        )
        if not testing_succeeded:
            return testing_result
        if self._should_pause_for_push_approval(task) or self._is_plan_source(task.id):
            return self._pause_for_push_approval(task, prepared_task, execution)
        return self.publish.publish_execution(task, prepared_task, execution)

    def _initialize_task_chat(self, task: Task) -> None:
        start_on_chosen_agent(
            self._session_manager, task.id, chat_agent(), task_summary=task.summary,
        )

    def _plan_step_wait_reason(self, task: Task) -> str:
        """Why a task must not start yet ('' = it may)."""
        from kato_core_lib.data_layers.service.plan_queue.step_gate import plan_step_wait_reason
        dependencies = getattr(self, 'task_dependencies', None)
        if dependencies and (reason := dependencies.pickup_reason(task)):
            return reason
        return plan_step_wait_reason(getattr(self, '_plan_queue_service', None), task)

    @staticmethod
    def _should_pause_for_push_approval(task: Task) -> bool:
        """Must this finished task wait for the operator before publishing?

        Publishing is an operator action, so the default is yes. Autonomous
        push + PR happens only when ``KATO_AUTO_PUSH_ENABLED`` is explicitly
        on, and even then the per-task ``kato:wait-before-git-push`` tag still
        forces a pause — the tag is a stricter statement than the global
        switch and must not be overridden by it.
        """
        if not auto_push_enabled():
            return True
        # ``kato:auto-wait`` stops before Done whatever the switch says: the
        # push is the operator's (its review loop, when tagged, runs at the park).
        if is_auto_wait(getattr(task, 'id', '')):
            return True
        return AgentService._task_has_wait_before_push_tag(task)

    @staticmethod
    def _task_has_wait_before_push_tag(task: Task) -> bool:
        tags = getattr(task, 'tags', None) or []
        target = TaskTags.WAIT_BEFORE_GIT_PUSH.lower()
        for tag in tags:
            if str(tag or '').strip().lower() == target:
                return True
        return False

    def _pause_for_push_approval(
        self,
        task: Task,
        prepared_task: PreparedTaskContext,
        execution: dict,
    ) -> dict[str, object]:
        """Stash the post-test execution context and post a "waiting" comment.

        The actual push happens via :meth:`approve_push` (called from the
        planning UI's "Approve push" button). We do NOT post the
        ``Kato completed task`` blocking-comment prefix here — that one
        signals success and would prevent re-processing. Instead we use
        a one-off informational comment that does not interfere with the
        existing comment-driven blocker mechanism.
        """
        task_id = str(task.id)
        with self._pending_publish_lock:
            self._pending_publish[task_id] = (task, prepared_task, execution)
        parked = {
            StatusFields.STATUS: 'awaiting_push_approval',
            'task_id': task_id,
        }
        if self._autopilot.requires_manual_done(task_id):
            return parked
        # Name the reason that actually applies. The tag used to be the only
        # way to get here, so the comment hard-coded it; now the default is a
        # pause and most parked tasks carry no tag at all.
        if self._task_has_wait_before_push_tag(task):
            reason = f'`{TaskTags.WAIT_BEFORE_GIT_PUSH}` is set'
            remedy = (
                'click "Approve push" in the planning UI, or remove the '
                f'`{TaskTags.WAIT_BEFORE_GIT_PUSH}` tag and re-trigger the '
                'task'
            )
        else:
            reason = AUTO_PUSH_DISABLED_REASON
            remedy = (
                'click "Approve push" in the planning UI, or set '
                f'`{AUTO_PUSH_ENABLED_KEY}` to publish without asking'
            )
        try:
            self._task_service.add_comment(
                task_id,
                'Kato has finished implementation and testing for this task. '
                f'Push and PR creation are paused because {reason}. '
                f'To proceed, {remedy}. '
                'Kato — not the agent — performs the push.',
            )
        except Exception:
            self.logger.exception(
                'failed to post wait-before-push comment for task %s', task_id,
            )
        if self._workspace_manager is not None:
            try:
                self._workspace_manager.update_status(
                    task_id, WORKSPACE_STATUS_REVIEW,
                )
            except Exception:
                self.logger.exception(
                    'failed to update workspace status for task %s', task_id,
                )
        self.logger.info(
            'task %s implementation complete; awaiting push approval', task_id,
        )
        autopilot = self._autopilot.task_parked(task)
        if autopilot is not None:
            parked['autopilot'] = autopilot
        return parked

    def _start_review_loop(self, task_id: str, rounds: int) -> None:
        """Hand the initial review to the webserver, leaving a refused start parked."""
        if self.parked_task_listener is None:
            self.logger.warning(
                'task %s asked for a review loop but no webserver is running', task_id,
            )
            return
        try:
            self.parked_task_listener(task_id, rounds)
        except Exception:
            self.logger.exception('could not start the review loop for task %s', task_id)

    def _task_was_reviewed(self, task_id: str) -> bool:
        """Any recorded loop counts, including manual starts and empty diffs."""
        return self._review_loop_service.state(task_id) is not None

    def _review_loop_rounds(self, task: Task) -> int:
        """The rounds the task's ``kato:review-loop`` tags ask for; 0 means no loop.

        Two tags on one ticket take the larger, so the answer does not depend on
        the order the tracker lists them in. ONLY the tag starts a loop: a task
        on ``kato:auto-wait`` or ``kato:autopilot`` without one gets none. Auto-wait
        used to default to the full rounds, and an untagged Auto task ran five
        review rounds nobody asked for (2026-11-30) — a loop spends tokens, so it
        is asked for per ticket, never implied by another tag.
        """
        rounds = 0
        for tag in getattr(task, 'tags', None) or []:
            if not is_review_loop_tag(tag):
                continue
            tag_rounds = review_rounds_from_tag(tag)
            if not tag_rounds:
                self.logger.warning(
                    'ignoring malformed tag %r on task %s', tag, task.id,
                )
            rounds = max(rounds, tag_rounds)
        return rounds


    # ----- diff-tab comments (kato-local + remote-synced) -----










    # Continuation / acknowledgement prompts carry no generalizable lesson.
    # Mining them just fires a throwaway ``claude -p`` per low-signal message
    # — the WorkingIndicator "continue" button, the Resume "please continue
    # from where you left off", "ok", "yes", etc. — which spammed the
    # operator's Claude session history. Skip them so candidate extraction
    # only runs on prompts that could actually encode a rule. Normalized
    # (lowercased, whitespace-collapsed, trailing punctuation stripped).































































    # ----- on-demand push / PR (planning UI buttons) -----



    def list_all_assigned_tasks(self) -> list[dict[str, str]]:
        """Return ``{id, summary, state, description}`` for every task assigned.

        Drives the planning UI's "+ Add task" picker. Spans the full
        ticket lifecycle (open / in progress / in review / done) so
        the operator can drop any of their tickets into kato — even
        completed ones for retrospective review or to re-run an
        agent against the existing branch.
        """
        try:
            tasks = self._task_service.list_all_assigned_tasks()
        except Exception:
            self.logger.exception('failed to list all assigned tasks')
            return []
        out: list[dict[str, str]] = []
        for task in tasks or []:
            out.append({
                'id': str(getattr(task, 'id', '') or ''),
                'summary': str(getattr(task, 'summary', '') or ''),
                'state': str(getattr(task, 'state', '') or ''),
                'description': str(getattr(task, 'description', '') or '')[:500],
            })
        return out

    def adopt_task(self, task_id: str) -> dict[str, object]:
        """Provision a workspace + clones for a task the operator picked.

        Drives the "+ Add task" flow on the left panel. Mirrors the
        autonomous initial-task path's first steps (resolve repos →
        workspace clones) so an operator-picked
        task has the same on-disk shape as one kato discovered via
        the queue scan. Skips the agent spawn — the operator will
        type into the chat tab when they're ready.

        Idempotent on already-adopted: if the workspace already
        exists, ``provision_task_workspace_clones`` reuses the
        existing clones (the create call is a no-op for an existing
        record), so re-clicking a task in the picker doesn't blow
        anything away.
        """
        normalized = str(task_id or '').strip()
        if not normalized:
            return {'adopted': False, 'error': 'empty task id'}
        # Re-adopting a forgotten task re-engages it: clear the persistent
        # "forgotten" mark so the review-comment scan polls its PR again.
        from kato_core_lib.helpers.forgotten_tasks_store import unforget
        unforget(normalized)
        if self._workspace_manager is None:
            return {
                'adopted': False, 'task_id': normalized,
                'error': 'workspace manager not wired',
            }
        # Find the live Task — needed for tags/description-driven
        # repo resolution.
        task_obj = find_assigned_or_review_task(self._task_service, normalized)
        if task_obj is None:
            return {
                'adopted': False, 'task_id': normalized,
                'error': (
                    f'task {normalized!r} is not assigned to this kato '
                    f'(or the ticket platform refused the lookup)'
                ),
            }
        # Resolve all task repos via the same path the autonomous
        # flow uses.
        try:
            repositories = self._repository_service.resolve_task_repositories(
                task_obj,
            )
        except Exception as exc:
            return {
                'adopted': False, 'task_id': normalized,
                'error': f'failed to resolve task repositories: {exc}',
            }
        # Provision clones via the same workspace_provisioner the
        # autonomous flow uses.
        from kato_core_lib.data_layers.service.workspace_provisioning_service import (
            provision_task_workspace_clones,
        )
        try:
            provisioned = provision_task_workspace_clones(
                self._workspace_manager,
                self._repository_service,
                task_obj,
                repositories,
            )
        except Exception as exc:
            self.logger.exception(
                'workspace provisioning failed for adopt_task %s', normalized,
            )
            return {
                'adopted': False, 'task_id': normalized,
                'error': f'workspace provisioning failed: {exc}',
            }
        self._initialize_task_chat(task_obj)
        cloned_ids = [
            str(getattr(r, 'id', '') or '') for r in (provisioned or [])
        ]
        return {
            'adopted': True,
            'task_id': normalized,
            'task_summary': str(getattr(task_obj, 'summary', '') or ''),
            'cloned_repositories': [rid for rid in cloned_ids if rid],
        }




















    def _task_moves(self) -> TaskMoves:
        # Built per use from the current state service — stateless, and tests
        # swap ``_task_state_service`` after construction.
        return TaskMoves(self._task_state_service, logger=self.logger)

    def _start_task_processing(self, task: Task, prepared_task: PreparedTaskContext) -> bool:
        try:
            self._task_moves().move(task.id, IN_PROGRESS, KATO_STARTED_IT)
        except Exception as exc:
            self._task_failure_handler.handle_task_failure(task, exc, prepared_task=prepared_task)
            return False
        self._task_publisher.comment_task_started(task, prepared_task.repositories)
        return True

    def _run_task_implementation(
        self,
        task: Task,
        prepared_task: PreparedTaskContext,
    ) -> dict[str, str | bool] | None:
        self._log_task_step(task.id, 'starting implementation')
        # ``kato:wait-planning`` is short-circuited earlier — by the time we
        # get here the task is one we *will* execute. Route through the
        # streaming runner when it's wired so the user can watch the work
        # (and intercept permission prompts) in the planning UI. Permission
        # modes are baked into the runner's defaults at construction time.
        runner = self._planning_session_runner
        try:
            if runner is not None:
                self._log_task_step(
                    task.id,
                    'streaming planning session (kato:wait-planning + bypass=false)',
                )
                execution = runner.implement_task(task, prepared_task=prepared_task) or {}
            else:
                execution = self._implementation_service.implement_task(
                    task,
                    prepared_task=prepared_task,
                ) or {}
        except SessionStoppedByUserError:
            # User clicked Stop — do NOT call handle_started_task_failure.
            # Moving the task back to "Open" would trigger an immediate
            # re-spawn; instead leave the task in its current state and
            # let the user decide (Resume button, manual ticket update, etc.).
            self.logger.info(
                'task %s: session stopped by user — skipping failure handler',
                task.id,
            )
            return None
        except Exception as exc:
            self.logger.exception('implementation request failed for task %s', task.id)
            self._task_failure_handler.handle_started_task_failure(
                task,
                exc,
                prepared_task=prepared_task,
            )
            return None
        if not implementation_succeeded(execution):
            self._task_failure_handler.handle_implementation_failure(
                task,
                execution,
                prepared_task=prepared_task,
            )
            return None
        self._log_task_step(
            task.id,
            'implementation completed successfully%s',
            session_suffix(execution),
        )
        return execution

    def _run_task_testing_validation(
        self,
        task: Task,
        prepared_task: PreparedTaskContext,
        execution: dict[str, str | bool],
    ) -> tuple[bool, dict | None, dict[str, str | bool]]:
        # Settings → Automation → "Run tests" (read fresh), or the older
        # OPENHANDS_SKIP_TESTING (read at boot; despite its name it always
        # applied to every backend).
        if self._skip_testing or not run_tests_enabled():
            execution = dict(execution)
            execution.pop(ImplementationFields.MESSAGE, None)
            self._log_task_step(task.id, 'testing validation skipped by configuration')
            return True, None, execution
        if not self._task_preflight_service.validate_task_branch_publishability(
            task,
            prepared_task,
            failure_handler=self._task_failure_handler.handle_started_task_failure,
        ):
            return False, None, execution
        self._log_task_step(task.id, 'task branches contain changes')
        testing = self._request_testing_validation(task, prepared_task)
        if testing is None:
            return False, None, execution
        if not testing_succeeded(testing):
            self._task_failure_handler.handle_testing_failure(
                task,
                testing,
                prepared_task=prepared_task,
            )
            return False, testing_failed_result(task.id), execution
        execution = apply_testing_message(execution, testing)
        self._log_task_step(task.id, 'testing validation passed')
        return True, None, execution

    def _request_testing_validation(
        self,
        task: Task,
        prepared_task: PreparedTaskContext,
    ) -> dict[str, str | bool] | None:
        self._log_task_step(task.id, 'starting testing validation')
        try:
            return self._testing_service.test_task(
                task,
                prepared_task=prepared_task,
            ) or {}
        except Exception as exc:
            self.logger.exception('testing request failed for task %s', task.id)
            self._task_failure_handler.handle_started_task_failure(
                task,
                exc,
                prepared_task=prepared_task,
            )
            return None
