from __future__ import annotations

import functools
import hashlib
import os
import signal
import sys
import threading
import time

import hydra
from omegaconf import DictConfig

from kato_core_lib.helpers.agent_version_utils import add_agent_install_dirs_to_path
from kato_core_lib.helpers.deadline import run_with_deadline
import logging

from kato_core_lib.helpers.instance_lock_utils import INSTANCE_RESTART_ENV, hold_instance_lock
from kato_core_lib.helpers.kato_tag_utils import task_branch
from kato_core_lib.helpers.logging_utils import configure_logger, enable_log_file
from kato_core_lib.helpers.kato_settings_store_utils import load_kato_settings_into_environ
from kato_core_lib.helpers.shell_status_utils import (
    clear_inline_status,
    sleep_with_countdown_spinner,
    spinning_status,
    supports_inline_status,
)
from kato_core_lib.helpers.status_broadcaster_utils import (
    StatusBroadcaster,
    install_status_broadcast_handler,
)
from sandbox_core_lib.sandbox_core_lib.tls_pin import (
    TlsPinError,
    validate_anthropic_tls_pin_or_refuse,
)
from agent_core_lib.agent_core_lib.helpers.session_id_utils import (
    read_session_id_from,
)
from kato_core_lib.helpers.action_guard_config import print_action_guard_posture
from kato_core_lib.errors import AgentBackendChangedError
from kato_core_lib.validate_env import collect_config_errors, collect_runtime_errors
from sandbox_core_lib.sandbox_core_lib.bypass_permissions_validator import (
    BypassPermissionsRefused,
    print_security_posture,
    validate_bypass_permissions,
    validate_read_only_tools_requires_docker,
)


_STATUS_BROADCASTER = StatusBroadcaster()
install_status_broadcast_handler(_STATUS_BROADCASTER)

# Shared between the scan loop thread and the Flask webserver thread.
# _FORCE_SCAN_EVENT: set by POST /api/scan/trigger to wake the idle loop early.
# _SCAN_IN_PROGRESS: set while the scan job is running so the endpoint can
# report the current state without doing anything.
_FORCE_SCAN_EVENT: threading.Event = threading.Event()
_SCAN_IN_PROGRESS: threading.Event = threading.Event()


class _ProcessAssignedTasksJobProxy:
    def __call__(self):
        from kato_core_lib.jobs.process_assigned_tasks import ProcessAssignedTasksJob as _ProcessAssignedTasksJob

        return _ProcessAssignedTasksJob()


class _KatoInstanceProxy:
    @staticmethod
    def init(
        core_lib_cfg: DictConfig,
        setup_mode: bool = False,
        defer_validation: bool = False,
    ) -> None:
        from kato_core_lib.kato_instance import KatoInstance as _KatoInstance

        _KatoInstance.init(
            core_lib_cfg,
            setup_mode=setup_mode,
            defer_validation=defer_validation,
        )

    @staticmethod
    def get():
        from kato_core_lib.kato_instance import KatoInstance as _KatoInstance

        return _KatoInstance.get()


ProcessAssignedTasksJob = _ProcessAssignedTasksJobProxy()
KatoInstance = _KatoInstanceProxy()

# A crash out of main() reaches sys.excepthook — and so kato's log file
# (``enable_log_file``) — only when hydra lets it through. Otherwise hydra
# prints a trimmed traceback and exits, and the file never hears of it: a
# crash under ``kato up`` left nothing to read once the terminal was closed.
os.environ.setdefault('HYDRA_FULL_ERROR', '1')


def _exit_with_status(task):
    """hydra discards its task's return value, so every ``return 1`` refusal
    below exited 0 — the launcher, Docker and the desktop app all read it as
    success. A non-zero status leaves as ``SystemExit`` instead."""
    @functools.wraps(task)
    def run(cfg):
        status = task(cfg)
        if status:
            raise SystemExit(status)
        return status
    return run


@hydra.main(
    version_base=None,
    config_path='config',
    config_name='kato_core_lib',
)
@_exit_with_status
def main(cfg: DictConfig) -> int:
    logger = configure_logger(cfg.core_lib.app.name)
    # Before anything that acts — its log file included, which is the running
    # kato's: a second kato on this ~/.kato would work the same tasks
    # (instance_lock_utils). Its port no longer keeps it out.
    already_running = hold_instance_lock()
    if already_running:
        logger.error('%s', already_running)
        return 1
    log_file = enable_log_file()
    if log_file is not None:
        logger.info('kato logs to %s', log_file)
    # Claude Code's native installer puts the CLI in ~/.local/bin and adds that
    # to the SHELL's profile, which a kato started from an older shell (or a
    # service) never read: put it on this process's PATH before anything looks.
    add_agent_install_dirs_to_path()
    # Settings first, before anything is built from the env (and before the
    # "is kato configured" check): every saved value wins over the environment
    # kato was started from (a stale .env loaded into the terminal), and a git
    # host set to "use my git login" / "use my gh login" gets its token now.
    for key in load_kato_settings_into_environ():
        if key.endswith('_API_TOKEN') and os.environ.get(key):
            logger.info('%s: from Settings', key)
    # Missing config no longer hard-exits at the terminal: kato boots into
    # SETUP MODE (the planning UI runs so the operator configures via the
    # Settings drawer) instead of dying. The SECURITY gates below (bypass /
    # docker / TLS) STILL exit — those are safety, not fill-in-later config.
    config_errors = collect_config_errors(mode='all')
    setup_mode = bool(config_errors)
    if setup_mode:
        # One line only — the setup WIZARD in the browser shows the full
        # detail; the terminal just needs to say why kato isn't scanning.
        logger.warning(
            'kato is not configured yet (%d setting(s) missing) — opening '
            'the setup wizard in the browser.', len(config_errors),
        )
    # Runtime problems are NOT setup problems. An uninstalled agent CLI used
    # to land in ``config_errors`` and therefore trip SETUP MODE, so a fully
    # configured install greeted the operator with the first-run wizard and
    # asked them to re-enter settings that were already right. The fix is on
    # the host, not in the Settings UI, so it is logged here and shown by the
    # agent-version banner instead of gating the boot.
    for runtime_error in collect_runtime_errors():
        logger.warning('%s', runtime_error)
    try:
        validate_bypass_permissions()
    except BypassPermissionsRefused as exc:
        logger.error('%s', exc)
        return 1
    # Read-only-tools pre-approval requires the sandbox boundary.
    # ``KATO_CLAUDE_ALLOWED_READ_ONLY_TOOLS=true`` without
    # ``KATO_CLAUDE_DOCKER=true`` would let pre-approved ``grep``/
    # ``cat``/``find`` run on the host with the operator's full
    # file-system access — defeating the purpose of pre-approving
    # only "safe" tools. Refused at startup the same way bypass
    # without docker is.
    try:
        validate_read_only_tools_requires_docker()
    except BypassPermissionsRefused as exc:
        logger.error('%s', exc)
        return 1
    # OG4 — TLS pin validator for api.anthropic.com. Strict-by-default
    # when ``KATO_SANDBOX_ANTHROPIC_TLS_PIN_SHA256`` is set; opt-out
    # via ``KATO_SANDBOX_ALLOW_NO_TLS_PIN=true``. A network failure at
    # boot does NOT promote to refusal (operator may be offline /
    # in a build env without connectivity); only a successful
    # connection with a pin mismatch fails-closed. See
    # ``sandbox_core_lib.sandbox_core_lib.tls_pin``.
    try:
        validate_anthropic_tls_pin_or_refuse(logger=logger)
    except TlsPinError as exc:
        logger.error('%s', exc)
        return 1
    # Docker mode wraps every Claude spawn in the hardened sandbox
    # (workspace bind-mount only, default-DROP egress firewall,
    # capability drop, read-only rootfs, audit log). When the operator
    # opts into it via ``KATO_CLAUDE_DOCKER=true``, the Docker daemon
    # MUST be available — falling back to host execution silently
    # would defeat the point of the flag. The same is true for
    # ``KATO_CLAUDE_BYPASS_PERMISSIONS=true`` (which requires docker
    # by the constraint enforced in ``validate_bypass_permissions``);
    # by the time this gate runs, bypass-without-docker has already
    # been refused, so checking ``is_docker_mode_enabled()`` alone
    # is sufficient.
    from sandbox_core_lib.sandbox_core_lib.bypass_permissions_validator import is_docker_mode_enabled
    if is_docker_mode_enabled():
        from sandbox_core_lib.sandbox_core_lib.manager import (
            check_docker_or_exit,
            check_gvisor_or_exit,
            docker_running_rootless,
            install_host_egress_backstop,
            prune_stale_secret_dirs,
            verify_audit_chain,
            reap_orphan_sandbox_containers,
        )
        check_docker_or_exit()
        # gVisor is REQUIRED for any docker-mode spawn. There is no
        # override any more: it is the only layer that survives a kernel
        # bug, so a sandbox without it is not the sandbox kato claims.
        # On Docker Desktop this means sandbox mode refuses to start —
        # that is the intended, stated consequence.
        check_gvisor_or_exit()
        logger.info(
            'sandbox: gVisor (runsc) runtime active — syscall-level '
            'isolation on top of namespaces',
        )
        if not docker_running_rootless():
            logger.info(
                'sandbox: Docker daemon is running in rooted mode. For '
                'stricter isolation (a container escape stays in your '
                'user account, not full root on the host) consider '
                'rootless Docker: https://docs.docker.com/engine/security/rootless/',
            )
        # Sweep sandbox containers left behind by a PREVIOUS kato that
        # died without unwinding (SIGKILL, power loss, closed terminal).
        # ``docker run --rm`` only fires when the container's own process
        # exits, so those keep running — workspace bind-mounted, creds in
        # tmpfs — until something removes them. Containers owned by a
        # LIVE process are left alone, so a second kato on the same host
        # is unaffected. Best-effort: never blocks startup.
        try:
            reaped = reap_orphan_sandbox_containers(logger=logger)
            if reaped:
                logger.warning(
                    'sandbox: reaped %d orphaned container(s) from a '
                    'previous run', len(reaped),
                )
            # Same sweep for the out-of-band secret drops: a drop whose
            # container is gone is a stray file holding an API key.
            dropped = prune_stale_secret_dirs()
            if dropped:
                logger.info(
                    'sandbox: pruned %d stale secret drop(s)', len(dropped),
                )
            # Host-side egress floor for the sandbox bridge. The
            # in-container firewall is the precise control; this one sits
            # where the container cannot reach it, so flushing the inner
            # rules still leaves only TCP/443 + pinned DNS. Best-effort:
            # the primary control applies regardless.
            install_host_egress_backstop(logger=logger)
            # The spawn log is hash-chained for tamper-evidence, which is
            # only worth anything if something reads it. Read-only, never
            # raises; a broken chain logs an error rather than blocking.
            verify_audit_chain(logger=logger)
        except Exception:
            logger.warning(
                'sandbox: orphan container sweep failed; continuing boot',
                exc_info=True,
            )
    print_security_posture()
    print_action_guard_posture()
    try:
        # ``defer_validation=True``: build the agent service but DON'T run the
        # network connection checks inside __init__. On a configured boot those
        # checks (providers + agent CLI) used to sit on the critical path
        # BEFORE the planning webserver bound — the desktop splash waited the
        # full ~minute for them. We now serve the UI first and validate in a
        # background thread (see ``_finalize_configured_boot``). Setup-mode is
        # unaffected (it never validates in __init__; complete_setup does).
        KatoInstance.init(cfg, setup_mode=setup_mode, defer_validation=True)
    except RuntimeError as exc:
        if str(exc).startswith('startup dependency validation failed:') or str(exc).startswith('[Error] '):
            logger.error('%s', exc)
            return 1
        raise
    app = KatoInstance.get()
    app.logger = getattr(app, 'logger', None) or logger
    app.logger.info('Starting kato agent')
    if setup_mode:
        # Not configured: run ONLY the webserver so the operator can configure
        # in the UI. Skip the scan loop + task-oriented boot steps (no ticket
        # service yet). The wait loop watches the layered config and finishes
        # the boot IN-PROCESS the moment configuration completes — the
        # operator never touches a terminal.
        _start_planning_webserver_if_enabled(app)
        _register_shutdown_hook(app)
        app.logger.warning(
            'kato is running in SETUP MODE — configure it in the planning UI '
            'and kato will start on its own.',
        )
        if not _wait_until_configured_then_finish_setup(app):
            return 0
        # Fall through: the agent service is live AND already validated
        # (complete_setup ran validate_connections). The webserver has been
        # serving the whole time, so we finish the boot synchronously here —
        # there is no UI to keep waiting on. The reconciliation steps must run
        # BEFORE the UI leaves setup mode so a restart never renders a
        # half-reconciled workspace list.
        _load_hooks_or_refuse(app, logger)
        _run_boot_reconciliation(app)
        _start_planning_webserver_if_enabled(app)  # no-op, already serving
        _mark_webserver_configured(app)
        _start_post_boot_workers(app)
        _start_lid_awake(app)
        _register_shutdown_hook(app)
        scan_interval_seconds = _task_scan_settings(cfg)
        _run_task_scan_loop(
            app,
            scan_interval_seconds=scan_interval_seconds,
            force_scan_event=_FORCE_SCAN_EVENT,
        )
        return 0
    # --- Configured-at-boot: UI-FIRST fast path ---------------------------
    # Hooks are a local, fail-closed config gate (bad hook schema must abort
    # the boot loudly), so they load BEFORE we serve. Everything network-bound
    # (connection validation, done-task cleanup) and every disk-walk
    # reconciliation moves into a background thread so the planning webserver
    # binds in ~seconds instead of after the ~minute validation tail.
    _load_hooks_or_refuse(app, logger)
    _ensure_connection_recheck(app)
    _start_planning_webserver_if_enabled(app)
    _ensure_connection_recheck(app)  # now the webserver exists: hand it over
    _register_shutdown_hook(app)
    boot_ready_event = threading.Event()
    threading.Thread(
        target=lambda: _finalize_configured_boot(app, boot_ready_event),
        name='kato-boot-finalize',
        daemon=True,
    ).start()
    scan_interval_seconds = _task_scan_settings(cfg)
    # The scan loop waits on ``boot_ready_event`` before its first tick, so no
    # autonomous scan runs until connections are validated and reconciliation
    # is done. If validation never succeeds the event never fires: the main
    # thread parks there, the webserver keeps serving, and the UI shows the
    # validation error (see ``_finalize_configured_boot``) — the UI-first
    # replacement for the old fail-closed process exit.
    _run_task_scan_loop(
        app,
        scan_interval_seconds=scan_interval_seconds,
        force_scan_event=_FORCE_SCAN_EVENT,
        ready_event=boot_ready_event,
    )
    return 0


