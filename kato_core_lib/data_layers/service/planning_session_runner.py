"""Bridge: take a Kato task, run it as a live planning session, return a one-shot-shaped result.

When ``KATO_CLAUDE_BYPASS_PERMISSIONS=false`` and the task carries the
``kato:wait-planning`` tag, the orchestrator uses this helper instead of
the one-shot :class:`ClaudeCliClient.implement_task` path. The helper
spawns a long-lived :class:`StreamingClaudeSession` via the shared
:class:`ClaudeSessionManager`, blocks until the agent emits its terminal
``result`` event, and shapes that into the same ``dict`` the rest of the
orchestration already understands. The browser tab connected to the
session sees the same events stream past in real time and can chat /
approve permissions while the agent works.
"""

from __future__ import annotations

from agent_core_lib.data.agent_backend import AgentBackend
import time
from collections.abc import Callable
from pathlib import PureWindowsPath
from dataclasses import dataclass, replace

from agent_core_lib.helpers.native_review import native_review_args
from agent_core_lib.helpers.session_id_utils import (
    AGENT_SESSION_ID,
    read_session_id_from,
)
from claude_core_lib.cli_client import ClaudeCliClient
from agent_core_lib.session.record import (
    SESSION_STATUS_REVIEW,
    SESSION_STATUS_TERMINATED,
)
from claude_core_lib.session.manager import (
    ClaudeSessionManager,
)
from kato_core_lib.data_layers.data.fields import ImplementationFields
from provider_client_base.data.review_comment import ReviewComment
from kato_core_lib.data_layers.data.task import Task
from agent_core_lib.helpers import agent_prompt_utils
from agent_core_lib.helpers.result_utils import build_openhands_result
from kato_core_lib.helpers.chat_turn_utils import send_chat_turn
from kato_core_lib.helpers.logging_utils import configure_logger
from kato_core_lib.helpers.claude_model_settings_utils import live_claude_model
from kato_core_lib.helpers.task_context_utils import PreparedTaskContext
from kato_core_lib.helpers.explain_mode_utils import (
    explain_prompt,
    resolve_explain_spawn,
)
from kato_core_lib.helpers.plan_mode_store import task_permission_mode
from kato_core_lib.helpers.plan_writer import PLAN_PROGRESS_GUIDANCE
from kato_core_lib.helpers.agent_git_access_utils import agent_git_access
from kato_core_lib.helpers.autopilot_guidance_utils import with_autopilot_guidance
from kato_core_lib.helpers.planning_hold_store import held_permission_mode
from kato_core_lib.helpers.run_tests_utils import with_test_policy
from kato_core_lib.helpers.remote_control_store import (
    schedule_remote_control_for_spawn,
)
from kato_core_lib.helpers.standing_instructions_utils import (
    with_standing_instructions,
)
from kato_core_lib.helpers.task_definition_prompt import task_definition_block
from kato_core_lib.helpers.task_effort_tag_store import task_effort_tag
from kato_core_lib.helpers.task_model_tag_store import task_model_tag
from agent_backend_core_lib.client.model_catalog_factory import (
    discover_effort_levels,
)
from agent_core_lib.helpers.agent_effort import closest_effort
from kato_core_lib.helpers.workspace_refusal_guidance import (
    KATO_AGENT_GUIDANCE,
)
from utils_core_lib.text_utils import normalized_text


def _is_waiting_for_operator(session) -> bool:
    """True while the agent is paused on a permission ask or a question."""
    probe = getattr(session, 'pending_control_request_tool', None)
    if not callable(probe):
        return False
    tool_name = probe()
    return isinstance(tool_name, str) and bool(tool_name.strip())


def _positive_int_or_none(value) -> int | None:
    """Parse a positive int from omegaconf-style values; None on anything else.

    Named for its SENTINEL on purpose. A different helper with the same
    ``_coerce_optional_int`` name returns ``''`` rather than ``None`` for the
    same failures, so identical names over different contracts invited a
    "dedupe" that would silently change what callers compare against.
    """
    if value in (None, ''):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _task_mode_spawn(task_id: str) -> dict:
    """Spawn overrides for a task's persisted mode lock (``{}`` when none).

    Explain is not a raw ``--permission-mode``: it resolves to ``default``
    PLUS a read-only tool set, so the lock has to be expanded here rather
    than passed through as a bare mode string — handing ``'explain'`` to the
    CLI would fail the spawn, and dropping the tool set would leave a session
    the operator believes is read-only able to edit.

    Never raises: a corrupt or unreadable lock file must not stop a spawn,
    and the configured default is the safe fallback.
    """
    try:
        mode = task_permission_mode(task_id)
        if not mode:
            return {}
        explain = resolve_explain_spawn(mode)
        if explain['permission_mode']:
            return explain
        return {'permission_mode': mode, 'allowed_tools': '', 'disallowed_tools': ''}
    except Exception:
        return {}


#: Every backend with an interactive chat, in tab order (the CLI transports).
_CHAT_BACKENDS = (
    AgentBackend.CLAUDE,
    AgentBackend.CODEX,
    AgentBackend.GROK,
    AgentBackend.OPENCODE,
    AgentBackend.BEDROCK,
)


