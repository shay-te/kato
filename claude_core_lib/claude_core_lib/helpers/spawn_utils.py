"""Shared subprocess-spawn helpers for the Claude one-shot + streaming paths.

``ClaudeCliClient`` (one-shot ``claude -p``) and ``StreamingClaudeSession``
(long-lived ``claude -p --output-format stream-json``) build nearly the
same argv and the same subprocess environment. The pieces that are
genuinely identical live here so the two stay in lockstep; the bits that
legitimately differ (leading ``-p`` / stream flags, resume-vs-session-id
pinning, the read-only allowlist merge) stay per-class.

No peer core-lib imports at module load: the ``sandbox_core_lib`` calls
are imported lazily inside the functions so the tests that patch
``sandbox_core_lib.sandbox_core_lib.manager.<name>`` /
``...system_prompt.compose_system_prompt`` keep working unchanged.
"""

from __future__ import annotations

import os

from utils_core_lib.utils_core_lib.text_utils import normalized_text
from claude_core_lib.claude_core_lib.helpers.model_ids import model_flags


def build_claude_subprocess_env(
    overrides: dict[str, str] | None = None,
) -> dict[str, str]:
    """Copy ``os.environ`` and apply the headless-Claude invariant.

    Returns a fresh dict: ``os.environ`` copied, then ``overrides``
    applied (streaming threads per-session env down this way), then
    ``CLAUDE_CODE_NONINTERACTIVE`` set-default'd to ``'1'`` so Claude
    forces JSON to stdout and never blocks on a TTY. ``setdefault``
    runs last so an explicit override of that key is honoured.
    """
    env = os.environ.copy()
    if overrides:
        env.update(overrides)
    env.setdefault('CLAUDE_CODE_NONINTERACTIVE', '1')
    return env


def append_model_effort_flags(
    command: list[str],
    *,
    model: str,
    max_turns: int | None,
    effort: str,
) -> None:
    """Append ``--model`` / ``--max-turns`` / ``--effort`` when set.

    ``max_turns`` is only emitted when present AND positive (the
    one-shot client coerces non-positive values to ``None`` up front,
    so this guard is a no-op there and the real filter for the
    streaming path which accepts a raw int).
    """
    command.extend(model_flags(model))
    if max_turns is not None and max_turns > 0:
        command.extend(['--max-turns', str(max_turns)])
    if effort:
        command.extend(['--effort', effort])


def build_appended_system_prompt(
    *,
    lessons_path: str,
    docker_mode_on: bool,
    logger,
    cwd: str = '',
    extra_system_prompt: str = '',
    git_access: str = '',
) -> str:
    """Compose the single ``--append-system-prompt`` value.

    Joins the task-folder boundary, the learned lessons, and (when docker
    mode is on) the sandbox addendum into one string — the
    Claude CLI takes a single ``--append-system-prompt``. Returns ``''`` when
    the composer produces nothing. Identical wiring for both spawn paths.

    ``cwd`` is the session's working directory. When it sits inside a known
    task folder, the system prompt carries the persistent boundary for that
    folder — every launch, new or resumed, one-shot or streaming. That rule
    used to ride only in the first user message, which a resumed session never
    receives and a long conversation summarises away, so the operator had to
    keep re-explaining it by hand.

    ``extra_system_prompt`` is the host's own standing guidance, appended
    last. It rides here for the same reason as the boundary: a rule that must
    hold for the whole task cannot live in a first message.

    ``git_access`` is the level the spawn's deny list was built at (already
    effective — see ``command_floor.effective_git_access``). At local access
    the agent is told what it may now run, rendered from the same tuples as
    the deny list, so the prompt can never promise what the floor refuses.
    It sits BEFORE the host's guidance so the operator's own standing text
    still has the last word.
    """
    from agent_core_lib.agent_core_lib.helpers.command_floor import (
        git_access_prompt_text,
    )
    from agent_core_lib.agent_core_lib.helpers.agent_prompt_utils import (
        task_boundary_system_block,
        task_folder_for,
    )
    from agent_core_lib.agent_core_lib.helpers.lessons_doc_utils import (
        lessons_skills_directory,
        read_lessons_file,
    )
    from agent_core_lib.agent_core_lib.helpers.task_skills import required_skill_paths
    from sandbox_core_lib.sandbox_core_lib.system_prompt import compose_system_prompt

    lessons_text = read_lessons_file(lessons_path, logger=logger)
    if lessons_text:
        required = required_skill_paths(lessons_path, cwd)
        if required:
            folder = lessons_skills_directory(lessons_path)
            names = ', '.join(os.path.relpath(path, folder) for path in required)
            lessons_text += f'Required after the index (under {folder}): {names}. Read each in full.\n'
    # Named as an exception only when its directive was actually emitted, so
    # the boundary never lists a file the agent was not told to open. It
    # lives OUTSIDE the task folder by design (the lessons file is shared
    # across tasks), and exact-path tool access to it is exactly
    # what the host's scope checks exempt — entering its folder is not.
    outside_files = [lessons_path] if lessons_text else []
    task_boundary = task_boundary_system_block(
        task_folder_for(cwd), outside_files=outside_files,
        skills_directory=lessons_skills_directory(lessons_path) if lessons_text else None,
    )
    composed = compose_system_prompt(
        docker_mode_on=docker_mode_on,
        lessons=lessons_text,
        task_boundary=task_boundary,
    )
    git_rules = git_access_prompt_text(git_access).strip()
    extra = str(extra_system_prompt or '').strip()
    return '\n\n'.join(part for part in (composed, git_rules, extra) if part)