def _run_boot_reconciliation(app) -> None:
    """The best-effort, idempotent boot-time reconciliation steps.

    Grouped so both the setup→running fall-through (runs them synchronously,
    the UI is already up) and the configured UI-first boot (runs them in the
    background finalize thread) share one ordering. Every step is
    self-correcting on the next scan tick, so a background run only means a
    freshly-restarted UI may briefly show a not-yet-reconciled workspace/tab
    for the few seconds before this completes.

    Sessions stay lazy after restart: opening a tab replays the disk JSONL via
    SSE so history shows immediately; Claude is re-spawned (``--resume``) only
    when the operator sends a follow-up — same UX as VS Code Claude Code.
    """
    _recover_orphan_workspaces(app)
    _reconcile_workspace_branches(app)
    _reset_stuck_workspace_statuses(app)
    _requeue_stuck_comments(app)
    _mark_interrupted_review_loops(app)
    _mark_interrupted_plan_queues(app)
    _log_known_session_ids(app)
    _cleanup_done_tasks_at_boot(app)


def _start_post_boot_workers(app) -> None:
    """Start the always-on background workers + inventory warm-up.

    These need the agent service to exist but not to be reachable, and none
    block the boot: queued-comment dispatch waits for the UI healthz itself,
    the two watchers are best-effort, and the inventory warm-up runs off-thread.
    """
    _start_pending_comment_work_after_ui(app)
    _start_resume_prompt_watcher(app)
    _start_comment_run_watcher(app)
    _start_plan_queue(app)
    _start_workspace_trash_reaper(app)
    _start_permission_auto_resolver(app)
    _start_restart_resume(app)
    _warm_up_repository_inventory(app)


def _start_restart_resume(app) -> None:
    """Resume the agents that were working when kato last stopped, then keep
    that list current (``restart_resume``). Best-effort: a failure here never
    stops the boot."""
    service = getattr(app, 'service', None)
    if service is None:
        return
    try:
        from kato_core_lib.data_layers.service.restart_resume.wiring import start_restart_resume
        app.running_agents_recorder = start_restart_resume(
            session_manager=getattr(app, 'session_manager', None),
            workspace_manager=getattr(app, 'workspace_manager', None),
            comment_runs=service.comment_runs,
            logger=app.logger,
        )
    except Exception:
        app.logger.exception('could not start resuming the agents that were working')


# How long the configured UI-first boot waits between failed connection-
# validation attempts. The webserver is already serving and showing the error
# the whole time; a shorter interval just re-hits the providers more often.
_CONFIGURED_BOOT_VALIDATION_RETRY_SECONDS = 30.0


def _finalize_configured_boot(
    app,
    ready_event: threading.Event,
    *,
    sleep_fn=time.sleep,
    max_attempts: int | None = None,
) -> None:
    """Validate connections + reconcile in the background, then release the
    scan loop.

    Runs off the main thread on a configured boot so the planning webserver is
    already serving. Connection validation is retried (the UI shows the error
    banner between attempts) instead of exiting the process — the UI-first
    replacement for the old fail-closed boot. Once validation passes, the
    reconciliation steps run, the webserver is flipped fully live, the
    background workers start, and ``ready_event`` is set so the scan loop's
    first tick fires.

    ``max_attempts`` is a test escape hatch; production passes ``None`` (retry
    until the providers come back or the operator fixes Settings).
    """
    _start_lid_awake(app)
    attempt = 0
    while max_attempts is None or attempt < max_attempts:
        attempt += 1
        try:
            app.service.validate_connections()
        except Exception as exc:
            # Surface ANY validation failure and keep serving — the whole point
            # of the UI-first boot is that a bad token / unreachable provider
            # shows in the UI instead of killing the process.
            message = str(exc)
            app.logger.error(
                'connection validation failed; the planning UI is up and '
                'showing the error — retrying in %ss: %s',
                _CONFIGURED_BOOT_VALIDATION_RETRY_SECONDS, message,
            )
            _flag_boot_validation_error(app, message)
            try:
                if _wait_or_apply_saved_settings(app, sleep_fn):
                    return
            except (KeyboardInterrupt, SystemExit):
                return
            continue
        break
    else:
        return
    _run_boot_reconciliation(app)
    # Clears the error banner + NEEDS_CONFIG from any failed attempt above and
    # publishes the live service to the webserver config.
    _mark_webserver_configured(app)
    _start_post_boot_workers(app)
    ready_event.set()
    app.logger.info('kato is fully started — autonomous scanning enabled')


# How often a start that could not connect looks for an operator's fix saved in
# Settings while it waits to retry (a local file read, no network).
_SAVED_SETTINGS_POLL_SECONDS = 2.0
# A restart for new connection settings that waits for the agents: how often it looks.
_RESTART_WHEN_FREE_POLL_SECONDS = 5.0


def _wait_or_apply_saved_settings(app, sleep_fn=time.sleep) -> bool:
    """Wait out a failed start's retry interval — and stop waiting once the saved
    connection settings change: kato then applies them through the ONE apply-and-
    recheck service (``connection_recheck``: a restart, unless an agent works).
    It used to retry with what it started with, so a fix saved in Settings never
    reached it. True when kato is restarting (the boot loop ends)."""
    from kato_core_lib.data_layers.service.connection_recheck import RESTARTING

    recheck = getattr(app, 'connection_recheck', None)
    waited = 0.0
    while waited < _CONFIGURED_BOOT_VALIDATION_RETRY_SECONDS:
        sleep_fn(_SAVED_SETTINGS_POLL_SECONDS)
        waited += _SAVED_SETTINGS_POLL_SECONDS
        if recheck is not None and recheck.settings_changed():
            if recheck.recheck()['status'] == RESTARTING:
                return True
    return False


def _ensure_connection_recheck(app):
    """kato's one apply-and-recheck service (``connection_recheck``), built once
    the agent service exists, and handed to the webserver ("Test connection" and
    Save call it)."""
    from kato_core_lib.data_layers.service.connection_recheck import ConnectionRecheck
    from kato_core_lib.data_layers.service.restart_resume.running_agents import running_task_ids
    from kato_core_lib.helpers.kato_settings_store_utils import read_kato_settings

    check = getattr(getattr(app, 'service', None), 'validate_connections', None)
    if not callable(check):
        return None  # no agent service yet (setup mode), nothing to check with
    recheck = getattr(app, 'connection_recheck', None)
    if recheck is None:
        recheck = ConnectionRecheck(
            check=check,
            saved_settings=read_kato_settings,
            working_tasks=lambda: running_task_ids(getattr(app, 'session_manager', None)),
            restart=lambda: _restart_soon(app),
            restart_when_free_every=_RESTART_WHEN_FREE_POLL_SECONDS,
        )
        app.connection_recheck = recheck
    flask_app = getattr(app, 'planning_flask_app', None)
    if flask_app is not None:
        flask_app.config['CONNECTION_RECHECK'] = recheck
    return recheck


