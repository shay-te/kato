import os
import time
from functools import partial

from omegaconf import DictConfig

from core_lib.core_lib import CoreLib

from agent_backend_core_lib.agent_backend_core_lib import AgentBackendCoreLib
from agent_backend_core_lib.agent_backend_core_lib.client.agent_client_factory import resolve_platform
from utils_core_lib.utils_core_lib.text_utils import text_from_mapping
# ClaudeSessionManager is the only Claude-specific surface kato
# still touches directly — it owns the planning UI's chat-time
# streaming sessions, which has no equivalent in OpenHands and
# therefore intentionally lives outside ``AgentProvider``.
from agent_core_lib.agent_core_lib.data.agent_backend import AgentBackend
from claude_core_lib.claude_core_lib import ClaudeSessionManager
from kato_core_lib.data_layers.service.side_chats import SessionsWithSideChats
from kato_core_lib.data_layers.service.agent_session_router import (
    AgentSessionRouter,
)
from kato_core_lib.data_layers.data_access.task_data_access import TaskDataAccess
from kato_core_lib.data_layers.service.agent_service import AgentService
from kato_core_lib.data_layers.service.agent_state_registry import AgentStateRegistry
from kato_core_lib.helpers.processed_review_comments_store import (
    default_path as processed_review_comments_default_path,
)
from kato_core_lib.data_layers.service.implementation_service import (
    ImplementationService,
)
from kato_core_lib.data_layers.service.notification_service import NotificationService
from kato_core_lib.data_layers.service.repository_service import RepositoryService
from kato_core_lib.data_layers.service.task_failure_handler import TaskFailureHandler
from kato_core_lib.data_layers.service.planning_session_runner import (
    PlanningSessionRunner,
)
from kato_core_lib.data_layers.service.task_preflight_service import (
    TaskPreflightService,
)
from kato_core_lib.data_layers.service.review_comment_service import (
    ReviewCommentService,
)
from kato_core_lib.data_layers.service.task_publisher import TaskPublisher
from kato_core_lib.data_layers.service.local_task_routing import (
    LocalAwareTaskService,
    LocalAwareTaskStateService,
    NoTrackerClient,
)
from kato_core_lib.data_layers.service.testing_service import TestingService
from kato_core_lib.data_layers.service.parallel_task_runner import ParallelTaskRunner
from kato_core_lib.data_layers.service.triage_service import (
    TriageService,
    build_claude_triage_investigator,
)
from kato_core_lib.data_layers.service.wait_planning_service import WaitPlanningService
from kato_core_lib.data_layers.service.workspace_manager import WorkspaceManager
from kato_core_lib.data_layers.service.workspace_provisioning_service import (
    provision_task_workspace_clones,
)
from kato_core_lib.data_layers.service.workspace_recovery_service import (
    WorkspaceRecoveryService,
)
from kato_core_lib.data_layers.data_access.lessons_data_access import (
    LessonsDataAccess,
)
from kato_core_lib.data_layers.service.lessons_service import LessonsService
from kato_core_lib.helpers.lessons_path_utils import (
    SHARED_SKILLS_KEY,
    LEGACY_ARCHITECTURE_DOC_ENV,
    lesson_extraction_cwd,
    resolve_and_sync_lessons_path,
)
from claude_core_lib.claude_core_lib.helpers.file_editor_utils import make_file_editor
from claude_core_lib.claude_core_lib.helpers.one_shot_utils import make_one_shot
from kato_core_lib.helpers.runtime_identity_utils import runtime_source_fingerprint
from sandbox_core_lib.sandbox_core_lib.bypass_permissions_validator import (
    is_docker_mode_enabled,
    is_read_only_tools_enabled,
)
from kato_core_lib.validation.branch_publishability import (
    TaskBranchPublishabilityValidator,
)
from kato_core_lib.validation.branch_push import TaskBranchPushValidator
from kato_core_lib.validation.model_access import TaskModelAccessValidator
from kato_core_lib.validation.repository_connections import (
    RepositoryConnectionsValidator,
)
from kato_core_lib.validation.startup_dependency_validator import (
    StartupDependencyValidator,
)
from kato_core_lib.errors import AgentBackendChangedError
from kato_core_lib.helpers.kato_paths_utils import kato_home_path, kato_session_state_dir
from kato_core_lib.helpers.late_binding import later
from kato_core_lib.helpers.release_notes_settings_utils import release_notes_enabled
from kato_core_lib.data_layers.service.plan_queue.pull_request_probe import KatoPullRequestProbe
from kato_core_lib.data_layers.service.release_note_links import ReleaseNoteLinks
from kato_core_lib.data_layers.service.release_note_sources import ReleaseNoteSources
from kato_core_lib.data_layers.service.release_note_writer import ReleaseNoteWriter
from kato_core_lib.data_layers.service.publish_conventions_writer import (
    PublishConventionsWriter,
)
from kato_core_lib.data_layers.service.release_notes_done_watcher import ReleaseNotesDoneWatcher
from kato_core_lib.data_layers.service.release_notes_google_sync import ReleaseNotesGoogleSync
from kato_core_lib.data_layers.service.release_notes_service import ReleaseNotesService
from kato_core_lib.data_layers.service.done_announcements import DoneAnnouncements
from kato_core_lib.data_layers.service.shared_skills_publisher import SharedSkillsPublisher
from kato_core_lib.data_layers.service.slack_done_announcer import SlackDoneAnnouncer
from kato_core_lib.data_layers.service.task_commits import TaskCommits
from kato_core_lib.data_layers.service.task_containers import TaskContainers
from kato_core_lib.data_layers.service.plan_queue.done_nudge import PlanQueueDoneNudge
from kato_core_lib.data_layers.service.task_consultation import TaskConsultation
from local_task_core_lib.local_task_core_lib.store import LocalTaskStore
from kato_core_lib.helpers.logging_utils import configure_logger
from kato_core_lib.helpers.issue_platform_utils import is_no_tracker
from kato_core_lib.data_layers.service.connection_health import ConnectionHealth
from kato_core_lib.helpers.ticket_image_utils import download_ticket_images
from kato_core_lib.helpers.kato_config_utils import (
    resolved_agent_backend,
    skip_testing_enabled,
)
from task_core_lib.task_core_lib.platform import Platform
from task_core_lib.task_core_lib.task_core_lib import TaskCoreLib

logger = configure_logger('KatoCoreLib')

# A publish is synchronous (the Done button / the scan loop waits on it), so
# this one-shot gets a short, dedicated timeout — not the 120s default used
# by the backgrounded release-note improver, which nothing is waiting on.
_PUBLISH_CONVENTIONS_TIMEOUT_SECONDS = 45

