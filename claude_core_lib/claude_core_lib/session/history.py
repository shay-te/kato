"""Replay archived Claude CLI sessions as raw stream-json events.

Claude Code persists every conversation it runs as a JSONL file under
``~/.claude/projects/<encoded-cwd>/<agent_session_id>.jsonl``. After an orchestrator
restart the in-memory ``_recent_events`` buffer is empty, so the only
way to repopulate the chat is to read those JSONL files and feed them
back into the SSE backlog. This module is the read side of that
pipeline — pure I/O, no the orchestrator types — so it stays trivially testable.
"""

from __future__ import annotations

import glob
import os
from collections import deque
from pathlib import Path

from agent_core_lib.agent_core_lib.data.agent_backend import AgentBackend
from agent_core_lib.agent_core_lib.helpers.session_id_utils import (
    fix_session_id,
    read_session_id_from,
)
from utils_core_lib.utils_core_lib.text_utils import text_from_mapping
from claude_core_lib.claude_core_lib.session.index import (
    CLAUDE_SESSIONS_ROOT_ENV_KEY as _CLAUDE_SESSIONS_ROOT_ENV_KEY,
    default_sessions_root,
    parse_jsonl_dict_line,
)


_DEFAULT_PROJECTS_ROOT = Path.home() / '.claude' / 'projects'


def _default_projects_root() -> Path:
    """Resolve Claude Code's ``projects/`` store, honouring the env override.

    Delegates to :func:`...session.index.default_sessions_root` so the
    two modules walk the exact same directory (and the same
    sessions-root override) — previously
    ``find_session_id_for_cwd`` ignored the override by reading
    ``_DEFAULT_PROJECTS_ROOT`` directly, so tests that redirected the
    store missed it.
    """
    return default_sessions_root()


def find_session_file(
    agent_session_id: str,
    *,
    projects_root: Path | str | None = None,
) -> Path | None:
    """Locate the JSONL transcript for ``agent_session_id``.

    Walks every ``~/.claude/projects/*/`` directory; Claude's per-project
    folder name is a lossy encoding of cwd (``/``, ``_`` and ``.`` all
    become ``-``), so reconstructing it deterministically is brittle —
    globbing is the simplest robust strategy.
    """
    agent_session_id = fix_session_id(agent_session_id)
    if not agent_session_id:
        return None
    root = Path(projects_root) if projects_root else _default_projects_root()
    if not root.is_dir():
        return None
    pattern = str(root / '*' / f'{agent_session_id}.jsonl')
    matches = glob.glob(pattern)
    if not matches:
        return None
    # One session id can exist under multiple project dirs — the orchestrator's
    # cwd-drift handling deliberately leaves the source JSONL behind as a
    # historical snapshot, and adoption copies rather than moves. Pick the
    # NEWEST copy (the live conversation), not glob's arbitrary readdir
    # order: returning a stale snapshot here would replay (and, via the
    # resume-migration path, even resurrect) an older state of the chat.
    if len(matches) > 1:
        matches.sort(key=_mtime_or_zero, reverse=True)
    return Path(matches[0])


def _mtime_or_zero(path: str) -> float:
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def delete_session_file(
    agent_session_id: str,
    *,
    projects_root: Path | str | None = None,
) -> bool:
    """Delete the JSONL transcript for ``agent_session_id``.

    Used when a task is permanently forgotten (reviewer marked it
    done / closed, or the operator hit "Forget task"): the workspace
    clones and the orchestrator session record are removed, so the Claude
    CLI transcript — which would otherwise accumulate forever under
    ``~/.claude/projects/`` — should go too.

    Deletes EVERY copy of the transcript, not just the one
    ``find_session_file`` would resolve: one session id legitimately
    exists under several project dirs (cwd-drift resume spawns leave
    the source behind as a snapshot; adoption copies rather than
    moves). Unlinking a single copy would leave the stale snapshots
    discoverable — the "forgotten" conversation would still show up
    in the adopt picker and be resumable at an older state.

    Returns ``True`` when at least one file was removed, ``False``
    when there was nothing to delete (no id, no matching transcript)
    or every unlink failed. Best-effort + never raises: a leftover
    transcript is a disk-space nuisance, not a reason to blow up the
    done-cleanup loop.
    """
    agent_session_id = fix_session_id(agent_session_id)
    if not agent_session_id:
        return False
    root = Path(projects_root) if projects_root else _default_projects_root()
    if not root.is_dir():
        return False
    removed = False
    for match in glob.glob(str(root / '*' / f'{agent_session_id}.jsonl')):
        try:
            Path(match).unlink()
            removed = True
        except OSError:
            # FileNotFoundError is an OSError subclass — a transcript
            # that vanished between glob + unlink is fine; other copies
            # are still attempted.
            continue
    return removed