class SessionStoppedByUserError(RuntimeError):
    """Raised by ``_run_to_terminal`` when the user explicitly stopped the session.

    Distinguished from a crash/failure so the caller can skip moving the
    task back to "Open" (which would cause an immediate re-spawn).
    """


@dataclass
class StreamingSessionDefaults(object):
    """The Claude-config settings the manager needs to spawn a session.

    Stored as a plain dataclass so :class:`KatoCoreLib` can build it from
    its existing config block without coupling the orchestrator to omegaconf.
    """

    binary: str = 'claude'
    model: str = ''
    permission_mode: str = 'acceptEdits'
    permission_prompt_tool: str = ''
    allowed_tools: str = ''
    disallowed_tools: str = ''
    max_turns: int | None = None
    effort: str = ''
    lessons_path: str = ''
    # Set from ``KATO_CLAUDE_DOCKER`` at boot. When True, every spawned
    # streaming session wraps the Claude subprocess in the hardened
    # Docker sandbox. Independent of ``permission_mode`` — docker is
    # the *containment* layer; permission_mode is the *prompt* layer.
    docker_mode_on: bool = False
    # Kato's standing guidance, appended to the system prompt of every spawn
    # — today the plan progress checklist, so EVERY plan the agent presents
    # ends with one and gets ticked as it works. The default, not a
    # ``_build_defaults`` argument, so no defaults object can be built
    # without it.
    extra_system_prompt: str = PLAN_PROGRESS_GUIDANCE