def _restart_soon(app, delay_seconds: float = 0.5) -> None:
    """Restart kato to apply new connection settings — after a moment, so the
    request that asked for it gets its answer first."""
    _set_webserver_setup_error(app, (
        'kato is restarting to use your new settings — this page reconnects by itself in a few seconds.'
    ))

    def _go() -> None:
        time.sleep(delay_seconds)
        try:
            _restart_in_place(app)
        except OSError:
            app.logger.exception('restart failed — restart kato to use the new settings')

    threading.Thread(target=_go, name='kato-apply-settings-restart', daemon=True).start()


# What the UI's setup screen is for: a first run (the default), or a kato that
# is set up but could not reach a service it needs.
SETUP_KIND_CANNOT_CONNECT = 'cannot_connect'


def _flag_boot_validation_error(app, message: str) -> None:
    """Surface a configured-boot validation failure in the planning UI.

    Publishes the error and flips the LIVE Flask app into the "needs config"
    surface so the onboarding/error banner renders it — a configured boot
    starts with ``NEEDS_CONFIG=False``, so without this the wizard that shows
    ``setup_error`` would never appear. ``_mark_webserver_configured`` clears
    both again once validation finally succeeds.
    """
    flask_app = getattr(app, 'planning_flask_app', None)
    if flask_app is None:
        return
    flask_app.config['SETUP_ERROR'] = message
    flask_app.config['NEEDS_CONFIG'] = True
    # Set up already — only a connection failed. The UI says that, and does
    # not greet the operator as a first-time user.
    flask_app.config['SETUP_KIND'] = SETUP_KIND_CANNOT_CONNECT


# How often the setup-mode wait loop re-checks the layered config. Short
# enough that "save in the wizard → kato starts" feels immediate; the check
# is a local settings.json read, no network.
_SETUP_POLL_SECONDS = 5.0
# A failed start attempt is normally re-tried only when the config CHANGES
# (fingerprint guard, so a bad token never hammers the provider every tick).
# But a transient failure (provider blip) or a value shadowed by the spawn
# env would then never retry — so an unchanged config is re-attempted every
# this-many ticks anyway (~2 minutes at the 5s poll).
_SETUP_RETRY_EVERY_TICKS = 24


def _config_env_fingerprint(env: dict) -> str:
    """Stable digest of a config env, used to avoid re-attempting startup
    (which runs real connection validation against the providers) until the
    operator actually changes something in Settings."""
    payload = repr(sorted(env.items()))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _wait_until_configured_then_finish_setup(
    app,
    sleep_fn=time.sleep,
    max_ticks: int | None = None,
) -> bool:
    """SETUP MODE park loop: poll the layered config until it is complete,
    then finish the boot in-process.

    Each tick re-evaluates ``collect_config_errors`` over the SAME layered
    env the ``/api/config-status`` endpoint uses (``effective_config_env``:
    settings.json > process env), so the UI's "you're all set" and
    this loop can never disagree. Once complete, the newly-saved values are
    loaded into the process env (Settings win — hydra's
    ``${oc.env:...}`` reads resolve on access) and
    ``complete_setup()`` builds the real agent service.

    Returns ``True`` when setup finished and the full boot should continue;
    ``False`` on shutdown (Ctrl-C / SIGTERM) or when ``max_ticks`` — a test
    escape hatch — runs out. A failed start attempt (e.g. bad credentials
    failing connection validation) keeps kato in setup mode and is NOT
    retried until the config changes — plus a slow periodic re-attempt
    (``_SETUP_RETRY_EVERY_TICKS``) so a transient provider blip or a value
    shadowed by the spawn-time env can still recover without a restart.
    """
    from kato_core_lib.helpers.kato_settings_store_utils import (
        effective_config_env,
    )

    last_failed_fingerprint = ''
    ticks = 0
    ticks_since_attempt = 0
    while max_ticks is None or ticks < max_ticks:
        ticks += 1
        ticks_since_attempt += 1
        try:
            sleep_fn(_SETUP_POLL_SECONDS)
        except (KeyboardInterrupt, SystemExit):
            return False
        env = effective_config_env()
        if collect_config_errors(mode='all', env=env):
            continue
        fingerprint = _config_env_fingerprint(env)
        if (
            fingerprint == last_failed_fingerprint
            and ticks_since_attempt < _SETUP_RETRY_EVERY_TICKS
        ):
            continue
        ticks_since_attempt = 0
        # Snapshot so a refused/failed attempt restores the env EXACTLY —
        # including keys complete_setup itself exports. Leaving residue
        # would shadow a corrected value saved later in the UI (process env
        # outranks settings.json), wedging setup mode until a restart.
        env_snapshot = dict(os.environ)
        load_kato_settings_into_environ()
        # SECURITY: the boot-time gates validated the env as it was at
        # startup. The operator may have saved gate-relevant flags DURING
        # setup (KATO_CLAUDE_BYPASS_PERMISSIONS / read-only pre-approval /
        # TLS pin / docker mode), so the same hard gates must pass against
        # the values just loaded before anything starts. Refusal keeps kato
        # in setup mode (strictly safer than exiting — nothing runs either
        # way, and the operator sees why in the wizard).
        gate_refusal = _run_transition_security_gates(app)
        if gate_refusal:
            _restore_environ(env_snapshot)
            last_failed_fingerprint = fingerprint
            app.logger.error('%s', gate_refusal)
            _set_webserver_setup_error(app, gate_refusal)
            continue
        try:
            app.complete_setup()
        except AgentBackendChangedError as exc:
            # The setup boot built its managers for the OLD backend and the
            # webserver holds references to them — the switch can't be
            # applied live. Deliver the no-terminal promise anyway: re-exec
            # kato in place. The just-loaded env (new backend included)
            # survives the exec, so the new process boots CONFIGURED and
            # the browser gate closes on its next poll.
            app.logger.warning('%s', exc)
            _set_webserver_setup_error(app, (
                'kato is restarting to apply the new agent backend — '
                'this page reconnects by itself in a few seconds.'
            ))
            try:
                _restart_in_place(app)
            except OSError:
                app.logger.exception(
                    'in-place restart failed — restart kato manually to '
                    'apply the new agent backend',
                )
                _restore_environ(env_snapshot)
                last_failed_fingerprint = fingerprint
            continue
        except Exception as exc:
            _restore_environ(env_snapshot)
            last_failed_fingerprint = fingerprint
            app.logger.exception(
                'configuration looks complete but starting kato failed — '
                'still in setup mode; fix the values in Settings and kato '
                'will retry automatically',
            )
            # Surface the failure to the UI too: without this the wizard
            # would keep saying "you're all set" while the terminal alone
            # knows the start failed. Validation messages name hosts /
            # projects, never secret values.
            # Whole: the useful part (which host, what it answered) is often
            # past the first few hundred characters.
            _set_webserver_setup_error(app, (
                f'{exc} — kato retries automatically after you '
                'save a change (and periodically). If the failing value was '
                'already set when kato started (shell env), restart '
                'kato to apply the new one.'
            ))
            continue
        # Clear any earlier failure immediately, but DON'T flip the UI out
        # of setup mode yet: main() first runs the same boot reconciliation
        # a configured boot runs BEFORE serving (orphan recovery, branch
        # reconcile, comment requeue). Flipping now would let the operator
        # race those steps — chat sends against workspaces whose branches
        # are still being checked out. ``_mark_webserver_configured`` runs
        # in the fall-through boot at the configured-boot equivalence point.
        _set_webserver_setup_error(app, '')
        app.logger.info('configuration complete — kato is starting')
        return True
    return False


# Exit-code contract with scripts/run_local.py: exiting with this code asks
# the launcher to relaunch kato cleanly (full teardown → port free).
_RESTART_EXIT_CODE = 87


def _restart_in_place(app) -> None:
    """Restart the kato process. Never returns on success.

    Preferred path: the launcher (``kato up`` → run_local) supervises us —
    exit with the restart code and let it respawn a FRESH process. That is
    reliable on every platform: the old process is fully gone (webserver
    port released) before the new one starts.

    Fallback (direct ``python -m kato_core_lib.main`` runs, POSIX): re-exec
    the process image in place.
    """
    os.environ.pop('WERKZEUG_SERVER_FD', None)
    if os.environ.get('KATO_SUPERVISED_RESTART') == '1':
        app.logger.warning('restarting kato (supervised relaunch)…')
        # Hand the terminal back before the relaunch, so the gap between this
        # process and its replacement never shows a raw-mode shell.
        _restore_terminal()
        os._exit(_RESTART_EXIT_CODE)
        return  # unreachable in production; keeps mocked-_exit tests honest
    argv = [sys.executable, '-m', 'kato_core_lib.main', *sys.argv[1:]]
    app.logger.warning('restarting kato in place: %s', ' '.join(argv))
    # The new process may start before this one has let go of the instance
    # lock (Python emulates execv on Windows): it waits for it, briefly.
    os.environ[INSTANCE_RESTART_ENV] = '1'
    os.execv(sys.executable, argv)


def _restore_environ(snapshot: dict) -> None:
    """Restore ``os.environ`` to ``snapshot`` exactly — removes keys added
    since, reinstates removed ones, and reverts changed values."""
    for key in list(os.environ):
        if key not in snapshot:
            del os.environ[key]
    for key, value in snapshot.items():
        if os.environ.get(key) != value:
            os.environ[key] = value