def find_session_id_for_cwd(
    cwd: str | Path,
    *,
    projects_root: Path | str | None = None,
) -> str:
    """Return the most-recent Claude session id whose ``cwd`` matches.

    Used by the workspace-recovery flow: when an orphan task folder has
    no ``.the orchestrator-meta.json`` we still want to attach Claude's existing
    transcript. Claude records each turn's ``cwd`` inside the JSONL, so
    we walk every transcript under ``~/.claude/projects/*`` and pick
    the freshest one whose first datum points at ``cwd``. Returns ''
    when no session matches.
    """
    target = str(cwd or '').strip()
    if not target:
        return ''
    root = Path(projects_root) if projects_root else _default_projects_root()
    if not root.is_dir():
        return ''
    matches: list[tuple[float, str]] = []
    for jsonl_path in root.glob('*/*.jsonl'):
        recorded_cwd, recorded_session_id = _peek_session_metadata(jsonl_path)
        if not recorded_session_id:
            continue
        if not _paths_equivalent(recorded_cwd, target):
            continue
        try:
            mtime = jsonl_path.stat().st_mtime
        except OSError:
            mtime = 0.0
        matches.append((mtime, recorded_session_id))
    if not matches:
        return ''
    matches.sort(reverse=True)
    return matches[0][1]


def _peek_session_metadata(path: Path) -> tuple[str, str]:
    """Return ``(cwd, agent_session_id)`` from the first record that has them.

    The first few lines are usually queue-ops without cwd; we read until
    we see a ``user``/``assistant`` record (which carries both fields)
    or give up after a few lines so we don't slurp giant transcripts.
    """
    try:
        with path.open('r', encoding='utf-8') as fh:
            for index, raw_line in enumerate(fh):
                if index >= 20:
                    break
                payload = parse_jsonl_dict_line(raw_line)
                if payload is None:
                    continue
                cwd = text_from_mapping(payload, 'cwd')
                agent_session_id = fix_session_id(payload.get('sessionId'))
                if cwd and agent_session_id:
                    return cwd, agent_session_id
    except OSError:
        pass
    return '', ''


def _paths_equivalent(left: str, right: str) -> bool:
    if not left or not right:
        return False
    try:
        return Path(left).resolve() == Path(right).resolve()
    except OSError:
        return left.rstrip('/') == right.rstrip('/')


def load_history_events(
    agent_session_id: str,
    *,
    projects_root: Path | str | None = None,
    max_events: int = 5000,
    tool_use_id: str = '',
) -> list[dict]:
    """Read the JSONL transcript and return UI-friendly raw events.

    Filters out Claude-internal noise (queue ops, attachment metadata,
    summary records) so the chat shows just the conversation. Each
    returned dict has the same shape the orchestrator emits over the live stream:
    ``{'type': 'user'|'assistant'|'system'|..., 'message': {...}, ...}``.
    """
    path = find_session_file(agent_session_id, projects_root=projects_root)
    if path is None:
        return []
    # The NEWEST ``max_events``, not the oldest.
    #
    # This used to append from the top of the file and STOP once it had
    # ``max_events``, so a long chat replayed its opening and never reached
    # the conversation the operator was actually in. Measured on a real
    # 182 MB transcript: the replay ended on 30 July while the last line was
    # 18 September — seven weeks of work the chat could not show after a
    # refresh, and 5,000 events of transfer paid to hide it.
    #
    # A bounded deque keeps at most ``max_events`` records in memory however
    # long the transcript is. It costs one full pass instead of an early
    # break: 0.26s -> 0.51s on that 182 MB file, for showing the right end of
    # the conversation.
    events: deque[dict] = deque(maxlen=max(0, int(max_events)))
    try:
        with path.open('r', encoding='utf-8') as fh:
            for raw_line in fh:
                if tool_use_id and tool_use_id not in raw_line:
                    continue
                event = _coerce_event(raw_line)
                if event is not None:
                    events.append(event)
    except OSError:
        return []
    return list(events)