ISSUE_PLATFORM_CONFIG_NAMES = {
    Platform.YOUTRACK: 'youtrack',
    Platform.JIRA: 'jira',
    Platform.GITHUB: 'github_issues',
    Platform.GITHUB_ISSUES: 'github_issues',
    Platform.GITLAB: 'gitlab_issues',
    Platform.GITLAB_ISSUES: 'gitlab_issues',
    Platform.BITBUCKET: 'bitbucket_issues',
    Platform.BITBUCKET_ISSUES: 'bitbucket_issues',
}


class _EmailCoreLibProxy:
    def __call__(self, *args, **kwargs):
        from email_core_lib.email_core_lib import EmailCoreLib as _EmailCoreLib

        return _EmailCoreLib(*args, **kwargs)


EmailCoreLib = _EmailCoreLibProxy()


def _export_agent_env_from_kato_config() -> None:
    """Mirror kato's ``KATO_*`` agent-facing config onto the generic ``AGENT_*``
    env names the agnostic agent libs read.

    All ``KATO_*`` variables live ONLY in kato_core_lib; the shared
    ``agent_core_lib`` (and the transports built on it) read product-agnostic
    ``AGENT_*`` names. This bridges the two so an operator keeps setting the
    documented ``KATO_*`` vars. Runs before any sub-service builds an agent
    prompt. ``setdefault`` so an explicitly-set ``AGENT_*`` value still wins.
    """
    ignored = os.environ.get('KATO_IGNORED_REPOSITORY_FOLDERS', '').strip()
    if ignored:
        os.environ.setdefault('AGENT_IGNORED_REPOSITORY_FOLDERS', ignored)
    # Read-dedupe (agent_core_lib/helpers/read_dedupe.py): blocks the agent
    # re-reading a file it already has in context. Off unless the operator
    # sets KATO_DEDUPE_READS. Its per-session state lives in kato's state dir.
    dedupe = os.environ.get('KATO_DEDUPE_READS', '').strip()
    if dedupe:
        os.environ.setdefault('AGENT_READ_DEDUPE_ENABLED', dedupe)
    from agent_core_lib.agent_core_lib.helpers.lessons_doc_utils import SHARED_SKILLS_DIRECTORY_ENV
    skills_directory = os.environ.get(SHARED_SKILLS_KEY, '').strip()
    if skills_directory:
        os.environ[SHARED_SKILLS_DIRECTORY_ENV] = skills_directory
    from kato_core_lib.helpers.kato_paths_utils import kato_home_path
    os.environ.setdefault(
        'AGENT_READ_DEDUPE_STATE_DIR',
        str(kato_home_path('read-dedupe', env_key='KATO_READ_DEDUPE_STATE_DIR')),
    )
    # Lessons gate (agent_core_lib/helpers/lessons_gate.py): the lessons file
    # is named in the prompt rather than pasted into it — inlining it pushed
    # the Windows spawn command line past its 32,767-char limit — so a
    # PreToolUse hook denies every other tool until the agent has read it.
    # Its own state dir, not read-dedupe's: that hook is opt-in, and a gate
    # that stopped recording because an unrelated feature was off would deny
    # every tool for the rest of the session.
    os.environ.setdefault(
        'AGENT_LESSONS_GATE_STATE_DIR',
        str(kato_home_path('lessons-gate', env_key='KATO_LESSONS_GATE_STATE_DIR')),
    )
    # The Claude, Grok and OpenCode transports read their model lists (and
    # OpenCode its session store) by running the CLI itself; name the binary the operator
    # configured, so a CLI outside PATH is found there too.
    for kato_key, agent_key in (
        ('KATO_CLAUDE_BINARY', 'CLAUDE_CLI_BINARY'),
        ('KATO_GROK_BINARY', 'GROK_CLI_BINARY'),
        ('KATO_OPENCODE_BINARY', 'OPENCODE_CLI_BINARY'),
    ):
        binary = os.environ.get(kato_key, '').strip()
        if binary:
            os.environ.setdefault(agent_key, binary)


def _export_agent_workspaces_root(workspace_manager) -> None:
    """Publish the REAL workspaces root under the generic ``AGENT_WORKSPACES_ROOT``.

    The agent libs read it to tell a task folder from an arbitrary checkout
    (``agent_prompt_utils.task_folder_for``). That is what pins the CLI's own
    memory directory inside ``<task>/memory`` instead of the per-user
    ``~/.claude/projects/...`` path the operator kept having to steer the agent
    away from by hand, on every new task.

    Taken from the BUILT workspace manager, not re-derived from
    ``KATO_WORKSPACES_ROOT``: the ``~/.kato/workspaces`` default is applied
    inside the manager and never written back to the environment, and
    settings.json can reach the environment after this process started. The
    manager's root is where clones actually go, so this value cannot disagree
    with it. ``setdefault`` like the rest of the bridge — an explicitly set
    ``AGENT_*`` value still wins.
    """
    from agent_core_lib.agent_core_lib.helpers.agent_prompt_utils import (
        WORKSPACES_ROOT_ENV,
    )
    root = str(getattr(workspace_manager, 'root', '') or '').strip()
    if root:
        os.environ.setdefault(WORKSPACES_ROOT_ENV, root)


# Budget for one run of the lessons document editor. Deliberately far above
# the shared interactive default: nothing waits on it, and a run searches the
# document and makes an edit per lesson, so it is minutes, not seconds.
# Measured: a full batch of 25 lessons filed into a 215 KB document took 708s
# (and left the document 4.5 KB smaller). Too small a budget and it times out
# on every run — which fails silently, in the background, and means the agent
# quietly stops learning.
_LESSONS_EDITOR_TIMEOUT_SECONDS = 1800

# Budget for one lesson EXTRACTION (one prompt in, one rule out). Measured: 12s
# on an idle API with Opus 5.5 [1m]. It still timed out at the shared 120s
# default (UNA-3416, 2026-11-13) — run beside the Done push, the PR, Slack and
# other agents, when the Claude CLI was retrying an overloaded / rate-limited
# API by itself. Nothing waits on it (``capture_task_lesson`` runs it on a
# background thread), so it gets room for those retries instead of losing the
# task's lesson to them.
_LESSON_EXTRACTION_TIMEOUT_SECONDS = 600

# How long the boot filing waits after a batch fails before trying again, and
# the most it backs off to. A failed batch used to end the filing for good:
# the rest of the backlog then sat until the next restart or the next
# promoted lesson. On the operator's machine that stranded six of ten
# batches for a day and a half after a run failed at 03:43 — most likely the
# laptop asleep or offline, which is exactly the failure that clears itself.
_LESSONS_FILING_RETRY_SECONDS = 300
_LESSONS_FILING_MAX_RETRY_SECONDS = 3600