def _run_transition_security_gates(app) -> str:
    """Re-run the boot security gates against the just-loaded env.

    Same validators the configured boot runs fatally (bypass double-confirm,
    read-only-tools-requires-docker, TLS pin, docker/gVisor preflight) — a
    flag saved through the Settings UI during setup mode must clear the
    exact same bar it would at a terminal boot. Returns ``''`` when every
    gate passes, else the refusal text for the wizard. The ``*_or_exit``
    docker preflights ``sys.exit`` by design; here that refusal is converted
    to "stay in setup mode", which runs nothing either way but keeps the
    setup UI alive so the operator can fix it.
    """
    try:
        validate_bypass_permissions()
        validate_read_only_tools_requires_docker()
        validate_anthropic_tls_pin_or_refuse(logger=app.logger)
    except (BypassPermissionsRefused, TlsPinError) as exc:
        return str(exc)
    from sandbox_core_lib.sandbox_core_lib.bypass_permissions_validator import (
        is_docker_mode_enabled,
    )
    if is_docker_mode_enabled():
        from sandbox_core_lib.sandbox_core_lib.manager import (
            check_docker_or_exit,
            check_gvisor_or_exit,
        )
        try:
            check_docker_or_exit()
            check_gvisor_or_exit()
        except SystemExit:
            return (
                'docker sandbox preflight refused the saved configuration '
                '(KATO_CLAUDE_DOCKER is on but the Docker/gVisor requirements '
                'are not met — details in the kato terminal). Fix the values '
                'in Settings or start Docker, and kato will retry.'
            )
    return ''


def _set_webserver_setup_error(app, message: str) -> None:
    """Publish (or clear, with ``''``) the last failed start attempt's error
    on the LIVE Flask app so ``/api/config-status`` can show it in the setup
    wizard."""
    flask_app = getattr(app, 'planning_flask_app', None)
    if flask_app is None:
        return
    flask_app.config['SETUP_ERROR'] = message


def _mark_webserver_configured(app) -> None:
    """Flip the LIVE Flask app out of setup mode after ``complete_setup``.

    The webserver thread started before the agent service existed, so its
    config carries ``AGENT_SERVICE=None`` + ``NEEDS_CONFIG=True``. Flask's
    config is a plain dict — updating it here is what makes
    ``/api/config-status`` report ``setup_mode: false`` (the UI's setup gate
    closes itself) and gives every service-backed route the live agent
    service, all without a restart.
    """
    flask_app = getattr(app, 'planning_flask_app', None)
    if flask_app is None:
        return
    flask_app.config['AGENT_SERVICE'] = getattr(app, 'service', None)
    flask_app.config['NEEDS_CONFIG'] = False
    _ensure_connection_recheck(app)
    # The routes were registered before this service existed, so a task tagged
    # ``kato:review-loop`` would otherwise park with no loop until a restart.
    if flask_app.config['AGENT_SERVICE'] is not None:
        flask_app.config['AGENT_SERVICE'].parked_task_listener = (
            flask_app.config.get('START_REVIEW_LOOP_ON_PARK')
        )
    # A stale error from an earlier failed attempt must not outlive success.
    flask_app.config['SETUP_ERROR'] = ''
    flask_app.config['SETUP_KIND'] = ''
    # The agent-CLI probe is cached for the process lifetime, and in setup
    # mode it ran BEFORE the operator supplied the backend settings — so it
    # cached "claude not found on PATH". Leaving it would greet a freshly
    # configured instance with a false "CLI not found" banner (and no Upgrade
    # button, since the plan collapses when the binary can't be resolved)
    # until someone happened to hit Refresh. Setup completion changes exactly
    # the inputs that probe reads, so drop it and let the next GET re-probe.
    flask_app.config.pop('AGENT_VERSION_INFO', None)


def _reconcile_workspace_branches(app) -> None:
    """Walk every workspace and align each clone to its task branch.

    Per-task workspace clones are *supposed* to live on the task's branch
    (``task_branch``: the name the operator gave it, else the task id).
    A previous kato session can leave them on ``master`` if it crashed
    mid-publish, or if a manual recovery left the clone in a weird
    state. This runs once at boot, idempotent and best-effort —
    workspaces that are dirty / can't be cleanly checked out are
    skipped with a warning so kato still boots.
    """
    workspace_manager = getattr(app, 'workspace_manager', None)
    if workspace_manager is None:
        return
    try:
        from kato_webserver.git_diff_utils import (
            current_branch,
            ensure_branch_checked_out,
        )
    except ImportError:
        # Webserver not on the path — kato can run headless without it.
        return
    try:
        records = workspace_manager.list_workspaces()
    except Exception:
        app.logger.exception('failed to list workspaces during branch reconcile')
        return
    realigned = 0
    skipped: list[str] = []
    for record in records:
        task_id = str(getattr(record, 'task_id', '') or '')
        if not task_id:
            continue
        branch = task_branch(task_id, getattr(record, 'tags', None))
        for repository_id in (getattr(record, 'repository_ids', []) or []):
            try:
                clone_path = workspace_manager.repository_path(
                    task_id, str(repository_id),
                )
            except Exception:
                continue
            if not clone_path.is_dir() or not (clone_path / '.git').is_dir():
                continue
            cwd = str(clone_path)
            on = current_branch(cwd)
            if on == branch:
                continue
            if ensure_branch_checked_out(cwd, branch):
                app.logger.info(
                    'workspace %s/%s realigned: %s -> %s',
                    task_id, repository_id, on or '<unknown>', branch,
                )
                realigned += 1
            else:
                skipped.append(f'{task_id}/{repository_id} (on {on or "<unknown>"})')
    if realigned:
        app.logger.info(
            'realigned %d workspace clone(s) to their task branch',
            realigned,
        )
    if skipped:
        app.logger.warning(
            'could not realign %d workspace clone(s) to task branch '
            '(dirty tree or missing branch): %s',
            len(skipped), ', '.join(skipped[:10]),
        )


def _cleanup_done_tasks_at_boot(app) -> None:
    """Prune tabs for tickets already done/closed — once, at startup.

    Cleanup otherwise only runs on a scan tick (inside
    ``get_new_pull_request_comments``), so a restart would render a
    tab for any task whose ``~/.kato/sessions/<id>.json`` is still on
    disk even though the ticket moved to done — it'd only vanish
    ~30s later on the first scan. Running the prune here, BEFORE the
    planning webserver starts serving the tab list, means a restart
    never resurrects a done task even briefly. Connections were
    already validated at boot, so the ticket-platform call this
    needs is safe. Best-effort: any failure is logged and boot
    continues (the scan-loop cleanup is still the backstop).
    """
    service = getattr(app, 'service', None)
    cleanup = getattr(getattr(service, 'cleanup', None), 'cleanup_done_tasks', None)
    if not callable(cleanup):
        return
    try:
        cleanup()
    except Exception:
        app.logger.exception(
            'boot-time done-task cleanup failed; the scan loop will '
            'retry it on the next tick',
        )


def _reset_stuck_workspace_statuses(app) -> None:
    """Promote PROVISIONING workspaces that have valid git repos to ACTIVE.

    A kato crash during provisioning leaves the workspace status stuck at
    PROVISIONING even though all or some repos may already be cloned. The
    on-demand chat-respawn path needs an ACTIVE workspace to attach to;
    promoting the ones that have at least one valid .git clone gives them
    a correct ACTIVE label so the lazy session spawn (on the operator's
    first follow-up message) lands in a workspace that's actually ready.

    Workspaces in ERRORED state are flagged with a visible warning so the
    operator knows they need attention (re-run the task or discard the
    workspace). Best-effort: any per-workspace failure is logged and skipped.
    """
    workspace_manager = getattr(app, 'workspace_manager', None)
    if workspace_manager is None:
        return
    try:
        from kato_core_lib.data_layers.service.workspace_manager import (
            WORKSPACE_STATUS_ACTIVE,
            WORKSPACE_STATUS_ERRORED,
            WORKSPACE_STATUS_PROVISIONING,
        )
    except ImportError:
        return
    try:
        records = workspace_manager.list_workspaces()
    except Exception:
        app.logger.exception('failed to list workspaces during status reset')
        return
    promoted = 0
    for record in records:
        task_id = str(getattr(record, 'task_id', '') or '')
        if not task_id:
            continue
        status = str(getattr(record, 'status', '') or '')
        if status == WORKSPACE_STATUS_ERRORED:
            app.logger.warning(
                'workspace %s is in errored state from a previous run — '
                'operator may need to re-run the task or discard the workspace',
                task_id,
            )
            continue
        if status != WORKSPACE_STATUS_PROVISIONING:
            continue
        has_valid_repo = _provisioning_workspace_has_git_repo(
            workspace_manager, task_id, record,
        )
        if has_valid_repo:
            try:
                workspace_manager.update_status(task_id, WORKSPACE_STATUS_ACTIVE)
                app.logger.info(
                    'workspace %s promoted from provisioning to active '
                    '(repos were cloned before the previous kato process stopped)',
                    task_id,
                )
                promoted += 1
            except Exception:
                app.logger.exception(
                    'failed to promote workspace %s from provisioning to active',
                    task_id,
                )
        else:
            app.logger.warning(
                'workspace %s is stuck in provisioning state with no valid '
                'git repos — the previous clone was incomplete. '
                'Re-run the task to provision it correctly.',
                task_id,
            )
    if promoted:
        app.logger.info(
            'promoted %d workspace(s) from provisioning to active at boot',
            promoted,
        )


def _provisioning_workspace_has_git_repo(
    workspace_manager, task_id: str, record,
) -> bool:
    """True when at least one repo clone under the workspace has a ``.git`` dir."""
    for repo_id in (getattr(record, 'repository_ids', []) or []):
        try:
            repo_path = workspace_manager.repository_path(task_id, str(repo_id))
        except Exception:
            continue
        if repo_path.is_dir() and (repo_path / '.git').exists():
            return True
    return False


def _load_hooks_or_refuse(app, logger) -> None:
    """Ensure ``app.hook_runner`` is installed; load on demand if not.

    In the normal boot path, :class:`KatoCoreLib.__init__` already
    loaded hooks (so sub-services see a real runner at construction
    time) and this call is just a presence check. In test setups
    that bypass ``KatoInstance.init`` (mocking it out and supplying
    a SimpleNamespace ``app``), the loader runs here for the first
    time. Either way we end with ``app.hook_runner`` populated.

    Refuses startup on schema errors so config bugs surface at boot.
    """
    if getattr(app, 'hook_runner', None) is not None:
        return
    from kato_core_lib.hooks.config import HookConfigError, load_hooks_config
    from kato_core_lib.hooks.runner import HookRunner
    try:
        config = load_hooks_config()
    except HookConfigError as exc:
        logger.error('hooks config rejected: %s', exc)
        raise SystemExit(1) from exc
    app.hooks_config = config
    app.hook_runner = HookRunner(config, logger=logger)
    if not config.is_empty():
        points = sorted(p.value for p, hs in config.hooks_by_point.items() if hs)
        logger.info(
            'kato hooks loaded: %d point(s) configured (%s)',
            len(points), ', '.join(points),
        )