class PlanningSessionRunner(object):
    """Run one task end-to-end via a streaming Claude session.

    Drop-in replacement for the one-shot ``implement_task`` call when the
    task is tagged ``kato:wait-planning``. The returned dict matches what
    :func:`build_openhands_result` would produce, so the existing publish
    flow (commit, push, PR, review-state transition) works unchanged.
    """

    DEFAULT_MAX_WAIT_SECONDS = 60 * 60 * 4   # generous: humans plan slowly
    DEFAULT_MAX_RUN_SECONDS = 60 * 60 * 8    # a whole night with the lid closed
    DEFAULT_DRAIN_TIMEOUT_SECONDS = 0.25

    @classmethod
    def from_config(
        cls,
        open_cfg,
        agent_backend: str,
        session_manager: ClaudeSessionManager | None,
        *,
        docker_mode_on: bool = False,
        hook_runner=None,
    ) -> PlanningSessionRunner | None:
        """Build the runner (or return None) from the kato config block.

        Returns None when the active backend has no interactive chat model
        (OpenHands is an API client, not a CLI session) or when the session
        manager wasn't created — the rest of the orchestration falls back to
        the one-shot path in those cases.

        Every chat backend (Claude, Codex, Grok, OpenCode) has one, and each
        reads its OWN config block: the binary, model, and tool settings differ
        per CLI, and reading Claude's block for another spawn would hand it a
        ``claude`` binary.
        """
        backend = AgentBackend.parse(agent_backend)
        if backend not in _CHAT_BACKENDS:
            return None
        if session_manager is None:
            return None
        # Each backend's own config block. Falls back to Claude's only for
        # Claude — a missing block for another CLI means that CLI is not
        # configured, not that it should silently borrow Claude's binary.
        config_key = backend.value
        claude_cfg = getattr(open_cfg, config_key, None)
        if claude_cfg is None:
            return None
        defaults = cls._build_defaults(claude_cfg, docker_mode_on=docker_mode_on)
        # Every chat backend that HAS a config block gets its own defaults, so
        # a spawn on a tab other than the configured backend still gets that
        # CLI's binary, model and tool settings.
        by_backend = {}
        for candidate in _CHAT_BACKENDS:
            cfg = getattr(open_cfg, candidate.value, None)
            if cfg is None:
                continue
            by_backend[candidate.value] = cls._build_defaults(
                cfg, docker_mode_on=docker_mode_on,
            )
        return cls(
            session_manager=session_manager,
            defaults=defaults,
            defaults_by_backend=by_backend,
            default_backend=backend.value,
            max_wait_seconds=_positive_int_or_none(
                getattr(claude_cfg, 'timeout_seconds', None),
            ),
            max_run_seconds=_positive_int_or_none(
                getattr(claude_cfg, 'max_run_seconds', None),
            ),
            hook_runner=hook_runner,
        )

    @staticmethod
    def _build_defaults(
        claude_cfg,
        *,
        docker_mode_on: bool = False,
    ) -> StreamingSessionDefaults:
        bypass = bool(getattr(claude_cfg, 'bypass_permissions', False))
        return StreamingSessionDefaults(
            binary=str(getattr(claude_cfg, 'binary', '') or 'claude'),
            model=str(getattr(claude_cfg, 'model', '') or ''),
            permission_mode='bypassPermissions' if bypass else 'acceptEdits',
            allowed_tools=str(getattr(claude_cfg, 'allowed_tools', '') or ''),
            disallowed_tools=str(getattr(claude_cfg, 'disallowed_tools', '') or ''),
            max_turns=_positive_int_or_none(getattr(claude_cfg, 'max_turns', None)),
            effort=str(getattr(claude_cfg, 'effort', '') or ''),
            lessons_path=str(getattr(claude_cfg, 'lessons_path', '') or ''),
            docker_mode_on=bool(docker_mode_on),
        )

    def __init__(
        self,
        session_manager: ClaudeSessionManager,
        defaults: StreamingSessionDefaults,
        *,
        max_wait_seconds: float | None = None,
        max_run_seconds: float | None = None,
        clock: Callable[[], float] = time.monotonic,
        hook_runner=None,
        defaults_by_backend: dict | None = None,
        default_backend: str = '',
    ) -> None:
        self._session_manager = session_manager
        self._defaults = defaults
        self._default_backend = default_backend
        # Defaults PER BACKEND, because a task's chat tab decides which CLI
        # runs — not the boot-time configured backend.
        #
        # There is one runner for the whole app, built from the configured
        # backend's config block, and every spawn used its ``binary``. So the
        # Codex tab spawned the CLAUDE binary with Codex's argv and the turn
        # died on ``error: unknown option '--json'`` — commander.js refusing a
        # flag only the Codex CLI has. The router had picked the right
        # manager; the binary handed to it came from the wrong block.
        self._defaults_by_backend = dict(defaults_by_backend or {})
        self._max_wait_seconds = (
            max_wait_seconds
            if max_wait_seconds is not None
            else self.DEFAULT_MAX_WAIT_SECONDS
        )
        self._max_run_seconds = (
            max_run_seconds
            if max_run_seconds is not None
            else self.DEFAULT_MAX_RUN_SECONDS
        )
        self._clock = clock
        # Operator-extensibility hooks. ``None`` (no config file at
        # boot) is treated as a silent no-op so existing behaviour
        # is unchanged for kato installs that never adopt hooks.
        self._hook_runner = hook_runner
        # ``(task_id, task_folder) -> local paths`` of the ticket's
        # screenshots, for a fresh chat's first turn (``attach_ticket_images``).
        self._ticket_images: Callable[[str, str], list[str]] | None = None
        self.logger = configure_logger(self.__class__.__name__)

    def attach_ticket_images(self, fetch: Callable[[str, str], list[str]]) -> None:
        """Name the ticket's screenshots in a fresh chat's first turn.

        ``fetch(task_id, task_folder)`` saves them into the task folder and
        returns the local paths. Late-bound: the task service that can reach
        the tracker is built after this runner.
        """
        self._ticket_images = fetch

    def _ticket_image_paths(self, task_id: str, task_folder: str) -> list[str]:
        """The screenshots to name; none when no fetcher is wired, or it fails."""
        if self._ticket_images is None or not task_folder:
            return []
        try:
            return list(self._ticket_images(task_id, task_folder) or [])
        except Exception:
            self.logger.exception('failed to fetch ticket images for task %s', task_id)
            return []

    def _defaults_for(self, task_id: str) -> StreamingSessionDefaults:
        """The spawn defaults for the backend THIS task's chat is on.

        Falls back to the configured backend's set when the manager cannot
        say (a single-backend host, or a task with no record yet), which is
        the behaviour every caller had before tabs existed.
        """
        resolver = getattr(self._session_manager, 'backend_for', None)
        if not callable(resolver) or not self._defaults_by_backend:
            return self.defaults_for_backend('')
        try:
            backend = str(resolver(task_id) or '').strip().lower()
        except Exception:
            return self.defaults_for_backend('')
        return self.defaults_for_backend(backend)

    def defaults_for_backend(self, backend: str) -> StreamingSessionDefaults:
        """The spawn defaults of ``backend`` — its binary, model, effort —
        else the configured backend's (one with no set of its own)."""
        backend = str(backend or '').strip().lower()
        defaults = self._defaults_by_backend.get(backend)
        if defaults is None:
            backend, defaults = self._default_backend, self._defaults
        if backend == AgentBackend.CLAUDE.value:
            return replace(defaults, model=live_claude_model(defaults.model))
        return defaults

    def tagged_model(self, task_id: str) -> str:
        """The model the task's ``kato:model:`` tag selects — Claude chats only.

        The tag names a Claude model, so a task whose chat is on another agent
        (Codex, ...) must not be handed it: that CLI would refuse a model it has
        never heard of and the chat would not start. Public because the
        webserver's model picker must show the model a spawn will actually use.
        """
        if self._task_backend(task_id) != AgentBackend.CLAUDE:
            return ''
        return task_model_tag(task_id)

    def tagged_effort(self, task_id: str) -> str:
        """The task's ``kato:agent_effort:`` level, as the nearest one its
        chat's agent offers ('' = no tag)."""
        level = task_effort_tag(task_id)
        if not level:
            return ''
        backend = self._task_backend(task_id) or self._default_backend
        return closest_effort(level, discover_effort_levels(getattr(backend, 'value', backend)))

    def _task_backend(self, task_id: str) -> AgentBackend | None:
        resolver = getattr(self._session_manager, 'backend_for', None)
        if callable(resolver):
            try:
                backend = str(resolver(task_id) or '').strip().lower()
            except Exception:
                backend = ''
            if backend:
                return AgentBackend.parse(backend)
        # No answer from the manager: the configured backend's own binary.
        # PureWindowsPath: it reads both ``\`` and ``/`` separators, so the
        # same line is right for ``C:\bin\claude.exe`` and ``/usr/bin/claude``
        # whichever OS kato runs on.
        binary = PureWindowsPath(str(self._defaults.binary or ''))
        return AgentBackend.parse(binary.stem)

    @property
    def session_manager(self) -> ClaudeSessionManager:
        """The manager owning the live subprocesses this runner spawns.

        Exposed so callers that need to stop a run they started through
        this runner (``ReviewCommentService.stop_active_review_comment_work``)
        can reach the same ``terminate_session`` the UI's Stop button uses,
        instead of reaching into a private attribute.
        """
        return self._session_manager

    def resume_session_for_chat(
        self,
        *,
        task_id: str,
        message: str,
        images: list[dict] | None = None,
        cwd: str = '',
        task_summary: str = '',
        task_description: str = '',
        workspace_root: str = '',
        additional_dirs: list[str] | None = None,
        model: str = '',
        effort: str = '',
        permission_mode: str = '',
        branch_name: str = '',
    ):
        """Spawn a fresh Claude subprocess for ``task_id`` and queue ``message``.

        Used by the webserver when the user sends a chat message to a tab
        whose previous subprocess has already exited. The session manager
        resumes via the persisted ``--resume <agent_session_id>`` if a Claude
        session is on file (kato-meta.json or kato/sessions), otherwise
        starts fresh. Returns the live ``StreamingClaudeSession`` so the
        caller can write follow-up messages, but the spawn itself does not
        block waiting for a result event.
        """
        normalized_task_id = str(task_id or '').strip()
        if not normalized_task_id:
            raise ValueError('task_id is required to resume a chat session')
        normalized_message = str(message or '').strip()
        if not normalized_message and not images:
            raise ValueError('message is required to resume a chat session')
        # Explain is the one composer mode that isn't a CLI permission mode:
        # it resolves into a permission mode + a read-only tool split, and the
        # message gets an answer-only instruction. Resolved here so BOTH chat
        # entry points (the send route and the comment-driven respawn) get it
        # from one place. Empty overrides for every other mode.
        #
        # A task held by ``kato:wait-planning`` runs Plan whatever the composer
        # says. Resolved before Explain, so a pick the hold overrides cannot
        # still reframe the message as an answer-only turn.
        permission_mode = held_permission_mode(normalized_task_id, permission_mode)
        explain_spawn = resolve_explain_spawn(permission_mode)
        native_review = native_review_args(normalized_message, self._task_backend(normalized_task_id)) is not None
        if explain_spawn['permission_mode'] and not native_review:
            # Re-sent on EVERY explain turn, resumed or not: the tool denial is
            # baked into the subprocess, but the "answer, don't plan" framing
            # is per-message — a session that switched into Explain mid-chat
            # has prior turns telling it to go implement things.
            normalized_message = explain_prompt(normalized_message)
        # When we have a saved session id, ``start_session`` will pass
        # ``--resume <id>`` to Claude — the prior conversation
        # (continuity, forbidden-repo guardrails, every prior turn) is
        # already loaded by the CLI. Wrapping the user's follow-up in
        # another FULL inventory/continuity block was making Claude
        # treat each respawn as a fresh task and re-explore the
        # workspace from scratch — so the full block below is still
        # first-spawn-only.
        #
        # The repo-scope reminder is the one exception: it is re-sent
        # on EVERY turn, resumed or not. A task's scope can widen after
        # the underlying Claude session was first spawned — the
        # operator attaches another repo mid-conversation, or an older
        # task's very first turn baked in a narrower scope than what
        # kato now resolves — and that first turn's history can never
        # be edited after the fact. A short, clearly-informational repo
        # list (no "read first" / continuity framing, so it does not
        # reproduce the "treat as fresh" regression above) keeps every
        # turn honest about what is actually in scope right now.
        existing_record = (
            self._session_manager.get_record(normalized_task_id)
            if self._session_manager is not None
            else None
        )
        resume_session_id = read_session_id_from(existing_record)
        if native_review:
            # CLI commands must be the whole message. The spawn still applies the task sandbox and tool restrictions.
            initial_prompt = normalized_message
        elif resume_session_id:
            # The task FOLDER goes in the reminder too, not just the repo
            # list. A resumed session that has lost track of where it is
            # cannot recover it from a list of repo paths alone — observed:
            # the agent guessed a plausible workspaces path, found nothing
            # there, and asked the operator to type the clone directory in.
            scope_reminder = agent_prompt_utils.workspace_inventory_block(
                cwd, additional_dirs, workspace_root=workspace_root,
                branch_name=branch_name,
            )
            initial_prompt = (
                f'{scope_reminder}\n\n{normalized_message}'
                if scope_reminder
                else normalized_message
            )
        else:
            # First spawn for this task: the agent has no history at all, so
            # without this it reads the operator's opening message with no
            # idea what the ticket actually asks for — "revert this" or "fix
            # the validation error" against a blank slate. The autonomous
            # implementation run always got the ticket text; a chat tab never
            # did. Resumed turns skip it: Claude already has it in session
            # history, and re-sending made it re-litigate the task each turn.
            definition = task_definition_block(
                task_id=normalized_task_id,
                summary=task_summary,
                description=task_description,
            )
            # The ticket's screenshots, as files on disk. The description only
            # carries the tracker's own link, which the agent cannot open.
            attachments = agent_prompt_utils.task_attachments_block(
                self._ticket_image_paths(normalized_task_id, workspace_root),
            )
            # The STRICT BOUNDARY block. Until now only the one-shot clients
            # emitted it, so a chat session — the surface the operator
            # actually drives — was never told where its world ends; it got a
            # repo inventory (informational) and nothing that says "do not go
            # outside". Scoped to the TASK FOLDER, which is the boundary the
            # docker sandbox enforces, so the prompt and the container agree.
            scope = agent_prompt_utils.workspace_scope_block(
                [workspace_root] if workspace_root else [],
                extra_refusal_guidance=KATO_AGENT_GUIDANCE,
            )
            first_turn = '\n\n'.join(
                part for part in (definition, attachments, normalized_message) if part
            )
            initial_prompt = agent_prompt_utils.prepend_chat_workspace_context(
                first_turn,
                cwd=cwd,
                additional_dirs=additional_dirs,
                branch_name=branch_name,
            )
            # The boundary goes ABOVE the continuity/inventory preamble, not
            # inside it. The block's own first line is "read this first", and
            # a hard rule buried under three paragraphs of context is not a
            # rule the agent reads first.
            if scope:
                initial_prompt = f'{scope}\n\n{initial_prompt}'
        # Fire user_prompt_submit BEFORE the spawn. Operator hooks
        # at this point see the raw message + task id and can
        # audit / mirror to Slack / etc. They cannot block (the
        # ``blocked`` semantic only applies to ``pre_tool_use``).
        self._fire_hook('user_prompt_submit', {
            'task_id': normalized_task_id,
            'message': normalized_message,
            'cwd': normalized_text(cwd),
            'resumed': bool(resume_session_id),
        })
        session = self.start_session(
            task_id=normalized_task_id,
            task_summary=normalized_text(task_summary),
            # An image turn must reach stdin in one envelope with its full context.
            initial_prompt='' if images else initial_prompt,
            cwd=normalized_text(cwd),
            model=model,
            effort=normalized_text(effort),
            permission_mode=explain_spawn['permission_mode']
            or normalized_text(permission_mode),
            allowed_tools=explain_spawn['allowed_tools'],
            disallowed_tools=explain_spawn['disallowed_tools'],
            workspace_root=normalized_text(workspace_root),
            additional_dirs=additional_dirs,
        )
        if images:
            send_chat_turn(session, initial_prompt, images)
        sid = read_session_id_from(session)
        self.logger.info(
            'task %s: chat session started — %s session id %s',
            normalized_task_id,
            'resuming' if resume_session_id else 'fresh',
            sid or '(unknown)',
        )
        # Fire session_start when a NEW subprocess was spawned (not
        # when reusing a still-alive session). ``resumed`` lets the
        # hook tell "fresh kato spawn" apart from "Claude --resume".
        self._fire_hook('session_start', {
            'task_id': normalized_task_id,
            'cwd': normalized_text(cwd),
            'resumed': bool(resume_session_id),
            AGENT_SESSION_ID: sid,
        })
        return session

    def _fire_hook(self, point: str, event: dict) -> None:
        """Fire a configured hook at ``point``. Never crashes the
        caller — the runner already isolates hook failures.
        """
        runner = self._hook_runner
        if runner is None:
            return
        try:
            # Import lazily so callers that don't use hooks (or
            # tests that don't construct a runner) don't pay the
            # import cost.
            from kato_core_lib.hooks.config import HookPoint
            runner.fire(HookPoint(point), dict(event))
        except Exception:
            # Defensive — should already be handled inside fire(),
            # but never let a hook bug take down the chat flow.
            self.logger.exception('hook firing failed for %s', point)

    def implement_task(
        self,
        task: Task,
        prepared_task: PreparedTaskContext | None = None,
    ) -> dict[str, str | bool]:
        branch_name = agent_prompt_utils.task_branch_name(task, prepared_task)
        return self._run_to_terminal(
            task_id=str(task.id),
            task_summary=normalized_text(task.summary),
            cwd=self._working_directory(prepared_task),
            initial_prompt=self._build_implementation_prompt(task, prepared_task),
            branch_name=branch_name,
            default_commit_message=f'Implement {task.id}',
            log_label='planning session',
        )

    def fix_review_comment(
        self,
        comment: ReviewComment,
        branch_name: str,
        *,
        task_id: str,
        task_summary: str = '',
        repository_local_path: str = '',
        additional_dirs: list[str] | None = None,
    ) -> dict[str, str | bool]:
        """Run a review-comment fix as a streaming session bound to ``task_id``.

        Each review-fix gets a fresh subprocess so the runner has a clean
        ``terminal_event`` to wait on; the persisted Claude agent_session_id
        carries conversation context across the restart. The browser tab
        stays bound to ``task_id``, so the user sees the new turn stream
        in next to the original implementation history.
        """
        return self.fix_review_comments(
            [comment],
            branch_name,
            task_id=task_id,
            task_summary=task_summary,
            repository_local_path=repository_local_path,
            additional_dirs=additional_dirs,
        )

    def fix_review_comments(
        self,
        comments: list[ReviewComment],
        branch_name: str,
        *,
        task_id: str,
        task_summary: str = '',
        repository_local_path: str = '',
        mode: str = 'fix',
        additional_dirs: list[str] | None = None,
    ) -> dict[str, str | bool]:
        """Address multiple comments in a single streaming session.

        Same teardown / resume mechanics as the singular path; only
        the prompt is batched. ``len(comments) == 1`` produces an
        identical prompt to ``fix_review_comment``. ``mode='answer'``
        switches the prompt to the question-answering shape.

        ``additional_dirs`` widens the session's sandbox (``--add-dir``)
        beyond ``repository_local_path`` to every OTHER repo the task
        touches — without it, a multi-repo task's review-fix session is
        stuck editing only the repo the triggering comment happens to
        live on, even when the fix legitimately spans several repos.
        """
        if not comments:
            raise ValueError('fix_review_comments requires at least one comment')
        normalized_task_id = str(task_id or '').strip()
        if not normalized_task_id:
            raise ValueError('task_id is required to fix review comments')
        if self._session_manager.get_session(normalized_task_id) is not None:
            self._session_manager.terminate_session(normalized_task_id)
            # The previous subprocess just got killed to make room for
            # the review-fix turn. ``reason='replaced'`` lets hooks
            # tell this apart from a natural finish.
            self._fire_hook('session_end', {
                'task_id': normalized_task_id,
                'reason': 'replaced',
                'log_label': 'review-fix session',
            })
        workspace = normalized_text(repository_local_path)
        # These two product params MUST be passed here, not just on the
        # one-shot client path. This is the STREAMING path — the one the UI
        # actually uses — and it was calling the builders without them:
        #
        #  * self_reply_prefixes: without it, ``review_comment_context_text``
        #    does no filtering, so kato's OWN "…addressed review comment…"
        #    replies are rendered back into the "Review comment context"
        #    block as though a reviewer had written them. The agent then
        #    re-reads its own past replies as fresh instructions — a direct,
        #    mechanical cause of the "kato comes to the comment like a noob /
        #    isn't connected to what happened before" report.
        #  * workspace_refusal_guidance: kato's product-specific
        #    out-of-sandbox refusal text silently vanished from every
        #    streaming review-fix prompt.
        #
        # Resolved from the configured client so there is ONE source of truth
        # rather than duplicating the literals here.
        # Imported here (not at module scope) to match how the rest of this
        # file defers kato-product imports, and read from the SAME constants
        # the one-shot client path is wired with.
        from kato_core_lib.helpers.review_comment_utils import (
            KATO_SELF_REPLY_PREFIXES,
        )
        from kato_core_lib.helpers.workspace_refusal_guidance import (
            KATO_AGENT_GUIDANCE,
        )
        prompt_params = {
            'workspace_refusal_guidance': KATO_AGENT_GUIDANCE,
            'self_reply_prefixes': KATO_SELF_REPLY_PREFIXES,
        }
        prompt = (
            ClaudeCliClient._build_review_prompt(
                comments[0], branch_name, workspace_path=workspace, mode=mode,
                additional_dirs=additional_dirs, **prompt_params,
            )
            if len(comments) == 1
            else ClaudeCliClient._build_review_comments_batch_prompt(
                comments, branch_name, workspace_path=workspace, mode=mode,
                additional_dirs=additional_dirs, **prompt_params,
            )
        )
        return self._run_to_terminal(
            task_id=normalized_task_id,
            task_summary=normalized_text(task_summary),
            cwd=normalized_text(repository_local_path),
            initial_prompt=prompt,
            branch_name=normalized_text(branch_name),
            default_commit_message='Address review comments',
            log_label='review-fix session',
            additional_dirs=additional_dirs,
        )

    def _run_to_terminal(
        self,
        *,
        task_id: str,
        task_summary: str,
        cwd: str,
        initial_prompt: str,
        branch_name: str,
        default_commit_message: str,
        log_label: str,
        additional_dirs: list[str] | None = None,
    ) -> dict[str, str | bool]:
        """Spawn the streaming session, block until terminal, shape the result.

        Shared by every entrypoint that runs the agent end-to-end. The
        per-call differences (which prompt to send, which commit message
        to default to, which log label to use, ...) are passed in.
        """
        self.logger.info(
            'starting %s for task %s (cwd=%s)', log_label, task_id, cwd or '?',
        )
        session = self.start_session(
            task_id=task_id,
            task_summary=task_summary,
            initial_prompt=initial_prompt,
            cwd=cwd,
            branch_name=branch_name,
            additional_dirs=additional_dirs,
        )
        sid = read_session_id_from(session)
        self.logger.info(
            'task %s: %s started — fresh session id %s',
            task_id, log_label, sid or '(unknown)',
        )
        # Hook fires here too — autonomous (non-chat) entrypoints
        # don't go through ``resume_session_for_chat`` so this is
        # the only spot where ``session_start`` sees them.
        self._fire_hook('session_start', {
            'task_id': task_id,
            'cwd': cwd,
            'resumed': False,
            'log_label': log_label,
            AGENT_SESSION_ID: sid,
        })
        terminal = self._wait_for_terminal_event(session, task_id=task_id)
        if terminal is None:
            # Check whether the session ended because the user explicitly
            # clicked Stop (record status already TERMINATED by
            # terminate_session) vs. an unexpected crash.
            record = self._session_manager.get_record(task_id)
            # A MISSING record means the task was forgotten/deleted mid-session
            # (the forget endpoint terminates with ``remove_record=True``,
            # wiping the record). That's an intentional teardown — the same
            # class as an explicit Stop — NOT an agent crash. Recognise it so
            # callers don't emit a scary "ended without a result event"
            # traceback, restore a git branch in a directory that's already
            # been deleted, or schedule a pointless retry for a task that no
            # longer exists.
            record_removed = record is None
            user_stopped = (
                record_removed
                or record.status == SESSION_STATUS_TERMINATED
            )
            if not user_stopped:
                self._session_manager.update_status(task_id, SESSION_STATUS_TERMINATED)
            self._fire_hook('session_end', {
                'task_id': task_id,
                'reason': 'stopped' if user_stopped else 'no_terminal_event',
                'log_label': log_label,
            })
            if user_stopped:
                reason = (
                    'task was forgotten/deleted'
                    if record_removed else 'stopped by user'
                )
                raise SessionStoppedByUserError(
                    f'{log_label} for task {task_id} {reason}'
                )
            raise RuntimeError(
                f'{log_label} for task {task_id} ended without a result event'
            )
        try:
            result_text = self._raise_if_terminal_failed(
                terminal, task_id=task_id, log_label=log_label,
            )
        except RuntimeError:
            # ``_raise_if_terminal_failed`` already flipped status to
            # TERMINATED — fire end here too with ``reason='error'``
            # before propagating.
            self._fire_hook('session_end', {
                'task_id': task_id,
                'reason': 'error',
                'log_label': log_label,
            })
            raise
        # Normal terminal — fire session_end before the publish flow
        # starts so observers see "agent finished" distinct from
        # "PR pushed".
        self._fire_hook('session_end', {
            'task_id': task_id,
            'reason': 'completed',
            'log_label': log_label,
            AGENT_SESSION_ID: read_session_id_from(session),
        })

        # Tab back to blue while the orchestrator publishes / waits for review.
        self._session_manager.update_status(task_id, SESSION_STATUS_REVIEW)
        return build_openhands_result(
            {
                ImplementationFields.SUCCESS: True,
                'summary': result_text,
                ImplementationFields.MESSAGE: result_text,
                ImplementationFields.AGENT_SESSION_ID: sid,
            },
            branch_name=branch_name,
            default_commit_message=default_commit_message,
            default_success=True,
        )

    def start_session(
        self,
        *,
        task_id: str,
        task_summary: str,
        initial_prompt: str,
        cwd: str,
        branch_name: str = '',
        model: str = '',
        effort: str = '',
        permission_mode: str = '',
        allowed_tools: str = '',
        disallowed_tools: str = '',
        workspace_root: str = '',
        additional_dirs: list[str] | None = None,
    ):
        # The operator's per-task mode lock, applied HERE because this is the
        # single funnel every spawn path goes through: chat, autonomous
        # implementation, review-comment fixes, diff-comment respawns.
        #
        # It used to be read only by the webserver's chat-send route, so a
        # task locked to Plan still got a fully editing session from every
        # other entrypoint — the next 180s scan tick would pick it up and
        # start editing files. That is the "I kept it on Plan but it is still
        # editing" report, and no test covered it because the one path that
        # DID honour the lock was the one under test.
        #
        # Precedence: an explicit caller argument wins (the chat route has
        # already resolved the same lock, and Explain's read-only tool set is
        # threaded through the same call), then the persisted lock, then the
        # configured default.
        #
        # The ``kato:wait-planning`` hold outranks all of it, the caller's
        # argument included: while the tag is on the ticket the task is being
        # discussed, not built. The tag used to hold only the first spawn —
        # every respawn after it came back as acceptEdits and edited files in
        # the middle of the discussion.
        permission_mode = held_permission_mode(task_id, permission_mode)
        locked = _task_mode_spawn(task_id) if not permission_mode else {}
        # The CLI this task's chat is actually on. Resolved per spawn, not
        # captured at boot: the operator picks it with the agent tabs.
        defaults = self._defaults_for(task_id)
        # Model precedence: the caller's explicit pick (the chat's model picker),
        # then the model the ticket's ``kato:model:`` tag selects, then the
        # configured default. The tag is the task's STARTING model, not a lock.
        model = model or self.tagged_model(task_id)
        session = self._session_manager.start_session(
            task_id=task_id,
            task_summary=task_summary,
            initial_prompt=initial_prompt,
            cwd=cwd,
            binary=defaults.binary,
            model=model or defaults.model,
            permission_mode=(
                permission_mode
                or locked.get('permission_mode', '')
                or defaults.permission_mode
            ),
            permission_prompt_tool=defaults.permission_prompt_tool,
            # Per-spawn tool overrides exist for the read-only composer modes
            # (Explain), which restrict BEYOND the configured defaults. Empty
            # means "no override" so every other spawn keeps the defaults.
            allowed_tools=(
                allowed_tools
                or locked.get('allowed_tools', '')
                or defaults.allowed_tools
            ),
            disallowed_tools=(
                disallowed_tools
                or locked.get('disallowed_tools', '')
                or defaults.disallowed_tools
            ),
            max_turns=defaults.max_turns,
            effort=effort or self.tagged_effort(task_id) or defaults.effort,
            expected_branch=branch_name,
            lessons_path=defaults.lessons_path,
            docker_mode_on=defaults.docker_mode_on,
            # Kato's guidance + the operator's standing instructions (Settings
            # → Prompts), read fresh so a save reaches the next spawn.
            # A task on autopilot is also told to finish by itself.
            # "Run tests" off (Settings → Automation) adds its section before
            # the operator's own text, which keeps the last word.
            extra_system_prompt=with_autopilot_guidance(task_id, with_standing_instructions(
                with_test_policy(defaults.extra_system_prompt),
            )),
            # The docker sandbox mounts THIS, not cwd: cwd is one repo
            # clone, so mounting it hides every sibling repo in the same
            # task. Empty ⇒ previous cwd-only mount.
            sandbox_root=workspace_root,
            additional_dirs=additional_dirs,
            # Strict git (default) or local git (Settings → Claude agent),
            # read fresh. The session itself withdraws local in
            # bypassPermissions, and a backend with no deny flag ignores it.
            git_access=agent_git_access(),
        )
        # Remote Control, applied HERE for the same reason the mode lock is:
        # this is the single funnel every spawn goes through. The bridge that
        # hands a session to claude.ai / the Claude app belongs to ONE
        # subprocess and dies with it, so a task the operator switched on
        # comes back disconnected on every respawn. Hooked only into the
        # webserver's chat-send route, it survived the operator typing and
        # nothing else — a comment run or review fix respawns through here and
        # silently dropped the bridge they were watching from their phone.
        schedule_remote_control_for_spawn(session, task_id, logger=self.logger)
        return session

    def _raise_if_terminal_failed(
        self,
        terminal,
        *,
        task_id: str,
        log_label: str,
    ) -> str:
        """Translate a terminal ``result`` event into success text or an error."""
        result_payload = terminal.raw or {}
        result_text = normalized_text(result_payload.get('result', ''))
        if bool(result_payload.get('is_error', False)):
            self._session_manager.update_status(task_id, SESSION_STATUS_TERMINATED)
            detail = result_text or f'{log_label} reported an error'
            raise RuntimeError(f'{log_label} failed: {detail}')
        return result_text

    def _wait_for_terminal_event(self, session, *, task_id: str):
        # Two limits. ``_max_wait_seconds`` is how long the agent may go
        # without a single event: a run still producing output is never given
        # up on, however long it takes. ``_max_run_seconds`` is the cap on a
        # run that keeps talking but never finishes. A fixed limit from the
        # start of the run failed long tasks that were working fine.
        #
        # Time spent waiting for the operator counts towards neither: with the
        # lid closed overnight, an unanswered permission ask is the operator
        # being away, not the agent being stuck.
        idle_limit = max(0.0, float(self._max_wait_seconds))
        run_limit = max(idle_limit, float(self._max_run_seconds))
        now = previous = self._clock()
        idle_deadline = now + idle_limit
        run_deadline = now + run_limit
        terminal = None
        while True:
            event = session.poll_event(timeout=self.DEFAULT_DRAIN_TIMEOUT_SECONDS)
            now = self._clock()
            if _is_waiting_for_operator(session):
                idle_deadline += now - previous
                run_deadline += now - previous
            previous = now
            if event is not None:
                idle_deadline = now + idle_limit
                if event.is_terminal:
                    terminal = event
                    # A turn that parked on a background task (a Workflow /
                    # Monitor) is not actually done — it resumes and emits a
                    # later ``result`` when the background work notifies back.
                    # Keep waiting for that real terminal instead of
                    # finalizing (and tearing the session down) now.
                    if not getattr(session, 'is_working', False):
                        break
            elif not session.is_alive:
                terminal = session.terminal_event
                break
            if now >= idle_deadline:
                self.logger.warning(
                    'planning session for task %s produced nothing for %.0fs',
                    task_id,
                    idle_limit,
                )
                break
            if now >= run_deadline:
                self.logger.warning(
                    'planning session for task %s ran past its %.0fs limit',
                    task_id,
                    run_limit,
                )
                break
        return terminal

    @staticmethod
    def _working_directory(prepared_task: PreparedTaskContext | None) -> str:
        if prepared_task is None:
            return ''
        repositories = list(prepared_task.repositories or [])
        if not repositories:
            return ''
        return normalized_text(getattr(repositories[0], 'local_path', '') or '')

    @staticmethod
    def _build_implementation_prompt(
        task: Task,
        prepared_task: PreparedTaskContext | None,
    ) -> str:
        # Reuse the same prompt the one-shot ClaudeCliClient builds so the
        # planning agent sees identical guardrails and instructions.
        from claude_core_lib.cli_client import ClaudeCliClient

        builder = ClaudeCliClient(binary='unused-builder-only')
        return builder._build_implementation_prompt(task, prepared_task)