def _coerce_event(raw_line: str) -> dict | None:
    payload = parse_jsonl_dict_line(raw_line)
    if payload is None:
        return None
    event_type = str(payload.get('type', '') or '')
    if event_type not in _RELEVANT_EVENT_TYPES:
        return None
    if event_type == 'user':
        # The CLI's own bookkeeping, never something the operator typed: the
        # note of where it cached a pasted image ("[Image: source: <path>]"),
        # a skill's base directory, a local command's caveat, "Continue from
        # where you left off". Claude Code hides these itself; shown, the note
        # read as "You asked [Image: source: /private/tmp/…]".
        if payload.get('isMeta') is True:
            return None
        message = payload.get('message')
        if _is_tool_result_only(message):
            return payload
        # A prompt that is ONLY images (pasted, no words) is still a prompt:
        # dropped for having no text, it vanished from the chat on a reload.
        if not _has_displayable_text(message) and not _has_image(message):
            return None
    return payload


_ORCHESTRATION_PROMPT_MARKERS = (
    'Security guardrails:',
    'Tool guardrails:',
    'Address pull request comment',
    'When you are done:',
)


def _is_orchestration_prompt(message) -> bool:
    """True when the user message is the orchestrator's auto-injected task prompt.

    Those carry security/tool guardrails plus an explicit completion
    contract — useful to Claude, noise to a human reading the history.
    """
    if not isinstance(message, dict):
        return False
    content = message.get('content')
    blocks = content if isinstance(content, list) else []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        text = block.get('text') or ''
        if any(marker in text for marker in _ORCHESTRATION_PROMPT_MARKERS):
            return True
    return False


_RELEVANT_EVENT_TYPES = frozenset(
    {
        'user',
        'assistant',
        'system',
        'result',
    }
)


def _has_displayable_text(message) -> bool:
    if not isinstance(message, dict):
        return False
    content = message.get('content')
    if isinstance(content, str):
        return bool(content.strip())
    if not isinstance(content, list):
        return False
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get('type') == 'text' and (block.get('text') or '').strip():
            return True
    return False


def _has_image(message) -> bool:
    content = message.get('content') if isinstance(message, dict) else None
    return isinstance(content, list) and any(
        isinstance(block, dict) and block.get('type') == 'image' for block in content
    )


def message_blocks(raw: dict, kind: str) -> list[dict]:
    message = raw.get('message')
    content = message.get('content') if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [block for block in content if isinstance(block, dict) and block.get('type') == kind]


def _is_tool_result_only(message) -> bool:
    if not isinstance(message, dict):
        return False
    content = message.get('content')
    if not isinstance(content, list) or not content:
        return False
    return all(
        isinstance(block, dict) and block.get('type') == 'tool_result'
        for block in content
    )


def _record_is_claude(record) -> bool:
    """Is this record's ACTIVE chat a Claude one?

    An empty backend means yes: records written before backends were tracked
    have no field to read, and they are all Claude. Treating them as
    "not Claude" would blank the scroll-back of every pre-existing chat.
    """
    backend = str(getattr(record, 'agent_backend', '') or '').strip().lower()
    return not backend or backend == AgentBackend.CLAUDE.value


def resolve_agent_session_id(manager, workspace_manager, task_id: str) -> str:
    """Return the agent session id bound to ``task_id``, or ``''``.

    Tries the live session manager's record first (its ``agent_session_id``
    field is set when the orchestrator spawned the agent in-process), then falls back
    to the workspace metadata's ``agent_session_id``. The fallback chain
    lets a freshly-booted webserver attach to an orphan workspace on
    disk even before the scan loop re-establishes the live record.

    Lives in ``claude_core_lib`` because the downstream consumer
    (Claude's JSONL transcript replay) is Claude-specific. Other
    backends (OpenHands, Codex) don't have an equivalent webserver
    SSE history-replay path, so they don't need an analogue.

    Answers '' for a task whose ACTIVE chat is on another backend, and does
    NOT consult the workspace fallback for one. That fallback reads a mirror
    written by the Claude session and never cleared on a backend switch — so
    a task switched to Codex, whose record correctly carries an empty (fresh)
    chat, fell through to it and replayed CLAUDE's transcript into the Codex
    tab. The id being Claude-specific is exactly why the backend has to gate
    it: an id is only meaningful next to the backend that issued it.
    """
    if manager is not None:
        try:
            record = manager.get_record(task_id)
        except Exception:
            record = None
        if record is not None:
            if not _record_is_claude(record):
                return ''
            record_id = read_session_id_from(record)
            if record_id:
                return record_id
    if workspace_manager is not None:
        try:
            workspace = workspace_manager.get(task_id)
        except Exception:
            workspace = None
        if workspace is not None:
            agent_id = read_session_id_from(workspace)
            if agent_id:
                return agent_id
    return ''