def _recover_orphan_workspaces(app) -> None:
    """Adopt out-of-band task folders dropped under ``KATO_WORKSPACES_ROOT``.

    Best-effort, runs exactly once per kato process. Failures are logged
    and swallowed so a flaky filesystem can't block startup.
    """
    recovery = getattr(app, 'workspace_recovery_service', None)
    if recovery is None:
        return
    try:
        adopted = recovery.recover_orphan_workspaces()
    except Exception:
        app.logger.exception('workspace recovery failed; continuing without it')
        return
    if adopted:
        app.logger.info(
            'recovered %d orphan workspace%s during startup',
            len(adopted),
            '' if len(adopted) == 1 else 's',
        )


def _start_planning_webserver_if_enabled(app) -> None:
    """Boot the Flask planning UI in a daemon thread inside this process.

    We run kato + webserver in the same Python process so they share the
    in-memory :class:`ClaudeSessionManager`. The webserver lives in a
    separate package (``webserver/``) but is imported here so the live
    sessions the orchestrator creates are the same ones the browser tabs
    talk to.
    """
    import os
    import threading

    if getattr(app, 'planning_flask_app', None) is not None:
        # Already serving — a setup-mode boot started the webserver before
        # the full boot fell through. Reuse the live thread; a second start
        # would only fail with "address already in use".
        return

    if str(os.environ.get('KATO_WEBSERVER_DISABLED', '')).strip().lower() in {'1', 'true', 'yes', 'on'}:
        app.logger.info('planning webserver disabled via KATO_WEBSERVER_DISABLED')
        return

    session_manager = getattr(app, 'session_manager', None)
    workspace_manager = getattr(app, 'workspace_manager', None)
    planning_session_runner = getattr(app, 'planning_session_runner', None)
    if session_manager is None and workspace_manager is None:
        # Both backends now use a workspace manager, so this only fires
        # in stripped-down setups (tests, embedded use). Nothing to
        # render → keep the webserver off.
        app.logger.info(
            'planning webserver skipped (no session_manager / workspace_manager wired)'
        )
        return

    try:
        from kato_webserver.app import create_app as _create_webserver_app
    except ImportError as exc:
        app.logger.warning(
            'planning webserver not available (%s); install ./webserver to enable', exc,
        )
        return

    host = os.environ.get('KATO_WEBSERVER_HOST', '127.0.0.1')
    port = int(os.environ.get('KATO_WEBSERVER_PORT', '5050'))
    if host not in ('127.0.0.1', 'localhost', '::1'):
        # Every security control in this webserver (the CSRF guard's "no
        # Origin/Referer = trusted local caller" exemption, the complete
        # absence of a login) assumes the socket is reachable ONLY from
        # this machine. Binding to a non-loopback address (0.0.0.0, a LAN
        # IP, ...) hands every route -- including ones that return git
        # provider / task provider API tokens verbatim, run agent prompts,
        # and approve/deny live tool-permission asks -- to anyone who can
        # reach this host on the network, with zero authentication.
        app.logger.warning(
            'planning webserver is binding to %s, not loopback -- this '
            'exposes kato\'s ENTIRE unauthenticated API (including stored '
            'provider credentials) to anything that can reach this host on '
            'the network, not just this machine. Only do this if you '
            'understand and accept that risk (e.g. behind your own '
            'authenticating reverse proxy).',
            host,
        )
    scheme, ssl_context = _resolve_webserver_tls(app.logger)
    from kato_core_lib.helpers.kato_paths_utils import kato_home_path
    flask_app = _create_webserver_app(
        session_manager=session_manager,
        workspace_manager=workspace_manager,
        planning_session_runner=planning_session_runner,
        status_broadcaster=_STATUS_BROADCASTER,
        agent_service=getattr(app, 'service', None),
        force_scan_event=_FORCE_SCAN_EVENT,
        scan_in_progress_event=_SCAN_IN_PROGRESS,
        hook_runner=getattr(app, 'hook_runner', None),
        needs_config=getattr(app, 'needs_config', False),
        # The Files pane's cached trees survive a kato restart here, so the
        # first open after one paints immediately (file_tree_cache.py).
        # ``file-trees``, not the first ``files``: trees cached before the
        # task-folder walk was bounded listed every file of a node_modules or
        # virtualenv — one task's copy was 612 MB — and a fresh directory
        # means none of those is ever served.
        file_tree_cache_dir=str(kato_home_path(
            'cache/file-trees', env_key='KATO_FILE_TREE_CACHE_DIR',
        )),
    )

    # Keep a handle to the live Flask app: the setup-mode transition
    # (``_mark_webserver_configured``) mutates its config in place once the
    # agent service exists, instead of restarting the webserver.
    app.planning_flask_app = flask_app

    # Silence Werkzeug's per-request access log — the planning UI polls
    # /api/sessions every 5s and that drowns the kato terminal in noise.
    # Errors and tracebacks still come through (they go to stderr).
    import logging as _logging
    _logging.getLogger('werkzeug').setLevel(_logging.ERROR)

    thread = threading.Thread(
        target=_serve_planning_webserver,
        args=(flask_app, host, port, app.logger, ssl_context),
        name='kato-planning-webserver',
        daemon=True,
    )
    thread.start()
    url = f'{scheme}://{host}:{port}'
    app.planning_webserver_url = url
    app.logger.info('planning webserver listening on %s', url)
    _open_browser_when_ready(_browser_url(scheme, host, port), app.logger)


def _resolve_webserver_tls(logger) -> tuple[str, tuple[str, str] | None]:
    """``(scheme, ssl_context)`` for the planning webserver.

    Enabled by default (``KATO_WEBSERVER_HTTPS=0`` opts out) — plain
    HTTP means anyone whose browser can reach the bound port (a page
    open on the operator's machine using it as a pivot, or the OS-level
    bind host if ever widened beyond loopback) can read/write everything
    kato serves, unencrypted. A loopback address can't get a CA-signed
    cert, so this generates + persists a self-signed one instead — the
    browser needs a one-time "trust this cert" click, not a restart-time
    one. Falls back to plain HTTP (never blocks startup) if the
    ``cryptography`` package is missing or the cert can't be written.
    """
    if str(os.environ.get('KATO_WEBSERVER_HTTPS', '1')).strip().lower() in {
        '0', 'false', 'no', 'off',
    }:
        return 'http', None
    from kato_core_lib.helpers.tls_cert_utils import ensure_local_tls_cert
    ssl_context = ensure_local_tls_cert(logger=logger, install_trust=True)
    return ('https', ssl_context) if ssl_context else ('http', None)


def _serve_planning_webserver(flask_app, host, port, logger, ssl_context) -> None:
    """The webserver thread: serve, and stop kato if the port stays taken."""
    _serve_flask_with_bind_retry(
        flask_app, host, port, logger, ssl_context=ssl_context,
        on_bind_failure=lambda: _stop_without_webserver(logger, port),
    )


def _serve_flask_with_bind_retry(
    flask_app, host, port, logger,
    sleep_fn=None, attempts: int = 20, ssl_context=None,
    on_bind_failure=None,
) -> None:
    """Run the Flask dev server, retrying briefly when the port is busy.

    After a kato self-restart the OS may not have released the previous
    process's listen socket yet (particularly on Windows, where process
    replacement is emulated). Werkzeug reacts to a busy port with
    ``SystemExit`` — a BaseException a plain ``except Exception`` misses —
    so both are caught and retried for ~10s before giving up loudly.

    ``load_dotenv=False``: with python-dotenv installed, Flask's ``run()``
    otherwise auto-loads ``<cwd>/.env`` into ``os.environ`` — a hidden
    config path. kato reads ONLY ``~/.kato/settings.json`` (+ shell env).

    ``ssl_context`` is the ``(cert_path, key_path)`` pair from
    ``tls_cert_utils.ensure_local_tls_cert`` — ``None`` serves plain HTTP
    (HTTPS disabled or cert generation failed; see ``_resolve_webserver_tls``).

    ``on_bind_failure`` runs once the budget is spent and the port is still
    taken (kato itself passes ``_stop_without_webserver``).
    """
    sleep = sleep_fn or time.sleep  # resolved per call, so a test can patch it
    for attempt in range(attempts):
        try:
            flask_app.run(
                host=host, port=port, debug=False, use_reloader=False,
                threaded=True, load_dotenv=False, ssl_context=ssl_context,
            )
            return
        except (OSError, SystemExit):
            if attempt == attempts - 1:
                logger.error(
                    'planning webserver could not bind %s:%s after %d '
                    'attempts — is another kato still running?',
                    host, port, attempts,
                )
                if on_bind_failure is not None:
                    on_bind_failure()
                return
            sleep(0.5)
        except Exception:
            logger.exception('planning webserver crashed')
            return


def _stop_without_webserver(logger, port) -> None:
    """Exit: another program holds the planning webserver's port.

    Carrying on without the webserver is not a degraded kato — it is a SECOND
    kato. Same ``~/.kato``, same scan loop: two agents picking up one task and
    posting the same comments twice, with no UI to approve anything from. A
    desktop app started while ``kato up`` ran in a terminal did exactly that,
    behind a blank window. ``KATO_WEBSERVER_DISABLED`` remains the way to run
    without a UI on purpose.
    """
    logger.error(
        'stopping: port %s is taken — most likely by another kato (a '
        'terminal `kato up`, or the desktop app). Stop that one, or give '
        'this one another port with KATO_WEBSERVER_PORT.',
        port,
    )
    _exit_now(1)


def _browser_url(scheme: str, host: str, port: int) -> str:
    """The URL to hand the BROWSER, which is not always the bind address.

    kato binds ``127.0.0.1`` — the literal loopback address — and that is
    the right thing to bind. But on Windows the browser frequently cannot
    load ``http://127.0.0.1:<port>``, while ``http://localhost:<port>``
    to the very same socket works: proxy-bypass rules, IPv6 preference
    and some security software all treat the literal address differently
    from the name. Operators saw a blank tab and assumed kato had failed
    to start.

    So the bind stays numeric and only the DISPLAYED/opened URL uses the
    hostname. ``localhost`` resolves to loopback, so this widens nothing:
    the socket is still reachable only from this machine. A non-loopback
    bind (the operator explicitly exposed kato) is passed through
    untouched — rewriting that to ``localhost`` would open a tab pointing
    at the wrong host entirely.
    """
    if host in ('127.0.0.1', '::1'):
        return f'{scheme}://localhost:{port}'
    return f'{scheme}://{host}:{port}'