class KatoCoreLib(CoreLib):
    def __init__(
        self,
        cfg: DictConfig,
        setup_mode: bool = False,
        defer_validation: bool = False,
    ) -> None:
        CoreLib.__init__(self)
        self.config = cfg
        _export_agent_env_from_kato_config()
        self.logger = configure_logger(cfg.core_lib.app.name)
        self._validate_runtime_source_fingerprint(cfg.kato)
        # Operator hooks must exist before sub-services are built so
        # the PlanningSessionRunner (and any other lifecycle caller)
        # can receive a real runner instead of None. The runner is
        # always installed — empty config produces a silent no-op.
        self.hooks_config, self.hook_runner = self._load_hooks(self.logger)
        # Built with the agent service; None in setup mode, where no task can
        # finish (the webserver's release-notes routes answer "not wired").
        self.release_notes_service = None
        self.release_notes_google_sync = None
        # SETUP MODE: kato is not configured (missing issue-platform creds).
        # Bring up ONLY the backend-agnostic managers the planning UI needs —
        # no ticket-driven service, no connection validation — so the webserver
        # runs and the operator can configure via the Settings drawer. The
        # full-boot path below is unchanged; this branch only runs for a case
        # that previously hard-crashed at startup.
        self.needs_config = setup_mode
        if setup_mode:
            self._build_setup_mode_managers(cfg.kato)
            self.service = None
            return
        self.service = self._build_agent_service(cfg.kato)
        # Wire the done-sentinel callback after both AgentService and
        # SessionManager exist. Every Claude session spawned from now on
        # (planning chats, autonomous turns, the boot-time resumes) carries
        # the callback automatically; when Claude prints the sentinel, kato
        # runs the publish flow. The sentinel string is kato's — the
        # transport lib takes it as a parameter so it stays product-agnostic.
        if self.session_manager is not None:
            from kato_core_lib.data_layers.data.sentinels import (
                KATO_TASK_DONE_SENTINEL,
            )
            self.session_manager.set_done_callback(
                self.service.finish_from_done_marker,
                KATO_TASK_DONE_SENTINEL,
            )
        # ``defer_validation``: build the service but SKIP the network
        # connection checks here so the caller can serve the planning UI
        # first and validate in the background (the UI-first boot in
        # ``main``). When False (the CLI / embedded default) validation runs
        # inline exactly as before, so a bad config still fails the boot
        # loudly and synchronously.
        if not defer_validation:
            self.service.validate_connections()

    def _build_setup_mode_managers(self, open_cfg: DictConfig) -> None:
        """Setup-boot manager build, tolerant of a broken agent-backend value.

        An unsupported ``KATO_AGENT_BACKEND`` (a typo the operator needs the
        setup UI to FIX) must not crash the setup boot — without managers the
        planning webserver refuses to start and the operator is left with a
        traceback instead of the wizard. Fall back to the default backend for
        the UI-only managers; the mismatch guard in ``_build_core_managers``
        turns a later backend switch into a clear restart message anyway.
        """
        try:
            self._build_core_managers(open_cfg)
            return
        except Exception:
            self.logger.exception(
                'could not build the planning-UI managers from the saved '
                'config — retrying with the default agent backend so the '
                'setup UI can start',
            )
        original = os.environ.get('KATO_AGENT_BACKEND')
        os.environ['KATO_AGENT_BACKEND'] = 'openhands'
        try:
            self._build_core_managers(open_cfg)
        finally:
            if original is None:
                os.environ.pop('KATO_AGENT_BACKEND', None)
            else:
                os.environ['KATO_AGENT_BACKEND'] = original

    def complete_setup(self) -> None:
        """SETUP MODE → RUNNING without a restart.

        Called by ``main``'s setup-mode wait loop once the operator has
        completed configuration in the UI (the layered config passes
        ``collect_config_errors`` and the new values are loaded into the
        process env). Builds the ticket-driven agent service that
        ``__init__`` skipped, runs connection validation, and only THEN
        wires the done-sentinel callback and commits — a failed attempt
        must leave no live wiring behind (a dead service on the manager's
        done callback would swallow real completions later).

        The managers built at setup boot are REUSED (see the guard in
        ``_build_core_managers``); config values are re-read live because
        hydra's ``${oc.env:...}`` interpolations resolve on access.

        Raises on failure (e.g. bad credentials fail connection
        validation) and leaves the instance in setup mode — ``service``
        stays ``None`` and ``needs_config`` stays ``True`` — so the wait
        loop can surface the error and retry after the next settings save.
        """
        if self.service is not None:
            return
        _export_agent_env_from_kato_config()
        service = self._build_agent_service(self.config.kato)
        service.validate_connections()
        if self.session_manager is not None:
            from kato_core_lib.data_layers.data.sentinels import (
                KATO_TASK_DONE_SENTINEL,
            )
            self.session_manager.set_done_callback(
                service.finish_from_done_marker,
                KATO_TASK_DONE_SENTINEL,
            )
        self.service = service
        self.needs_config = False

    @staticmethod
    def _load_hooks(logger):
        """Load ``~/.kato/hooks.json`` and build a HookRunner.

        Refuses startup on schema errors so config bugs surface at
        boot, not on the first hook fire. No file → empty config →
        no-op runner that returns ``[]`` for every fire().
        """
        from kato_core_lib.hooks.config import HookConfigError, load_hooks_config
        from kato_core_lib.hooks.runner import HookRunner
        try:
            config = load_hooks_config()
        except HookConfigError as exc:
            logger.error('hooks config rejected: %s', exc)
            raise
        runner = HookRunner(config, logger=logger)
        if not config.is_empty():
            points = sorted(p.value for p, hs in config.hooks_by_point.items() if hs)
            logger.info(
                'kato hooks loaded: %d point(s) configured (%s)',
                len(points), ', '.join(points),
            )
        return config, runner

    def _build_core_managers(self, open_cfg: DictConfig):
        """Build the backend-agnostic managers the planning UI needs — session,
        workspace, lessons, parallel runner, planning-session runner. These
        need NO issue-platform credentials, so they come up even when kato is
        unconfigured. That is exactly what lets the setup UI boot without the
        ticket-driven services (see ``__init__``'s ``setup_mode``). Returns
        ``(agent_backend, docker_mode_on)`` for the full-service caller to reuse.
        """
        agent_backend = resolved_agent_backend(open_cfg)
        # Read once at boot; threaded through every Claude spawn so the
        # sandbox-wrap decision is uniform across one-shot + streaming paths.
        docker_mode_on = is_docker_mode_enabled()
        if (
            getattr(self, 'session_manager', None) is not None
            or getattr(self, 'workspace_manager', None) is not None
        ):
            # Already built — this is ``complete_setup()`` finishing a
            # setup-mode boot. REUSE the managers: the planning webserver
            # captured these exact references at ``create_app`` time, so
            # rebuilding here would split the orchestrator and the UI onto
            # different manager instances (browser tabs would stop seeing
            # the sessions the orchestrator creates).
            #
            # ...UNLESS the agent backend changed since they were built
            # (e.g. openhands → claude picked in Settings during setup):
            # the managers are backend-shaped (a claude backend NEEDS a
            # session manager the openhands boot didn't build), and the
            # webserver's captured references can't be swapped live.
            # Refuse loudly instead of silently running mis-wired.
            built_for = getattr(self, '_managers_agent_backend', None)
            if built_for != agent_backend:
                raise AgentBackendChangedError(
                    f'agent backend changed ({built_for} → {agent_backend}) '
                    'after the setup-mode boot — kato restarts itself to '
                    'apply the new backend',
                )
            return agent_backend, docker_mode_on
        # kato owns where session metadata lives; the transport libs take it
        # as a parameter (so no lib reads a KATO_ env or a ~/.kato default).
        self.session_manager = self._build_session_manager(
            open_cfg, agent_backend,
        )
        # Per-task workspace folders (one clone-set per ticket id) are
        # backend-agnostic — both Claude and OpenHands use them for isolation.
        self.workspace_manager = WorkspaceManager.from_config(
            open_cfg, agent_backend,
        )
        # Before anything can spawn an agent: every session's memory setting
        # and scope prompt resolve the task folder against this root.
        _export_agent_workspaces_root(self.workspace_manager)
        # Lessons subsystem: per-task capture + AI filing into the document. Claude clients
        # re-read ``lessons_path`` per spawn so fresh lessons apply next turn.
        self.lessons_service = self._build_lessons_service(open_cfg)
        if self.session_manager is not None and self.workspace_manager is not None:
            self.session_manager.attach_workspace_manager(self.workspace_manager)
        # Worker pool sized to KATO_MAX_PARALLEL_TASKS (max=1 == the old
        # synchronous submit-then-block, so single-task setups pay nothing).
        self.parallel_task_runner = ParallelTaskRunner(
            max_workers=self.workspace_manager.max_parallel_tasks,
        )
        chat_backend = (
            self.session_manager.default_backend if self.session_manager is not None else agent_backend
        )
        self.planning_session_runner = PlanningSessionRunner.from_config(
            open_cfg, chat_backend, self.session_manager,
            docker_mode_on=docker_mode_on,
            hook_runner=self.hook_runner,
        )
        # Remember which backend shaped these managers so the setup-mode
        # reuse guard above can detect a mid-setup backend switch.
        self._managers_agent_backend = agent_backend
        self.logger.info('using agent backend: %s', agent_backend)
        return agent_backend, docker_mode_on

    def _build_session_manager(self, open_cfg, agent_backend: str):
        """One session-manager face over every backend that has chats.

        A Bedrock chat can also run beside an OpenHands ticket backend.
        OpenHands itself has no interactive session manager.

        The Claude manager owns RECORD bookkeeping for every backend — the
        records are backend-agnostic and share one state directory, so a
        second record owner would fragment the chat list the UI shows as one.
        Each per-turn manager (Codex, Grok, OpenCode) owns only its live
        sessions and publishes the records it writes back into that one view.
        """
        from agent_backend_core_lib.agent_backend_core_lib.client.session_manager_factory import (
            PER_TURN_CHAT_PLATFORMS,
            has_chat,
            session_manager_class,
        )
        state_dir = kato_session_state_dir()
        backend = AgentBackend.parse(agent_backend)
        chat_only = backend is not None and not has_chat(backend.value)
        if backend is None:
            return None
        if chat_only:
            bedrock_cfg = getattr(open_cfg, AgentBackend.BEDROCK.value, None)
            if not getattr(bedrock_cfg, 'enabled', False):
                return None
            backend = AgentBackend.BEDROCK
        record_owner = ClaudeSessionManager(state_dir=state_dir)
        managers = {} if chat_only else {AgentBackend.CLAUDE.value: record_owner}
        for platform in PER_TURN_CHAT_PLATFORMS:
            name = platform.value
            if chat_only and name != backend.value:
                continue
            # Each per-turn chat is opt-in. Its config block always resolves
            # (it has defaults), so presence cannot be the signal — the
            # operator has to say yes, or be running it as their agent backend.
            chat_cfg = getattr(open_cfg, name, None)
            chat_on = bool(getattr(chat_cfg, 'enabled', False)) or backend.value == name
            if chat_cfg is not None and chat_on:
                from kato_core_lib.helpers.agent_git_access_utils import agent_git_access
                managers[name] = session_manager_class(platform)(
                    state_dir=state_dir,
                    record_sink=record_owner.save_record,
                    # The read side, so a spawn can see an id the operator
                    # adopted and can update the task's existing record
                    # instead of overwriting it.
                    record_source=record_owner.get_record,
                    # Strict git (Settings → Strict git) is global: each turn
                    # asks it fresh, the same setting Claude's spawns read.
                    git_access_source=agent_git_access,
                )
            elif backend.value == name:
                # Configured for this CLI with no config block: nothing can spawn.
                self.logger.warning(
                    'agent backend is %s but no %s config block exists; '
                    'chats are unavailable', name, name,
                )
                return None
        router = AgentSessionRouter(
            managers=managers,
            record_manager=record_owner,
            default_backend=backend.value,
        )
        if chat_only:
            return router
        return SessionsWithSideChats(
            router, ClaudeSessionManager(state_dir=f'{state_dir}-side-chats'),
        )

    def _build_agent_service(self, open_cfg: DictConfig) -> AgentService:
        retry_cfg = open_cfg.retry
        agent_backend, docker_mode_on = self._build_core_managers(open_cfg)
        # ``KATO_CLAUDE_ALLOWED_READ_ONLY_TOOLS`` pre-approves the read-only Bash
        # allowlist (grep/cat/ls/…) — the startup gate already refused it when
        # docker is off, so an enabled flag here implies docker is on.
        read_only_tools_on = is_read_only_tools_enabled()
        ticket_client, ticket_cfg = self._build_ticket_client(open_cfg, retry_cfg.max_retries)
        implementation_service = ImplementationService(
            self._build_agent_client(
                open_cfg,
                retry_cfg.max_retries,
                docker_mode_on=docker_mode_on,
                read_only_tools_on=read_only_tools_on,
            )
        )
        testing_service = TestingService(
            self._build_agent_client(
                open_cfg,
                retry_cfg.max_retries,
                testing=True,
                docker_mode_on=docker_mode_on,
                read_only_tools_on=read_only_tools_on,
            )
        )
        task_data_access = TaskDataAccess(ticket_cfg, ticket_client)
        # Tasks created in kato's own UI ("New task", no tracker) live beside
        # the tracker's: both services route LOCAL-* ids to this store and
        # list local tasks with the tracker's (local_task_routing).
        local_tasks = LocalTaskStore(
            kato_home_path('local_tasks.json', env_key='KATO_LOCAL_TASKS_PATH'),
        )
        task_service = LocalAwareTaskService(ticket_cfg, task_data_access, local_tasks)
        task_state_service = LocalAwareTaskStateService(
            ticket_cfg, task_data_access, local_tasks,
            # Every route to done announces itself here — the release notes.
            done_observer=later(self, 'done_announcements'),
        )
        if self.planning_session_runner is not None:
            # A fresh chat's first turn names the ticket's screenshots too.
            # Attached here because the runner is built before the task
            # service exists (``_build_core_managers``).
            self.planning_session_runner.attach_ticket_images(
                lambda task_id, task_folder: download_ticket_images(
                    task_service, task_id, task_folder, self.logger,
                ),
            )
        repository_service = RepositoryService(open_cfg, retry_cfg.max_retries)
        # Repo tags the operator adds from kato live in the workspace metadata,
        # not on the tracker; resolution reads them from there. Looked up per
        # call so a replaced workspace manager is the one consulted.
        repository_service.attach_kato_task_tags(
            lambda task_id: self._kato_tags_for_task(task_id),
        )
        # A plan's sub-task merges into the branch of the task it was split
        # from; the agent service (built later) knows which task that is.
        repository_service.attach_plan_merge_target(
            lambda task_id: self._plan_merge_branch(task_id),
        )
        self.release_notes_service = self._build_release_notes_service(
            open_cfg, task_service, repository_service,
        )
        # A task reaching Done is told to each of these, on its own.
        self.slack_done_announcer = self._build_slack_done_announcer(task_service, repository_service)
        # The containers the task's agent started: stopped once it is done.
        self.task_containers = TaskContainers(workspace_manager=later(self, 'workspace_manager'))
        # A plan's sub-task reaching Done moves its board card at once.
        self.plan_queue_done_nudge = PlanQueueDoneNudge(agent_service=later(self, 'service'))
        self.shared_skills_publisher = SharedSkillsPublisher()
        notification_service = self._build_notification_service(open_cfg)
        # Persist processed-review-comment marks to ~/.kato so a restart does
        # not re-work every still-open PR comment (they're left unresolved for
        # the reviewer by design). Tests build the registry without a path
        # (in-memory only), so they never touch real ~/.kato state.
        state_registry = AgentStateRegistry(
            processed_review_comments_path=processed_review_comments_default_path(),
        )
        repository_connections_validator = RepositoryConnectionsValidator(repository_service)
        startup_validator = StartupDependencyValidator(
            repository_connections_validator,
            task_service,
            implementation_service,
            testing_service,
            skip_testing_enabled(open_cfg.openhands),
            agent_backend=agent_backend,
        )
        task_model_access_validator = TaskModelAccessValidator(
            implementation_service,
        )
        task_branch_push_validator = TaskBranchPushValidator(repository_service)
        task_branch_publishability_validator = TaskBranchPublishabilityValidator(
            repository_service
        )
        # Bind the workspace provisioner here so the preflight service
        # stays free of WorkspaceManager coupling. The lambda closes over
        # the manager + repository service; calling it on a task returns
        # repos with rewritten ``local_path`` pointing at the per-task
        # workspace clones.
        workspace_provisioner = (
            (lambda task, repos: provision_task_workspace_clones(
                self.workspace_manager, repository_service, task, repos,
            ))
            if self.workspace_manager is not None
            else None
        )
        # Pre-execution security scanner. Reads its config from the
        # ``security_scanner`` block; falls back to defaults when the
        # block is missing so existing operator deployments keep
        # working without yaml edits.
        security_scanner_service = self._build_security_scanner_service(open_cfg)
        task_preflight_service = TaskPreflightService(
            task_model_access_validator=task_model_access_validator,
            task_service=task_service,
            repository_service=repository_service,
            task_branch_push_validator=task_branch_push_validator,
            task_branch_publishability_validator=task_branch_publishability_validator,
            workspace_provisioner=workspace_provisioner,
            security_scanner_service=security_scanner_service,
        )
        task_failure_handler = TaskFailureHandler(
            task_service=task_service,
            task_state_service=task_state_service,
            repository_service=repository_service,
            notification_service=notification_service,
        )
        # Reshapes kato's own commit message / PR title / PR description to
        # follow a repository's CLAUDE.md/AGENTS.md, when the operator turns
        # that on — shared by every place that writes one (see
        # publish_conventions_writer.py).
        self.publish_conventions_writer = self._build_publish_conventions_writer(open_cfg)
        task_publisher = TaskPublisher(
            task_service=task_service,
            task_state_service=task_state_service,
            repository_service=repository_service,
            notification_service=notification_service,
            state_registry=state_registry,
            failure_handler=task_failure_handler,
            publish_max_retries=TaskPublisher.max_retries_from_config(open_cfg),
            publish_conventions_writer=self.publish_conventions_writer,
        )
        # What kato could not reach on its last try (the ticket system, each git
        # host) — the scan and the review scan report, the screen shows it.
        self.connection_health = ConnectionHealth(tracker_label=str(open_cfg.issue_platform or 'youtrack'))
        task_runner = (
            self.planning_session_runner if AgentBackend.parse(agent_backend) != AgentBackend.OPENHANDS
            else None
        )
        review_comment_service = ReviewCommentService(
            connection_health=self.connection_health,
            task_service=task_service,
            implementation_service=implementation_service,
            repository_service=repository_service,
            state_registry=state_registry,
            planning_session_runner=task_runner,
            # Always stream review-fixes through the planning UI when the
            # streaming runner is wired (Claude backend). The user's tag
            # decides what gets executed, not bypass mode.
            use_streaming_for_review_fixes=task_runner is not None,
            # Per-task workspace clones isolate parallel review-fix
            # workers from each other's git state on the shared repo.
            workspace_manager=self.workspace_manager,
            publish_conventions_writer=self.publish_conventions_writer,
        )
        # Stash recovery so main.py can invoke it once after startup
        # validation — adopting orphan workspace folders is opt-in, runs
        # exactly once per process, and never blocks the scan loop.
        self.workspace_recovery_service = (
            WorkspaceRecoveryService(
                workspace_manager=self.workspace_manager,
                task_service=task_service,
                repository_service=repository_service,
            )
            if self.workspace_manager is not None
            else None
        )
        service = AgentService(
            task_consultation=TaskConsultation(
                config=open_cfg, workspace_manager=self.workspace_manager,
                docker_mode_on=docker_mode_on,
            ),
            task_service=task_service,
            task_state_service=task_state_service,
            implementation_service=implementation_service,
            testing_service=testing_service,
            repository_service=repository_service,
            notification_service=notification_service,
            state_registry=state_registry,
            review_comment_service=review_comment_service,
            task_failure_handler=task_failure_handler,
            task_publisher=task_publisher,
            shared_skills_publisher=self.shared_skills_publisher,
            publish_conventions_writer=self.publish_conventions_writer,
            repository_connections_validator=repository_connections_validator,
            startup_validator=startup_validator,
            task_preflight_service=task_preflight_service,
            skip_testing=skip_testing_enabled(open_cfg.openhands),
            planning_session_runner=task_runner,
            session_manager=self.session_manager,
            workspace_manager=self.workspace_manager,
            parallel_task_runner=self.parallel_task_runner,
            wait_planning_service=WaitPlanningService(
                session_manager=self.session_manager,
                repository_service=repository_service,
                task_state_service=task_state_service,
                task_service=task_service,
                workspace_manager=self.workspace_manager,
                planning_session_runner=self.planning_session_runner,
                track_planning_holds=True,
            ),
            triage_service=TriageService(
                task_service=task_service,
                # Hand the investigator only when we have a Claude
                # backend that can answer free-form prompts. For
                # OpenHands or no-backend setups, TriageService still
                # lives — it just posts an "unavailable" comment when
                # a triage tag arrives, instead of silently ignoring it.
                triage_investigator=build_claude_triage_investigator(
                    implementation_service,
                ),
            ),
            review_workspace_ttl_seconds=float(
                getattr(open_cfg, 'review_workspace_ttl_seconds', 3600)
            ),
            lessons_service=self.lessons_service,
            release_notes_watcher=self._build_release_notes_watcher(
                task_service, task_state_service, local_tasks,
            ),
        )
        self.done_announcements = DoneAnnouncements([
            later(self, 'release_notes_service'),
            later(self, 'task_containers'), later(self, 'plan_queue_done_nudge'),
            service.publish,
        ], slack=later(self, 'slack_done_announcer'))
        # The Done button (push, PR, In Review) posts the task to Slack too,
        # and its toast says so.
        service.publish.announce_finished = self.slack_done_announcer.announce
        service.connection_health = self.connection_health
        return service


    def _build_security_scanner_service(self, open_cfg):
        """Construct the ``SecurityScannerService`` from operator config.

        Falls through to ``default_config()`` when no ``security_scanner``
        block is set — keeps deployments that haven't yet adopted the
        new yaml block working with sane defaults (all runners on,
        block on critical/high). When the block sets ``enabled: false``,
        we still construct a service (so the wiring stays uniform) but
        with no runners — calls to ``scan_workspace`` short-circuit.
        """
        from security_scanner_core_lib.security_scanner_core_lib.security_finding import Severity
        from security_scanner_core_lib.security_scanner_core_lib.security_scanner_service import (
            RunnerConfig,
            SecurityScannerConfig,
            SecurityScannerService,
            default_config,
        )

        scanner_cfg = getattr(open_cfg, 'security_scanner', None)
        if scanner_cfg is None:
            # Operator hasn't opted in; default-on with the standard
            # block-on-critical/high threshold matches the security
            # posture documented in BYPASS_PROTECTIONS.md.
            return SecurityScannerService(default_config())
        enabled = bool(getattr(scanner_cfg, 'enabled', True))
        block_severities_raw = getattr(scanner_cfg, 'block_on_severity', None)
        if block_severities_raw is None:
            # Defensive fallback matches the YAML default. Critical-only
            # so the scanner doesn't refuse a task on routine
            # transitive-dep CVE noise. Operators tighten via YAML
            # when their codebase is clean enough that HIGH+ should
            # never appear.
            block_on_severity = (Severity.CRITICAL,)
        else:
            block_on_severity = tuple(
                Severity.from_string(str(s)) for s in block_severities_raw
            )
        # Honour per-runner enable flags. We rebuild the runner list
        # off the default set, dropping anything turned off.
        runner_toggles = getattr(scanner_cfg, 'runners', None)
        toggles = {}
        if runner_toggles is not None:
            for name in (
                'env_file', 'detect_secrets', 'bandit', 'safety', 'npm_audit',
            ):
                toggles[name.replace('_', '-')] = bool(
                    getattr(runner_toggles, name, True),
                )
        timeouts = getattr(scanner_cfg, 'timeouts', None)
        timeout_overrides = {}
        if timeouts is not None:
            for kato_name, runner_name in (
                ('secrets', 'detect-secrets'),
                ('dependencies', 'safety'),
                ('code_patterns', 'bandit'),
            ):
                value = getattr(timeouts, kato_name, None)
                if value is not None:
                    timeout_overrides[runner_name] = int(value)
            # ``dependencies`` covers both safety + npm-audit.
            if 'safety' in timeout_overrides:
                timeout_overrides.setdefault(
                    'npm-audit', timeout_overrides['safety'],
                )
        runners = []
        for runner in default_config().runners:
            if not toggles.get(runner.name, True):
                continue
            runners.append(RunnerConfig(
                name=runner.name,
                fn=runner.fn,
                timeout_seconds=timeout_overrides.get(
                    runner.name, runner.timeout_seconds,
                ),
                enabled=True,
            ))
        config = SecurityScannerConfig(
            enabled=enabled,
            block_on_severity=block_on_severity,
            runners=runners,
        )
        return SecurityScannerService(config)

    @staticmethod
    @staticmethod
    def _build_ticket_client(open_cfg: DictConfig, max_retries: int) -> tuple[object, DictConfig]:
        """The tracker client and its config block.

        An install with no tracker (``KATO_ISSUE_PLATFORM=local``) gets the
        empty one its local tasks sit on — nothing to poll, no keys to ask for.
        """
        if is_no_tracker(open_cfg.issue_platform):
            return NoTrackerClient(), open_cfg.local_tasks
        issue_platform, ticket_cfg = KatoCoreLib._resolve_ticket_platform_config(open_cfg)
        return TaskCoreLib(issue_platform, ticket_cfg, max_retries).issue, ticket_cfg

    @staticmethod
    def _resolve_ticket_platform_config(
        open_cfg: DictConfig,
    ) -> tuple[Platform, DictConfig]:
        raw = str(open_cfg.issue_platform or 'youtrack').strip().lower()
        platform = Platform(raw)
        config_name = ISSUE_PLATFORM_CONFIG_NAMES.get(platform)
        ticket_cfg = getattr(open_cfg, config_name, None) if config_name else None
        if ticket_cfg is None:
            raise ValueError(f'missing issue platform config for: {platform.value}')
        return platform, ticket_cfg

    def _plan_merge_branch(self, task_id: str) -> str:
        """The branch a plan sub-task merges into ('' before the agent service exists)."""
        merge_target = getattr(getattr(self, 'service', None), 'plan_merge_target', None)
        return merge_target.branch_for(task_id) if merge_target is not None else ''

    def _kato_tags_for_task(self, task_id: str) -> list[str]:
        """The tags kato recorded on a task itself (none without a workspace)."""
        workspace = (
            self.workspace_manager.get(task_id)
            if self.workspace_manager is not None else None
        )
        return list(getattr(workspace, 'tags', None) or [])

    def _build_notification_service(self, open_cfg: DictConfig) -> NotificationService:
        return NotificationService(
            app_name=self.config.core_lib.app.name,
            email_core_lib=EmailCoreLib(self.config),
            failure_email_cfg=open_cfg.failure_email,
            completion_email_cfg=open_cfg.completion_email,
        )

    def _build_lessons_service(self, open_cfg: DictConfig) -> LessonsService:
        """Construct ``LessonsService`` and bring the lessons document up to date.

        Resolves the lessons file path: explicit ``KATO_LESSONS_PATH``
        wins, else defaults under ``KATO_WORKSPACES_ROOT``. The state-dir
        for per-task pending files is the parent of that file.
        ``KATO_CLAUDE_BINARY`` and ``KATO_CLAUDE_MODEL`` thread into
        the one-shot LLM helper so extraction reuses the
        operator-configured Claude install.
        """
        claude_cfg = getattr(open_cfg, 'claude', None)
        # Resolve the lessons path ONCE and sync it back into the config, so the
        # agent client (which reads ``claude.lessons_path`` via the factory at
        # spawn time) injects the SAME file LessonsService writes. Previously the
        # writer and reader diverged when an unset ``KATO_LESSONS_PATH`` left
        # the reader with '' → the agent saw no
        # lessons and kept repeating mistakes.
        lessons_path = resolve_and_sync_lessons_path(claude_cfg)
        state_dir = lessons_path.parent
        data_access = LessonsDataAccess(state_dir)
        binary, model, cwd = self._claude_one_shot_settings(open_cfg)
        # Extraction is one prompt in, one line out — but under load the CLI's
        # own API retries need more than the shared budget (see the constant).
        llm_one_shot = make_one_shot(
            binary=binary, model=model, cwd=cwd,
            timeout_seconds=_LESSON_EXTRACTION_TIMEOUT_SECONDS,
        )
        # Filing is the AI run that WRITES the lessons document. It is given
        # that one file and three tools — read, search, edit — and nothing
        # else; ``cwd`` stays the scratch dir, so the file is reached through
        # its allow rule and nothing near it comes along.
        editor_factory = partial(
            make_file_editor, binary=binary, model=model, cwd=cwd,
            timeout_seconds=_LESSONS_EDITOR_TIMEOUT_SECONDS,
        )
        service = LessonsService(
            data_access, llm_one_shot, document_editor=editor_factory(str(lessons_path)),
            skill_editor_factory=editor_factory,
        )
        self._bring_lessons_document_up_to_date(service)
        self._point_lessons_gate_at(lessons_path)
        return service

    @staticmethod
    def _claude_one_shot_settings(open_cfg: DictConfig) -> tuple[str, str, str]:
        """``(binary, model, cwd)`` for kato's own short ``claude -p`` calls.

        ``KATO_CLAUDE_BINARY`` / ``KATO_CLAUDE_MODEL`` so they reuse the
        operator-configured Claude install. They run in an isolated scratch
        dir so their throwaway transcripts don't pollute the cwd kato's own
        process runs in (the operator's interactive Claude history); an
        uncreatable scratch dir degrades to kato's own cwd (the call still
        runs; its transcript just lands there).
        """
        claude_cfg = getattr(open_cfg, 'claude', None)
        binary = str(getattr(claude_cfg, 'binary', '') or '').strip() or 'claude'
        model = str(getattr(claude_cfg, 'model', '') or '').strip()
        scratch = lesson_extraction_cwd()
        try:
            scratch.mkdir(parents=True, exist_ok=True)
            cwd = str(scratch)
        except OSError:
            cwd = ''
        return binary, model, cwd

    def _build_publish_conventions_writer(self, open_cfg: DictConfig) -> PublishConventionsWriter:
        """Kato's commit message / PR title / PR description, reshaped to
        follow a repository's own CLAUDE.md / AGENTS.md — see
        ``publish_conventions_writer.py``. Built unconditionally, like
        ``ReleaseNoteWriter``; whether it is actually consulted is the
        operator's switch (``publish_conventions_gate_utils``), checked at
        each publish call site, not here.
        """
        binary, model, cwd = self._claude_one_shot_settings(open_cfg)
        return PublishConventionsWriter(one_shot=make_one_shot(
            binary=binary, model=model, cwd=cwd,
            timeout_seconds=_PUBLISH_CONVENTIONS_TIMEOUT_SECONDS,
        ))

    def _build_release_notes_service(self, open_cfg: DictConfig, task_service, repository_service):
        """The release notes: a dated line per task that reaches Done.

        Built from single-purpose parts (see ``ReleaseNotesService``). Its
        settings are read fresh on every write, so the Settings drawer changes
        them without a restart. The Google Doc copy follows each write when
        that destination is chosen.
        """
        binary, model, cwd = self._claude_one_shot_settings(open_cfg)
        google_sync = ReleaseNotesGoogleSync()
        self.release_notes_google_sync = google_sync
        return ReleaseNotesService(
            sources=ReleaseNoteSources(
                workspace_manager=later(self, 'workspace_manager'), task_service=task_service,
            ),
            writer=ReleaseNoteWriter(one_shot=make_one_shot(binary=binary, model=model, cwd=cwd)),
            links=ReleaseNoteLinks(
                pull_requests=KatoPullRequestProbe(
                    repository_service=repository_service,
                ).pull_requests_of_branch,
            ),
            after_write=google_sync.request,
        )

    def _build_slack_done_announcer(self, task_service, repository_service) -> SlackDoneAnnouncer:
        """A finished task, posted to the Slack channel set in Settings with its
        pull requests — read and found the same way as for the release notes.
        Posted again once something is committed in it since (``TaskCommits``)."""
        return SlackDoneAnnouncer(
            sources=ReleaseNoteSources(
                workspace_manager=later(self, 'workspace_manager'), task_service=task_service,
            ),
            links=ReleaseNoteLinks(
                pull_requests=KatoPullRequestProbe(
                    repository_service=repository_service,
                ).pull_requests_of_branch,
            ),
            commits=TaskCommits(
                workspace_manager=later(self, 'workspace_manager'), git=repository_service,
            ).read,
        )

    def _build_release_notes_watcher(self, task_service, task_state_service, local_tasks):
        """Notices tickets closed in the tracker and adds them to the release notes."""
        from kato_core_lib.helpers.forgotten_tasks_store import is_forgotten

        return ReleaseNotesDoneWatcher(
            task_service=task_service,
            task_state_service=task_state_service,
            on_done=lambda task_id: self.release_notes_service.task_done(task_id),
            state_path=kato_home_path(
                'release_notes_watch.json', env_key='KATO_RELEASE_NOTES_WATCH_PATH',
            ),
            is_local=local_tasks.owns,
            is_forgotten=is_forgotten,
            enabled=release_notes_enabled,
        )

    @staticmethod
    def _bring_lessons_document_up_to_date(service: LessonsService) -> None:
        """Settle the lessons document at boot.

        * A legacy second document, if this install still names one, becomes
          the lessons document — once. That is a plain file copy, done inline
          so the gate below already sees the result.
        * Lessons that were validated but never filed — kato stopped before
          the editor ran, or they were just queued by the adoption above —
          are filed now. That is an AI run per batch, minutes each, so it
          goes to a background thread and the boot does not wait for it.

        Never allowed to stop a boot: lessons make the agent better, they are
        not what makes kato run.
        """
        import threading

        try:
            service.adopt_legacy_document(
                os.environ.get(LEGACY_ARCHITECTURE_DOC_ENV, ''),
            )
        except Exception:
            service.logger.exception(
                'failed to adopt the legacy document into the lessons document',
            )

        threading.Thread(
            target=KatoCoreLib._keep_filing, args=(service,),
            name='kato-lessons-startup-filing', daemon=True,
        ).start()

    @staticmethod
    def _keep_filing(service: LessonsService, *, sleep=time.sleep) -> None:
        """File the pending lessons, retrying with backoff until none are left.

        One failed batch must not end the filing: the run that failed is
        usually one that will work later (the machine slept, the network
        dropped, the CLI was mid-upgrade). The wait doubles from
        ``_LESSONS_FILING_RETRY_SECONDS`` up to the hourly cap, and resets
        after a call that made progress. Without an editor there is nothing
        that could ever succeed, so it does not loop at all.
        """
        if not service.can_file:
            return
        delay = _LESSONS_FILING_RETRY_SECONDS
        while True:
            try:
                progressed = service.file_pending()
            except Exception:
                # The service logs its own failures; a worker that dies must
                # never take the orchestrator with it.
                progressed = False
            if not service.has_pending():
                return
            if progressed:
                delay = _LESSONS_FILING_RETRY_SECONDS
            sleep(delay)
            if not progressed:
                delay = min(delay * 2, _LESSONS_FILING_MAX_RETRY_SECONDS)

    @staticmethod
    def _point_lessons_gate_at(lessons_path) -> None:
        """Tell the lessons GATE which file it is guarding.

        Set only when the file has content, matching ``read_lessons_file``: it
        injects its "read this first" directive on the same condition, so the
        gate and the instruction for satisfying it are never out of step. A
        gate with no directive would deny every tool while nothing said why.

        Runs AFTER the document is brought up to date: an install whose only
        knowledge was the legacy document has an empty lessons file until the
        merge, and checking first would leave the gate off for that boot.
        """
        try:
            if lessons_path.is_file() and lessons_path.read_text(
                encoding='utf-8',
            ).strip():
                os.environ['AGENT_LESSONS_PATH'] = str(lessons_path)
            else:
                os.environ.pop('AGENT_LESSONS_PATH', None)
        except OSError:
            os.environ.pop('AGENT_LESSONS_PATH', None)

    def _validate_runtime_source_fingerprint(self, open_cfg: DictConfig) -> None:
        expected_source_fingerprint = text_from_mapping(open_cfg, 'source_fingerprint')
        if not expected_source_fingerprint:
            return

        current_source_fingerprint = runtime_source_fingerprint()
        if current_source_fingerprint == expected_source_fingerprint:
            return

        raise RuntimeError(
            'startup dependency validation failed: '
            'Kato source fingerprint mismatch: '
            f'expected {expected_source_fingerprint}, '
            f'got {current_source_fingerprint}; '
            'rebuild the Kato image before running'
        )

    @classmethod
    def _build_agent_client(
        cls,
        open_cfg: DictConfig,
        max_retries: int,
        *,
        testing: bool = False,
        docker_mode_on: bool = False,
        read_only_tools_on: bool = False,
    ):
        """Pick the configured backend through ``agent_core_lib``.

        Backend-selection logic + per-backend construction now
        lives in ``agent_core_lib`` (the same way ticket-platform
        selection lives in ``task_core_lib``). Kato hands the
        config + the runtime knobs to the factory and gets back
        an ``AgentProvider`` it can call by interface — no more
        if-claude-else-openhands branches in this file.
        """
        from kato_core_lib.helpers.workspace_refusal_guidance import (
            KATO_AGENT_GUIDANCE,
        )
        from kato_core_lib.helpers.review_comment_utils import (
            KATO_SELF_REPLY_PREFIXES,
        )
        from kato_core_lib.helpers.claude_model_settings_utils import live_claude_model
        platform = resolve_platform(getattr(open_cfg, 'agent_backend', '') or '')
        return AgentBackendCoreLib(
            platform,
            open_cfg,
            max_retries,
            testing=testing,
            docker_mode_on=docker_mode_on,
            read_only_tools_on=read_only_tools_on,
            workspace_refusal_guidance=KATO_AGENT_GUIDANCE,
            # The body prefixes kato's bot uses for the replies it posts, so
            # the agent doesn't get fed back its own prior review replies. The
            # 'Kato' brand lives here in kato, not in agent_core_lib. The set
            # is a NAMED CONSTANT rather than an inline tuple because the
            # streaming review-fix path needs the identical set and, while
            # this was the only definition, that path shipped with none.
            self_reply_prefixes=KATO_SELF_REPLY_PREFIXES,
            claude_model_resolver=live_claude_model,
        ).agent