def append_additional_dirs(command: list[str], additional_dirs) -> None:
    """Append a ``--add-dir <path>`` pair per non-blank directory."""
    for directory in additional_dirs or []:
        normalized_dir = normalized_text(str(directory))
        if normalized_dir:
            command.extend(['--add-dir', normalized_dir])


def sandbox_mount_for(cwd: str, sandbox_root: str) -> tuple[str, str]:
    """``(bind_mount_root, workdir_subpath)`` for the docker sandbox.

    Without a ``sandbox_root`` this is the old behaviour: mount ``cwd``,
    WORKDIR at the mount root. With one, mount the task folder so every
    repo in the task is reachable, and keep the agent's working directory
    on the SAME repo it would have had — widening the mount must not
    silently relocate the agent.

    Falls back to mounting ``cwd`` if ``cwd`` is not actually inside
    ``sandbox_root``; a mount root that doesn't contain the working
    directory would put the agent outside its own sandbox.

    Shared by the streaming session and the one-shot client, so a one-shot
    run that needs the whole task (a reviewer reading every repo) is mounted
    exactly like a chat session.
    """
    if not sandbox_root:
        return cwd, ''
    root = os.path.normpath(sandbox_root)
    normalized_cwd = os.path.normpath(cwd) if cwd else ''
    if not normalized_cwd or normalized_cwd == root:
        return root, ''
    try:
        relative = os.path.relpath(normalized_cwd, root)
    except ValueError:
        # Different drives on Windows — no containment relationship.
        return cwd, ''
    if relative.startswith(os.pardir) or os.path.isabs(relative):
        return cwd, ''
    return root, relative.replace(os.sep, '/')


def wrap_spawn_for_docker(
    command: list[str],
    *,
    workspace_path: str,
    task_id: str,
    logger,
    workdir_subpath: str = '',
) -> tuple[list[str], str]:
    """Run the six sandbox pre-spawn steps and return ``(docker_argv, container_name)``.

    Identical containment sequence for both spawn paths: ensure the
    image, rate-check spawns, name the container, refuse committed
    workspace secrets, wrap the command, then audit-log the spawn.
    Each ``SandboxError`` is re-raised as a ``RuntimeError`` with the
    same operator-facing message the inline blocks used.

    Callers compute ``workspace_path`` differently (the one-shot client
    falls back through cwd → repository root → ``os.getcwd()``; the
    streaming session uses its bound cwd), so it is a parameter here.
    The caller is responsible for setting ``spawn_cwd=None`` afterwards
    — the docker WORKDIR is ``/workspace`` and the host cwd is
    irrelevant to the docker client itself.

    The container name is returned (not just embedded in the argv) so
    a caller that has to force-kill the wrapping ``docker run`` client
    process can ALSO issue ``docker kill <container_name>`` — SIGKILL
    to the client can never be forwarded to the container, so without
    this the container leaks and keeps running after the host process
    is gone (``--rm`` only fires on the container's own clean exit).
    """
    from sandbox_core_lib.sandbox_core_lib.manager import (
        SandboxError,
        arm_container_watchdog,
        assert_gvisor_or_raise,
        check_spawn_rate,
        ensure_image,
        enforce_no_workspace_secrets,
        make_container_name,
        record_spawn,
        start_task_egress_proxy,
        wrap_command,
    )

    # gVisor first: if the daemon lost runsc since boot, say so in those
    # words rather than letting ``docker run`` fail later with a bare
    # "Unknown runtime specified runsc" that names neither cause nor fix.
    try:
        assert_gvisor_or_raise()
    except SandboxError as exc:
        raise RuntimeError(str(exc)) from exc
    try:
        ensure_image(logger=logger)
    except SandboxError as exc:
        raise RuntimeError(
            f'failed to prepare Claude sandbox image: {exc}',
        ) from exc
    try:
        check_spawn_rate()
    except SandboxError as exc:
        raise RuntimeError(
            f'sandbox spawn rate-limited: {exc}',
        ) from exc
    container_name = make_container_name(task_id)
    try:
        enforce_no_workspace_secrets(workspace_path, logger=logger)
    except SandboxError as exc:
        raise RuntimeError(
            f'sandbox spawn blocked: {exc}',
        ) from exc
    # Per-task egress: a private ``--internal`` network with exactly this
    # sandbox and its own SNI-pinning proxy. Raises (rather than quietly
    # using a weaker rule) if it cannot be created — the guarantee is not
    # worth having if it can silently switch itself off.
    try:
        task_network, proxy_ip = start_task_egress_proxy(
            container_name, logger=logger,
        )
    except SandboxError as exc:
        raise RuntimeError(f'sandbox egress setup failed: {exc}') from exc
    wrapped = wrap_command(
        command,
        workspace_path=workspace_path,
        task_network=task_network,
        proxy_ip=proxy_ip,
        # Set when the mount is WIDER than the directory the agent should
        # start in (task folder mounted, primary repo as cwd).
        workdir_subpath=workdir_subpath,
        container_name=container_name,
        task_id=task_id,
    )
    try:
        record_spawn(
            task_id=task_id,
            container_name=container_name,
            workspace_path=workspace_path,
            logger=logger,
        )
    except SandboxError as exc:
        raise RuntimeError(
            f'sandbox audit log required but failed: {exc}',
        ) from exc
    # Arm the parent-loss watchdog. Deliberately fire-and-forget: it
    # retires itself once the container is gone, and it re-verifies the
    # ownership labels before removing anything, so an un-disarmed
    # watchdog is harmless. Never raises — failing to arm must not block
    # a spawn, and the boot-time sweep still covers the gap.
    arm_container_watchdog(
        container_name, workspace_path=workspace_path, logger=logger,
    )
    return wrapped, container_name