def _open_browser_when_ready(url: str, logger) -> None:
    """Wait until the planning webserver answers, then open the browser tab.

    Off by default in CI / headless setups: set ``KATO_OPEN_BROWSER=0`` to
    skip. The poll runs in a daemon thread so kato's main loop never waits
    on the browser opening.
    """
    import os
    import threading
    import webbrowser

    if str(os.environ.get('KATO_OPEN_BROWSER', '1')).strip().lower() in {'0', 'false', 'no', 'off'}:
        return

    def _wait_and_open() -> None:
        if not _wait_for_planning_ui_healthz(url, logger=logger):
            logger.warning('planning webserver never answered /healthz; not opening browser')
            return
        try:
            webbrowser.open_new_tab(url)
        except Exception:
            logger.exception('failed to open planning UI in browser')

    threading.Thread(
        target=_wait_and_open,
        name='kato-open-browser',
        daemon=True,
    ).start()


#: Seconds between autonomous task scans. Change it here. ``0`` = manual-only.
#: Rate-limit note: at 16+ parallel PR-lookups a tick this is ~1152 req/hour
#: against Bitbucket's ~1000/hour (30s was 1920 and tripped it). Raise this
#: first if you see 429s.
DEFAULT_SCAN_INTERVAL_SECONDS = 50.0


#: How long a graceful shutdown may take before kato stops waiting for it.
#: Cleanup terminates live agent subprocesses, and one that ignores its
#: terminate leaves the operator holding a Ctrl+C that did nothing.
SHUTDOWN_GRACE_SECONDS = 8.0


#: The desktop app sets this on the kato it starts. A graceful shutdown then
#: says ``DESKTOP_QUIT_MARKER`` on stderr, and the app quits with its kato
#: instead of reporting a service that stopped (``desktop/src-tauri``'s
#: ``QUIT_MARKER``, pinned equal by a test). A terminal user never sees it.
DESKTOP_APP_ENV_KEY = 'KATO_DESKTOP_APP'
DESKTOP_QUIT_MARKER = 'KATO-QUIT'


#: How long the final log flush may take before the process leaves without it.
#: ``logging.shutdown()`` acquires every handler's lock, and any thread can be
#: holding one — see ``_emit_raw``.
FLUSH_GRACE_SECONDS = 2.0


def _emit_raw(text: str) -> None:
    """Write to stderr WITHOUT touching the logging module.

    Nothing on the shutdown path may go through ``logging``. Every handler
    guards itself with a lock, and kato logs from many threads at once (the
    idle spinner, webserver request threads, the watchers, agent readers). A
    SIGINT that lands while one of them holds that lock leaves the handler
    blocking on it forever — and because the handler never reaches its own
    ``os._exit``, no amount of further Ctrl+C helps. Reproduced 5 times out
    of 5: the process was still alive 20s after the signal.

    Writing to ``sys.stderr`` directly is fine and is what callers see (and
    what the shutdown-responsiveness tests capture): it is only the logging
    module's own handler locks that another thread holds for an unbounded
    time. ``os.write`` on fd 2 is the fallback for a stderr that has been
    closed or replaced with something broken.
    """
    try:
        sys.stderr.write(text)
        sys.stderr.flush()
        return
    except Exception:
        pass
    try:
        os.write(2, text.encode('utf-8', 'replace'))
    except Exception:
        # A closed or redirected stderr must never turn Ctrl+C into a crash.
        pass


#: The terminal's line settings as they were BEFORE kato (or any child) touched
#: them: ``(fd, termios_attrs)`` or ``None``. An agent CLI puts the terminal
#: into raw / no-echo mode for its own UI; on a clean exit it restores it, but a
#: killed-abruptly child cannot — leaving the operator's shell with no echo
#: until they run ``reset``. kato owns the terminal for the whole run, so it
#: snapshots the pristine mode once at boot and restores it on EVERY exit path,
#: however kato stops. Reported as "the terminal is broken — I don't see what I
#: type" after a forced shutdown.
_ORIGINAL_TERMINAL: tuple[int, object] | None = None


def _snapshot_terminal(fd: int | None = None) -> None:
    """Remember the terminal's line settings, once, before anything changes them.

    ``fd`` is for tests; in production it scans the real std streams for the
    controlling terminal.
    """
    global _ORIGINAL_TERMINAL
    if os.name == 'nt':
        return  # POSIX termios only; Windows consoles don't break this way.
    try:
        import termios  # noqa: PLC0415 - optional, POSIX-only
        if fd is not None:
            if os.isatty(fd):
                _ORIGINAL_TERMINAL = (fd, termios.tcgetattr(fd))
            return
        for stream in (sys.__stdin__, sys.__stderr__, sys.__stdout__):
            candidate = getattr(stream, 'fileno', lambda: -1)()
            if candidate is not None and candidate >= 0 and os.isatty(candidate):
                _ORIGINAL_TERMINAL = (candidate, termios.tcgetattr(candidate))
                return
    except Exception:
        _ORIGINAL_TERMINAL = None


def _restore_terminal() -> None:
    """Put the terminal back the way it was at boot — best-effort, never raises.

    Called from every exit path. Restores the saved line discipline (so echo
    and cooked-mode input return) and re-shows the cursor + clears any pending
    SGR, which an interrupted agent UI may have left off.
    """
    if _ORIGINAL_TERMINAL is None:
        return
    fd, attrs = _ORIGINAL_TERMINAL
    try:
        import termios  # noqa: PLC0415 - optional, POSIX-only
        termios.tcsetattr(fd, termios.TCSADRAIN, attrs)
    except Exception:
        pass
    try:
        # Show the cursor and reset colours, in case the killed UI hid them.
        os.write(fd, b'\x1b[?25h\x1b[0m')
    except Exception:
        pass


def _exit_now(code: int) -> None:
    """Leave the process without waiting for interpreter teardown.

    ``raise SystemExit`` is not enough, and this is the whole reason Ctrl+C
    still looked ignored after the graceful path was already bounded:
    ``ThreadPoolExecutor`` workers have been NON-daemon since Python 3.9, and
    ``concurrent.futures`` registers an exit hook that JOINS them. So a scan
    task in flight — a git clone, a provider call, a whole agent run — holds
    the interpreter open after the main thread has unwound, silently, for as
    long as that task takes. Measured: handler done at 0.5s, process alive
    until 12.1s for a 12s worker.

    Nothing is lost by skipping teardown. Cleanup has already stopped the
    watchers and the agent subprocesses, kato's state is written with atomic
    writes as it goes, and the log handlers are flushed just below.

    A seam, not a bare ``os._exit``: the shutdown handler is called directly
    by tests, and a real exit there would take the test runner with it.

    The flush is BOUNDED for the same reason the handler no longer logs:
    ``logging.shutdown()`` acquires every handler's lock, so a thread stuck
    mid-write would hold the exit open indefinitely. Losing the last few log
    lines is strictly better than not exiting.
    """
    _restore_terminal()
    run_with_deadline(
        _flush_log_handlers,
        seconds=FLUSH_GRACE_SECONDS,
        default=None,
        on_timeout=lambda: _emit_raw(
            'log flush timed out — exiting without it.\n',
        ),
    )
    os._exit(code)


def _flush_log_handlers() -> None:
    """Push buffered log records out before the process leaves abruptly.

    ``os._exit`` skips ``logging.shutdown()``, so without this the last lines
    of a shutdown — including anything cleanup complained about — could be
    lost in a handler's buffer.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass
    try:
        logging.shutdown()
    except Exception:
        pass


def _register_shutdown_hook(app) -> None:
    # Remember the terminal's pristine line settings before any agent CLI puts
    # it into raw mode, so every exit path can hand the operator's shell back
    # with echo intact (see ``_restore_terminal``). Registered once, at boot,
    # before chat sessions spawn.
    _snapshot_terminal()
    #: Set by the first signal. A second one means the operator is still
    #: pressing Ctrl+C at a process that has not died — they get an immediate
    #: exit rather than a longer wait.
    shutting_down = threading.Event()

    def _cleanup():
        # FIRST, while the agents still run: which of them were working, so
        # the next start resumes them. Stopping them below would otherwise be
        # recorded as "nothing was running".
        recorder = getattr(app, 'running_agents_recorder', None)
        if recorder is not None:
            try:
                recorder.record_final()
            except Exception:
                app.logger.exception('could not record the working agents')
        for attr in (
            'resume_prompt_watcher',
            'comment_run_watcher',
            'lid_awake_service',
            'permission_auto_resolver',
        ):
            watcher = getattr(app, attr, None)
            if watcher is None:
                continue
            try:
                watcher.stop()
            except Exception:
                app.logger.exception('error stopping %s', attr)
        service = getattr(app, 'service', None)
        if service is not None:
            try:
                service.shutdown()
            except Exception:
                app.logger.exception('error during shutdown cleanup')

    def _shutdown(signum, frame):
        if shutting_down.is_set():
            # Second Ctrl+C. Do NOT go back through cleanup — that is what
            # is already stuck. os._exit skips interpreter teardown, which
            # is the point: nothing here can block it.
            # NO logging here, and nothing buffered: this is the escape hatch
            # for a first Ctrl+C that is already stuck, so it must not be able
            # to block on anything. ``app.logger.warning`` used to run first
            # and could itself wait on a handler lock held by another thread,
            # which made the force-exit as unreliable as the path it rescues.
            _emit_raw(
                'second shutdown signal — exiting immediately, '
                'cleanup skipped.\n',
            )
            # Still put the terminal back, even on the escape hatch — it is one
            # best-effort syscall, so it cannot reintroduce the hang this path
            # exists to bypass.
            _restore_terminal()
            os._exit(130)
            # Unreachable in production — os._exit does not return. Explicit
            # so the escalation cannot fall through into the graceful path it
            # exists to bypass.
            return
        shutting_down.set()
        # SAY SOMETHING, IMMEDIATELY, ON THE TERMINAL.
        #
        # Cleanup can take seconds, and until this line existed the operator
        # got NO acknowledgement in that window: the idle spinner had just
        # repainted its "Idle · next scan in Ns" line, the shutdown went to
        # the logger, and Ctrl+C looked ignored. Reported as "i cannot ctrl+c
        # to stop kato" — for a process that was, in fact, stopping.
        #
        # Written straight to stderr rather than through the logger: this has
        # to appear even if logging is configured away, and it has to clear
        # the inline status line first or it lands on top of the spinner.
        try:
            if supports_inline_status(sys.stderr):
                clear_inline_status(sys.stderr)
        except Exception:
            # A closed / redirected stderr must never turn Ctrl+C into a
            # crash. The shutdown below proceeds regardless.
            pass
        _emit_raw(
            'stopping kato… (press Ctrl+C again to force an immediate exit)\n',
        )
        if os.environ.get(DESKTOP_APP_ENV_KEY):
            # The Shut down button inside the desktop app: the app goes too.
            _emit_raw(f'{DESKTOP_QUIT_MARKER}\n')
        # BOUNDED. Cleanup used to run inline in the handler, so a session
        # whose subprocess would not terminate held the whole shutdown open
        # and Ctrl+C looked broken. On timeout kato exits anyway — the
        # workspace state is on disk, and a hung child is the OS's to reap.
        run_with_deadline(
            _cleanup,
            seconds=SHUTDOWN_GRACE_SECONDS,
            default=None,
            on_timeout=lambda: _emit_raw(
                f'graceful shutdown exceeded {SHUTDOWN_GRACE_SECONDS}s — '
                'exiting anyway.\n',
            ),
        )
        # NOT ``raise SystemExit`` — see ``_exit_now``. Unwinding the main
        # thread is not the same as ending the process while a pool worker is
        # still running, and that difference is what the operator experiences
        # as "I still can't kill kato up with Ctrl+C".
        _exit_now(0)

    # SIGINT works on every supported platform. SIGTERM works on POSIX
    # but Windows refuses to install a Python handler for it (and
    # delivers TerminateProcess instead) — register defensively so
    # kato boots cleanly on Windows shells too.
    signal.signal(signal.SIGINT, _shutdown)
    try:
        signal.signal(signal.SIGTERM, _shutdown)
    except (AttributeError, ValueError):
        app.logger.debug(
            'SIGTERM handler not installable on this platform; '
            'relying on SIGINT for graceful shutdown',
        )


def _mark_interrupted_review_loops(app) -> None:
    """Close review loops the previous kato process left running.

    A loop's thread dies with its process, so its saved state still says
    "running" — and the header would show a loop that is not happening. It is
    recorded as interrupted, never resumed: the chat it was waiting on is gone,
    and running again is the operator's call. Best-effort: never aborts boot.
    """
    service = getattr(app, 'service', None)
    loops = getattr(service, 'review_loops', None)
    if loops is None:
        return
    from kato_core_lib.data_layers.service.review_loop_adapters import (
        mark_interrupted_review_loops,
    )
    try:
        closed = mark_interrupted_review_loops(loops)
    except Exception:
        app.logger.exception('failed to close interrupted review loops at boot')
        return
    if closed:
        app.logger.info(
            'marked %d review loop(s) interrupted by the restart', closed,
        )


def _mark_interrupted_plan_queues(app) -> None:
    """Boot: a plan that was running is paused, a proposal in progress failed.

    Nothing the previous process had in motion carries on unasked — the
    operator presses Run again. Best-effort: never aborts boot.
    """
    queue = getattr(getattr(app, 'service', None), 'plan_queue', None)
    if queue is None:
        return
    from kato_core_lib.data_layers.service.plan_queue.wiring import (
        mark_interrupted_plan_queues,
    )
    try:
        mark_interrupted_plan_queues(queue)
    except Exception:
        app.logger.exception('failed to pause interrupted plan queues at boot')


def _start_plan_queue(app) -> None:
    """Bind the plan queue's launcher (the webserver's local-task starter)
    and start its background tick. Without a webserver nothing is launched:
    plans are still tracked, but no step is started. Best-effort."""
    queue = getattr(getattr(app, 'service', None), 'plan_queue', None)
    if queue is None:
        return
    try:
        flask_app = getattr(app, 'planning_flask_app', None)
        if flask_app is not None:
            from kato_webserver.plan_queue_launcher import LocalStepLauncher
            step_source = getattr(app.service, 'plan_step_source', None)
            queue.bind_launcher(LocalStepLauncher(
                flask_app,
                announce_task=step_source.announce if step_source is not None else None,
            ))
            dependencies = getattr(app.service, 'task_dependencies', None)
            if dependencies and flask_app.config.get('LOCAL_TASK_STARTER'):
                dependencies.start(flask_app.config['LOCAL_TASK_STARTER'].start)
        queue.start()
    except Exception:
        app.logger.exception('failed to start the plan queue')


def _requeue_stuck_comments(app) -> None:
    """Re-queue local comments orphaned IN_PROGRESS by the last restart.

    Without this a comment whose agent was mid-run when kato stopped
    stays IN_PROGRESS forever: the scan-loop drain only re-dispatches
    QUEUED comments, and lazy resume (see the boot comment above
    ``_start_planning_webserver_if_enabled``) means the chat session
    is not respawned at boot — so the thread sits unaddressed and its
    tab stays "Claude: sleeping". Flipping it back to QUEUED lets the
    next scan tick pick it up and respawn the session. Best-effort:
    a failure here must never abort boot.
    """
    service = getattr(app, 'service', None)
    requeue = getattr(getattr(service, 'comment_runs', service), 'requeue_stuck_in_progress_comments', None)
    if not callable(requeue):
        return
    try:
        requeued = requeue()
    except Exception:
        app.logger.exception(
            'failed to requeue stuck in-progress comments at boot',
        )
        return
    if requeued:
        app.logger.info(
            'requeued %d comment(s) stuck in-progress from the previous '
            'run; _start_pending_comment_work will dispatch them next',
            len(requeued),
        )


def _log_known_session_ids(app) -> None:
    """Log every known Claude session id at kato startup.

    Operators use these IDs to cross-reference ``claude /status``
    output, find JSONL histories on disk, and diagnose stale state.
    Best-effort: any failure here must never abort boot.
    """
    service = getattr(app, 'service', None)
    session_manager = getattr(service, '_session_manager', None)
    if session_manager is None:
        return
    try:
        records = session_manager.list_records()
    except Exception:
        app.logger.exception('failed to list session records at boot')
        return
    if not records:
        app.logger.info('no known Claude session ids at startup')
        return
    lines = []
    for record in records:
        task_id = str(getattr(record, 'task_id', '') or '').strip()
        sid = read_session_id_from(record)
        if task_id and sid:
            lines.append(f'  task {task_id}: session id {sid}')
    if lines:
        app.logger.info(
            'known Claude session ids at startup:\n%s', '\n'.join(lines),
        )
    else:
        app.logger.info('no Claude session ids recorded at startup')


def _start_pending_comment_work(app) -> None:
    """At boot, immediately start the agent on every task that has a
    queued comment — don't make the operator wait for the first scan
    tick (startup delay + scan interval).

    Runs straight after ``_requeue_stuck_comments`` so a comment
    orphaned IN_PROGRESS by the previous run (now flipped back to
    QUEUED) is dispatched in the same boot pass: kato spawns/resumes
    the session and works on the comment right away instead of the
    tab sitting on "kato working" until a scan tick happens to come
    round. Best-effort: a failure here must never abort boot — the
    scan loop's own drain remains the backstop.
    """
    service = getattr(app, 'service', None)
    drain = getattr(getattr(service, 'comment_runs', service), 'drain_all_queued_task_comments', None)
    if not callable(drain):
        return
    try:
        started = drain()
    except Exception:
        app.logger.exception(
            'failed to dispatch queued comments at boot',
        )
        return
    if started:
        app.logger.info(
            'started agent work on %d task(s) with queued comments at boot',
            len(started),
        )


def _start_pending_comment_work_after_ui(app) -> None:
    """Dispatch queued comments after the planning UI has had first shot.

    The actual drain can spawn Claude sessions. Keep it off the boot
    path so a restart serves the UI first, then resumes queued local
    comment work in the background.
    """
    thread = threading.Thread(
        target=lambda: _start_pending_comment_work_when_ui_ready(app),
        name='kato-start-pending-comments',
        daemon=True,
    )
    thread.start()


def _start_pending_comment_work_when_ui_ready(app) -> None:
    url = str(getattr(app, 'planning_webserver_url', '') or '')
    if url and not _wait_for_planning_ui_healthz(url, logger=app.logger):
        app.logger.warning(
            'planning UI did not answer /healthz before queued-comment '
            'startup drain; dispatching queued comments anyway',
        )
    _start_pending_comment_work(app)


def _wait_for_planning_ui_healthz(
    url: str,
    *,
    timeout: float = 15.0,
    logger,
) -> bool:
    """Poll ``<url>/healthz`` until it answers or ``timeout`` elapses.

    Returns True once the endpoint responds, False on timeout. Callers
    decide what to log / do on timeout.
    """
    import urllib.error
    import urllib.request

    ssl_context = _healthz_ssl_context()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(
                f'{url}/healthz', timeout=1, context=ssl_context,
            ):
                return True
        except (urllib.error.URLError, OSError):
            time.sleep(0.25)
    return False


def _healthz_ssl_context():
    """An SSL context trusting ONLY kato's own generated local CA
    (never a blanket "skip verification") — this poll hits our own
    just-started ``https://127.0.0.1:.../healthz``, whose leaf cert is
    signed by that CA, not self-signed, so the CA (not the leaf) is the
    correct trust anchor. Returns None (default verification) when the
    CA doesn't exist yet — the normal state for plain-HTTP mode, where
    ``context`` is unused anyway. Best-effort: any read failure also
    falls back to None.
    """
    try:
        from kato_core_lib.helpers.tls_cert_utils import ca_paths
        ca_cert_path, _ca_key_path = ca_paths()
        if not ca_cert_path.is_file():
            return None
        import ssl
        return ssl.create_default_context(cafile=str(ca_cert_path))
    except Exception:
        return None


def _warm_up_repository_inventory(app) -> None:
    service = getattr(app, 'service', None)
    warm_up = getattr(service, 'warm_up_repository_inventory', None)
    if callable(warm_up):
        warm_up()


#: How often the trash reaper frees detached workspaces, and how long one
#: pass may run. Deleting a task now RENAMES its folder into the workspaces
#: root's ``.trash`` (O(1), ~0.1ms) and returns; this is what actually frees
#: the bytes. Slowness here costs nobody anything — but it must run, or
#: ``.trash`` grows without bound.
_TRASH_REAP_INTERVAL_SECONDS = 20.0
_TRASH_REAP_BUDGET_SECONDS = 10.0


def _start_workspace_trash_reaper(app) -> None:
    """Free the bytes of workspaces that delete detached.

    Daemon thread, best-effort: a failure here leaves the bytes on disk for
    the next pass and never affects a delete, which has already returned.
    """
    workspace_manager = getattr(app, 'workspace_manager', None)
    reap = getattr(workspace_manager, 'reap_trash', None)
    if not callable(reap):
        return

    def _loop() -> None:
        while True:
            try:
                freed = reap(budget_seconds=_TRASH_REAP_BUDGET_SECONDS)
                if freed:
                    app.logger.info(
                        'freed %d deleted workspace(s) from disk', freed,
                    )
            except Exception:
                app.logger.exception(
                    'workspace trash reap failed; retrying next pass',
                )
            time.sleep(_TRASH_REAP_INTERVAL_SECONDS)

    threading.Thread(
        target=_loop, name='kato-workspace-reaper', daemon=True,
    ).start()


def _start_resume_prompt_watcher(app) -> None:
    """Background writer for per-task ``<workspace>/resume_prompt.md``.

    Polls live sessions every few seconds; whenever a Claude turn
    ends (a fresh ``result`` event lands in the session's recent-
    events buffer) it rewrites the markdown snapshot. The file is
    paste-into-Cursor-ready, so the operator can hand off the task
    to another agent without losing context.

    Best-effort: failure to start the watcher logs but doesn't
    block kato boot — kato runs fine without resume_prompt.md.
    """
    session_manager = getattr(app, 'session_manager', None)
    workspace_manager = getattr(app, 'workspace_manager', None)
    if session_manager is None or workspace_manager is None:
        app.logger.info(
            'resume_prompt watcher not started: session or workspace '
            'manager is not wired (headless / partial init)',
        )
        return
    try:
        from kato_core_lib.data_layers.service.resume_prompt_watcher import (
            build_and_start_resume_prompt_watcher,
        )
        watcher = build_and_start_resume_prompt_watcher(
            session_manager=session_manager,
            workspace_manager=workspace_manager,
        )
    except Exception:
        app.logger.exception(
            'failed to start resume_prompt watcher; kato will continue '
            'without auto-updated resume_prompt.md files',
        )
        return
    # Stash on the app so the shutdown hook can stop it cleanly.
    app.resume_prompt_watcher = watcher


def _start_comment_run_watcher(app) -> None:
    """Always-on, browser-independent drain of local comment runs.

    The ticket-scan loop's comment drain is gated by
    ``scan_interval_seconds`` (~50s, and disabled at 0) and the live
    SSE path only fires when a browser tab is watching that task — so a
    queued comment whose prior turn ended with no tab open was stranded.
    This watcher ticks the service's EXISTING advance/drain primitives
    every couple of seconds regardless, so the next comment starts
    promptly and the last one never hangs. Best-effort: a failure to
    start logs but never blocks boot — the scan-loop drain stays a
    backstop.
    """
    service = getattr(app, 'service', None)
    if service is None:
        return
    try:
        from kato_core_lib.data_layers.service.comment_run_watcher import (
            build_and_start_comment_run_watcher,
        )
        app.comment_run_watcher = build_and_start_comment_run_watcher(
            service=service,
        )
    except Exception:
        app.logger.exception(
            'failed to start comment-run watcher; queued comments will '
            'still drain via the scan loop / live SSE, just less promptly',
        )


def _start_permission_auto_resolver(app) -> None:
    """Answer remembered permissions with no browser open.

    The UI stops polling while its page is hidden, and there is no page at all
    with the lid closed, so this cannot wait to be asked. Best-effort: a failure
    only means a remembered answer waits for the UI, as it used to.
    """
    flask_app = getattr(app, 'planning_flask_app', None)
    if flask_app is None:
        return
    try:
        from kato_webserver.permission_auto_resolver import (
            build_and_start_permission_auto_resolver,
        )
        app.permission_auto_resolver = build_and_start_permission_auto_resolver(flask_app)
    except Exception:
        app.logger.exception('failed to start the permission auto-resolver')


def _start_lid_awake(app) -> None:
    """Keep the Mac awake with the lid closed, if the operator asked for it.

    Runs even with the setting off, to clean up after a kato that crashed
    while holding sleep off, and before connections are validated: opening the
    laptop offline must not switch this off. Best-effort: a failure to start
    only means the lid sleeps the computer as usual, and the watchdog still
    covers a crash.
    """
    try:
        from kato_core_lib.data_layers.service.lid_awake.wiring import (
            build_and_start_lid_awake_service,
        )
        app.lid_awake_service = build_and_start_lid_awake_service(
            session_manager=getattr(app, 'session_manager', None),
        )
        flask_app = getattr(app, 'planning_flask_app', None)
        if flask_app is not None:
            flask_app.config['LID_AWAKE_SERVICE'] = app.lid_awake_service
    except Exception:
        app.logger.exception('failed to start the lid-closed service')


def _task_scan_settings(cfg: DictConfig) -> float:
    task_scan_cfg = cfg.kato.get('task_scan', {}) or {}
    return float(
        task_scan_cfg.get('scan_interval_seconds', DEFAULT_SCAN_INTERVAL_SECONDS),
    )


def _wait_for_boot_ready(
    ready_event: threading.Event, *, poll_seconds: float = 1.0,
) -> None:
    """Block until ``ready_event`` is set, polling so the main thread stays
    responsive to SIGINT/SIGTERM (the shutdown handler runs on this thread)
    instead of blocking uninterruptibly on a bare ``wait()``."""
    while not ready_event.wait(timeout=poll_seconds):
        continue


SCAN_STARTED_TEXT = 'Scanning for new tasks and reviews'
SCAN_FINISHED_TEXT = 'Scan complete'
_SCAN_STATUS_LOGGER = 'kato.workflow.scan'


def _publish_scan_status(message: str) -> None:
    """To the UI's status feed only — the broadcaster, not the logger, so no
    line lands on the terminal or in the log file."""
    _STATUS_BROADCASTER.publish(level='INFO', logger_name=_SCAN_STATUS_LOGGER, message=message)

def _run_task_scan_loop(
    app,
    *,
    scan_interval_seconds: float,
    sleep_fn=time.sleep,
    max_cycles: int | None = None,
    force_scan_event: threading.Event | None = None,
    ready_event: threading.Event | None = None,
) -> None:
    job = ProcessAssignedTasksJob()
    job.initialized(app)
    # Manual-scan mode: ``scan_interval_seconds <= 0`` means "no
    # auto-poll". Kato stays alive and serves the webserver, but
    # no autonomous scan ever runs — every task pickup / review-
    # comment check has to be triggered by the operator via the
    # UI ("Scan now" in the tab strip, "Sync" on a task header,
    # or POST /api/scan/trigger). This is the default: the auto-
    # poll was hammering Bitbucket / GitHub / GitLab every 30s
    # with N parallel PR-lookups per (task × repo) and tripping
    # rate limits on multi-repo accounts. The operator can opt
    # the loop back in by setting ``scan_interval_seconds > 0``
    # in config or via the ``KATO_SCAN_INTERVAL_SECONDS`` env.
    #
    # The force-scan path (POST /api/scan/trigger) still works
    # without the loop because the webserver invokes
    # ``ProcessAssignedTasksJob.run()`` directly on the request
    # thread — see ``_register_scan_trigger_route``.
    if scan_interval_seconds <= 0:
        app.logger.info(
            'Autonomous scan loop disabled (scan_interval_seconds=%s). '
            'Use the UI "Scan now" / "Sync" buttons or '
            'POST /api/scan/trigger to run a scan on demand.',
            scan_interval_seconds,
        )
        return
    if ready_event is not None:
        # UI-first boot: block until the background finalize (connection
        # validation + reconciliation) is done before the first scan. If it
        # never completes we park here indefinitely — the webserver keeps
        # serving and the UI shows the validation error.
        _wait_for_boot_ready(ready_event)

    cycles = 0
    while True:
        if force_scan_event is not None:
            force_scan_event.clear()
        _SCAN_IN_PROGRESS.set()
        # A scan every few seconds is not news: it spins on the terminal's one
        # status line (two new lines per scan filled the terminal), and its
        # start/end reach only the UI's status feed. What a scan DOES — a task
        # picked up, a failure — still logs as a line of its own.
        _publish_scan_status(SCAN_STARTED_TEXT)
        try:
            with spinning_status(SCAN_STARTED_TEXT):
                job.run()
            _publish_scan_status(SCAN_FINISHED_TEXT)
        except Exception:
            app.logger.warning(
                'task scan failed; retrying in %s seconds',
                scan_interval_seconds,
            )
        finally:
            _SCAN_IN_PROGRESS.clear()

        cycles += 1
        if max_cycles is not None and cycles >= max_cycles:
            return
        _idle_with_heartbeat(
            scan_interval_seconds,
            logger=app.logger,
            sleep_fn=sleep_fn,
            force_scan_event=force_scan_event,
        )


def _idle_with_heartbeat(
    interval_seconds: float,
    *,
    logger,
    sleep_fn=time.sleep,
    heartbeat_seconds: float = 5.0,
    force_scan_event: threading.Event | None = None,
) -> None:
    """Sleep ``interval_seconds`` between scan ticks.

    The terminal sees a single inline-status line that updates in place
    via carriage-return; no new lines per heartbeat. The planning UI's
    SSE feed sees one heartbeat entry per ``heartbeat_seconds`` chunk so
    the status bar shows a live countdown — published directly to the
    broadcaster (bypassing the Python logger so it doesn't double-print
    to stderr).

    The loop is driven by chunk count, not wall-clock, so a mocked
    ``sleep_fn`` in tests doesn't have to also patch ``time.monotonic``.
    """
    del logger  # unused: we publish to the broadcaster directly now
    total = float(interval_seconds)
    if total <= 0:
        return
    step = max(1.0, float(heartbeat_seconds))
    use_spinner = supports_inline_status()
    remaining = total
    while remaining > 0:
        if force_scan_event is not None and force_scan_event.is_set():
            break
        chunk = step if remaining >= step else remaining
        countdown = int(round(remaining))
        # Push the heartbeat to the SSE feed only — the broadcaster bypasses
        # the Python logger so no new line lands on the terminal.
        _STATUS_BROADCASTER.publish(
            level='INFO',
            logger_name='kato.heartbeat',
            message=f'Idle · next scan in {countdown}s',
        )
        if use_spinner:
            # Carriage-return spinner with countdown — single inline line
            # the terminal updates in place every chunk.
            sleep_with_countdown_spinner(
                chunk,
                status_text='Idle · next scan in',
                countdown_seconds=countdown,
                sleep_fn=sleep_fn,
            )
        else:
            # Use event.wait so a force-scan request wakes the loop
            # immediately instead of waiting out the full chunk.
            if force_scan_event is not None:
                force_scan_event.wait(timeout=chunk)
            else:
                sleep_fn(chunk)
        remaining -= chunk


if __name__ == '__main__':
    raise SystemExit(main())
