"""Flask app entrypoint for the Kato planning UI.

Bridges browser tabs to live :class:`StreamingClaudeSession` instances
managed by the kato process. Uses Server-Sent Events (server→browser)
plus regular POST endpoints (browser→server) instead of WebSockets — same
functional surface, but reliable on Werkzeug's dev server.

Endpoints:
    GET  /                                              — HTML shell
    GET  /healthz                                       — liveness
    GET  /logo.png                                      — kato logo
    GET  /api/sessions                                  — list all session records
    GET  /api/sessions/<task_id>                        — one record + recent events
    GET  /api/sessions/<task_id>/events                 — SSE: live agent events
    GET  /api/sessions/<task_id>/files                  — repo file tree (Files tab)
    GET  /api/sessions/<task_id>/diff                   — committed + uncommitted diff
    GET  /api/sessions/<task_id>/commits?repo=<id>      — recent commits on a repo's task branch
    GET  /api/sessions/<task_id>/commit?repo=<id>&sha=  — unified diff for one commit
    POST /api/sessions/<task_id>/messages               — body: {"text", "images": [{media_type, data}]}
    POST /api/sessions/<task_id>/permission             — body: {"request_id", "allow", "rationale", "remember"}
    GET  /api/tool-decisions                            — list remembered "allow/deny always" decisions
    POST /api/tool-decisions/set                        — body: {"tool_name", "command_signature", "allow"}
    POST /api/tool-decisions/forget                      — body: {"tool_name", "command_signature"}
    POST /api/tool-decisions/clear                       — clear every remembered decision
    POST /api/sessions/<task_id>/adopt-agent-session    — body keyed by AGENT_SESSION_ID
    POST /api/sessions/<task_id>/sync-repositories      — clone task repos missing from workspace
    POST /api/sessions/<task_id>/add-repository         — body: {"repository_ids": [...]} or {"repository_id"} — tag + clone
    POST /api/sessions/<task_id>/rename-branch          — body: {"branch": "<name>"} — every clone, and the remote where pushed
    GET  /api/repositories                              — list inventory repos for the chooser
    GET  /api/release-notes                             — the release notes + the Google Doc copy state
    POST /api/release-notes/sync                        — copy the release notes into the Google Doc now
    GET  /api/tasks                                     — every task assigned to kato (all states)
    POST /api/tasks/<task_id>/adopt                     — provision workspace + clones for a picked task
    GET  /api/sessions/<task_id>/comments?repo=<id>     — list local + synced-remote diff comments
    POST /api/sessions/<task_id>/comments               — add comment, immediately queue/run kato
    POST /api/sessions/<task_id>/comments/<id>/resolve  — mark thread resolved
    POST /api/sessions/<task_id>/comments/<id>/reopen   — re-open a resolved thread
    POST /api/sessions/<task_id>/comments/<id>/addressed — mark addressed + post on remote
    POST /api/sessions/<task_id>/comments/<id>/retry    — re-run a FAILED comment
    DEL  /api/sessions/<task_id>/comments/<id>          — delete comment + replies
    POST /api/sessions/<task_id>/comments/<id>/edit     — edit queued local comment body / kato_status
    POST /api/sessions/<task_id>/comments/sync          — git pull + pull remote PR comments
    GET  /api/agent/sessions                            — list a backend's adoptable CLI sessions
    GET  /api/status/events                             — SSE: live kato-process log feed
"""

from __future__ import annotations

import heapq
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from concurrent.futures import ThreadPoolExecutor

from flask import (
    Flask,
    Response,
    jsonify,
    render_template,
    request,
    send_file,
    stream_with_context,
    url_for,
)

from agent_core_lib.agent_core_lib.session.chat_history_gone import ChatHistoryGoneError
from agent_core_lib.agent_core_lib.helpers.session_id_utils import (
    AGENT_SESSION_ID,
    fix_session_id,
    read_session_id_from,
    same_session_id,
)
from utils_core_lib.utils_core_lib.text_utils import text_from_mapping
from agent_core_lib.agent_core_lib.helpers.plain_write import is_plain_write
from agent_core_lib.agent_core_lib.helpers.lessons_doc_utils import shared_skill_edit_path
from agent_core_lib.agent_core_lib.helpers.read_only_tools import (
    READ_ONLY_DISALLOWED_TOOLS,
)
from kato_core_lib.helpers.explain_mode_utils import (
    EXPLAIN_MODE,
    is_explain_mode,
    session_is_in_explain_mode,
)
from kato_core_lib.helpers.kato_paths_utils import kato_session_state_dir
from kato_core_lib.helpers.kato_tag_utils import task_branch
from kato_core_lib.helpers.model_label_utils import model_display_label
from kato_core_lib.helpers.workspace_repo_utils import (
    resolve_session_cwd,
    sibling_repository_dirs,
    task_workspace_root,
)
from claude_core_lib.claude_core_lib.session.wire_protocol import (
    CLAUDE_EVENT_CONTROL_REQUEST,
    CLAUDE_EVENT_PERMISSION_REQUEST,
    CLAUDE_EVENT_PERMISSION_RESPONSE,
    CLAUDE_EVENT_RESULT,
    CLAUDE_SYSTEM_SUBTYPE_ACTION_GUARD_BLOCK,
    SSE_EVENT_SESSION_CLOSED,
    SSE_EVENT_SESSION_EVENT,
    SSE_EVENT_SESSION_HISTORY_EVENT,
    SSE_EVENT_SESSION_IDLE,
    SSE_EVENT_SESSION_MISSING,
    SSE_EVENT_SESSION_TURN_STATE,
    SSE_EVENT_STATUS_DISABLED,
    SSE_EVENT_STATUS_ENTRY,
)
from kato_webserver.agent_git_busy import agent_git_busy_reason
from kato_core_lib.data_layers.service.side_chats import side_records
from kato_core_lib.helpers.side_chat_utils import is_side_chat, owning_task
from kato_webserver.file_tree_cache import (
    CACHE_HIT_HEADER,
    CACHE_HIT_VALUE,
    FileTreeCache,
)
from kato_webserver.http_payload import (
    TaggedPayload,
    conditional_json_response,
    register_response_compression,
)
from kato_webserver.git_diff_utils import (
    blob_size_at_ref,
    file_bytes_at_ref,
    changed_paths,
    conflicted_paths,
    current_branch,
    detect_default_branch,
    forget_default_branches,
    diff_against_base,
    diff_for_commit,
    ensure_branch_checked_out,
    file_text_at_ref,
    has_origin_remote,
    list_branch_commits,
    resolve_base_ref,
    task_folder_file_tree,
    read_workspace_file_index,
)
from kato_webserver.prompt_attachment_store import save_attachment
from kato_webserver.prompt_draft_store import read_draft, write_draft
from kato_webserver.task_agent_stop import NO_AGENT, fire_webserver_hook, stop_task_agent
from kato_webserver.usage_routes import keep_deleted_task_usage, snapshot_task_usage


REPO_ROOT = Path(__file__).resolve().parents[1]
KATO_REPO_ROOT = REPO_ROOT.parent
if getattr(sys, 'frozen', False):
    # Desktop sidecar only (PyInstaller one-file): bundled assets unpack under
    # sys._MEIPASS, where the freeze ships static/, templates/ and kato.png at
    # the root. Anchor both roots there so /static, /templates and the
    # /logo.png + /favicon.png routes resolve. No effect on a normal run.
    REPO_ROOT = KATO_REPO_ROOT = Path(sys._MEIPASS)

# Browser-driven SSE stream cadence. The follow loop polls the
# session for new events and yields them as they arrive. We tried a
# Condition-based blocking wait once — it tested clean locally but
# stalled live-update delivery in production (events arrived only
# after a tab switch forced a fresh SSE connection). Until we can
# reproduce that reliably the safe primitive is a tight poll: 100ms
# of latency is invisible to humans, and the per-tick cost is now
# bounded by ``events_after`` (slice-read of only the new tail)
# rather than the old ``recent_events()`` full-list copy.
_SSE_POLL_INTERVAL_SECONDS = 0.1
# Periodic SSE comment that keeps proxies / load balancers from idling
# the connection out and lets the browser detect server crashes.
_SSE_HEARTBEAT_SECONDS = 15.0
# Claude's planning-only permission mode (``claude --permission-mode plan``):
# the agent may read / search / plan but never edit files or run mutating
# tools. Backs the composer's plan-mode lock.
PLAN_PERMISSION_MODE = 'plan'
EDIT_AUTOMATICALLY_MODE = 'acceptEdits'
# Kato's own files in a task folder (``.kato-meta.json`` holds the task's
# branch and repositories), which an agent edit must not change unasked.
KATO_TASK_FILE_PREFIX = '.kato-'
# Agent modes the composer can select, as the CLI's ``--permission-mode``.
# '' = kato's configured default (acceptEdits) — the composer's "Edit
# automatically". Anything outside this set is refused at the route rather
# than handed to the CLI, where it would break the spawn instead.
# ``EXPLAIN_MODE`` is the one entry that is NOT a CLI permission mode: it is a
# kato-level mode that the spawn path resolves into a permission mode plus a
# read-only tool split (see helpers/explain_mode_utils.py). It is accepted here
# because this set is what the COMPOSER may select, not what reaches the CLI.
AGENT_PERMISSION_MODES = frozenset({
    '', 'default', 'acceptEdits', PLAN_PERMISSION_MODE, 'bypassPermissions',
    EXPLAIN_MODE,
})


def _record_cwd_or_none(manager, task_id: str) -> str | None:
    """Return the session's cwd if a record exists and points to a real dir."""
    record = manager.get_record(task_id)
    if record is None:
        return None
    cwd = getattr(record, 'cwd', '') or ''
    if not cwd or not Path(cwd).is_dir():
        return None
    return cwd


def _task_repository_ids(workspace_manager, task_id: str, *, record=...) -> list[str]:
    """Repository ids for the task, merging metadata with what is on disk.

    Any repo directory found on disk that is not in the metadata list (e.g.
    manually cloned after the workspace was created, or added via a new
    YouTrack tag before sync ran) is included so the Files / Changes tabs pick
    it up immediately without requiring a sync or a reload.

    Returned in ALPHABETICAL order (case-insensitive). Metadata order is just
    the order the repos happened to be attached to the task, and every list
    built from this — the Files trees, the Changes accordions, the "All repos"
    picker — showed that order: "security-checks, ob-love-admin-client, …,
    core-lib, …" on a 20-repo task, with no way to find a repo by name. One
    sort here orders every view the same way.

    Falls back to the disk scan entirely when no workspace record exists —
    which happens after publish when the in-memory record is cleared but
    the on-disk clones are still present.
    """
    if workspace_manager is None:
        return []
    if record is ...:
        record = _read_workspace_record(workspace_manager, task_id)
    meta_ids = []
    if record is not None:
        meta_ids = [
            str(repo_id)
            for repo_id in (getattr(record, 'repository_ids', []) or [])
            if repo_id
        ]
    disk_ids = _enumerate_repo_ids_from_disk(workspace_manager, task_id)
    if not meta_ids:
        return sorted(disk_ids, key=str.casefold)
    meta_lower = {rid.lower() for rid in meta_ids}
    extras = [rid for rid in disk_ids if rid.lower() not in meta_lower]
    return sorted(meta_ids + extras, key=str.casefold)


def _enumerate_repo_ids_from_disk(workspace_manager, task_id: str) -> list[str]:
    """List ``<repo>/.git`` directories under the task's workspace path.

    Used as the fallback for ``_task_repository_ids`` when the
    in-memory workspace record has been cleaned up but the clones
    are still on disk (post-publish, after a kato restart that lost
    its in-memory state, etc.).
    """
    if workspace_manager is None or not task_id:
        return []
    try:
        task_path = workspace_manager.workspace_path(task_id)
    except Exception:
        return []
    if not task_path.is_dir():
        return []
    discovered: list[str] = []
    try:
        entries = sorted(task_path.iterdir())
    except OSError:
        return []
    for repo_dir in entries:
        if not repo_dir.is_dir():
            continue
        if not (repo_dir / '.git').exists():
            continue
        discovered.append(repo_dir.name)
    return discovered


def _repository_cwd(
    workspace_manager,
    task_id: str,
    repo_id: str,
) -> str | None:
    """Resolve <workspace>/<task>/<repo>/ as a cwd, validating it exists."""
    if workspace_manager is None or not repo_id:
        return None
    try:
        path = workspace_manager.repository_path(task_id, repo_id)
    except Exception:
        return None
    return str(path) if path.is_dir() else None


def _repo_relative_path(path_arg: str, cwd: str) -> str | None:
    """Normalize an API path into a repo-relative git path."""
    if not path_arg or path_arg == '/dev/null' or not cwd:
        return None
    raw = Path(path_arg)
    root = Path(cwd).resolve()
    try:
        candidate = raw.resolve() if raw.is_absolute() else (root / raw).resolve()
    except (OSError, ValueError):
        return None
    if not _is_inside(candidate, root):
        return None
    rel = candidate.relative_to(root).as_posix()
    return rel or None


def _resolve_setting(key: str) -> dict:
    """Resolve one settings key across kato's two stores.

    Precedence mirrors boot (``settings_first_env``): ``~/.kato/settings.json``
    > the live ``os.environ``. Returns ``{value, source}`` where ``source`` is
    one of ``kato_settings`` / ``env`` / ``unset`` so the UI can label where a
    value lives. (``.env`` support was removed — settings.json is kato's
    only config file.)
    """
    from kato_core_lib.helpers.kato_settings_store_utils import read_kato_settings
    from kato_core_lib.helpers.claude_model_settings_utils import CLAUDE_MODEL_KEY

    live = os.environ.get(key, '')
    settings = read_kato_settings()
    settings_value = settings.get(key, '')
    if settings_value or (key == CLAUDE_MODEL_KEY and key in settings):
        value, source = settings_value, 'kato_settings'
    elif live:
        value, source = live, 'env'
    else:
        value, source = '', 'unset'
    return {
        'value': value,
        'source': source,
    }


def _validate_settings(updates: dict[str, str]) -> list[str]:
    from kato_core_lib.helpers.kato_settings_schema_utils import (
        validate_settings_values,
    )
    return validate_settings_values(updates)


def _validate_persist_and_respond(updates: dict, app: Flask | None = None):
    """Validate → persist → standard "saved, restart required" response.

    Shared tail for the three settings-write POST handlers
    (task-providers / git-providers / all-settings). On validation
    failure returns the ``400`` ``'; '``-joined error; on a write
    ``OSError`` returns the ``500`` failure body; otherwise the
    ``{ok, updated_keys, restart_required, message}`` success envelope.
    Callers own their allowlist filtering and the "no recognised
    updates" empty-payload guard — this is purely the common tail.

    ``app`` (when passed) lets a saved key take effect immediately
    instead of at the next restart — see :func:`_apply_live_settings`.
    """
    validation_errors = _validate_settings(updates)
    if validation_errors:
        return jsonify({'error': '; '.join(validation_errors)}), 400
    try:
        _persist_settings(updates)
    except OSError as exc:
        return jsonify({'error': f'failed to write settings file: {exc}'}), 500
    live_message = _apply_live_settings(app, updates) if app is not None else ''
    # A save can mix a live key with restart-only ones (the General tab
    # POSTs every dirty field at once) — the banner must stay up unless
    # EVERY saved key applies live, or a restart-only change silently
    # looks like it already took effect.
    restart_required = not (live_message and set(updates) <= _live_settings_keys())
    message = live_message or 'Saved. Restart kato for the change to take effect.'
    if live_message and restart_required:
        message = f'{live_message} Restart kato for the other change(s).'
    return jsonify({
        'ok': True,
        'updated_keys': sorted(updates.keys()),
        'restart_required': restart_required,
        'message': message,
    })


def _new_task_chat_agent(app: Flask) -> str:
    """The agent a new task's chat would start on, as ``start_on_chosen_agent``
    decides it: the operator's pick when this kato has it wired and it is not
    already the default; '' otherwise (the default agent)."""
    from kato_core_lib.helpers.chat_agent_utils import chat_agent, preferred_chat_agent

    return preferred_chat_agent(app.config.get('SESSION_MANAGER'), chat_agent())


def _live_settings_keys() -> frozenset[str]:
    """Schema keys :func:`_apply_live_settings` enforces without a restart."""
    from kato_core_lib.data_layers.service.lid_awake.settings import (
        LID_AWAKE_ENABLED_KEY,
    )
    from kato_core_lib.helpers.agent_name_utils import AGENT_NAME_KEY
    from kato_core_lib.helpers.claude_model_settings_utils import CLAUDE_MODEL_KEY
    from kato_core_lib.helpers.done_states_utils import DONE_STATES_KEY
    from kato_core_lib.helpers.release_notes_settings_utils import RELEASE_NOTES_KEYS
    from kato_core_lib.helpers.review_comment_gate_utils import (
        REVIEW_COMMENTS_ENABLED_KEY,
    )
    from kato_core_lib.helpers.slack_done_settings_utils import SLACK_DONE_KEYS
    from kato_core_lib.helpers.standing_instructions_utils import (
        STANDING_INSTRUCTIONS_KEY,
    )

    return (
        frozenset({
            REVIEW_COMMENTS_ENABLED_KEY,
            STANDING_INSTRUCTIONS_KEY,
            LID_AWAKE_ENABLED_KEY,
            DONE_STATES_KEY,
            AGENT_NAME_KEY,
            CLAUDE_MODEL_KEY,
        })
        | RELEASE_NOTES_KEYS
        | SLACK_DONE_KEYS
        | _read_fresh_switch_keys()
    )


def _read_fresh_switch_keys() -> frozenset[str]:
    """Switches every use reads straight from settings.json — saving one
    already applied it. They used to answer "restart required" anyway."""
    from kato_core_lib.helpers.agent_git_access_utils import AGENT_GIT_STRICT_KEY
    from kato_core_lib.helpers.automation_switches_utils import AUTOMATION_SWITCH_KEYS
    from kato_core_lib.helpers.publish_conventions_gate_utils import (
        PUBLISH_FOLLOWS_PROJECT_CONVENTIONS_KEY,
    )
    from kato_core_lib.helpers.push_approval_gate_utils import AUTO_PUSH_ENABLED_KEY
    from kato_core_lib.helpers.chat_agent_utils import CHAT_AGENT_KEY

    from kato_core_lib.helpers.review_loop_guidance import REVIEW_LOOP_SETTINGS_KEYS

    return AUTOMATION_SWITCH_KEYS | REVIEW_LOOP_SETTINGS_KEYS | frozenset({
        AGENT_GIT_STRICT_KEY, AUTO_PUSH_ENABLED_KEY, PUBLISH_FOLLOWS_PROJECT_CONVENTIONS_KEY,
        CHAT_AGENT_KEY,  # read fresh when a task starts
    })


def _apply_live_settings(app: Flask, updates: dict) -> str:
    """Enforce the just-saved settings that apply WITHOUT a restart.

    Returns the operator-facing message to send back, or ``''`` when
    nothing live was touched (caller falls back to "restart required").

    The release-notes settings and the standing instructions are read fresh
    on every use, so saving them already applied them. The review-comment
    switch needs this hook.
    """
    from kato_core_lib.data_layers.service.lid_awake.settings import (
        LID_AWAKE_ENABLED_KEY,
    )
    from kato_core_lib.helpers.done_states_utils import DONE_STATES_KEY
    from kato_core_lib.helpers.claude_model_settings_utils import CLAUDE_MODEL_KEY
    from kato_core_lib.helpers.release_notes_settings_utils import RELEASE_NOTES_KEYS
    from kato_core_lib.helpers.standing_instructions_utils import (
        STANDING_INSTRUCTIONS_KEY,
    )

    messages = [_apply_review_comment_switch(app, updates)]
    if CLAUDE_MODEL_KEY in updates:
        messages.append('Saved. New Claude tasks will use this default.')
    if DONE_STATES_KEY in updates:
        messages.append('Saved. Plan boards read ticket states with it within a minute.')
    if LID_AWAKE_ENABLED_KEY in updates:
        messages.append('Saved. The header shows the lid status within seconds.')
    if RELEASE_NOTES_KEYS & set(updates):
        messages.append('Saved. Release notes settings apply to the next finished task.')
    if STANDING_INSTRUCTIONS_KEY in updates:
        messages.append(
            'Saved. Standing instructions apply to the next chat kato starts; '
            'a chat already running keeps the ones it started with.'
        )
    if _read_fresh_switch_keys() & set(updates):
        messages.append('Saved. It applies from now on — no restart needed.')
    return ' '.join(message for message in messages if message)


def _apply_review_comment_switch(app: Flask, updates: dict) -> str:
    """Turning the review-comment switch off has to do two things: stop the
    next poll (the gate in ``review_comment_gate_utils`` reads settings.json
    fresh, so persisting already did that) and stop the run already going —
    which needs the live service, hence this hook."""
    from kato_core_lib.helpers.review_comment_gate_utils import (
        REVIEW_COMMENTS_ENABLED_KEY,
    )

    if REVIEW_COMMENTS_ENABLED_KEY not in updates:
        return ''
    turned_on = str(updates[REVIEW_COMMENTS_ENABLED_KEY]).strip().lower() != 'false'
    if turned_on:
        return 'Saved. Kato will pull PR review comments on the next scan.'
    stopped = _stop_review_comment_work(app)
    if not stopped:
        return 'Saved. Kato has stopped pulling PR review comments.'
    return (
        'Saved. Kato has stopped pulling PR review comments and stopped '
        f'{len(stopped)} run(s) in progress: {", ".join(stopped)}.'
    )


def _stop_review_comment_work(app: Flask) -> list[str]:
    """Best-effort stop of in-flight review-comment runs. Never raises —
    the settings write already succeeded and must not report failure
    because a teardown hiccuped; the gate still blocks the next poll."""
    service = app.config.get('AGENT_SERVICE')
    stopper = _agent_method(service, 'comments.stop_review_comment_work')
    if not callable(stopper):
        return []
    try:
        stopped = stopper()
    except Exception:
        app.logger.exception(
            'failed to stop in-flight review-comment runs after the switch '
            'was turned off',
        )
        return []
    return [str(task_id) for task_id in (stopped or [])]


def _persist_settings(updates: dict) -> None:
    """Write UI-edited settings to ``~/.kato/settings.json`` (atomic).

    Single chokepoint so every settings route writes the same place.

    Also mirrors the saved values into ``os.environ``. Boot copies
    settings.json INTO the process env (``_load_layered_config_into_environ``),
    and ``_resolve_setting`` reads env first — so without this mirror a key
    that existed at boot keeps reporting its BOOT value after a save, and the
    UI redraws the field with the old value the moment it refreshes. That
    reads as "my change didn't save". Mirroring keeps the two stores saying
    the same thing inside the live process; anything already read at boot is
    unaffected, and live readers now see what the operator actually chose.

    A CLEARED field is REMOVED from the env, not mirrored as ``''``. Every
    other layer already treats empty as unset — ``_resolve_setting``
    (``if live:``), ``effective_config_env``,
    ``load_kato_settings_into_environ``, the setup-mode loader in ``main`` —
    and a set-but-empty var is the one thing omegaconf will NOT apply a
    default for (``${oc.env:KEY,"State"}`` resolves to ``''``). Mirroring the
    blank therefore hands live readers the exact value that broke ticket
    transitions, and it also hides a real shell value the next boot would
    still use. Deleting shows what kato would actually resolve.
    """
    from kato_core_lib.helpers.kato_settings_store_utils import write_kato_settings

    write_kato_settings(updates)
    for key, value in updates.items():
        if str(value):
            os.environ[str(key)] = str(value)
        else:
            os.environ.pop(str(key), None)


# ---------------------------------------------------------------------------
# Provider settings split into two concepts the operator thinks about
# separately:
#
#   * TASK provider — where tickets live + which one kato polls.
#     Drives ``KATO_ISSUE_PLATFORM``. Full field set (connection +
#     issue scoping + state transitions). One is "active".
#
#   * GIT host — where code + PRs live. kato infers the host from
#     each repo's remote URL, so there's NO "active" selector here;
#     this is purely "set the credentials kato uses to clone / push
#     / open PRs against <host>". Connection-level keys only.
#
# Shared fields stay available to setup and connection tests. The Settings
# drawer edits those fields through the Git provider tab.
# ---------------------------------------------------------------------------

# Task providers — ``POST /api/task-providers`` writes these +
# ``KATO_ISSUE_PLATFORM``. Adding a field / platform = edit here.
_TASK_PROVIDER_FIELDS: dict[str, tuple[str, ...]] = {
    # The order the form shows them: what connects, then which tasks, then
    # the optional workflow states (the form folds those away).
    'youtrack': (
        'YOUTRACK_API_BASE_URL',
        'YOUTRACK_API_TOKEN',
        'YOUTRACK_ASSIGNEE',
        'YOUTRACK_PROJECT',
        'YOUTRACK_ISSUE_STATES',
        'YOUTRACK_PROGRESS_STATE_FIELD',
        'YOUTRACK_PROGRESS_STATE',
        'YOUTRACK_REVIEW_STATE_FIELD',
        'YOUTRACK_REVIEW_STATE',
        'YOUTRACK_DONE_STATE_FIELD',
        'YOUTRACK_DONE_STATE',
    ),
    'jira': (
        'JIRA_API_BASE_URL',
        'JIRA_EMAIL',
        'JIRA_API_TOKEN',
        'JIRA_ASSIGNEE',
        'JIRA_PROJECT',
        'JIRA_ISSUE_STATES',
        'JIRA_PROGRESS_STATE_FIELD',
        'JIRA_PROGRESS_STATE',
        'JIRA_REVIEW_STATE_FIELD',
        'JIRA_REVIEW_STATE',
        'JIRA_DONE_STATE_FIELD',
        'JIRA_DONE_STATE',
    ),
    'github': (
        'GITHUB_API_BASE_URL',
        'GITHUB_API_TOKEN',
        'GITHUB_API_TOKEN_SOURCE',
        'GITHUB_OWNER',
        'GITHUB_REPO',
        'GITHUB_ASSIGNEE',
        'GITHUB_PROGRESS_STATE_FIELD',
        'GITHUB_PROGRESS_STATE',
        'GITHUB_REVIEW_STATE_FIELD',
        'GITHUB_REVIEW_STATE',
        'GITHUB_DONE_STATE_FIELD',
        'GITHUB_DONE_STATE',
        'GITHUB_ISSUE_STATES',
    ),
    'gitlab': (
        'GITLAB_API_BASE_URL',
        'GITLAB_API_TOKEN',
        'GITLAB_API_TOKEN_SOURCE',
        'GITLAB_PROJECT',
        'GITLAB_ASSIGNEE',
        'GITLAB_PROGRESS_STATE_FIELD',
        'GITLAB_PROGRESS_STATE',
        'GITLAB_REVIEW_STATE_FIELD',
        'GITLAB_REVIEW_STATE',
        'GITLAB_DONE_STATE_FIELD',
        'GITLAB_DONE_STATE',
        'GITLAB_ISSUE_STATES',
    ),
    'bitbucket': (
        'BITBUCKET_API_BASE_URL',
        'BITBUCKET_API_TOKEN',
        'BITBUCKET_API_TOKEN_SOURCE',
        'BITBUCKET_USERNAME',
        'BITBUCKET_API_EMAIL',
        'BITBUCKET_WORKSPACE',
        'BITBUCKET_REPO_SLUG',
        'BITBUCKET_ASSIGNEE',
        'BITBUCKET_PROGRESS_STATE_FIELD',
        'BITBUCKET_PROGRESS_STATE',
        'BITBUCKET_REVIEW_STATE_FIELD',
        'BITBUCKET_REVIEW_STATE',
        'BITBUCKET_DONE_STATE_FIELD',
        'BITBUCKET_DONE_STATE',
        'BITBUCKET_ISSUE_STATES',
    ),
    # No tracker: tasks are created in kato itself, so there is nothing to
    # connect to and no field to fill — choosing it is the whole setting.
    'local': (),
}

# Git hosts — where code + PRs live. Bitbucket / GitHub / GitLab /
# Azure DevOps (YouTrack + Jira are pure trackers with no git; Azure is a
# git host only here — Azure Boards is not a task provider). NO active
# selector: kato infers the host from each repo's remote URL, so
# this tab is "set the credentials kato uses to clone / push / open
# PRs against <host>". Connection-level keys only — issue scoping +
# state-transition fields belong on the Task provider tab.
def _git_host_set_up(fields: dict) -> bool:
    """A git host is set up once kato has a way to sign in to it: a token
    typed in, or a login it reuses (``*_API_TOKEN_SOURCE``)."""
    return any(
        str((resolved or {}).get('value') or '').strip()
        for key, resolved in fields.items()
        if key.endswith('_API_TOKEN') or key.endswith('_API_TOKEN_SOURCE')
    )


_GIT_HOST_FIELDS: dict[str, tuple[str, ...]] = {
    'bitbucket': (
        'BITBUCKET_API_BASE_URL',
        'BITBUCKET_API_TOKEN',
        'BITBUCKET_API_TOKEN_SOURCE',
        'BITBUCKET_USERNAME',
        'BITBUCKET_API_EMAIL',
        'BITBUCKET_WORKSPACE',
        'BITBUCKET_REPO_SLUG',
    ),
    'github': (
        'GITHUB_API_BASE_URL',
        'GITHUB_API_TOKEN',
        'GITHUB_API_TOKEN_SOURCE',
        'GITHUB_OWNER',
        'GITHUB_REPO',
    ),
    'gitlab': (
        'GITLAB_API_BASE_URL',
        'GITLAB_API_TOKEN',
        'GITLAB_API_TOKEN_SOURCE',
        'GITLAB_PROJECT',
    ),
    # No token-source picker: there is no Azure CLI login kato reads yet, so
    # the token is pasted. The base URL is usually left blank (each repo's own
    # host is used); the username is the bot's sign-in name reviewers mention.
    'azure': (
        'AZURE_API_BASE_URL',
        'AZURE_API_TOKEN',
        'AZURE_USERNAME',
    ),
}


def _filtered_provider_updates(
    field_map: dict[str, tuple[str, ...]], provider: str, fields,
) -> dict[str, str]:
    """Keep only ``fields`` entries whitelisted for ``provider``.

    Shared by the task-provider / git-host POST handlers: a payload
    can't smuggle env keys that don't belong to the named provider.
    Each kept value is coerced to ``str(value or '')`` (so ``None`` /
    missing becomes the empty string the settings layer expects).
    ``fields`` is expected to already be a validated dict.
    """
    allowed = set(field_map[provider])
    return {
        key: str(value or '')
        for key, value in fields.items()
        if key in allowed
    }




def _file_preview_payload(size: int, content: str, base_fields: dict):
    """Binary-vs-text payload shaping for the ``/base-file`` preview.

    Given a file's ``size``, its decoded ``content`` string, and the
    route-specific ``base_fields`` (``{repo_id, path, base}``), returns
    the ``jsonify`` payload:

      * a NUL char in the first 8KB ⇒ ``{**base_fields, size, binary: True}``
      * otherwise ⇒ ``{**base_fields, size, binary: False, content}``

    The 1 MB cap is intentionally NOT here: both file routes guard on
    ``size`` *before* fetching content (``/file`` skips ``read_bytes``,
    ``/base-file`` skips ``file_text_at_ref``), so the cap can't move
    into a helper that already receives the content.

    ``/file`` deliberately does NOT route through this: it runs its NUL
    heuristic on the raw *bytes* (``b'\\x00' in raw[:8192]``) before
    decoding, and that 8KB window is measured in bytes — switching it to
    this string-based check would shift the binary/text boundary for the
    pathological case of a NUL byte sitting just past the 8KB mark behind
    a multibyte-heavy prefix. Kept byte-exact there.
    """
    if '\x00' in content[:8192]:
        return jsonify({**base_fields, 'size': size, 'binary': True})
    return jsonify({
        **base_fields,
        'size': size,
        'binary': False,
        'content': content,
    })


def _is_inside(candidate, root) -> bool:
    """True when ``candidate`` is at or under ``root`` (both pathlib.Path)."""
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return False


def _read_workspace_record(workspace_manager, task_id: str):
    """Best-effort workspace metadata, including older on-disk tasks."""
    try:
        return workspace_manager.get(task_id) if workspace_manager is not None else None
    except Exception:
        return None


def _compute_repo_diff(
    repo_id: str,
    cwd: str,
    *,
    branch: str = '',
    agent_service=None,
    full_paths=(),
) -> dict[str, Any]:
    """Build the per-repo diff payload the Changes-tab accordion expects.

    A per-task workspace clone is supposed to live on the task ``branch``
    (which is not always the task id). If
    the clone has drifted to ``master`` for any reason, opening the
    Changes tab self-heals it by checking out the task branch first
    — otherwise the operator would see "No changes between master
    and master" and have no way to fix it from the UI.

    Base branch resolution: ALWAYS prefer the kato config's
    ``destination_branch`` for the repo. Kato forks every task
    branch from that ref, so ``git diff <task_branch>...origin/<base>``
    only makes sense when ``<base>`` matches the configured value.
    Auto-detecting via git (``origin/HEAD``) returns the *remote's*
    default branch, which is a different thing — we hit a real bug
    where a repo with default ``master`` but configured base
    ``develop`` had the Changes tab show hundreds of unrelated
    commits because the diff was computed against the wrong base.
    Git detection only kicks in as a last-resort fallback when the
    inventory cannot answer (e.g. unknown repo id).

    Failures (e.g. a repo where ``origin/<base>`` isn't reachable)
    surface as an ``error`` field so the UI can render that single
    accordion section in an error state without breaking the rest.
    """
    checked_out = bool(branch) and ensure_branch_checked_out(cwd, branch)
    return _read_repo_diff(
        repo_id, cwd, agent_service=agent_service, full_paths=full_paths,
        checked_out_branch=branch if checked_out else '',
    )


def _read_repo_diff(
    repo_id: str,
    cwd: str,
    *,
    agent_service=None,
    full_paths=(),
    checked_out_branch: str = '',
) -> dict[str, Any]:
    """``_compute_repo_diff`` without the branch self-heal: READ-ONLY.

    The Changes tab may check the task branch out first (an operator looking
    at a drifted clone wants it fixed); a background reader — the review
    loop's reviewer, mid-way through someone else's turn — must never touch
    git state, so it calls this half alone.
    """
    base = _resolve_diff_base(repo_id, cwd, agent_service)
    ref, is_local = resolve_base_ref(cwd, base)
    # A repo WITH an origin remote but no resolvable base is a genuine config
    # problem (wrong/missing destination_branch) — surface the guiding error
    # rather than silently HEAD-diffing and hiding committed task-branch work.
    # A repo with NO origin remote is a local-only clone the operator dropped
    # into the task: there is no cloud base, so diff the working tree against
    # HEAD to show the edits they see in their editor.
    if is_local and has_origin_remote(cwd):
        return {
            'repo_id': repo_id,
            'cwd': cwd,
            'base': '',
            'head': '',
            'diff': '',
            'error': _no_base_error_message(repo_id),
        }
    # Conflicted file list — surfaces in the Changes tab as a yellow
    # CONFLICTED badge and in the Files tree as a warning icon. Best-
    # effort: an empty list is the common (no-conflict) case AND the
    # error case; the rest of the payload is unaffected either way.
    return {
        'repo_id': repo_id,
        'cwd': cwd,
        'base': '' if is_local else base,
        'head': checked_out_branch or current_branch(cwd),
        'diff': diff_against_base(cwd, ref, full_paths=full_paths),
        'conflicted_files': conflicted_paths(cwd),
        'error': '',
    }


def _resolve_diff_base(repo_id: str, cwd: str, agent_service) -> str:
    """Configured destination_branch first, then git auto-detect.

    Pulled out of ``_compute_repo_diff`` so the resolution policy
    is in one named place — both the diff endpoint AND the commits
    endpoint share it.
    """
    if repo_id and agent_service is not None:
        lookup = getattr(getattr(agent_service, 'publish', agent_service), 'configured_destination_branch', None)
        if callable(lookup):
            # ``cwd`` is the task's clone: a plan sub-task's is compared with
            # its plan's branch, the branch it was cut from and merges into.
            configured = (lookup(repo_id, local_path=cwd) or '').strip()
            if configured:
                return configured
    return detect_default_branch(cwd)


def _changed_files_for_repo(repo_id: str, cwd: str, agent_service, untracked_paths: list[str]) -> list[str]:
    """Changed-vs-base file list for the Files tree, base-resolved
    the same way the Changes tab does so the two never disagree.

    Read-only (no ``ensure_branch_checked_out``): the Files tab must
    not mutate git state. Empty list when a base is required (repo has a
    remote) but can't be resolved — the tree just renders without change
    colouring. A no-remote local clone falls back to a HEAD diff so its
    working-tree edits still colour the tree (matches the Changes tab).
    """
    base = _resolve_diff_base(repo_id, cwd, agent_service)
    ref, is_local = resolve_base_ref(cwd, base)
    if is_local and has_origin_remote(cwd):
        return []
    return changed_paths(cwd, ref, untracked_paths=untracked_paths)


def _finalize_resolved_merges(agent_service, task_id: str) -> None:
    """Best-effort: commit any pending merge whose conflicts are resolved.

    Called at the top of the polled Files / Changes reads so a merge the
    agent just resolved gets finalised (it can't run git itself), leaving
    the diff showing only the branch's work. A cheap no-op when no merge is
    pending. Never lets a git hiccup break the read the operator is waiting
    on.
    """
    if agent_service is None:
        return
    try:
        agent_service.publish.finalize_resolved_merges_for_task(task_id)
    except Exception:
        logging.getLogger(__name__).exception(
            'finalize-resolved-merges failed for %s', task_id,
        )


def _build_files_payload(session_manager, workspace_manager, agent_service, task_id: str) -> dict:
    """The Files pane's payload for ``task_id``, read from the workspace now.

    Read-only — it never finalises a merge or otherwise changes git state; the
    route decides separately whether to do that first. Returned as a dict so
    the route can cache it (``file_tree_cache.py``) before it is serialised.
    """
    # Repos kato can't push to (read-only / reference) — badge them in the
    # tree so the operator knows edits there won't be published.
    from kato_core_lib.helpers.read_only_repos_store import read_only_repos
    read_only_ids = read_only_repos(task_id)
    repository_ids = _task_repository_ids(workspace_manager, task_id)
    # Multi-repo task: enumerate every clone so the UI can render
    # one tree per repo. Single-repo / legacy: fall back to the
    # session record cwd so the response shape is unchanged.
    if repository_ids:
        trees = []
        # Keep expensive Git reads parallel across repos and preserve display order.
        def _tree_for(repo_id: str):
            cwd = _repository_cwd(workspace_manager, task_id, repo_id)
            if cwd is None:
                return None
            index = read_workspace_file_index(cwd)
            return {
                'repo_id': repo_id,
                'cwd': cwd,
                'read_only': repo_id in read_only_ids,
                # Which branch this clone is actually ON. The operator
                # could see a repo's files and its diff but nothing said
                # what they were relative to — and a clone stranded on the
                # default branch (a failed branch prep) looks exactly like
                # a healthy one until its work fails to push.
                'branch': current_branch(cwd) or '',
                'tree': index.tree,
                # Conflict markers — same source as the Changes
                # tab. UI marks each path with a warning icon so
                # the operator spots merge conflicts at a glance.
                'conflicted_files': index.conflicts,
                # Files that differ from the destination branch —
                # same base + coverage as the Changes-tab diff so
                # the tree can colour what kato has touched.
                'changed_files': _changed_files_for_repo(
                    repo_id, cwd, agent_service, index.untracked,
                ),
            }

        trees.extend(build_in_parallel(repository_ids, _tree_for))
        # The task folder's OWN files, after the repo clones. The agent
        # writes real deliverables here (a scratch page to open in a
        # browser, pr_description.md) and nothing listed them, so the
        # operator could not reach a file kato had just told them about.
        task_root = task_workspace_root(workspace_manager, task_id)
        if task_root:
            own_files = task_folder_file_tree(
                task_root, [t['cwd'] for t in trees],
            )
            if own_files:
                trees.append({
                    'repo_id': TASK_FOLDER_TREE_ID,
                    'cwd': task_root,
                    'read_only': True,
                    'tree': own_files,
                    # Not a git repo — no diff base, so nothing to
                    # colour and no conflicts to mark.
                    'conflicted_files': [],
                    'changed_files': [],
                    # ...and therefore nothing can ever be "changed" here.
                    # Without this the section rendered the default
                    # changed-files view, which for an empty changed set
                    # says "Nothing changed yet" — so plan.md and
                    # pr_description.md, real deliverables the agent had
                    # just told the operator about, were listed by this
                    # endpoint and never shown.
                    'has_diff': False,
                })
        if trees:
            return {
                'repository_ids': [
                    t['repo_id'] for t in trees
                    if t['repo_id'] != TASK_FOLDER_TREE_ID
                ],
                # No top-level copy of the first repo's tree: the client reads
                # ``trees``, and the copy only added its size to every fetch.
                'trees': trees,
            }
    cwd = _record_cwd_or_none(session_manager, task_id)
    if cwd is None:
        # Workspace clones already gone (task forgotten / never
        # provisioned). Return an empty payload with 200 instead
        # of 404 so the Files tab shows "no repositories" rather
        # than the scary "Error: session not found" the operator
        # sees right after kato finishes a publish.
        return {
            'repository_ids': [],
            'trees': [],
        }
    index = read_workspace_file_index(cwd)
    legacy_changed = _changed_files_for_repo('', cwd, agent_service, index.untracked)
    return {
        'repository_ids': [],
        'trees': [{
            'repo_id': '', 'cwd': cwd, 'tree': index.tree,
            'conflicted_files': index.conflicts,
            'changed_files': legacy_changed,
        }],
    }


def _no_base_error_message(repo_id: str) -> str:
    """Operator-facing message when no diff base can be resolved."""
    if repo_id:
        return (
            f'no destination_branch configured for repository {repo_id!r} '
            f'in your kato config, and the workspace clone has no '
            f'``origin/HEAD`` set either. Add a ``destination_branch`` '
            f'entry under that repo in your kato config and restart '
            f'kato (or run ``git remote set-head origin --auto`` in the '
            f'workspace clone if you cannot edit the config).'
        )
    return (
        'no destination branch configured and could not detect one '
        'from the workspace clone — check your kato config.'
    )


# Branch-safety lock is gone in workspace mode: each task has its own
# clone, so there's no shared HEAD that another task could drift away
# under. Kept the helper out of the import surface; the SSE generator
# below no longer emits ``branch_state`` events and POST handlers no
# longer 409 on branch divergence.


def _requested_chat_backend(payload) -> str:
    """The backend an operator picked for a new chat, or ``''``.

    Validated against the known names rather than trusted: this value is
    persisted on the record and used to route every later turn, so an
    unrecognised string would route nowhere for the life of the chat.
    """
    from agent_core_lib.agent_core_lib.data.agent_backend import AgentBackend
    backend = AgentBackend.parse((payload or {}).get('agent_backend'))
    return backend.value if backend is not None else ''


def _agent_method(agent_service, method_name: str):
    """Look up ``method_name`` on the agent service — dotted names allowed.

    A dotted name addresses a SUB-SERVICE: ``comments.add_task_comment``,
    ``publish.push_task``, ``repositories.sync_task_repositories``. Each
    subsystem lives on its own object, and routes name it that way instead of
    relying on a pass-through method being kept on the facade.

    Returns ``None`` when any hop is missing, so callers decide whether that
    is a 501 or a soft empty payload. A service (or a test double) that
    predates the sub-service split still answers the bare name on the facade,
    so a missing hop falls back to it.
    """
    holder = target = agent_service
    for part in method_name.split('.'):
        holder, target = target, getattr(target, part, None)
        if target is None:
            return getattr(holder, method_name.rsplit('.', 1)[-1], None)
    return target


def _resolve_agent_method(
    app: Flask, method_name: str, *, not_callable_message: str = '',
):
    """Resolve a bound agent-service method, or the wiring/guard error.

    Returns ``(method, None)`` when the agent service is wired AND the
    named method is callable. Otherwise returns ``(None, error_response)``
    where the error is the standard ``503`` ("agent service not wired")
    or a ``501`` JSON envelope the ~16 publish/git/comment/task routes
    share.

    ``not_callable_message`` overrides the 501 body — each route keeps
    its own operator-facing phrasing (``does not support push`` vs
    ``comments not supported`` vs ``does not support PR creation``)
    verbatim. Defaults to ``agent service does not support <method>``.
    """
    agent_service = app.config.get('AGENT_SERVICE')
    if agent_service is None:
        return None, (jsonify({'error': 'agent service not wired'}), 503)
    method = _agent_method(agent_service, method_name)
    if not callable(method):
        message = (
            not_callable_message
            or f'agent service does not support {method_name}'
        )
        return None, (jsonify({'error': message}), 501)
    return method, None


def _agent_git_busy_response(app: Flask, task_id: str):
    """409 while the task's agent may be running git itself, else ``None``.

    For the routes where kato runs git in the task's clones on the operator's
    behalf (push, pull, merge, update source, pull request, approve, Done).
    See ``agent_git_busy`` for why only a local-git session mid-turn counts.
    """
    reason = agent_git_busy_reason(app.config.get('SESSION_MANAGER'), task_id)
    if not reason:
        return None
    return jsonify({'error': reason, 'agent_busy': True, 'task_id': task_id}), 409


def _envelope_response(result, success_key: str, *, missing_key: str = 'no workspace'):
    """Standard publish/git-route response: success key + substring status map.

    ``result`` is the agent-service return (coerced to ``{}`` when
    falsy). When it carries an ``error`` AND the operation did NOT
    succeed (``success_key`` falsy), the status is ``404`` if
    ``missing_key`` appears in the error string else ``500``. Otherwise
    the payload is returned with the default ``200``.
    """
    result = result or {}
    if result.get('error') and not result.get(success_key):
        status = 404 if missing_key in str(result['error']) else 500
        return jsonify(result), status
    return jsonify(result)


def _send_kato_png(*, cache_control: str = '', not_found_message: str = 'not found'):
    """Serve ``<kato-repo>/kato.png`` for the logo / favicon routes.

    ``cache_control`` (when non-empty) sets the response's
    ``Cache-Control`` header — the favicon routes ask browsers to
    revalidate so a fresh ``kato.png`` is picked up; the logo route
    leaves it unset. ``not_found_message`` is the ``404`` body string
    (``'logo not found'`` vs ``'favicon not found'``), kept verbatim
    per route.
    """
    candidate = KATO_REPO_ROOT / 'kato.png'
    if not candidate.exists():
        return (not_found_message, 404)
    response = send_file(candidate, mimetype='image/png')
    if cache_control:
        response.headers['Cache-Control'] = cache_control
    return response


#: A backend id that may be folded into a per-task override key.
_BACKEND_KEY_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,31}$')


def _override_key(app: Flask, task_id: str) -> str:
    """Store key for a per-task override: the task AND its active backend.

    Model and effort are backend-specific — ``opus`` means nothing to Codex,
    which answers a request for it with "The 'opus' model is not supported
    when using Codex with a ChatGPT account" and fails the turn. Keying these
    on ``task_id`` alone made switching a task to the Codex tab inherit the
    Claude model the operator had picked, so the first message died before it
    reached the model.

    Falls back to the bare task id when the backend is unknown, which keeps
    the key stable for a single-backend host.
    """
    backend = ''
    manager = app.config.get('SESSION_MANAGER')
    resolver = getattr(manager, 'backend_for', None)
    if callable(resolver):
        try:
            backend = str(resolver(task_id) or '').strip().lower()
        except Exception:
            backend = ''
    # Only a plausible backend identifier is allowed into the key. Anything
    # else — a stub that returns an object, a resolver that answers with a
    # repr — would mint an unstable key, and the operator's saved model would
    # silently read back empty on the very next request.
    if not _BACKEND_KEY_RE.match(backend):
        backend = ''
    return f'{task_id}::{backend}' if backend else str(task_id)


# ---------------------------------------------------------------------------
# The task-mode (plan / explain) store is keyed by the BARE task id.
#
# NOT ``_override_key``. That helper appends the active backend because model
# and effort genuinely are backend-specific — ``opus`` means nothing to Codex.
# A permission mode is the opposite: it is a SAFETY LOCK, and "don't let the
# agent edit" has to hold whichever CLI happens to be running.
#
# Using the backend-suffixed key here also split one map into two shapes,
# because two readers were already using the bare id: the boot loader
# (``read_task_modes()``, which persists bare ids) and the chat route that
# actually spawns the agent. The result was a lock the UI could see and the
# spawn could not — ``/agent-mode`` wrote ``UNA-3025::claude`` while the
# spawn read ``UNA-3025``, got '', and started an ordinary editing session.
# The operator saw "Plan" in the composer and watched the agent change code.
# The same split silently dropped the lock across a restart, since the
# persisted file only ever held bare ids.
# ---------------------------------------------------------------------------

def _task_mode_of(app: Flask, task_id: str) -> str:
    """The mode the task's next spawn runs with ('' = kato's configured default).

    Plan while the ``kato:wait-planning`` tag holds the task, whatever the
    operator picked; otherwise the operator's pick; otherwise Auto for a task
    on autopilot, else the default mode for new tasks (Settings → Claude
    agent) — ``unpicked_task_mode``, the spawn's own answer.
    """
    from kato_core_lib.helpers.plan_mode_store import unpicked_task_mode
    from kato_core_lib.helpers.planning_hold_store import held_permission_mode
    # A planning hold on the task holds its side chats too.
    return held_permission_mode(
        owning_task(task_id),
        (app.config.get('TASK_PLAN_MODE_OVERRIDES') or {}).get(str(task_id), '')
        or unpicked_task_mode(task_id),
    )


def _set_task_mode_of(app: Flask, task_id: str, mode: str = '') -> bool:
    """Write (or clear) the task's agent mode; False when not wired."""
    store = app.config.get('TASK_PLAN_MODE_OVERRIDES')
    if store is None:
        return False
    key = str(task_id)
    if mode:
        store[key] = mode
    else:
        store.pop(key, None)
    return True


def _tagged_model(app: Flask, task_id: str) -> str:
    """The model the task's ``kato:model:`` tag selects ('' when none / not Claude)."""
    reader = getattr(app.config.get('PLANNING_SESSION_RUNNER'), 'tagged_model', None)
    if not callable(reader):
        return ''
    try:
        return str(reader(task_id) or '')
    except Exception:
        app.logger.exception('failed to read the model tag for task %s', task_id)
        return ''


def _get_task_override(app: Flask, key: str, task_id: str) -> str:
    """Read a per-task override (model / effort) from its config store.

    Treats a missing / ``None`` store as "no override" — returns the
    empty string, matching the GET routes' ``... or {}`` fallback.
    """
    return (app.config.get(key) or {}).get(_override_key(app, task_id), '')


def _last_user_message(manager, task_id: str) -> str:
    """The text of the task chat's most recent user message, or ''.

    Reads the live session's event history (same source the turn-end detector
    uses) without consuming it. Used to resend the flagged prompt on the
    fallback model — read BEFORE the respawn, which drops the history.
    """
    if manager is None:
        return ''
    try:
        session = manager.get_session(task_id)
        events = list(session.recent_events() or []) if session is not None else []
    except Exception:
        return ''
    for event in reversed(events):
        raw = getattr(event, 'raw', None) or {}
        if raw.get('type') != 'user':
            continue
        content = (raw.get('message') or {}).get('content')
        if isinstance(content, str) and content.strip():
            return content
        if isinstance(content, list):
            text = ' '.join(
                block.get('text', '') for block in content
                if isinstance(block, dict) and block.get('type') == 'text'
            ).strip()
            if text:
                return text
    return ''


def _set_task_override(app: Flask, key: str, task_id: str, value: str = '') -> bool:
    """Write (or clear) a per-task override; ``False`` when not wired.

    A truthy ``value`` is stored; an empty ``value`` clears the
    override (``pop``, back to the configured default). Returns
    ``False`` when the store config slot is ``None`` so the caller can
    return its ``503 {'error': 'not available'}`` — distinct from the
    ``app.config.get(...) or {}`` read path, which must NOT mutate a
    fresh throwaway dict.
    """
    store = app.config.get(key)
    if store is None:
        return False
    store_key = _override_key(app, task_id)
    if value:
        store[store_key] = value
    else:
        store.pop(store_key, None)
    return True


# Only OPTIONS is exempt: Flask/Werkzeug answers it automatically
# (allowed-methods introspection) without ever running a view
# function, so there is no route body — and therefore no side
# effect — it could reach. Every other method, INCLUDING GET/HEAD,
# is guarded: see the docstring below for why "GET never mutates"
# does not actually hold in this app.
_CSRF_EXEMPT_HTTP_METHODS = frozenset({'OPTIONS'})

#: ``Sec-Fetch-Site`` values that may reach the app. ``same-origin`` is the UI
#: itself; ``none`` is a user-initiated navigation (typed URL, bookmark) — the
#: same case the missing-header bail already lets through. ``same-site`` is
#: deliberately absent: the Origin compare is per-netloc, so another port on
#: the same host is cross-origin to it, and this must not be the looser rule.
_CSRF_ALLOWED_FETCH_SITES = frozenset({'same-origin', 'none'})


def _is_page_navigation(req) -> bool:
    """A TOP-LEVEL navigation to a page — not an API call.

    Carved out of the fetch-metadata check for two reasons, one of them
    load-bearing for the desktop app.

    The Tauri shell points its webview at ``http://localhost:<port>/?_=<nonce>``
    via ``WebviewUrl::External`` (desktop/src-tauri/src/main.rs). That is an
    embedder-initiated navigation, and the platform webviews (WKWebView on
    macOS, WebView2 on Windows) are not obliged to label it ``none`` the way a
    typed URL in a browser is. If one of them reports ``cross-site``, a strict
    check would answer the desktop app's very first request with a 403 and the
    operator would see an error page instead of kato.

    It is also not a CSRF vector. A top-level navigation loads a DOCUMENT the
    initiating page cannot read — no response body crosses back to it. The
    vector this guard exists to stop is the SUBRESOURCE one (``<img>``,
    ``fetch``), which is never ``Sec-Fetch-Mode: navigate``.

    ``/api/*`` is deliberately excluded from the carve-out: those routes have
    real side effects (permission auto-resolve, comment dispatch, merge
    commits), and while a navigation to one is noisy — it opens a visible
    window — there is no reason to permit it.
    """
    return (
        req.headers.get('Sec-Fetch-Mode') == 'navigate'
        and not req.path.startswith('/api/')
    )


def _register_csrf_guard(app: Flask) -> None:
    """Reject cross-origin requests — including GET.

    Kato has no login/session, so the risk here isn't a stolen
    authenticated cookie (there isn't one) — it's a page open in the
    operator's own browser using that browser as a network pivot to
    reach the loopback-bound API a remote attacker's own machine can't
    reach directly (e.g. a malicious page running
    ``fetch('http://127.0.0.1:5050/api/...', {method: 'POST', ...})``).
    Browsers attach ``Origin`` (or, failing that, ``Referer``) on every
    cross-origin request and on same-origin non-GET/HEAD requests too,
    so comparing it against the server's own host is a real defense
    even with zero authentication. A request with NEITHER header
    (curl, a local script, server-to-server calls, direct navigation —
    typing the URL or a bookmark) is let through — it carries no
    ambient browser context to abuse in the first place, so this
    check has nothing to defend against there.

    GET is deliberately NOT exempted, unlike a textbook CSRF guard.
    An audit turned up real GET-triggered mutations in this app:
    ``/files``/``/diff`` can commit a resolved merge, and
    ``/sessions``/``/permissions/pending``/the SSE stream can
    auto-resolve (approve/deny) a live agent's pending tool
    permission from a remembered decision — reachable via nothing
    more than ``<img src="http://127.0.0.1:5050/api/sessions">`` on
    any page the operator's browser visits, no JavaScript required.
    Browsers DO send ``Referer`` on a cross-origin ``<img>`` request
    even though they skip ``Origin`` for it — but ONLY under the default
    referrer policy, which the requesting page chooses. That made the
    Origin/Referer pair alone insufficient for GET: ``referrerpolicy=
    "no-referrer"`` on the image (or a document-wide ``<meta name=
    "referrer">``) suppresses both headers and lands on the
    no-header bail. ``Sec-Fetch-Site`` is checked first for exactly that
    reason — the browser sets it, the page cannot suppress it, and
    non-browser callers omit it so the bail still covers them.

    Comparison is allowlist-style (reject unless it resolves to OUR
    host), not blocklist-style (reject only a resolvable mismatch).
    ``Origin: null`` — sent by real browsers from an opaque-origin
    context (a sandboxed iframe without ``allow-same-origin``, a
    ``data:`` URI) — is the textbook null-origin CSRF bypass: it IS a
    header the attacker's page sent, but ``urlsplit('null').netloc``
    is ``''``, which a blocklist compare (``origin_host and ... !=``)
    silently treated identically to "no header sent at all." A header
    that was sent but doesn't resolve to a real host is exactly the
    suspicious case, not the safe one.
    """
    @app.before_request
    def _reject_cross_origin_request():
        if request.method in _CSRF_EXEMPT_HTTP_METHODS:
            return None
        # Fetch metadata FIRST, because the Origin/Referer pair below can be
        # switched off by the very page this guard exists to stop.
        #
        # The docstring's justification for covering GET — "browsers DO send
        # Referer on a cross-origin <img>" — holds only under the DEFAULT
        # referrer policy, and the requesting page picks the policy. All three
        # of these reach the ``if not origin: return None`` bail below with
        # neither header, and were allowed:
        #
        #     <img src="http://127.0.0.1:5050/api/sessions" referrerpolicy="no-referrer">
        #     <meta name="referrer" content="no-referrer">  (document-wide)
        #     fetch(url, {mode: 'no-cors', referrerPolicy: 'no-referrer'})
        #
        # ``Sec-Fetch-Site`` is a forbidden header name: the browser sets it,
        # page script cannot forge or clear it, and referrer policy has no
        # effect on it. Non-browser callers (curl, the /healthz probe,
        # server-to-server) omit it entirely, so the deliberate
        # no-ambient-context exemption below survives untouched.
        #
        # Only ``same-origin`` and ``none`` (direct navigation — typed URL or
        # bookmark) are accepted, matching what the Origin compare already
        # enforces: it compares ``netloc``, so a different PORT on the same
        # host is cross-origin and rejected. Accepting ``same-site`` here
        # would be looser than the check it backs up.
        #
        # Deliberately no ``Sec-Fetch-Dest`` rule: browsers send Dest and Site
        # together, so for the attack this closes, Dest adds nothing Site has
        # not already caught — and a Dest allowlist is one more thing to get
        # wrong against a future request type.
        fetch_site = request.headers.get('Sec-Fetch-Site', '')
        if (
            fetch_site
            and fetch_site not in _CSRF_ALLOWED_FETCH_SITES
            and not _is_page_navigation(request)
        ):
            return jsonify({'error': 'cross-origin request rejected'}), 403
        origin = request.headers.get('Origin') or request.headers.get('Referer') or ''
        if not origin:
            return None
        origin_host = urlsplit(origin).netloc
        if origin_host != request.host:
            return jsonify({'error': 'cross-origin request rejected'}), 403
        return None


def _register_side_chat_scope(app: Flask) -> None:
    """Point a side chat's file requests at its task's folder.

    The composer lists files for ``@`` and saves attachments there. Its draft is
    not one of these: it would overwrite the task's own.
    """
    @app.url_value_preprocessor
    def task_folder_of_side_chat(endpoint, values):
        if endpoint in ('list_session_files', 'upload_session_attachment'):
            values['task_id'] = owning_task(values['task_id'])

    @app.before_request
    def side_chat_draft_stays_in_the_browser():
        if request.endpoint in ('get_session_draft', 'set_session_draft'):
            if is_side_chat(request.view_args.get('task_id')):
                return jsonify({'text': '', 'images': [], 'ok': True})
        return None


def create_app(
    *,
    session_manager=None,
    workspace_manager=None,
    planning_session_runner=None,
    fallback_state_dir: str = '',
    status_broadcaster=None,
    agent_service=None,
    force_scan_event=None,
    scan_in_progress_event=None,
    hook_runner=None,
    needs_config=False,
    file_tree_cache_dir: str = '',
) -> Flask:
    app = Flask(
        __name__,
        template_folder=str(REPO_ROOT / 'templates'),
        static_folder=str(REPO_ROOT / 'static'),
    )
    _register_csrf_guard(app)
    # kato serves its own static files, so nothing else compresses them: the
    # UI bundle went out at 5.3 MB on every cold load where 1.5 MB would do.
    register_response_compression(app)
    if session_manager is None:
        session_manager = _build_fallback_manager(fallback_state_dir)
    app.config['SESSION_MANAGER'] = session_manager
    app.config['WORKSPACE_MANAGER'] = workspace_manager
    app.config['PLANNING_SESSION_RUNNER'] = planning_session_runner
    _register_side_chat_scope(app)
    app.config['STATUS_BROADCASTER'] = status_broadcaster
    app.config['AGENT_SERVICE'] = agent_service
    app.config['FORCE_SCAN_EVENT'] = force_scan_event
    app.config['SCAN_IN_PROGRESS_EVENT'] = scan_in_progress_event
    app.config['HOOK_RUNNER'] = hook_runner
    # The Files pane's last-built tree per task (file_tree_cache.py). On disk
    # only when the caller names a directory, which kato's own boot does; a
    # bare app (tests, the dev server) keeps it in memory for its lifetime.
    app.config['FILE_TREE_CACHE'] = FileTreeCache(file_tree_cache_dir or None)
    # True when kato booted UNCONFIGURED (setup mode): the webserver is up so
    # the operator can configure from the UI, but there's no ticket service
    # and no scan loop. The onboarding gate reads this via /api/config-status.
    app.config['NEEDS_CONFIG'] = bool(needs_config)
    # The last failed in-process start attempt's error (set by main's setup
    # wait loop, cleared on success) so the wizard can show WHY kato didn't
    # start instead of silently claiming "all set".
    app.config['SETUP_ERROR'] = ''
    app.config['TASK_MODEL_OVERRIDES'] = {}
    # The pinned model a flagged session retries on — the "go down a version"
    # the chat offers when the API's safeguards reject a turn. A full id, not
    # an alias (an alias always resolves to the LATEST, i.e. the version that
    # was flagged). Configurable via KATO_CLAUDE_FALLBACK_MODEL; an ABSENT var
    # defaults to the previous Opus, while an explicit empty value disables the
    # offer.
    app.config['SAFEGUARD_FALLBACK_MODEL'] = os.environ.get(
        'KATO_CLAUDE_FALLBACK_MODEL', 'claude-opus-4-8',
    ).strip()
    # Per-task chat effort override (Claude ``--effort`` level), set from
    # the composer's effort selector. Empty/absent => the configured
    # default. Applied on (re)spawn of the chat session.
    app.config['TASK_EFFORT_OVERRIDES'] = {}
    # Per-task "plan mode" lock, set from the composer's plan-mode toggle.
    # When on, the chat session spawns with ``--permission-mode plan`` so
    # the agent can ONLY plan — it never edits files or runs mutating
    # tools. Stored as the literal ``'plan'`` (on) or '' (off, the
    # configured default). Like model/effort the CLI bakes the mode at
    # spawn, so toggling it on a live idle session forces a respawn.
    #
    # Unlike model/effort, plan mode is a SAFETY lock, so it persists across
    # restarts: reload the locked tasks from ``plan_mode.json`` into the
    # live override map at boot, so the next respawn re-applies the lock.
    # Reloads EVERY persisted mode, not just the plan lock: the composer's
    # mode picker writes the literal ``--permission-mode`` here, so a task
    # left on "Manual" must come back on Manual rather than silently
    # dropping to the permissive default.
    from kato_core_lib.helpers.plan_mode_store import read_task_modes
    app.config['TASK_PLAN_MODE_OVERRIDES'] = dict(read_task_modes())

    # Per-task Remote Control preference (the composer's ``/`` menu, Claude
    # only): the set of tasks whose chat session should be reachable from
    # claude.ai / the Claude app. Unlike model / effort / permission-mode
    # this is NOT a spawn flag — it is a control request sent to the running
    # subprocess — but it still has to be remembered, because the bridge dies
    # with that subprocess and kato respawns chat sessions constantly. Loaded
    # from ``remote_control.json`` at boot and re-applied on every spawn.
    from kato_core_lib.helpers.remote_control_store import read_remote_control_tasks
    app.config['TASK_REMOTE_CONTROL'] = set(read_remote_control_tasks())

    # Cache-bust the unhashed static bundles. ``static/build/app.js``
    # and ``static/css/app.css`` keep fixed names across rebuilds, so
    # ``url_for('static', …)`` yields a stable URL the browser caches
    # forever — every UI change silently 304s to the old asset until a
    # manual hard-reload. Appending the file's mtime as ``?v=`` makes
    # the URL change whenever the file does, so a normal reload always
    # picks up a rebuilt bundle / edited CSS. Falls back to the plain
    # URL if the file is missing (e.g. before the first build).
    static_root = REPO_ROOT / 'static'

    @app.context_processor
    def _inject_asset_url():  # noqa: WPS430 (Flask requires a closure here)
        def asset_url(filename: str) -> str:
            url = url_for('static', filename=filename)
            try:
                version = int((static_root / filename).stat().st_mtime)
            except OSError:
                return url
            separator = '&' if '?' in url else '?'
            return f'{url}{separator}v={version}'

        return {
            'asset_url': asset_url,
            'ui_build_id': lambda: ui_build_id(static_root),
        }

    # The cache-bust above only helps a page that is RELOADED. A window that
    # is simply left open keeps running the bundle it loaded, however many
    # times the bundle is rebuilt underneath it — every UI fix needed someone
    # to remember to reload before it existed for them. So the page is told
    # which build it loaded (a <meta> in index.html) and every API response
    # says which build is current; when the two part ways, the UI reloads
    # itself (stores/uiBuildStore.js).
    @app.after_request
    def _stamp_ui_build(response):  # noqa: WPS430
        if request.path.startswith('/api/'):
            response.headers[UI_BUILD_HEADER] = ui_build_id(static_root)
        elif request.endpoint == 'static' and response.status_code in (200, 206, 304):
            filename = (request.view_args or {}).get('filename', '')
            if _UI_HASHED_ASSET.fullmatch(filename):
                response.cache_control.no_cache = None
                response.cache_control.public = True
                response.cache_control.max_age = 365 * 24 * 60 * 60
                response.cache_control.immutable = True
        return response

    _register_http_routes(app)
    _register_streaming_routes(app)
    _register_status_routes(app)
    from kato_webserver.review_loop_routes import register_review_loop_routes
    register_review_loop_routes(
        app, collect_diffs=lambda task_id: _collect_review_diffs(app, task_id),
    )
    from kato_webserver.usage_routes import register_usage_routes
    register_usage_routes(app)
    from kato_webserver.lid_awake_routes import register_lid_awake_routes
    register_lid_awake_routes(app)
    from kato_webserver.task_container_routes import register_task_container_routes
    register_task_container_routes(app)
    from kato_webserver.shutdown_routes import register_shutdown_routes
    register_shutdown_routes(app)
    from kato_webserver.release_notes_routes import register_release_notes_routes
    register_release_notes_routes(app)
    from kato_webserver.local_task_routes import register_local_task_routes
    register_local_task_routes(
        app,
        set_mode=lambda task_id, mode: _set_task_mode_of(app, task_id, mode),
        set_override=lambda key, task_id, value: _set_task_override(app, key, task_id, value),
        effort_levels=lambda: _discover_chat_effort_levels(app),
        start_chat=lambda task_id, text: _spawn_or_reject_chat_session(app, task_id, text),
    )
    from kato_webserver.plan_queue_routes import register_plan_queue_routes
    register_plan_queue_routes(app, effort_levels=lambda: _discover_chat_effort_levels(app))
    from kato_webserver.plan_question_routes import register_plan_question_routes
    register_plan_question_routes(app)
    from kato_webserver.consultation_routes import register_consultation_routes
    register_consultation_routes(app)
    from kato_webserver.task_definition_routes import register_task_definition_routes
    register_task_definition_routes(app)
    from kato_webserver.chat_image_routes import register_chat_image_routes
    register_chat_image_routes(app)
    from kato_webserver.chat_tool_output import register_chat_output_routes
    register_chat_output_routes(app)
    from kato_webserver.browser_routes import register_browser_routes
    register_browser_routes(app)
    from kato_webserver.terminal_routes import register_terminal_routes
    register_terminal_routes(app)
    from kato_webserver.handover_routes import register_handover_routes
    register_handover_routes(app)
    from kato_webserver.claude_models_routes import register_claude_models_routes
    register_claude_models_routes(app)
    from kato_webserver.skill_routes import register_skill_routes
    register_skill_routes(app)
    from kato_webserver.folder_dialog_routes import register_folder_dialog_routes
    register_folder_dialog_routes(app)
    from kato_webserver.connection_routes import register_connection_routes
    register_connection_routes(app)
    from kato_webserver.quick_start_routes import register_quick_start_routes
    register_quick_start_routes(app)
    return app


#: The files a page load pulls in. Their mtimes, together, identify the build
#: a window is running — the same files ``asset_url`` cache-busts.
_UI_BUILD_FILES = ('build/app.js', 'build/app.css', 'css/app.css')
_UI_HASHED_ASSET = re.compile(r'build/assets/[^/]+-[A-Za-z0-9_-]{8}\.[^./]+')

#: Response header naming the build currently on disk.
UI_BUILD_HEADER = 'X-Kato-UI-Build'


def ui_build_id(static_root: Path) -> str:
    """An id that changes whenever any file of the UI bundle is rewritten.

    A missing file contributes ``0`` rather than failing: before the first
    build there is nothing to compare, and the id only has to be EQUAL for the
    same files and different for different ones.
    """
    parts: list[str] = []
    for filename in _UI_BUILD_FILES:
        try:
            parts.append(str(int((static_root / filename).stat().st_mtime)))
        except OSError:
            parts.append('0')
    return '-'.join(parts)


# ----- HTTP routes -----


#: Extensions served with their REAL content type so a browser renders them.
#: Deliberately an allowlist: these bytes come from an agent, and anything
#: not listed is handed back as an opaque download rather than something the
#: browser will execute or render in the operator's own origin.
# A workspace file served as bytes is agent-written: nothing in it may run.
_RAW_FILE_CSP = "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'"
_BASE_IMAGE_MAX_BYTES = 10 * 1024 * 1024

_INLINE_MEDIA_TYPES = {
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.gif': 'image/gif',
    '.webp': 'image/webp',
    '.avif': 'image/avif',
    '.bmp': 'image/bmp',
    '.ico': 'image/x-icon',
    '.svg': 'image/svg+xml',
    '.pdf': 'application/pdf',
}


#: Parallelism for the Files-tree build. Each repo is four git/disk passes;
#: past a handful the disk, not the CPU, is the limit, so this is deliberately
#: modest rather than "one thread per repo".
_FILES_TREE_MAX_WORKERS = 8


def build_in_parallel(items, build_one, max_workers: int = _FILES_TREE_MAX_WORKERS):
    """``[build_one(item) …]`` computed concurrently, ``None``s dropped.

    ORDER IS THE POINT. The Files pane renders repos in the order the task
    lists them, so results are placed by index rather than appended as they
    finish — a fan-out that returns them in completion order would shuffle
    the pane on every load.

    Extracted from the route so the concurrency and the ordering can be
    tested without standing up Flask, a workspace manager and a git tree.
    """
    entries = list(items or [])
    if not entries:
        return []
    workers = max(1, min(len(entries), max_workers))
    if workers == 1:
        built = [build_one(entry) for entry in entries]
    else:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            built = list(executor.map(build_one, entries))
    return [entry for entry in built if entry is not None]


def _resolve_task_workspace_file(app, task_id: str, path_arg: str):
    """``(Path, None)`` for a readable file, or ``(None, error_response)``.

    THE single place a caller-supplied path is checked against the task's
    workspace roots. Extracted rather than copied so the raw-asset route
    below cannot drift from it — a second, slightly-different copy of a
    containment check is how a path-traversal hole gets introduced.
    """
    workspace_manager = app.config.get('WORKSPACE_MANAGER')
    task_root = task_workspace_root(workspace_manager, task_id)
    raw_path = Path(path_arg)
    absolute_path = None
    if task_root and raw_path.is_absolute():
        try:
            absolute_path = raw_path.resolve()
            if _is_inside(absolute_path, Path(task_root).resolve()) and absolute_path.is_file():
                return absolute_path, None
        except (OSError, ValueError):
            pass
    # Build the set of legitimate workspace roots for this task
    # so we can refuse anything that escapes them.
    roots: list[str] = []
    for repo_id in _task_repository_ids(workspace_manager, task_id):
        cwd = _repository_cwd(workspace_manager, task_id, repo_id)
        if cwd:
            roots.append(cwd)
    # The TASK FOLDER itself, not just the repo clones inside it. The
    # agent writes real deliverables there — a scratch HTML page to try
    # something in a browser, pr_description.md, plan.md — and the
    # operator opening one got "path is outside the task workspace",
    # which reads as kato refusing to show a file it just told them it
    # created. It is the task's own folder, so it is in scope by
    # definition; ``task_workspace_root`` never derives it by walking
    # up from a repo path, so this cannot widen to the operator's whole
    # source root.
    if task_root:
        roots.append(task_root)
    if not roots:
        manager = app.config['SESSION_MANAGER']
        legacy_cwd = _record_cwd_or_none(manager, task_id)
        if legacy_cwd:
            roots.append(legacy_cwd)
    if not roots:
        return None, (jsonify({'error': 'no workspace for this task'}), 404)
    # The file tree returns repo-relative paths (e.g.
    # ``dev_scripts/export_users.py``) — the UI forwards those
    # verbatim. An absolute path is also accepted so legacy
    # callers / direct API users keep working. For a relative
    # input we try joining with each workspace root and pick the
    # first one that lands on a real file inside that root.
    candidates: list[Path] = []
    if raw_path.is_absolute():
        try:
            candidates.append(absolute_path if absolute_path is not None else raw_path.resolve())
        except (OSError, ValueError):
            return None, (jsonify({'error': 'invalid path'}), 400)
    else:
        for root in roots:
            try:
                candidates.append((Path(root) / raw_path).resolve())
            except (OSError, ValueError):
                continue
    resolved_roots: list[Path] = []
    for root in roots:
        try:
            resolved_roots.append(Path(root).resolve())
        except (OSError, ValueError):
            continue
    # First preference: a candidate that lives inside a root AND
    # exists on disk — the file the operator actually clicked.
    # Fallback: a candidate that lives inside a root but doesn't
    # exist (so the caller still gets a clear 404 instead of a
    # 403). 403 is reserved for "path escaped every root".
    resolved: Path | None = None
    in_workspace: Path | None = None
    for candidate in candidates:
        inside_a_root = any(
            _is_inside(candidate, root_resolved)
            for root_resolved in resolved_roots
        )
        if not inside_a_root:
            continue
        if in_workspace is None:
            in_workspace = candidate
        if candidate.is_file():
            resolved = candidate
            break
    if resolved is None and in_workspace is None:
        return None, (jsonify({'error': 'path is outside the task workspace'}), 403)
    if resolved is None:
        return None, (jsonify({'error': 'file not found'}), 404)
    if not resolved.is_file():
        return None, (jsonify({'error': 'file not found'}), 404)
    return resolved, None


def _register_http_routes(app: Flask) -> None:

    @app.get('/')
    def index() -> str:
        # Minimal HTML shell — the React bundle fetches /api/sessions
        # itself and re-renders on every poll, so server-side template
        # rendering of the tab list is gone.
        return render_template('index.html')

    @app.get('/api/sessions')
    def list_sessions():
        records = _records_as_dicts(
            app.config['SESSION_MANAGER'],
            app.config.get('WORKSPACE_MANAGER'),
            app.config.get('AGENT_SERVICE'),
            app=app,
        )
        return conditional_json_response(app, request, TaggedPayload.from_payload(records))

    @app.post('/api/refresh')
    def refresh_discovery_cache():
        """Drop a named discovery cache. See ``cache_refresh`` for the why.

        One route rather than a refresh verb per resource, so the whole
        feature is a file, a route and a client util — removable in one go.
        """
        from kato_webserver.cache_refresh import TARGET_NAMES, refresh_target
        body = request.get_json(silent=True) or {}
        target = text_from_mapping(body, 'target')
        ok, error = refresh_target(app, target)
        if not ok:
            status = 400 if target not in TARGET_NAMES else 500
            return jsonify({'ok': False, 'error': error}), status
        return jsonify({'ok': True, 'target': target})

    @app.get('/api/models')
    def list_models():
        # Discovered, not hardcoded: Claude serves the stable CLI aliases
        # (opus/sonnet/haiku) with live version labels when a credential is
        # available; Codex reads its own model cache. The picker can no longer
        # show a stale version (it used to hardcode "Opus 4.7"). ``?refresh=1``
        # bypasses the discovery cache so the UI refresh updates labels live.
        # No ``?refresh``: re-probing spawns a subprocess and calls out to
        # the models API, so it is POST /api/refresh now. This stays a read.
        return jsonify({'models': _discover_chat_models(app, backend=_requested_backend())})

    @app.get('/api/openrouter/models')
    def list_openrouter_models():
        # Live OpenRouter catalogue for the settings ``OPENHANDS_LLM_MODEL``
        # autocomplete (the field declares ``datalist: 'openrouter'``). Same shape
        # as ``/api/models`` — ``{'models': [{id, label}]}`` — so the FE fetches it
        # the same way; cached + fallback, so the request never fails the page.
        return jsonify({'models': _discover_openrouter_models(app)})

    @app.get('/api/sessions/<task_id>/model')
    def get_session_model(task_id: str):
        # The operator's own pick, else the model the ticket's ``kato:model:``
        # tag selects — the picker shows what a spawn will actually run.
        picked = _get_task_override(app, 'TASK_MODEL_OVERRIDES', task_id)
        return jsonify({'model': picked or _tagged_model(app, task_id)})

    @app.post('/api/sessions/<task_id>/model')
    def set_session_model(task_id: str):
        body = request.get_json(silent=True) or {}
        model = text_from_mapping(body, 'model')
        if not _set_task_override(app, 'TASK_MODEL_OVERRIDES', task_id, model):
            return jsonify({'error': 'not available'}), 503
        return jsonify({'model': model})

    # The pinned fallback model (and its human label) the chat offers when a
    # turn is flagged by the API's safeguards. Empty ``model`` → no offer.
    @app.get('/api/safeguard-fallback')
    def safeguard_fallback():
        model = str(app.config.get('SAFEGUARD_FALLBACK_MODEL', '') or '')
        return jsonify({'model': model, 'label': model_display_label(model)})

    # Retry a safeguard-flagged turn on the pinned fallback model: pin it as
    # the task's model override, then respawn the chat on it and resend the
    # flagged message (the model change forces the respawn). The operator
    # triggers this from the "retry on <fallback>" action on the flagged turn.
    @app.post('/api/sessions/<task_id>/retry-on-fallback')
    def retry_on_fallback_model(task_id: str):
        fallback = str(app.config.get('SAFEGUARD_FALLBACK_MODEL', '') or '')
        if not fallback:
            return jsonify({'error': 'no safeguard fallback model is configured'}), 503
        body = request.get_json(silent=True) or {}
        manager = app.config.get('SESSION_MANAGER')
        # The message to retry: whatever the caller passed, else the flagged
        # turn's own prompt — the last user message, READ BEFORE the respawn
        # terminates the session (recent_events dies with it).
        text = text_from_mapping(body, 'text') or _last_user_message(manager, task_id)
        if not text:
            return jsonify({'error': 'nothing to retry (no message to resend)'}), 400
        if not _set_task_override(app, 'TASK_MODEL_OVERRIDES', task_id, fallback):
            return jsonify({'error': 'not available'}), 503
        if manager is not None:
            try:
                manager.terminate_session(task_id, remove_record=False)
            except Exception:
                app.logger.exception(
                    'failed to terminate session for safeguard-fallback respawn (task %s)',
                    task_id,
                )
        return _spawn_or_reject_chat_session(app, task_id, text)

    # Composer draft (the in-progress prompt: text + pasted images), persisted
    # server-side in <workspace>/.kato-prompts.json so it survives a refresh, a
    # different browser, and switching tasks — not just per-browser localStorage.
    @app.get('/api/sessions/<task_id>/draft')
    def get_session_draft(task_id: str):
        workspace_manager = app.config.get('WORKSPACE_MANAGER')
        if workspace_manager is None:
            return jsonify({'text': '', 'images': []})
        try:
            workspace_dir = workspace_manager.workspace_path(task_id)
        except Exception:  # noqa: BLE001 - best-effort; unknown task → empty draft
            return jsonify({'text': '', 'images': []})
        return jsonify(read_draft(workspace_dir))

    @app.post('/api/sessions/<task_id>/draft')
    def set_session_draft(task_id: str):
        workspace_manager = app.config.get('WORKSPACE_MANAGER')
        if workspace_manager is None:
            return jsonify({'error': 'not available'}), 503
        body = request.get_json(silent=True) or {}
        try:
            workspace_dir = workspace_manager.workspace_path(task_id)
        except Exception:  # noqa: BLE001 - best-effort; unknown task is a no-op
            return jsonify({'ok': True})
        write_draft(workspace_dir, body.get('text', ''), body.get('images', []))
        return jsonify({'ok': True})

    @app.post('/api/sessions/<task_id>/attachments')
    def upload_session_attachment(task_id: str):
        """Save a large composer attachment into the task workspace.

        Small text files are inlined into the prompt by the composer. Past a
        size threshold that only wastes context and truncates the interesting
        part, so the file is written to disk here and the prompt references
        its path instead — the agent reads it with its own tools.
        """
        workspace_manager = app.config.get('WORKSPACE_MANAGER')
        if workspace_manager is None:
            return jsonify({'ok': False, 'error': 'not available'}), 503
        upload = request.files.get('file')
        if upload is None:
            return jsonify({'ok': False, 'error': 'no file in the request'}), 400
        try:
            workspace_dir = workspace_manager.workspace_path(task_id)
        except Exception:  # noqa: BLE001 - unknown task has nowhere to write
            return jsonify(
                {'ok': False, 'error': 'no workspace for this task'},
            ), 404
        result = save_attachment(workspace_dir, upload.filename, upload.read())
        return jsonify(result), (200 if result.get('ok') else 400)

    @app.get('/api/effort-levels')
    def list_effort_levels():
        # Discovered from the live CLI's --help (not hardcoded), so the
        # set tracks the installed agent version. '' = "Auto" (configured
        # default). ``default`` is the configured effort the UI shows as
        # the Auto resolution.
        backend = _requested_backend()
        return jsonify({
            'levels': _discover_chat_effort_levels(app, backend),
            'default': _configured_chat_effort(app, backend),
        })

    @app.get('/api/sessions/<task_id>/effort')
    def get_session_effort(task_id: str):
        return jsonify({'effort': _get_task_override(app, 'TASK_EFFORT_OVERRIDES', task_id)})

    @app.post('/api/sessions/<task_id>/effort')
    def set_session_effort(task_id: str):
        body = request.get_json(silent=True) or {}
        effort = text_from_mapping(body, 'effort').lower()
        # Guard "not wired" BEFORE validation so a missing store still
        # returns 503 (not a 400) even for an unknown effort.
        if app.config.get('TASK_EFFORT_OVERRIDES') is None:
            return jsonify({'error': 'not available'}), 503
        # '' clears the override (back to Auto). Any explicit level must be
        # one the CLI actually advertises, so a typo can't reach the spawn.
        levels = _discover_chat_effort_levels(app, _task_backend(app, task_id))
        if effort and effort not in levels:
            return jsonify({
                'error': f'unknown effort {effort!r}; '
                f'expected one of {levels} or empty',
            }), 400
        _set_task_override(app, 'TASK_EFFORT_OVERRIDES', task_id, effort)
        return jsonify({'effort': effort})

    # NOTE: there is no ``/plan-mode`` route pair. It was the boolean ancestor
    # of ``/agent-mode`` below, superseded when Plan became one entry in the
    # composer's modes picker, and by then nothing called it: MessageForm took
    # ``planMode``/``onPlanModeChange`` as props and referenced neither, so the
    # GET fed state no one read and the POST was unreachable from any UI.
    #
    # Removed rather than left dormant because the POST was not inert. Both
    # routes wrote the SAME override map and the same ``plan_mode.json`` record
    # as ``/agent-mode``, but through a boolean — so ``{"plan_mode": false}``
    # wrote '' over whatever was there, including a ``bypassPermissions`` lock,
    # and then called ``_stop_live_session_on_restriction_change`` on the way out. A
    # dead endpoint that can clear a safety lock and kill a live session is
    # worse than one that merely wastes a request.
    #
    # Read "is this task plan-locked" as ``mode == 'plan'`` off ``/agent-mode``.

    @app.get('/api/sessions/<task_id>/agent-mode')
    def get_session_agent_mode(task_id: str):
        """The task's agent mode — the literal ``--permission-mode`` to spawn with.

        Empty string means "kato's configured default" (acceptEdits), which is
        what the composer shows as "Edit automatically".

        ``held_by_tag`` names the ticket tag deciding the mode ('' when none),
        so the composer can say why it shows Plan.
        """
        from kato_core_lib.data_layers.data.fields import TaskTags
        from kato_core_lib.helpers.planning_hold_store import task_is_planning_held
        return jsonify({
            'mode': _task_mode_of(app, task_id),
            'held_by_tag': (
                TaskTags.WAIT_PLANNING if task_is_planning_held(task_id) else ''
            ),
        })

    @app.post('/api/sessions/<task_id>/agent-mode')
    def set_session_agent_mode(task_id: str):
        """Set the task's agent mode. Persisted — it survives a restart.

        Rejects anything outside the known set rather than passing it to the
        CLI: an unrecognised ``--permission-mode`` makes the spawn fail, which
        would look like "kato stopped responding" long after the bad value was
        chosen.
        """
        body = request.get_json(silent=True) or {}
        mode = str(body.get('mode', '') or '').strip()
        if mode not in AGENT_PERMISSION_MODES:
            return jsonify({
                'error': f'unknown mode {mode!r}',
                'allowed': sorted(AGENT_PERMISSION_MODES),
            }), 400
        # "Edit automatically" picked while a default mode is set: kept as an
        # explicit acceptEdits, or it would read back as that default.
        from kato_core_lib.helpers.plan_mode_store import picked_mode_to_store
        mode = picked_mode_to_store(mode, task_id)
        if not _set_task_mode_of(app, task_id, mode):
            return jsonify({'error': 'not available'}), 503
        # ``kato:wait-planning`` only decides the STARTING mode. A pick made
        # on the fly wins, so the tag must not drag the task back into Plan —
        # it yields until the tag is removed and added again.
        if mode != PLAN_PERMISSION_MODE:
            from kato_core_lib.helpers.planning_hold_store import yield_planning_hold
            yield_planning_hold(task_id)
        # Best-effort persistence — a write failure must not fail the choice
        # the operator just made in the live session.
        from kato_core_lib.helpers.plan_mode_store import set_task_mode
        set_task_mode(task_id, mode)
        stopped = _stop_live_session_on_restriction_change(app, task_id, mode)
        return jsonify({'mode': mode, 'session_stopped': stopped})

    @app.post('/api/sessions/<task_id>/planning-hold/release')
    def release_session_planning_hold(task_id: str):
        """Drop the planning hold from HERE, without opening the tracker.

        Removes ``kato:wait-planning`` from the ticket and then clears the
        hold. The tag is what the next scan reads, so clearing only the local
        record would re-hold the task within a scan cycle — the operator would
        pick a mode, watch it stick, and find themselves back in Plan.

        The ticket write can fail (token, permissions, tracker down). It
        answers ``502`` and the task stays held, because a picker that unlocks
        while every spawn still runs Plan is the failure this whole mechanism
        exists to prevent.
        """
        release = _agent_method(
            app.config.get('AGENT_SERVICE'), 'release_planning_hold',
        )
        if not callable(release):
            return jsonify({'error': 'not available'}), 503
        try:
            result = release(task_id) or {}
        except Exception as exc:
            app.logger.exception('could not release the planning hold of %s', task_id)
            return jsonify({'error': str(exc) or 'could not update the ticket'}), 502
        if not result.get('ok'):
            return jsonify({
                'error': result.get('error') or 'could not update the ticket',
            }), 502
        return jsonify(result)

    @app.get('/api/sessions/<task_id>/remote-control')
    def get_session_remote_control(task_id: str):
        """Remote Control status for a task's chat session.

        ``{supported, enabled, live, session_url, connect_url}``. ``enabled``
        is the operator's PREFERENCE (persisted); ``live`` says whether a
        running subprocess is actually bridged right now. The two differ
        legitimately — an idle tab has no subprocess, so the preference is on
        and nothing is bridged until the next message respawns it.
        """
        return jsonify(_remote_control_status(app, task_id))

    @app.post('/api/sessions/<task_id>/remote-control')
    def set_session_remote_control(task_id: str):
        """Turn Remote Control on/off for a task's chat session.

        Applies to the live subprocess when there is one, and is persisted
        either way so the next spawn re-applies it.
        """
        body = request.get_json(silent=True) or {}
        on = bool(body.get('enabled'))
        store = app.config.get('TASK_REMOTE_CONTROL')
        if store is None:
            return jsonify({'error': 'not available'}), 503
        if on and not _remote_control_supported(app, task_id):
            return jsonify({
                'error': 'this agent CLI does not support remote control',
            }), 400
        applied, error = _apply_remote_control(app, task_id, on)
        # Turning it OFF is persisted even when the live call failed: the
        # operator has said "stop exposing this session", and a preference
        # that stayed on would quietly re-bridge on the next spawn. Turning
        # it ON is only persisted once the CLI has actually agreed, so a
        # refusal (not signed in, CLI too old) never leaves kato claiming a
        # bridge that was never built.
        if not on or not error:
            _store_remote_control(app, task_id, on)
        status = _remote_control_status(app, task_id)
        if error:
            status['error'] = error
            return jsonify(status), 502
        status['applied'] = applied
        return jsonify(status)

    @app.get('/api/sessions/<task_id>/plan')
    def get_session_plan(task_id: str):
        """Return the agent's captured plan (``<workspace>/plan.md``).

        Written by ``ResumePromptWatcher`` whenever the agent presents a
        plan via ExitPlanMode (see ``plan_capture_utils`` / ``plan_writer``).
        The UI polls this to auto-open the plan in the centre pane for
        review — ``mtime`` drives the "a NEW plan just landed" detection so
        the view only auto-opens on a fresh plan, never on every refresh.

        Always 200: ``{ exists, content, mtime, captured_mtime }``.
        ``{exists: false, content: '', mtime: 0}`` for a task with no plan
        yet, no workspace, or any read error — the UI treats all of those the
        same.

        ``mtime`` moves on EVERY write, including the agent ticking a box in
        the plan's progress checklist; ``captured_mtime`` moves only when kato
        captures a NEW plan. The UI refreshes the content off the first and
        auto-opens off the second — otherwise every finished milestone would
        yank the centre pane onto the plan.

        ``?known_mtime=`` is the client echoing the timestamp of the plan it
        already holds. A match answers ``{exists, mtime, unchanged: True}``
        and the file is never read: the plan is polled every five seconds and
        changes only when the agent presents a new one, so re-sending it was
        up to 33 KB a tick (measured) of text the pane already had. Same
        pattern as the file route below.
        """
        from pathlib import Path

        from kato_core_lib.helpers.plan_writer import (
            PLAN_FILENAME,
            plan_captured_mtime,
        )

        empty = {'exists': False, 'content': '', 'mtime': 0}
        workspace_manager = app.config.get('WORKSPACE_MANAGER')
        if workspace_manager is None:
            return jsonify(empty)
        try:
            workspace_dir = workspace_manager.workspace_path(task_id)
        except Exception:  # noqa: BLE001 - unknown task → no plan
            return jsonify(empty)
        if not workspace_dir:
            return jsonify(empty)
        plan_path = Path(str(workspace_dir)) / PLAN_FILENAME
        try:
            if not plan_path.is_file():
                return jsonify(empty)
            # Stat BEFORE reading: an unchanged plan costs no file read at all.
            mtime = plan_path.stat().st_mtime_ns
            known_mtime = (request.args.get('known_mtime') or '').strip()
            if known_mtime and known_mtime == str(mtime):
                return jsonify({'exists': True, 'mtime': mtime, 'unchanged': True})
            content = plan_path.read_text(encoding='utf-8')
        except (OSError, ValueError, UnicodeDecodeError):
            return jsonify(empty)
        # No marker (a plan written before it existed) → the file's own
        # mtime, which for such a plan only ever moved on a capture.
        captured = plan_captured_mtime(workspace_dir) or mtime
        return jsonify({
            'exists': True,
            'content': content,
            'mtime': mtime,
            'captured_mtime': captured,
        })

    @app.post('/api/scan/trigger')
    def trigger_scan():
        force_event = app.config.get('FORCE_SCAN_EVENT')
        in_progress = app.config.get('SCAN_IN_PROGRESS_EVENT')
        if force_event is None:
            return jsonify({'status': 'unavailable'}), 503
        if in_progress is not None and in_progress.is_set():
            return jsonify({'status': 'scanning'})
        force_event.set()
        return jsonify({'status': 'triggered'})

    @app.get('/api/scan/status')
    def scan_status():
        """Is a scan running RIGHT NOW?

        The trigger above only SETS an event and returns — the scan itself runs
        on the scan-loop thread and takes as long as it takes. So the POST
        finishing says nothing about the scan finishing, and the Scan-now
        button, which spun for exactly as long as that request was in flight,
        blinked once and went idle while kato was still working. This endpoint
        is the actual answer, read from the same ``SCAN_IN_PROGRESS`` event the
        scan loop sets around ``job.run()``.

        ``available`` is False when no scan loop is wired (a webserver-only
        boot, setup mode), so the caller can stop polling instead of waiting
        for a state that will never arrive.
        """
        in_progress = app.config.get('SCAN_IN_PROGRESS_EVENT')
        return jsonify({
            'scanning': bool(in_progress is not None and in_progress.is_set()),
            'available': in_progress is not None,
        })

    @app.get('/api/sessions/<task_id>')
    def get_session(task_id: str):
        manager = app.config['SESSION_MANAGER']
        record = manager.get_record(task_id)
        if record is None:
            return jsonify({'error': 'session not found'}), 404
        payload = _record_to_dict(record)
        session = manager.get_session(task_id)
        payload['live'] = session is not None and session.is_alive
        if session is not None:
            payload['recent_events'] = [
                event.to_dict() for event in session.recent_events()
            ]
        else:
            payload['recent_events'] = []
        payload['context_usage'] = _session_context_usage(app, session, record)
        return jsonify(payload)

    @app.route('/api/sessions/<task_id>/ticket-state', methods=['GET', 'POST'])
    def session_ticket_state(task_id: str):
        agent = app.config.get('AGENT_SERVICE')
        if agent is None:
            return jsonify({'error': 'Kato is still starting. Reopen the task to load its statuses.'}), 503
        workspace = _read_workspace_record(app.config.get('WORKSPACE_MANAGER'), task_id)
        if workspace is None or workspace.task_id != task_id:
            return jsonify({'error': f'No workspace for task {task_id}.'}), 404
        if request.method != 'POST':
            targets = agent.task_states.move_targets(task_id)
            reason = '' if targets else 'This ticket belongs to a tracker that is no longer connected.'
            return jsonify({'choices': list(targets), 'targets': targets, 'reason': reason})

        body = request.get_json(silent=True)
        state = body.get('state') if isinstance(body, dict) else None
        if not isinstance(state, str) or not state.strip():
            return jsonify({'error': 'Choose a task status.'}), 400
        try:
            changed = agent.ticket_states.change(task_id, state)
        except Exception as exc:
            app.logger.exception('Could not change the status of %s', task_id)
            return jsonify({'error': str(exc) or 'The task status could not be updated.'}), 502
        if not changed:
            return jsonify({'error': 'That status is unavailable. Reopen the task to reload its statuses.'}), 400
        return jsonify({'ticket_state': state})

    @app.get('/api/sessions/<task_id>/background-jobs/<job_id>/output')
    @app.post('/api/sessions/<task_id>/background-jobs/<job_id>/stop')
    def session_background_job(task_id: str, job_id: str):
        session, error = _resolve_writable_session(app.config['SESSION_MANAGER'], task_id)
        if error:
            return error
        control = getattr(session, 'background_job', None)
        if control is None:
            return jsonify({'error': 'This agent does not support background task controls.'}), 409
        try:
            result = control(job_id, stop=request.method == 'POST', session_id=request.args.get(AGENT_SESSION_ID, ''))
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 409
        except RuntimeError as exc:
            return jsonify({'error': str(exc)}), 502
        return jsonify(result), 200, {'Cache-Control': 'no-store'}

    @app.get('/api/sessions/<task_id>/context-usage')
    def get_session_context_usage(task_id: str):
        """Just the composer's context-window reading.

        Exists because the meter used to read it off ``GET /api/sessions/<id>``
        above and discard everything else — and "everything else" includes
        ``recent_events``, which is not a bounded tail. ``_recent_events`` in
        the streaming session is a plain list ("Memory grows linearly with
        events... A bounded deque was a footgun"), and each event's ``raw`` is
        the whole CLI stream-json object, tool inputs and outputs included.

        The meter refreshes on mount, on task switch, and at every TURN
        BOUNDARY — precisely when that log is longest — so the cost grew with
        the conversation and peaked exactly when the operator was waiting on
        the next turn. Four fields were paid for with the entire transcript.
        """
        manager = app.config['SESSION_MANAGER']
        record = manager.get_record(task_id)
        if record is None:
            return jsonify({'error': 'session not found'}), 404
        session = manager.get_session(task_id)
        return jsonify(_session_context_usage(app, session, record))

    @app.get('/api/agent/sessions')
    def list_agent_sessions():
        """List an agent backend's local sessions, for the adoption picker.

        ``backend=<claude|codex>`` chooses whose store is read; each
        transport knows its own layout (Claude's cwd-keyed transcripts under
        ``~/.claude/projects``, Codex's date-foldered rollouts under
        ``~/.codex/sessions``) and every one returns the same row shape, so
        the response needs no per-backend branch. An unset backend keeps the
        historical behaviour and reads Claude's.

        This replaced ``/api/claude/sessions``, which could only ever offer
        Claude sessions — adoption was unavailable to a Codex operator purely
        because the route named one backend in its path.

        Query string ``q=<text>`` filters case-insensitively against cwd and
        either message preview. Empty ``q`` returns all (capped server-side).
        """
        from agent_backend_core_lib.agent_backend_core_lib.client.session_index_factory import (  # noqa: E501
            list_adoptable_sessions,
        )
        from agent_core_lib.agent_core_lib.session.backend_chats import parked_chat

        query = request.args.get('q', '') or ''
        # Resolved ONCE. Listing rows and the adopted-by lookup below must
        # agree on which backend this is: with an unset parameter,
        # ``parked_chat(record, '')`` returns each record's ACTIVE chat, so a
        # parked Claude id would be reported as un-adopted — exactly the case
        # the comment below says is handled.
        backend = _requested_backend() or 'claude'
        rows = list_adoptable_sessions(backend, query=query)
        # Mark sessions already adopted by a task so the UI can warn before
        # re-adoption. Cheap O(N*M) — N = sessions on disk, M = task records
        # — both small in practice.
        #
        # Read the id for the backend BEING LISTED, not the record's active
        # one: a task whose operator is currently in the Claude tab still
        # holds its adopted Codex thread, parked. Checking only the active
        # chat would report that thread as free and invite a second task to
        # adopt it.
        manager = app.config['SESSION_MANAGER']
        adopted_by: dict[str, str] = {}
        try:
            for record in manager.list_records():
                # A record written before backends were tracked has no
                # ``agent_backend`` and exactly one chat — a Claude one, since
                # Claude was then the only backend. Asking it for a NAMED
                # backend would find nothing and report its session as free to
                # adopt, so such a record answers with the chat it holds.
                asked = (
                    '' if not str(getattr(record, 'agent_backend', '') or '')
                    else backend
                )
                sid = fix_session_id(
                    parked_chat(record, asked).get('agent_session_id', ''),
                )
                if sid and sid not in adopted_by:
                    adopted_by[sid] = record.task_id
        except Exception:  # pragma: no cover — defensive
            adopted_by = {}
        return jsonify({
            'sessions': [
                {
                    **{
                        key: value
                        for key, value in row.to_dict().items()
                        if key != 'agent_session_id'
                    },
                    AGENT_SESSION_ID: row.agent_session_id,
                    'adopted_by_task_id': adopted_by.get(row.agent_session_id, ''),
                }
                for row in rows
            ],
        })

    @app.post('/api/sessions/<task_id>/adopt-agent-session')
    def adopt_agent_session(task_id: str):
        """Bind an existing agent session id to ``task_id``.

        Body: keyed by ``AGENT_SESSION_ID``, plus an optional
        ``agent_backend`` naming whose session it is. The next agent spawn
        for ``task_id`` will ``--resume`` that session instead of
        starting a fresh conversation. Refuses when a live session is
        already running for ``task_id`` — the operator must close it
        first to avoid two writers on the same record.

        The backend is what makes this work for more than one agent. An
        id is only meaningful to the CLI that issued it, so adopting a
        Codex thread onto a record still pointing at Claude would hand the
        wrong CLI an id it cannot resolve — it would start blank and the
        adopted conversation would look lost. Switching the record first
        parks the outgoing chat rather than discarding it, so an operator
        who adopts into a Codex tab still finds their Claude thread waiting.
        """
        payload = request.get_json(silent=True) or {}
        agent_session_id = fix_session_id(payload.get(AGENT_SESSION_ID))
        if not agent_session_id:
            return jsonify({'error': 'agent_session_id is required'}), 400
        backend = str(payload.get('agent_backend', '') or '').strip().lower()
        manager = app.config['SESSION_MANAGER']
        live_session = manager.get_session(task_id)
        if live_session is not None and live_session.is_alive:
            return jsonify({
                'error': (
                    'a live planning session is already running for this task; '
                    'stop it before adopting a different agent session'
                ),
            }), 409
        if backend:
            from agent_core_lib.agent_core_lib.session.backend_chats import (
                record_accepts_backend,
                switch_backend,
            )
            existing = manager.get_record(task_id)
            if existing is not None and not record_accepts_backend(
                existing, backend,
            ):
                switch_backend(existing, backend)
                manager.save_record(existing)
        # Only sent when the caller actually named one, so a manager that
        # predates per-backend adoption keeps its original call shape rather
        # than being handed a parameter it never declared.
        backend_kwargs = {'agent_backend': backend} if backend else {}
        try:
            record = manager.adopt_session_id(
                task_id,
                agent_session_id=agent_session_id,
                **backend_kwargs,
            )
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400
        except RuntimeError as exc:
            return jsonify({'error': str(exc)}), 409
        # Claude resolves a transcript through a cwd-keyed directory, so an
        # adopted one has to be snapshotted under this task's workspace.
        # Codex resolves a rollout by id in one flat store — it is already
        # where ``codex exec resume`` looks, and copying would duplicate it.
        from agent_backend_core_lib.agent_backend_core_lib.client.session_index_factory import (  # noqa: E501
            requires_transcript_migration,
        )
        migration = (
            _migrate_adopted_session_transcript(app, task_id, agent_session_id)
            if requires_transcript_migration(backend or 'claude')
            else None
        )
        migration_path = str(migration) if migration else ''
        return jsonify({
            'task_id': record.task_id,
            AGENT_SESSION_ID: record.agent_session_id,
            'transcript_migrated_to': migration_path,
        })

    @app.get('/api/sessions/<task_id>/chats')
    def list_task_chats(task_id: str):
        """List the task's chats — the active one plus detached previous ones.

        Each entry carries transcript metadata (turn count, first/last
        user-message previews, mtime) when the JSONL is on disk, so the
        chats menu can label conversations meaningfully. The active chat
        (if it has a session id yet) comes first; previous chats follow
        newest-detached first.
        """
        manager = app.config['SESSION_MANAGER']
        record = manager.get_record(task_id)
        if record is None:
            return jsonify({'task_id': task_id, 'chats': []})
        # Each backend has its OWN chat history: the tabs are separate
        # conversations with different agents, so a Claude tab must never
        # list a Codex thread it cannot resume. Defaults to the active
        # backend, which is what the front tab is showing.
        from agent_core_lib.agent_core_lib.session.backend_chats import (
            parked_chat,
        )
        requested_backend = _requested_chat_backend(request.args) or str(
            getattr(record, 'agent_backend', '') or '',
        )
        chat = parked_chat(record, requested_backend)
        active_id = str(chat['agent_session_id'] or '')
        previous_ids = [
            sid for sid in chat['previous_session_ids']
            if sid and sid != active_id
        ]
        ordered = ([active_id] if active_id else []) + list(reversed(previous_ids))
        meta_by_id = _claude_session_metadata_by_id(set(ordered))
        # Operator-given names, if any. The UI falls back to the first user
        # message when a chat has never been renamed — see chat_name_store.
        from kato_core_lib.helpers.chat_name_store import read_chat_names
        names = read_chat_names()
        chats = []
        for sid in ordered:
            row = meta_by_id.get(sid)
            chats.append({
                AGENT_SESSION_ID: sid,
                'active': sid == active_id,
                'name': names.get(sid, ''),
                # Which CLI produced this chat. Read from the RECORD, not from
                # current config: the operator can switch backends between
                # chats, and yesterday's chat still belongs to the CLI that
                # wrote it. Empty for chats that predate the field — the UI
                # shows no chip rather than guessing.
                'agent_backend': requested_backend,
                'last_modified_epoch': row.last_modified_epoch if row else 0.0,
                'turn_count': row.turn_count if row else 0,
                'first_user_message': row.first_user_message if row else '',
                'last_user_message': row.last_user_message if row else '',
            })
        return jsonify({'task_id': record.task_id, 'chats': chats})

    @app.post('/api/sessions/<task_id>/chats/<chat_id>/name')
    def rename_task_chat(task_id: str, chat_id: str):
        """Name a chat, or clear the name with an empty string.

        Purely an operator label: the agent never sees it and no behaviour
        keys on it. Cleared names fall back to the first-user-message preview
        the list derived before, so rename and un-rename are one operation.

        The chat must belong to THIS task. Without that check any session id
        on the machine could be labelled through a task the operator happens
        to have open, which is both wrong and a way to discover ids.
        """
        from kato_core_lib.helpers.chat_name_store import set_chat_name

        manager = app.config['SESSION_MANAGER']
        record = manager.get_record(task_id)
        if record is None:
            return jsonify({'ok': False, 'error': 'session not found'}), 404

        from agent_core_lib.agent_core_lib.session.backend_chats import parked_chat
        requested_backend = _requested_chat_backend(request.args) or str(
            getattr(record, 'agent_backend', '') or '',
        )
        chat = parked_chat(record, requested_backend)
        known = {str(chat['agent_session_id'] or '')}
        known.update(str(sid) for sid in chat['previous_session_ids'] if sid)
        known.discard('')
        if chat_id not in known:
            return jsonify({
                'ok': False, 'error': 'that chat does not belong to this task',
            }), 404

        body = request.get_json(silent=True) or {}
        stored = set_chat_name(chat_id, text_from_mapping(body, 'name'))
        return jsonify({'ok': True, 'name': stored})

    @app.post('/api/sessions/<task_id>/chats')
    def start_task_chat(task_id: str):
        """Start a fresh chat, or switch back to one of the task's own chats.

        Empty body (or no id) → detach the current chat and let the next
        message spawn a brand-new Claude session. With an id → it must be
        one of THIS task's chats (current or previous); use the adopt
        endpoint to attach an external session. The live subprocess (if
        any) is terminated as part of the switch.
        """
        payload = request.get_json(silent=True) or {}
        agent_session_id = fix_session_id(payload.get(AGENT_SESSION_ID))
        manager = app.config['SESSION_MANAGER']
        record = manager.get_record(task_id)
        if record is None:
            if agent_session_id:
                return jsonify({
                    'error': f'no session record for task {task_id}',
                }), 404
            # "New chat" on a task that never had a chat: nothing to
            # detach — succeed as a no-op (the first message will spawn
            # fresh anyway) instead of confusing the operator with a 404.
            return jsonify({
                'task_id': task_id,
                AGENT_SESSION_ID: '',
                'previous_session_ids': [],
            })
        # A kato comment-run owns (or is about to own) the session.
        # Switching would kill an IN_PROGRESS fix mid-run — the watcher
        # then requeues it — and a QUEUED comment would be dispatched by
        # the next 2s watcher tick straight INTO the operator's new chat,
        # hijacking the conversation they just asked for. Refuse both.
        # (Note: stopping the session does NOT cancel a comment-run — the
        # watcher respawns it — so the message doesn't suggest that.)
        if _task_has_active_comment_run(app, task_id):
            return jsonify({'error': _COMMENT_RUN_BLOCKS_CHAT_SWITCH}), 409
        if _task_review_loop_running(app, task_id):
            return jsonify({'error': _REVIEW_LOOP_BLOCKS_CHAT_SWITCH}), 409
        if agent_session_id:
            known = {read_session_id_from(record)}
            known.update(getattr(record, 'previous_session_ids', []) or [])
            if agent_session_id not in known:
                return jsonify({
                    'error': (
                        'that session id is not one of this task\'s chats; '
                        'use adopt-agent-session to attach an external session'
                    ),
                }), 400
        try:
            record = manager.start_new_chat(
                task_id, agent_session_id=agent_session_id,
            )
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 404
        # A fresh chat may pick a different backend. Recorded on the chat
        # (not read from config at spawn time) because that record is what
        # routes every later turn — and what tells the operator, months from
        # now, which CLI this conversation belongs to.
        chosen = _requested_chat_backend(payload)
        if chosen and not agent_session_id:
            record.agent_backend = chosen
            saver = getattr(manager, 'save_record', None)
            if callable(saver):
                saver(record)
        return jsonify({
            'task_id': record.task_id,
            AGENT_SESSION_ID: record.agent_session_id,
            'agent_backend': str(getattr(record, 'agent_backend', '') or ''),
            'previous_session_ids': list(record.previous_session_ids),
        })

    @app.post('/api/sessions/<task_id>/chats/handoff')
    def start_chat_from_handoff(task_id: str):
        """Start a fresh chat that opens with the current chat's handoff summary.

        The second step of the context meter's "New chat from a summary": the
        composer has asked the agent for a summary between the handoff markers,
        and that turn has ended. The summary is read back from the live
        session — or from the transcript on disk when the subprocess already
        exited — and the current chat is then detached exactly as "New chat"
        does. The response carries the opening message for the composer to
        send, so the new chat's first turn IS the summary.

        Nothing is detached when there is no summary to carry over: a new
        chat without its context is the one outcome this must not produce.
        """
        from kato_core_lib.helpers.chat_handoff_utils import (
            handoff_summary_from_events,
            new_chat_opening_message,
        )
        manager = app.config['SESSION_MANAGER']
        record = manager.get_record(task_id)
        if record is None:
            return jsonify({'error': f'no session record for task {task_id}'}), 404
        if _task_has_active_comment_run(app, task_id):
            return jsonify({'error': _COMMENT_RUN_BLOCKS_CHAT_SWITCH}), 409
        if _task_review_loop_running(app, task_id):
            return jsonify({'error': _REVIEW_LOOP_BLOCKS_CHAT_SWITCH}), 409
        summary = handoff_summary_from_events(_current_chat_events(app, task_id))
        if not summary:
            return jsonify({
                'error': (
                    'the agent has not written a handoff summary in this chat, '
                    'so no new chat was started — ask again once it has'
                ),
            }), 409
        try:
            record = manager.start_new_chat(task_id)
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 404
        return jsonify({
            'task_id': record.task_id,
            AGENT_SESSION_ID: record.agent_session_id,
            'agent_backend': str(getattr(record, 'agent_backend', '') or ''),
            'previous_session_ids': list(record.previous_session_ids),
            'summary': summary,
            'opening_message': new_chat_opening_message(summary),
        })

    @app.post('/api/sessions/<task_id>/backend')
    def switch_task_backend(task_id: str):
        """Switch which agent this task's chat pane is talking to.

        The tabs are separate conversations with different agents. Switching
        parks the outgoing chat (id + history) and lifts the incoming one, so
        an operator who tries the other agent and comes back finds their
        thread where they left it rather than a blank one.

        The live subprocess of the outgoing chat is left running: the operator
        switched tabs, they did not end the conversation.
        """
        from agent_core_lib.agent_core_lib.session.backend_chats import (
            switch_backend,
        )
        backend = _requested_chat_backend(request.get_json(silent=True) or {})
        if not backend:
            return jsonify({'error': 'unknown agent backend'}), 400
        if _task_review_loop_running(app, task_id):
            return jsonify({'error': _REVIEW_LOOP_BLOCKS_CHAT_SWITCH}), 409
        manager = app.config['SESSION_MANAGER']
        available = getattr(manager, 'available_backends', None)
        wired = list(available()) if callable(available) else []
        if wired and backend not in wired:
            # Switching to a backend with no manager would hand the operator
            # a tab whose first message fails.
            return jsonify({
                'error': f'the {backend} backend is not configured on this host',
            }), 400
        record = manager.get_record(task_id)
        if record is None:
            # No chat yet: nothing to park. The tab is still a valid place to
            # start one, so this is a no-op success rather than a 404.
            return jsonify({
                'task_id': task_id, 'agent_backend': backend,
                AGENT_SESSION_ID: '', 'previous_session_ids': [],
            })
        switch_backend(record, backend)
        saver = getattr(manager, 'save_record', None)
        if callable(saver):
            saver(record)
        return jsonify({
            'task_id': record.task_id,
            'agent_backend': record.agent_backend,
            AGENT_SESSION_ID: record.agent_session_id,
            'previous_session_ids': list(record.previous_session_ids),
        })

    @app.get('/api/sessions/<task_id>/agent-status')
    def get_task_agent_status(task_id: str):
        """Liveness of EVERY backend's chat for this task, not just the active one.

        Both subprocesses can run at once — switching agent tabs parks the
        outgoing conversation and leaves its process alive — so one status
        chip could only ever describe the tab in front of the operator, and
        said nothing about the agent still working behind it.

        The ACTIVE backend's chip is still driven by the live SSE stream in
        the UI (it alone distinguishes "sleeping" from "closed"); this answers
        for the ones the stream says nothing about.
        """
        from kato_core_lib.helpers.agent_backend_readiness import (
            CHAT_BACKENDS,
            backend_label,
        )
        manager = app.config.get('SESSION_MANAGER')
        lookup = getattr(manager, 'sessions_by_backend', None)
        sessions = {}
        if callable(lookup):
            try:
                sessions = lookup(task_id) or {}
            except Exception:
                app.logger.exception(
                    'per-backend session lookup failed for task %s', task_id,
                )
        active = ''
        resolver = getattr(manager, 'backend_for', None)
        if callable(resolver):
            try:
                active = str(resolver(task_id) or '').strip().lower()
            except Exception:
                active = ''
        rows = []
        for backend in CHAT_BACKENDS:
            if backend not in sessions:
                continue
            session = sessions.get(backend)
            rows.append({
                'id': backend,
                'label': backend_label(backend),
                'active': backend == active,
                'live': bool(getattr(session, 'is_alive', False)),
                'working': bool(getattr(session, 'is_working', False)),
            })
        return jsonify({'task_id': task_id, 'backends': rows})

    @app.get('/api/agent-backends')
    def list_agent_backends():
        """Backends this host can actually start a chat on.

        Derived from what is WIRED, not from a static list: offering a
        backend whose manager does not exist would hand the operator a
        picker entry that fails at the first message.
        """
        # No ``?refresh``: clearing the probe cache is process-GLOBAL, so it
        # is POST /api/refresh now (the setup panel's "Check again" posts
        # first, then re-reads). This stays a read.
        from agent_backend_core_lib.agent_backend_core_lib.client.session_index_factory import (  # noqa: E501
            supports_session_adoption,
        )
        from kato_core_lib.helpers.agent_backend_readiness import (
            probe_chat_backends,
        )
        manager = app.config.get('SESSION_MANAGER')
        available = getattr(manager, 'available_backends', None)
        wired = set(available()) if callable(available) else set()
        if not wired:
            # A host with a single (unrouted) manager still has one backend.
            wired = {str(getattr(manager, 'AGENT_BACKEND', '') or '')}
        entries = []
        for probe in probe_chat_backends(app.config.get('AGENT_BINARIES') or {}, wired=wired):
            # ``wired`` and ``ready`` are DIFFERENT questions and both matter:
            # wired = kato built a session manager for it; ready = its CLI is
            # installed and answers. A tab is shown either way — an unready
            # one opens the setup panel instead of a chat — but only a
            # both-true backend can actually take a message.
            entries.append({
                **probe,
                'wired': probe['id'] in wired,
                'chat_available': probe['ready'] and probe['id'] in wired,
                # Whether this backend keeps conversations on THIS machine, so
                # the UI can hide the adopt control for one that does not.
                # OpenHands runs its sessions server-side; offering adoption
                # there opens a picker that can only ever come back empty.
                # Reported by the server rather than re-derived in the client,
                # so the rule lives in exactly one place.
                'supports_session_adoption': supports_session_adoption(
                    probe['id'],
                ),
            })
        return jsonify({
            'backends': entries,
            'default': str(getattr(manager, 'default_backend', '') or ''),
        })

    @app.get('/healthz')
    def healthz():
        return {'status': 'ok'}

    @app.get('/api/safety')
    def safety_state():
        from sandbox_core_lib.sandbox_core_lib.bypass_permissions_validator import (
            is_bypass_enabled,
            is_running_as_root,
        )
        from kato_core_lib.helpers.timed_tool_grant_store import (
            timed_grant_allowed_outside_workspace,
        )
        return jsonify({
            'bypass_permissions': is_bypass_enabled(),
            'running_as_root': is_running_as_root(),
            # Whether the permission modal may offer "Allow for N min" on a
            # command that reaches outside the task folder. The SERVER is the
            # authority — it re-derives this on every auto-resolve — so the
            # UI reads it rather than keeping its own copy, and can never
            # offer a button the backend would decline to honour.
            'timed_grant_outside_workspace': timed_grant_allowed_outside_workspace(),
        })

    @app.get('/api/config-status')
    def config_status():
        """Is kato configured, and if not, WHAT is missing.

        Same source of truth as the boot-time check
        (``collect_config_errors``) so the two never drift — but evaluated
        across the layered settings stores (env > settings.json), so
        saving in the Settings UI clears the "not configured" state without a
        restart.

        - ``setup_mode``: did THIS process boot unconfigured? If so it is not
          scanning tickets and the UI shows the onboarding gate.
        - ``needs_config``: live config completeness. Flips to ``false`` the
          moment the operator finishes filling in the required settings.
        - ``missing``: the human-readable list of what's still required.
        """
        from kato_core_lib.helpers.kato_settings_store_utils import (
            effective_config_env,
        )
        from kato_core_lib.validate_env import collect_config_errors

        env = effective_config_env()
        errors = collect_config_errors(mode='all', env=env)
        return jsonify({
            'setup_mode': bool(app.config.get('NEEDS_CONFIG')),
            'needs_config': bool(errors),
            'missing': errors,
            # The ticket system tasks come from ('local' = none: tasks are
            # made in kato), so the UI names the right one. Unset is YouTrack.
            'issue_platform': str(env.get('KATO_ISSUE_PLATFORM') or 'youtrack').strip().lower(),
            # The agent a new task's chat starts on ('' = the configured one):
            # New task offers Claude's models only when it is Claude.
            'chat_agent': _new_task_chat_agent(app),
            # Why the last in-process start attempt failed ('' when none):
            # config can be COMPLETE yet still fail to start (bad token
            # fails connection validation). The wizard must show that
            # instead of "you're all set".
            'setup_error': str(app.config.get('SETUP_ERROR') or ''),
            # 'first_run', or 'cannot_connect': set up already, and a service
            # it needs could not be reached (the screen must not say "welcome").
            'setup_kind': str(app.config.get('SETUP_KIND') or 'first_run'),
            # What kato could not reach on its last try (the ticket system, a
            # git host), with the service's own words — a banner until it
            # answers again (connection_health.py). [] when all is well.
            'connection_problems': _connection_problems(app),
        })

    @app.post('/api/setup/test-tracker-connection')
    def test_tracker_connection():
        """Reach the ticket system — in full words when it cannot be reached.

        No body: the settings saved right now (the setup wizard asks right
        after its ticket details are saved). ``{platform, fields}``: what the
        Settings form holds, BEFORE Save (its "Test connection" button) — only
        that provider's own fields are taken, like the save route takes them.
        """
        from kato_core_lib.helpers.kato_settings_store_utils import (
            config_env_with_form,
            effective_config_env,
        )
        from kato_core_lib.validation.tracker_connection_check import check_tracker_connection

        payload = request.get_json(silent=True) or {}
        platform = text_from_mapping(payload, 'platform').lower()
        if not platform:
            return jsonify(check_tracker_connection(effective_config_env()))
        if platform not in _TASK_PROVIDER_FIELDS:
            return jsonify({'error': f'unknown task provider: {platform}'}), 400
        fields = payload.get('fields') or {}
        if not isinstance(fields, dict):
            return jsonify({'error': 'fields must be an object'}), 400
        form = {'KATO_ISSUE_PLATFORM': platform,
                **_filtered_provider_updates(_TASK_PROVIDER_FIELDS, platform, fields)}
        return jsonify(check_tracker_connection(config_env_with_form(form)))

    @app.get('/api/settings')
    def get_settings():
        """Operator-editable settings, resolved across kato's two stores.

        Source label tells the operator where the value currently
        lives: ``env`` (live process / shell) or ``kato_settings``
        (``~/.kato/settings.json`` — what the UI writes; kato's only
        config file).
        """
        from kato_core_lib.helpers.kato_settings_store_utils import (
            kato_settings_path,
        )

        repo_root = _resolve_setting('REPOSITORY_ROOT_PATH')
        return jsonify({
            'repository_root_path': repo_root,
            'settings_file_path': str(kato_settings_path()),
        })

    @app.post('/api/settings')
    def update_settings():
        """Persist the operator-editable settings to ``~/.kato/settings.json``.

        Body: ``{repository_root_path: "/abs/path"}``. The path is
        validated (must exist + be a directory) before the write so
        the operator can't accidentally point kato at a missing
        folder. The write is atomic. The change takes effect on the
        next kato restart (env is read at boot); we say so via
        ``restart_required: true``.
        """
        payload = request.get_json(silent=True) or {}
        new_path = text_from_mapping(payload, 'repository_root_path')
        if not new_path:
            return jsonify({'error': 'repository_root_path is required'}), 400
        # Resolve ``~`` and relative segments so the operator can
        # paste ``~/Projects`` or ``./projects`` and have it land
        # as the canonical absolute path on disk.
        try:
            resolved = Path(new_path).expanduser().resolve()
        except (OSError, ValueError) as exc:
            return jsonify({'error': f'invalid path: {exc}'}), 400
        if not resolved.exists():
            return jsonify({'error': f'path does not exist: {resolved}'}), 400
        if not resolved.is_dir():
            return jsonify({'error': f'path is not a directory: {resolved}'}), 400
        try:
            _persist_settings({'REPOSITORY_ROOT_PATH': str(resolved)})
        except OSError as exc:
            return jsonify({'error': f'failed to write settings file: {exc}'}), 500
        return jsonify({
            'ok': True,
            'repository_root_path': str(resolved),
            'restart_required': True,
            'message': 'Saved. Restart kato for the change to take effect.',
        })

    def _provider_field_values(fields_map):
        """Shared GET shaping for the task / git provider routes: each
        field resolves via ``_resolve_setting`` (live env > settings.json),
        with the ``default`` an empty field means (read from kato's config
        files), and ``order`` — the fields as listed here, most needed first.
        JSON sorts an object's keys, so without it the form came out
        alphabetical (Jira's Email below "Done state field").
        """
        from kato_core_lib.helpers.config_defaults_utils import config_defaults

        defaults = config_defaults()
        out = {}
        for name, fields in fields_map.items():
            field_values = {key: {**_resolve_setting(key), 'default': defaults.get(key, '')} for key in fields}
            out[name] = {'fields': field_values, 'order': list(fields)}
        return out

    @app.get('/api/credential-sources')
    def list_credential_sources():
        """Credentials for ``?provider=`` that are ALREADY on this machine.

        Powers the wizard's "use my gh CLI login" option so a first-comer
        never has to mint and paste a token — operator feedback was, in
        full, "api key is prehistoric". Probes the provider CLI, git's
        credential helper and the conventional env vars.

        Returns only ``{id, label, detail, account}`` per source — the
        token itself NEVER crosses to the browser; picking a source
        stores the source name, and kato resolves the live token
        server-side at boot.

        Unknown / non-discoverable providers (Jira, YouTrack: trackers
        with no CLI and no git credential) return an empty list, and the
        UI falls back to the paste form.
        """
        provider = str(request.args.get('provider', '') or '').strip().lower()
        if not provider:
            return jsonify({'error': 'provider is required'}), 400
        try:
            from kato_core_lib.helpers.credential_sources import (
                base_url_key,
                discover_credential_sources,
            )
            base_url = _resolve_setting(base_url_key(provider))['value']
            sources = discover_credential_sources(provider, base_url)
        except Exception:
            # A wedged CLI must not break the setup screen — the paste
            # form is always the fallback.
            app.logger.exception('credential source discovery failed')
            sources = []
        return jsonify({'provider': provider, 'sources': sources})

    @app.get('/api/task-providers')
    def list_task_providers():
        """Active task platform + every platform's env-backed fields.

        ``active`` is driven by ``KATO_ISSUE_PLATFORM`` (kato config
        reads ``${oc.env:KATO_ISSUE_PLATFORM,"youtrack"}`` so the env
        var is the operator-facing knob). This is the "where do
        tickets live + which one does kato poll" tab.
        """
        from kato_core_lib.helpers.kato_settings_store_utils import (
            kato_settings_path,
        )

        out = _provider_field_values(_TASK_PROVIDER_FIELDS)
        for name, git_fields in _GIT_HOST_FIELDS.items():
            if name in out:
                out[name]['shared_git_fields'] = [
                    key for key in git_fields if key in out[name]['fields']
                ]
        active = (_resolve_setting('KATO_ISSUE_PLATFORM')['value'] or 'youtrack')
        active = active.strip().lower()
        return jsonify({
            'active': active,
            'providers': out,
            'settings_file_path': str(kato_settings_path()),
            'supported': list(_TASK_PROVIDER_FIELDS.keys()),
        })

    @app.post('/api/task-providers')
    def update_task_provider():
        """Persist one task platform's fields + active to settings.json.

        Body: ``{active?, provider?, fields?}``. ``active`` switches
        ``KATO_ISSUE_PLATFORM``. Only keys in the named provider's
        whitelist are written — a payload can't smuggle unrelated
        env keys. ``restart_required: true`` because kato reads the
        env at boot.
        """
        payload = request.get_json(silent=True) or {}
        updates: dict[str, str] = {}
        active = text_from_mapping(payload, 'active').lower()
        if active:
            if active not in _TASK_PROVIDER_FIELDS:
                return jsonify({
                    'error': f'unknown task provider: {active}. Pick one of '
                             f'{list(_TASK_PROVIDER_FIELDS.keys())}.',
                }), 400
            updates['KATO_ISSUE_PLATFORM'] = active
        provider = text_from_mapping(payload, 'provider').lower()
        fields = payload.get('fields') or {}
        if provider:
            if provider not in _TASK_PROVIDER_FIELDS:
                return jsonify({'error': f'unknown task provider: {provider}'}), 400
            if not isinstance(fields, dict):
                return jsonify({'error': 'fields must be an object'}), 400
            updates.update(
                _filtered_provider_updates(_TASK_PROVIDER_FIELDS, provider, fields),
            )
        if not updates:
            return jsonify({'error': 'no recognised updates'}), 400
        return _validate_persist_and_respond(updates)

    @app.post('/api/git-providers/test')
    def test_git_provider():
        """The Git provider tab's "Test connection": ``{provider, fields}`` —
        what the form holds, BEFORE Save — asked of that host's pull request
        API for a few of your repositories there (git_host_connection_check.py).
        Only that host's own fields are taken, like the save route takes them."""
        from kato_core_lib.helpers.kato_settings_store_utils import config_env_with_form
        from kato_core_lib.validation.git_host_connection_check import check_git_host_connection

        payload = request.get_json(silent=True) or {}
        provider = text_from_mapping(payload, 'provider').lower()
        if provider not in _GIT_HOST_FIELDS:
            return jsonify({'error': f'unknown git host: {provider or "(none)"}'}), 400
        fields = payload.get('fields') or {}
        if not isinstance(fields, dict):
            return jsonify({'error': 'fields must be an object'}), 400
        form = _filtered_provider_updates(_GIT_HOST_FIELDS, provider, fields)
        return jsonify(check_git_host_connection(config_env_with_form(form), provider))

    @app.get('/api/git-providers')
    def list_git_providers():
        """Credentials for the git hosts (Bitbucket / GitHub / GitLab).

        NO active selector — kato infers the host from each repo's
        remote URL. This is purely "set the creds kato uses to
        clone / push / open PRs against <host>".
        """
        from kato_core_lib.helpers.kato_settings_store_utils import (
            kato_settings_path,
        )

        out = _provider_field_values(_GIT_HOST_FIELDS)
        # Which hosts the operator set up, so the tab opens on one of them —
        # it always opened on Bitbucket, the first in the list, even for an
        # operator who only uses Azure DevOps.
        for entry in out.values():
            entry['set_up'] = _git_host_set_up(entry['fields'])
        return jsonify({
            'providers': out,
            'settings_file_path': str(kato_settings_path()),
            'supported': list(_GIT_HOST_FIELDS.keys()),
        })

    @app.post('/api/git-providers')
    def update_git_provider():
        """Persist one git host's credentials to settings.json.

        Body: ``{provider, fields}``. Does NOT touch
        ``KATO_ISSUE_PLATFORM`` — selecting a git host here only
        edits its connection creds. Only that host's whitelisted
        keys are written.
        """
        payload = request.get_json(silent=True) or {}
        provider = text_from_mapping(payload, 'provider').lower()
        fields = payload.get('fields') or {}
        if not provider or provider not in _GIT_HOST_FIELDS:
            return jsonify({
                'error': f'unknown git host: {provider or "(none)"}. '
                         f'Pick one of {list(_GIT_HOST_FIELDS.keys())}.',
            }), 400
        if not isinstance(fields, dict):
            return jsonify({'error': 'fields must be an object'}), 400
        updates = _filtered_provider_updates(_GIT_HOST_FIELDS, provider, fields)
        if not updates:
            return jsonify({'error': 'no recognised fields'}), 400
        return _validate_persist_and_respond(updates)

    @app.get('/api/all-settings')
    def list_all_settings():
        """Schema + resolved values for every env-backed setting.

        Powers the schema-driven Settings tabs (General, Claude
        agent, Sandbox, Security scanner, Email & Slack, OpenHands,
        Docker/infra, AWS). Provider/repo-root keys are intentionally
        absent — they have dedicated tabs with custom logic.
        """
        from kato_core_lib.helpers.kato_settings_schema_utils import (
            ACTION_GUARD_SECURE_DEFAULTS,
            DEFAULT_ON_BOOL_KEYS,
            schema_for_api,
        )
        from kato_core_lib.helpers.kato_settings_store_utils import (
            kato_settings_path,
        )
        from kato_core_lib.data_layers.service.shared_skills_publisher import SharedSkillsPublisher
        from kato_core_lib.helpers.lessons_path_utils import AUTO_PUSH_SKILLS_KEY, SHARED_SKILLS_KEY

        _, skills_push_reason = SharedSkillsPublisher().repository(_resolve_setting(SHARED_SKILLS_KEY)['value'])
        schema = schema_for_api()
        for section in schema:
            for field in section['fields']:
                resolved = _resolve_setting(field['key'])
                field['value'] = resolved['value']
                field['source'] = resolved['source']
                if field['key'] == AUTO_PUSH_SKILLS_KEY:
                    field['disabled_reason'] = skills_push_reason
                # Action Guard pickers must always show a CONCRETE posture
                # (never blank / "Auto") — fill the secure default when the
                # operator has not set one. The picker then reflects exactly
                # what the guard will enforce.
                if (not str(field['value']).strip()
                        and field['key'] in ACTION_GUARD_SECURE_DEFAULTS):
                    field['value'] = ACTION_GUARD_SECURE_DEFAULTS[field['key']]
                    field['source'] = 'action_guard_secure_default'
                # Opt-OUT toggles are ON unless explicitly disabled — show them
                # checked when unset so they reflect the real default (no
                # ambiguous "off-looking but actually on" picker).
                if (field['key'] in DEFAULT_ON_BOOL_KEYS
                        and not str(field['value']).strip()):
                    field['value'] = 'true'
                    field['source'] = 'default'
        return jsonify({
            'sections': schema,
            'settings_file_path': str(kato_settings_path()),
        })

    @app.post('/api/all-settings')
    def update_all_settings():
        """Persist any schema-declared key to ``~/.kato/settings.json``.

        Body: ``{updates: {KEY: value}}``. The schema is the
        whitelist — a key not declared in any section is dropped, so
        a payload can't smuggle one the UI doesn't own. Booleans /
        numbers are coerced to the string form settings.json stores.
        ``restart_required`` because kato reads env at boot.
        """
        from kato_core_lib.helpers.kato_settings_schema_utils import (
            all_settings_keys,
        )
        from kato_core_lib.data_layers.service.shared_skills_publisher import SharedSkillsPublisher
        from kato_core_lib.helpers.lessons_path_utils import AUTO_PUSH_SKILLS_KEY, SHARED_SKILLS_KEY

        payload = request.get_json(silent=True) or {}
        raw = payload.get('updates')
        if not isinstance(raw, dict):
            return jsonify({'error': 'updates must be an object'}), 400
        allowed = all_settings_keys()
        updates: dict[str, str] = {}
        for key, value in raw.items():
            if key not in allowed:
                continue
            if isinstance(value, bool):
                updates[key] = 'true' if value else 'false'
            else:
                updates[key] = str(value if value is not None else '')
        if not updates:
            return jsonify({'error': 'no recognised settings in payload'}), 400
        if updates.get(AUTO_PUSH_SKILLS_KEY, '').strip().lower() == 'true':
            skills_dir = updates.get(SHARED_SKILLS_KEY, _resolve_setting(SHARED_SKILLS_KEY)['value'])
            _, reason = SharedSkillsPublisher().repository(skills_dir)
            if reason:
                return jsonify({'error': reason}), 400
        return _validate_persist_and_respond(updates, app)

    @app.get('/logo.png')
    def logo():
        return _send_kato_png(not_found_message='logo not found')

    @app.get('/favicon.png')
    def favicon_png():
        # Browsers cache favicons aggressively. Tell them to revalidate so
        # a fresh kato.png gets picked up without forcing the operator to
        # clear browser site data.
        return _send_kato_png(
            cache_control='no-cache, must-revalidate',
            not_found_message='favicon not found',
        )

    @app.get('/favicon.ico')
    def favicon_ico():
        # Browsers probe /favicon.ico by default even without a <link>
        # tag. Serve the same PNG (mislabelled as image/x-icon is fine,
        # every browser kato targets honors the actual content).
        return _send_kato_png(
            cache_control='no-cache, must-revalidate',
            not_found_message='favicon not found',
        )

    @app.post('/api/sessions/<task_id>/repositories/<repo_id>/recheck-push')
    def recheck_repository_push(task_id: str, repo_id: str):
        """Re-test push access for a read-only repo (the tree's "try again").

        Returns ``{repo_id, read_only}`` — ``read_only`` is false once kato can
        push (push permission was granted); the UI then reloads the tree.
        """
        agent_service = app.config.get('AGENT_SERVICE')
        recheck = getattr(getattr(agent_service, 'publish', agent_service), 'recheck_repository_push_access', None)
        if not callable(recheck):
            return jsonify({'error': 'push re-check is not available'}), 503
        try:
            pushable = recheck(task_id, repo_id)
        except Exception as exc:
            return jsonify({'error': str(exc)}), 500
        return jsonify({'repo_id': repo_id, 'read_only': not pushable})

    @app.get('/api/sessions/<task_id>/files')
    def list_session_files(task_id: str):
        cache = app.config['FILE_TREE_CACHE']
        # ``?cached=1`` is a client with nothing on screen for this task yet —
        # a reload, a first open. It gets the last tree the server built at
        # once and follows up with a plain request (see file_tree_cache.py).
        # With no copy to give, it falls through to a build like any read.
        if _truthy_arg(request.args.get('cached')):
            entry = cache.cached(task_id)
            if entry is not None:
                return _file_tree_response(entry, cache_hit=True)
        agent_service = app.config.get('AGENT_SERVICE')
        # A merge the agent has just resolved is still uncommitted (the agent
        # can't run git), so the tree would show every merged-in file as a
        # conflict + change. Finalise it here — a cheap no-op unless a merge
        # is pending AND its markers are gone — so the tree reflects only the
        # branch's work.
        _finalize_resolved_merges(agent_service, task_id)
        payload = _build_files_payload(
            app.config['SESSION_MANAGER'],
            app.config.get('WORKSPACE_MANAGER'),
            agent_service,
            task_id,
        )
        return _file_tree_response(cache.store(task_id, payload))

    def _file_tree_response(entry, *, cache_hit: bool = False):
        """The tree: 304, gzipped, or plain (see ``http_payload``).

        The tree is re-read every five seconds while a task is open and is
        almost always byte-identical to the last one — the agent edits a
        handful of files, it does not reshape the repository.
        """
        return conditional_json_response(
            app, request, entry,
            headers=({CACHE_HIT_HEADER: CACHE_HIT_VALUE} if cache_hit else None),
        )

    def _diff_response(payload: dict):
        """The task's diff, tagged exactly like the tree above.

        The heaviest polled payload in the app by some way: a 27-repository
        task measured 4.3 MB, rebuilt and re-sent every five seconds, and
        almost always identical to what the pane was already showing.
        """
        return conditional_json_response(
            app, request, TaggedPayload.from_payload(payload),
        )

    @app.get('/api/sessions/<task_id>/diff')
    def get_session_diff(task_id: str):
        manager = app.config['SESSION_MANAGER']
        workspace_manager = app.config.get('WORKSPACE_MANAGER')
        agent_service = app.config.get('AGENT_SERVICE')
        # Commit a just-resolved merge before diffing so the Changes tab
        # shows only the branch's work, not the whole merged-in default
        # branch (see list_session_files). No-op unless a merge is pending.
        _finalize_resolved_merges(agent_service, task_id)
        # ``?full=<path>`` (repeatable) opts ONE file out of the oversized-diff
        # elision. Per-path on purpose: a blanket "send everything" would let a
        # 40-file changeset undo the protection the cap exists for.
        full_paths = tuple(request.args.getlist('full'))
        # ``?repo=<id>`` scopes the response to ONE clone.
        #
        # The client has been sending it all along and the handler ignored it,
        # so de-eliding a single file re-ran ``_compute_repo_diff`` for EVERY
        # repository in the task — each one a fresh set of git subprocesses,
        # nothing cached — and shipped the lot, for the client to pick one
        # entry out of with a ``.find`` and discard the rest. On a multi-repo
        # task that is the whole changeset recomputed to open one file.
        #
        # An unknown id yields an EMPTY result rather than falling back to
        # every repo: silently widening a scoped request is how a filter
        # becomes a no-op nobody notices.
        wanted_repo = str(request.args.get('repo', '') or '').strip()
        record = _read_workspace_record(workspace_manager, task_id)
        workspace_status = str(getattr(record, 'status', '') or '')
        repository_ids = _task_repository_ids(workspace_manager, task_id, record=record)
        # Whether this task has ENUMERATED repos at all, recorded before the
        # filter empties the list — the legacy single-repo path below keys off
        # it, and a scoped miss must not be confused with "no repos".
        has_enumerated_repos = bool(repository_ids)
        if wanted_repo and repository_ids:
            repository_ids = [
                repo_id for repo_id in repository_ids
                if str(repo_id) == wanted_repo
            ]
        branch = task_branch(task_id, getattr(record, 'tags', None))
        # Multi-repo task: compute one diff per clone so the UI can
        # render accordions side by side. Single-repo / legacy path:
        # fall back to the session record cwd, same shape as before.
        if repository_ids:
            # PARALLEL across repos, order preserved — the Files tree's helper
            # and reasoning. Each repo is several git subprocesses and this
            # runs on every 5-second poll: one repo at a time, a six-repo task
            # spent 1.5 s per poll here.
            def _diff_for(repo_id: str):
                cwd = _repository_cwd(workspace_manager, task_id, repo_id)
                if cwd is None:
                    return None
                return _compute_repo_diff(
                    repo_id, cwd, branch=branch, agent_service=agent_service,
                    full_paths=full_paths,
                )

            diffs = build_in_parallel(repository_ids, _diff_for)
            # No top-level copy of the first repo's diff: the client reads
            # ``diffs``, and that copy was half of every poll's bytes.
            if diffs:
                return _diff_response({
                    'repository_ids': [d['repo_id'] for d in diffs],
                    'diffs': diffs,
                    'workspace_status': workspace_status,
                })
        cwd = _record_cwd_or_none(manager, task_id)
        # Did a scoped request miss?
        #
        # A scope that misses must NOT fall through to the legacy whole-record
        # path — answering "just this repo" with a different repo's diff is
        # worse than answering nothing.
        #
        # But the legacy path has a repo identity of its own, even though the
        # payload reports ``repo_id: ''``: the client synthesizes one from the
        # cwd's basename (``diffModel.js``) and sends THAT back on ``?repo``
        # when de-eliding a file. Treating every scoped request as a miss here
        # broke the only way to read an oversized file's diff — the request
        # answered empty and the pane reported the file missing. So compare
        # against the same name the client derived, rather than either
        # rejecting all of them or serving any of them.
        legacy_repo_id = os.path.basename(str(cwd or '').rstrip('/\\'))
        scoped_miss = bool(wanted_repo) and (
            has_enumerated_repos or wanted_repo != legacy_repo_id
        )
        if cwd is None or scoped_miss:
            # Same rationale as the Files endpoint above: prefer an
            # empty diff payload over a 404 so the Changes tab shows
            # "No repositories for this task." instead of an error.
            return _diff_response({
                'repository_ids': [],
                'diffs': [],
                'workspace_status': workspace_status,
            })
        single = _compute_repo_diff(
            '', cwd, branch=branch, agent_service=agent_service,
            full_paths=full_paths,
        )
        return _diff_response({
            'repository_ids': [],
            'diffs': [single],
            'workspace_status': workspace_status,
        })

    @app.post('/api/sessions/<task_id>/files/discard-changes')
    def discard_session_file_changes(task_id: str):
        """Discard uncommitted changes to one file in a task clone.

        Backs the Files-tree right-click "Discard changes" — named for the
        effect, not for a git subcommand: "revert" would read as ``git
        revert`` (a NEW commit undoing an old one), which is a different
        operation. This runs ``git restore``. Deliberately an
        operator-driven git call rather than a message to the agent: it
        works with no session running, costs no turn, and cannot be
        reinterpreted by a model.

        Body: ``{"repo_id": "...", "path": "<repo-relative path>"}``.

        The path is validated twice on purpose — here against the task's
        own workspace roots (so nothing outside the task can be named at
        all), and again in ``GitClientMixin.restore_paths``, which refuses
        anything that is not a plain repo-relative file path. This
        DESTROYS uncommitted work, and the work is not committed until
        publish, so there is nothing to recover it from.
        """
        body = request.get_json(silent=True) or {}
        repo_id = str(body.get('repo_id', '') or '').strip()
        raw_path = str(body.get('path', '') or '').strip()
        if not raw_path:
            return jsonify({'error': 'path is required'}), 400
        service = app.config.get('AGENT_SERVICE')
        discard = _agent_method(
            service, 'repositories.discard_workspace_file_changes',
        ) if service is not None else None
        if not callable(discard):
            return jsonify({'error': 'not available'}), 503
        workspace_manager = app.config.get('WORKSPACE_MANAGER')
        repo_ids = _task_repository_ids(workspace_manager, task_id)
        if repo_id and repo_id not in repo_ids:
            return jsonify({'error': f'unknown repository {repo_id}'}), 404
        # No repo named (older callers / a flat tree): find the clone the
        # path actually lives in rather than guessing the first one.
        candidates = [repo_id] if repo_id else list(repo_ids)
        from pathlib import Path
        for candidate in candidates:
            cwd = _repository_cwd(workspace_manager, task_id, candidate)
            if not cwd:
                continue
            try:
                resolved = (Path(cwd) / raw_path).resolve()
                root = Path(cwd).resolve()
            except (OSError, ValueError):
                continue
            if not _is_inside(resolved, root):
                return jsonify({'error': 'path is outside the task workspace'}), 403
            if not repo_id and not resolved.exists():
                continue
            # Anchor the discard on the SAME ref the Files tree colours
            # against. Against HEAD, a change the agent had already committed
            # on the task branch looked clean — the operator clicked Discard
            # and watched nothing happen while the file stayed marked.
            base = _resolve_diff_base(candidate, cwd, service)
            base_ref, _is_local = resolve_base_ref(cwd, base)
            try:
                discarded = discard(
                    task_id, candidate, [raw_path], source=base_ref,
                )
            except ValueError as exc:
                return jsonify({'error': str(exc)}), 400
            except Exception as exc:
                return jsonify({'error': f'discard failed: {exc}'}), 500
            return jsonify({'discarded': discarded, 'repo_id': candidate})
        return jsonify({'error': 'file not found in this task workspace'}), 404

    @app.get('/api/sessions/<task_id>/file/raw')
    def get_session_file_raw(task_id: str):
        """Serve a workspace file's BYTES — images, SVG, fonts, PDFs.

        The JSON ``/file`` route answers ``{"binary": true}`` for anything
        that is not text, so the Files tab could only ever say "Binary file —
        no text preview available" for the assets an operator most wants to
        look at: a logo the agent just changed, an icon, a screenshot.

        Same containment check as ``/file`` — it calls the one resolver, so a
        path that escapes the workspace is refused identically here. Served
        ``inline`` with a sniff-proof content type: these bytes are written by
        an agent, and a workspace HTML file rendered as a document in the
        operator's session origin would be a stored-XSS primitive. Only the
        media types below are given their real type; everything else is
        handed back as an opaque download.
        """
        path_arg = str(request.args.get('path', '') or '').strip()
        if not path_arg:
            return jsonify({'error': 'path query parameter is required'}), 400
        resolved, error = _resolve_task_workspace_file(app, task_id, path_arg)
        if error is not None:
            return error
        media_type = _INLINE_MEDIA_TYPES.get(resolved.suffix.lower(), '')
        response = send_file(
            resolved,
            mimetype=media_type or 'application/octet-stream',
            as_attachment=not media_type,
            download_name=resolved.name,
            max_age=0,
        )
        # SVG is XML: a browser renders script inside it when the document is
        # navigated to directly. ``img-src``-only plus a strict CSP keeps an
        # agent-authored file from executing in the operator's origin.
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Content-Security-Policy'] = _RAW_FILE_CSP
        return response

    @app.get('/api/sessions/<task_id>/file')
    def get_session_file(task_id: str):
        """Return the contents of a single tracked file in the task workspace.

        Powers the in-browser Monaco read-only editor: the operator
        clicks a file in the Files tree and the editor loads it here.

        Required query params:
          ``path``  absolute path to the file (as returned by the
                    file-tree endpoint's ``node.data.path``).

        Safety:
          - The path MUST live inside one of the task's workspace
            clones, otherwise we refuse with 403. This guards
            against ``..`` traversal that could leak host files.
          - Files larger than 1MB are refused (Monaco struggles
            past that point and the operator almost never wants
            to read them anyway).
          - Binary content is detected by a NUL-byte scan in the
            first 8KB and returned as ``{ "binary": true }`` rather
            than a string — the UI shows a placeholder.
        """
        path_arg = (request.args.get('path') or '').strip()
        if not path_arg:
            return jsonify({'error': 'path query parameter is required'}), 400
        resolved, error = _resolve_task_workspace_file(app, task_id, path_arg)
        if error is not None:
            return error
        try:
            stat_result = resolved.stat()
        except OSError as exc:
            return jsonify({'error': f'stat failed: {exc}'}), 500
        size = stat_result.st_size
        # Stable string form (not the raw float) so the client can send
        # it straight back for an EXACT match — see below. The client
        # caches file content across task-tab switches; a background
        # branch sync, merge, or an operator editing the file directly
        # can all change it without any SSE event the frontend would
        # ever see, so re-verifying against the server's OWN stat() on
        # every read (not a client-side "has anything happened?" guess)
        # is what makes that cache safe rather than a staleness risk.
        mtime = str(stat_result.st_mtime)
        known_mtime = (request.args.get('known_mtime') or '').strip()
        if known_mtime and known_mtime == mtime:
            return jsonify({
                'path': str(resolved),
                'size': size,
                'mtime': mtime,
                'unchanged': True,
            })
        # 1 MB cap — Monaco's perf cliff is around 5MB but file
        # diffs that big are pathological and rarely useful for a
        # read-only preview.
        if size > 1_000_000:
            return jsonify({
                'error': 'file too large for preview (max 1 MB)',
                'size': size,
                'too_large': True,
            }), 200
        try:
            raw = resolved.read_bytes()
        except OSError as exc:
            return jsonify({'error': f'read failed: {exc}'}), 500
        if b'\x00' in raw[:8192]:
            return jsonify({
                'path': str(resolved),
                'size': size,
                'mtime': mtime,
                'binary': True,
            })
        try:
            content = raw.decode('utf-8')
        except UnicodeDecodeError:
            content = raw.decode('utf-8', errors='replace')
        return jsonify({
            'path': str(resolved),
            'size': size,
            'mtime': mtime,
            'binary': False,
            'content': content,
        })

    def _base_file_location():
        """``(found, None)`` — the clone, path and ref this request names
        at the diff base — or ``(None, error_response)``."""
        task_id = request.view_args['task_id']
        path_arg = (request.args.get('path') or '').strip()
        repo_id = (request.args.get('repo') or '').strip()
        if not path_arg:
            return None, (jsonify({'error': 'path query parameter is required'}), 400)
        if path_arg == '/dev/null':
            return None, (jsonify({'error': 'file not found at base'}), 404)
        workspace_manager = app.config.get('WORKSPACE_MANAGER')
        manager = app.config['SESSION_MANAGER']
        agent_service = app.config.get('AGENT_SERVICE')
        cwd = (
            _repository_cwd(workspace_manager, task_id, repo_id)
            if repo_id
            else _record_cwd_or_none(manager, task_id)
        )
        if cwd is None:
            return None, (jsonify({'error': 'no workspace for this task'}), 404)
        rel_path = _repo_relative_path(path_arg, cwd)
        if rel_path is None:
            return None, (jsonify({'error': 'path is outside the task repository'}), 403)
        base = _resolve_diff_base(repo_id, cwd, agent_service)
        ref, is_local = resolve_base_ref(cwd, base)
        if is_local and has_origin_remote(cwd):
            return None, (jsonify({'error': _no_base_error_message(repo_id)}), 404)
        # For a no-remote local clone ``ref`` is HEAD — the base the diff is
        # computed against — so context expansion reads the right blob.
        return (repo_id, cwd, rel_path, base, ref), None

    @app.get('/api/sessions/<task_id>/base-file/raw')
    def get_session_base_file_raw(task_id: str):
        """An image's BYTES as they were at the diff base — the "before"
        of a changed or deleted picture. Images only."""
        found, error = _base_file_location()
        if error is not None:
            return error
        _repo_id, cwd, rel_path, _base, ref = found
        media_type = _INLINE_MEDIA_TYPES.get(Path(rel_path).suffix.lower(), '')
        if not media_type.startswith('image/'):
            return jsonify({'error': 'not an image'}), 415
        size = blob_size_at_ref(cwd, ref, rel_path)
        if size is None:
            return jsonify({'error': 'file not found at base'}), 404
        if size > _BASE_IMAGE_MAX_BYTES:
            return jsonify({'error': 'image too large to preview'}), 413
        content = file_bytes_at_ref(cwd, ref, rel_path)
        if content is None:
            return jsonify({'error': 'file not found at base'}), 404
        response = Response(content, mimetype=media_type)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Content-Security-Policy'] = _RAW_FILE_CSP
        response.headers['Cache-Control'] = 'no-cache'
        return response

    @app.get('/api/sessions/<task_id>/base-file')
    def get_session_base_file(task_id: str):
        """Return a file as it exists at the configured diff base."""
        found, error = _base_file_location()
        if error is not None:
            return error
        repo_id, cwd, rel_path, base, ref = found
        size = blob_size_at_ref(cwd, ref, rel_path)
        if size is None:
            return jsonify({'error': 'file not found at base'}), 404
        if size > 1_000_000:
            return jsonify({
                'error': 'file too large for context expansion (max 1 MB)',
                'size': size,
                'too_large': True,
            }), 200
        content = file_text_at_ref(cwd, ref, rel_path)
        if content is None:
            return jsonify({'error': 'file not found at base'}), 404
        return _file_preview_payload(
            size, content,
            {'repo_id': repo_id, 'path': rel_path, 'base': base},
        )

    @app.get('/api/sessions/<task_id>/commits')
    def list_repo_commits(task_id: str):
        """Recent commits on a repo's task branch (newest first).

        Drives the Files-tab "view changes from commit" dropdown
        on each repo's header. Required query param: ``repo``
        (the repository id, matching the ``files`` / ``diff``
        endpoints). Optional ``limit`` (default 50, capped at 200)
        for very long-running task branches.
        """
        repo_id = (request.args.get('repo') or '').strip()
        if not repo_id:
            return jsonify({'error': 'repo query parameter is required'}), 400
        try:
            limit = int(request.args.get('limit', '50'))
        except (TypeError, ValueError):
            limit = 50
        workspace_manager = app.config.get('WORKSPACE_MANAGER')
        agent_service = app.config.get('AGENT_SERVICE')
        cwd = _repository_cwd(workspace_manager, task_id, repo_id)
        if cwd is None:
            return jsonify({'error': f'repository {repo_id!r} not in workspace'}), 404
        # Same resolver as the diff endpoint — configured
        # destination_branch wins over git auto-detection so the
        # commit list matches what the operator sees in Changes.
        base = _resolve_diff_base(repo_id, cwd, agent_service)
        ref, is_local = resolve_base_ref(cwd, base)
        if is_local and has_origin_remote(cwd):
            return jsonify({
                'commits': [],
                'error': _no_base_error_message(repo_id),
            }), 200
        # No-remote local clone: no "commits ahead of a base" concept, so the
        # list is simply empty (HEAD ahead of HEAD is nothing) — not an error.
        commits = list_branch_commits(cwd, ref, limit=limit)
        return jsonify({
            'repo_id': repo_id,
            'base': '' if is_local else base,
            'head': current_branch(cwd),
            'commits': commits,
        })

    @app.get('/api/sessions/<task_id>/commit')
    def get_repo_commit_diff(task_id: str):
        """Unified diff for a single commit on a repo.

        Required query params: ``repo`` (repository id) and ``sha``
        (the commit SHA returned by ``/commits``). The diff is the
        same shape as ``/diff`` so the existing ``react-diff-view``
        rendering works without changes.
        """
        repo_id = (request.args.get('repo') or '').strip()
        sha = (request.args.get('sha') or '').strip()
        if not repo_id:
            return jsonify({'error': 'repo query parameter is required'}), 400
        if not sha:
            return jsonify({'error': 'sha query parameter is required'}), 400
        workspace_manager = app.config.get('WORKSPACE_MANAGER')
        cwd = _repository_cwd(workspace_manager, task_id, repo_id)
        if cwd is None:
            return jsonify({'error': f'repository {repo_id!r} not in workspace'}), 404
        diff = diff_for_commit(cwd, sha)
        return jsonify({
            'repo_id': repo_id,
            'sha': sha,
            'diff': diff,
        })

    @app.post('/api/sessions/<task_id>/approve-push')
    def approve_task_push(task_id: str):
        """Operator approves the paused push for a ``kato:wait-before-git-push`` task."""
        approve, err = _resolve_agent_method(
            app, 'publish.approve_push',
            not_callable_message='agent service does not support push approval',
        )
        if err:
            return err
        busy = _agent_git_busy_response(app, task_id)
        if busy:
            return busy
        result = approve(task_id)
        if result is None:
            return jsonify({
                'approved': False,
                'task_id': task_id,
                'error': 'no pending publish for this task',
            }), 404
        return jsonify({'approved': True, 'task_id': task_id, 'result': result})

    @app.get('/api/sessions/<task_id>/awaiting-push-approval')
    def get_awaiting_push_approval(task_id: str):
        """UI uses this to decide whether to render the "Approve push" button."""
        agent_service = app.config.get('AGENT_SERVICE')
        if agent_service is None:
            return jsonify({'awaiting_push_approval': False, 'task_id': task_id})
        check = getattr(getattr(agent_service, 'publish', agent_service), 'is_awaiting_push_approval', None)
        if not callable(check):
            return jsonify({'awaiting_push_approval': False, 'task_id': task_id})
        return jsonify({
            'awaiting_push_approval': bool(check(task_id)),
            'task_id': task_id,
        })

    @app.post('/api/sessions/<task_id>/push')
    def push_task(task_id: str):
        """Operator-triggered push from the planning UI's ``Push`` button."""
        push, err = _resolve_agent_method(
            app, 'publish.push_task',
            not_callable_message='agent service does not support push',
        )
        if err:
            return err
        busy = _agent_git_busy_response(app, task_id)
        if busy:
            return busy
        return _envelope_response(push(task_id), 'pushed')

    @app.post('/api/sessions/<task_id>/pull')
    def pull_task(task_id: str):
        """Operator-triggered fast-forward pull from the planning UI's
        ``Pull`` button. Symmetric to ``/push``."""
        pull, err = _resolve_agent_method(
            app, 'publish.pull_task',
            not_callable_message='agent service does not support pull',
        )
        if err:
            return err
        busy = _agent_git_busy_response(app, task_id)
        if busy:
            return busy
        return _envelope_response(pull(task_id), 'pulled')

    @app.post('/api/sessions/<task_id>/merge-default-branch')
    def merge_default_branch(task_id: str):
        """Fetch + merge each clone's default branch into the task branch.

        Drives the planning UI's ``Merge master`` button. On
        conflict the markers are left in the working tree (not
        aborted) so the chat agent can resolve them — the clone is
        intentionally blocked from running git itself.
        """
        merge, err = _resolve_agent_method(
            app, 'publish.merge_default_branch_for_task',
            not_callable_message='agent service does not support merge-default',
        )
        if err:
            return err
        busy = _agent_git_busy_response(app, task_id)
        if busy:
            return busy
        result = merge(task_id) or {}
        # A conflicted merge is a SUCCESSFUL outcome of this button —
        # the operator wanted the default branch in so the agent can
        # fix conflicts. Only a hard error (no workspace / git
        # failure) is non-2xx.
        err = result.get('error')
        if err and not result.get('merged') and not result.get('has_conflicts'):
            return jsonify(result), 404 if 'no workspace' in str(err) else 500
        return jsonify(result)

    @app.post('/api/sessions/<task_id>/pull-request')
    def create_task_pull_request(task_id: str):
        """Operator-triggered PR open from the planning UI's ``Pull request`` button."""
        create, err = _resolve_agent_method(
            app, 'publish.create_pull_request_for_task',
            not_callable_message='agent service does not support PR creation',
        )
        if err:
            return err
        busy = _agent_git_busy_response(app, task_id)
        if busy:
            return busy
        return _envelope_response(create(task_id), 'created')

    @app.post('/api/sessions/<task_id>/update-source')
    def update_task_source(task_id: str):
        """Push + sync the operator's REPOSITORY_ROOT_PATH clones to the
        task branch. Pure git plumbing — no AI involvement. Drives the
        planning UI's ``Update source`` button.
        """
        update, err = _resolve_agent_method(
            app, 'publish.update_source_for_task',
            not_callable_message='agent service does not support source-update',
        )
        if err:
            return err
        busy = _agent_git_busy_response(app, task_id)
        if busy:
            return busy
        # ``{repository_id}`` / ``{repository_ids: [...]}``: only those — the
        # Changes tab's per-repository button. No body: every repository.
        body = request.get_json(silent=True) or {}
        only = body.get('repository_ids') if isinstance(body, dict) else None
        single = text_from_mapping(body, 'repository_id') if isinstance(body, dict) else ''
        if single:
            only = [single]
        if only is not None and not (isinstance(only, list) and all(isinstance(rid, str) for rid in only)):
            return jsonify({'error': '"repository_ids" must be a list of repository ids'}), 400
        result = (update(task_id, repository_ids=only) if only else update(task_id)) or {}
        if result.get('already_running'):
            return jsonify(result), 409
        return _envelope_response(result, 'updated')

    @app.post('/api/sessions/<task_id>/update-source/stop')
    def stop_task_source_update(task_id: str):
        stop, err = _resolve_agent_method(app, 'publish.stop_source_update')
        if err:
            return err
        if not stop(task_id):
            return jsonify({'error': 'There is no source update running for this task.'}), 409
        return jsonify({'stopping': True}), 202

    @app.get('/api/sessions/<task_id>/comments')
    def list_task_comments(task_id: str):
        """Every comment on the task workspace (optionally per-repo).

        ``?repo`` works — it reaches ``comment_store.list_for_repo``, which has
        its own tests including case-insensitive matching — but NO client sends
        it, and that is deliberate rather than an oversight. One unscoped fetch
        feeds the file-tree badges, the diff-pane threads, the editor threads
        and the chat tint (``stores/taskCache/slices/commentsChild.js``);
        narrowing it would make four surfaces each ask for their own slice.
        ``DiffPane.test.jsx`` pins the unscoped call.

        Kept because it is a working, tested capability rather than rot — the
        same call made for ``sync_remote_comments`` above. The dead half, a
        ``repoId`` parameter on the client function that the one call site
        never passed, is gone.
        """
        agent_service = app.config.get('AGENT_SERVICE')
        if agent_service is None:
            return jsonify({'error': 'agent service not wired'}), 503
        list_comments = getattr(
        getattr(agent_service, 'comments', agent_service), 'list_task_comments', None)
        if not callable(list_comments):
            return jsonify({'comments': []})
        repo_id = (request.args.get('repo') or '').strip()
        return jsonify({'comments': list_comments(task_id, repo_id)})

    @app.post('/api/sessions/<task_id>/comments')
    def create_task_comment(task_id: str):
        """Add a local comment + immediately kick / queue kato.

        Body: ``{repo, file_path, line?, body, parent_id?}``. ``line``
        defaults to -1 (file-level). ``parent_id`` makes this a reply
        — replies don't kick the agent (they're additional context;
        kato runs on top-of-thread).
        """
        add_comment, err = _resolve_agent_method(
            app, 'comments.add_task_comment',
            not_callable_message='comments not supported',
        )
        if err:
            return err
        payload = request.get_json(silent=True) or {}
        result = add_comment(
            task_id,
            repo_id=text_from_mapping(payload, 'repo'),
            file_path=text_from_mapping(payload, 'file_path'),
            line=int(payload.get('line', -1) or -1),
            body=str(payload.get('body') or ''),
            parent_id=str(payload.get('parent_id') or ''),
            author=str(payload.get('author') or ''),
        ) or {}
        if not result.get('ok'):
            err = str(result.get('error', 'add failed'))
            status = 404 if 'no workspace' in err else 400
            return jsonify(result), status
        return jsonify(result)

    @app.post('/api/sessions/<task_id>/comments/<comment_id>/resolve')
    def resolve_task_comment(task_id: str, comment_id: str):
        resolve, err = _resolve_agent_method(
            app, 'comments.resolve_task_comment',
            not_callable_message='comments not supported',
        )
        if err:
            return err
        payload = request.get_json(silent=True) or {}
        return jsonify(resolve(
            task_id, comment_id,
            resolved_by=str(payload.get('resolved_by') or ''),
        ))

    @app.post('/api/sessions/<task_id>/comments/<comment_id>/addressed')
    def mark_comment_addressed(task_id: str, comment_id: str):
        """Mark kato_status=ADDRESSED + post 'Kato addressed' on remote.

        Body (optional): ``{"addressed_sha": "<commit-sha>"}``.
        Called after a kato run produces a fix for the comment.
        For remote-sourced comments, also posts the standard
        "Kato addressed this review comment and pushed a follow-up
        update" reply on the source git platform.
        """
        mark, err = _resolve_agent_method(
            app, 'comments.mark_comment_addressed',
            not_callable_message='comments not supported',
        )
        if err:
            return err
        payload = request.get_json(silent=True) or {}
        return jsonify(mark(
            task_id, comment_id,
            addressed_sha=str(payload.get('addressed_sha') or ''),
        ))

    @app.post('/api/sessions/<task_id>/comments/<comment_id>/reopen')
    def reopen_task_comment(task_id: str, comment_id: str):
        reopen, err = _resolve_agent_method(
            app, 'comments.reopen_task_comment',
            not_callable_message='comments not supported',
        )
        if err:
            return err
        return jsonify(reopen(task_id, comment_id))

    @app.post('/api/sessions/<task_id>/comments/<comment_id>/retry')
    def retry_task_comment(task_id: str, comment_id: str):
        retry, err = _resolve_agent_method(
            app, 'comments.retry_task_comment',
            not_callable_message='comments not supported',
        )
        if err:
            return err
        return jsonify(retry(task_id, comment_id))

    @app.delete('/api/sessions/<task_id>/comments/<comment_id>')
    def delete_task_comment(task_id: str, comment_id: str):
        delete, err = _resolve_agent_method(
            app, 'comments.delete_task_comment',
            not_callable_message='comments not supported',
        )
        if err:
            return err
        return jsonify(delete(task_id, comment_id))

    @app.post('/api/sessions/<task_id>/comments/<comment_id>/edit')
    def edit_task_comment(task_id: str, comment_id: str):
        """Edit a queued local comment's body and/or kato_status.

        Body (JSON): ``{"body": "...", "kato_status": "editing"|"queued"}``
        — both optional. Used by the inline-edit flow: the UI flips a
        QUEUED comment to ``editing`` when the operator opens the
        editor (so the agent skips it), then back to ``queued`` with
        the new body on save (or just back to ``queued`` on cancel).
        """
        edit, err = _resolve_agent_method(
            app, 'comments.edit_task_comment',
            not_callable_message='comments not supported',
        )
        if err:
            return err
        payload = request.get_json(silent=True) or {}
        body = payload.get('body')
        kato_status = payload.get('kato_status')
        return jsonify(edit(
            task_id, comment_id,
            body=None if body is None else str(body),
            kato_status=None if kato_status is None else str(kato_status),
        ))

    @app.post('/api/sessions/<task_id>/comments/sync')
    def sync_task_comments(task_id: str):
        """Pull remote PR comments + ``git pull`` the workspace clone.

        BUILT BUT NOT WIRED. No client calls this: ``api.js`` has no
        ``syncTaskComments`` export, and the Changes tab's sync icon calls
        ``syncTaskRepositories`` — a different operation. An audit flagged the
        pair as dead and proposed deleting it along with
        ``task_comment_service.sync_remote_comments``.

        Kept deliberately. The backing method is a working, ~15-test-covered
        capability (it upserts PROVIDER comments into the same local store the
        agent reads, which ``test_comment_prompt_framing_parity`` reasons about
        as an invariant), so deleting it destroys built work rather than
        removing rot. Whether to wire it to a control or drop it is a product
        call, not a cleanup — flagged for the operator rather than decided here.
        """
        sync, err = _resolve_agent_method(
            app, 'comments.sync_remote_comments',
            not_callable_message='comments not supported',
        )
        if err:
            return err
        payload = request.get_json(silent=True) or {}
        repo_id = text_from_mapping(payload, 'repo')
        if not repo_id:
            return jsonify({'ok': False, 'error': 'repo is required'}), 400
        return jsonify(sync(task_id, repo_id))

    @app.get('/api/tasks')
    def list_all_tasks():
        """Every task assigned to kato, regardless of state.

        Drives the planning UI's "+ Add task" picker on the left
        panel. Includes open / in-progress / in-review / done so
        the operator can pick anything they own.
        """
        agent_service = app.config.get('AGENT_SERVICE')
        if agent_service is None:
            return jsonify({'error': 'agent service not wired'}), 503
        list_tasks = getattr(agent_service, 'list_all_assigned_tasks', None)
        if not callable(list_tasks):
            return jsonify({'tasks': []})
        return jsonify({'tasks': list_tasks()})

    @app.post('/api/tasks/<task_id>/adopt')
    def adopt_task(task_id: str):
        """Pull a task into kato: provision a workspace + clones.

        Mirrors the autonomous initial-task path's first steps
        (resolve repos → workspace clones) so the
        adopted task lands with the same on-disk shape kato's queue
        scan would produce. No agent spawn — the operator types
        into the chat tab when ready.
        """
        adopt, err = _resolve_agent_method(app, 'adopt_task')
        if err:
            return err
        result = adopt(task_id) or {}
        if result.get('error') and not result.get('adopted'):
            err = str(result.get('error', ''))
            status = 404 if 'not assigned' in err else 500
            return jsonify(result), status
        return jsonify(result)

    @app.get('/api/repositories')
    def list_inventory_repositories():
        """Return the list of repos kato knows about — the chooser source.

        Drives the Files-tab "+ Add repository" picker. Filtering
        ("which of these are already on this task") happens UI-side
        so the same payload can power other chooser UIs without
        re-fetching per task.
        """
        agent_service = app.config.get('AGENT_SERVICE')
        if agent_service is None:
            return jsonify({'error': 'agent service not wired'}), 503
        list_repos = _agent_method(
            agent_service, 'repositories.list_inventory_repositories',
        )
        if not callable(list_repos):
            return jsonify({'repositories': []})
        try:
            repositories = list_repos()
        except (OSError, ValueError) as exc:
            app.logger.exception('could not scan the repository inventory')
            return jsonify({'error': str(exc)}), 500
        response = jsonify({'repositories': repositories})
        response.cache_control.no_store = True
        return response

    @app.post('/api/sessions/<task_id>/add-repository')
    def add_task_repository(task_id: str):
        """Tag the task with ``kato:repo:<id>`` and clone the repo.

        Body: ``{"repository_ids": ["<inventory-id>", ...]}`` (several at
        once — one sync clones them together) or ``{"repository_id":
        "<inventory-id>"}`` (one). Combines the platform-side tag write
        with the workspace-side clone in one call so the operator can
        attach new repos without bouncing through YouTrack / Jira and
        the Sync button.
        """
        payload = request.get_json(silent=True) or {}
        repository_ids = payload.get('repository_ids')
        if isinstance(repository_ids, list):
            method, wanted = 'repositories.add_task_repositories', [
                str(item or '').strip() for item in repository_ids if str(item or '').strip()
            ]
            if not wanted:
                return jsonify({'error': 'repository_ids is required'}), 400
        else:
            method = 'repositories.add_task_repository'
            wanted = text_from_mapping(payload, 'repository_id')
            if not wanted:
                return jsonify({'error': 'repository_id is required'}), 400
        add_repo, err = _resolve_agent_method(
            app, method,
            not_callable_message='agent service does not support add-repository',
        )
        if err:
            return err
        result = add_repo(task_id, wanted) or {}
        if result.get('error') and not result.get('added'):
            err = str(result.get('error', ''))
            status = 404 if 'not in the kato inventory' in err else 500
            return jsonify(result), status
        return jsonify(result)

    @app.post('/api/sessions/<task_id>/rename-branch')
    def rename_task_branch(task_id: str):
        """Rename the task's branch. Body: ``{"branch": "<new name>"}``.

        Every clone, and the remote where the branch was pushed. Refused (409,
        with the reason) where that would lose or break something; a rename
        that stands but left something behind lists it in ``problems``.
        """
        branch = text_from_mapping(request.get_json(silent=True) or {}, 'branch')
        if not branch:
            return jsonify({'error': 'branch is required'}), 400
        rename, err = _resolve_agent_method(
            app, 'branches.rename_task_branch',
            not_callable_message='agent service does not support renaming a branch',
        )
        if err:
            return err
        try:
            return jsonify(rename(task_id, branch))
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 409

    @app.post('/api/sessions/<task_id>/sync-repositories')
    def sync_task_repositories(task_id: str):
        """Add any task repos missing from the workspace; never remove.

        Drives the Files-tab "Sync repositories" icon. Reads the
        ticket platform's view of the task (its tags + description),
        resolves the full repo set, and clones any that aren't yet
        on disk. Already-cloned repos and repos that are on disk but
        no longer on the task are LEFT ALONE — sync is purely
        additive.
        """
        sync, err = _resolve_agent_method(
            app, 'repositories.sync_task_repositories',
            not_callable_message='agent service does not support repo sync',
        )
        if err:
            return err
        result = sync(task_id)
        # A sync can CLONE a repo that was missing, and a fresh clone can land
        # on a different default branch than the one cached for that path (or
        # replace a broken clone that had none). The cache is keyed by path
        # and lives for the process, so without this the Files tree would keep
        # diffing against a branch the repo no longer has.
        forget_default_branches()
        return _envelope_response(result, 'synced')

    @app.post('/api/sessions/<task_id>/finish')
    def finish_task(task_id: str):
        """Operator-triggered "I'm done" — same flow Claude triggers via
        the ``<KATO_TASK_DONE>`` sentinel. Pushes pending changes, opens
        a PR if none exists, and moves the ticket to In Review — or, for a
        plan's sub-task, to Done (``by_operator``: only the operator closes
        a ticket). The header's Done and a plan board card's Done both call it.
        """
        finish, err = _resolve_agent_method(
            app, 'publish.finish_task_planning_session',
            not_callable_message='agent service does not support finish',
        )
        if err:
            return err
        busy = _agent_git_busy_response(app, task_id)
        if busy:
            return busy
        result = finish(task_id, by_operator=True) or {}
        if result.get('error') and not result.get('finished'):
            return jsonify(result), 500
        return jsonify(result)

    @app.get('/api/sessions/<task_id>/publish-state')
    def get_task_publish_state(task_id: str):
        """Git-button state (workspace + local push-readiness). Local-only
        and instant — the PR-existence check lives at ``/pull-request-state``
        so a slow provider can never freeze these buttons."""
        agent_service = app.config.get('AGENT_SERVICE')
        if agent_service is None:
            return jsonify({
                'has_workspace': False,
                'has_changes_to_push': False,
                'task_id': task_id,
            })
        check = getattr(getattr(agent_service, 'publish', agent_service), 'task_publish_state', None)
        if not callable(check):
            return jsonify({
                'has_workspace': False,
                'has_changes_to_push': False,
                'task_id': task_id,
            })
        state = check(task_id) or {}
        state['task_id'] = task_id
        return jsonify(state)

    @app.get('/api/sessions/<task_id>/pull-request-state')
    def get_task_pull_request_state(task_id: str):
        """Best-effort PR-existence for the Pull-request button and the
        header's pull-request list (each repository's open PR). Fetched
        separately from publish-state (tab-load + click, not polled) so its
        provider retry backoff never blocks the git buttons."""
        agent_service = app.config.get('AGENT_SERVICE')
        check = getattr(getattr(agent_service, 'publish', agent_service), 'task_pull_request_state', None)
        if not callable(check):
            return jsonify({
                'has_pull_request': False,
                'pull_request_urls': [],
                'repositories': [],
                'task_id': task_id,
            })
        state = check(task_id) or {}
        state['task_id'] = task_id
        return jsonify(state)

    @app.get('/api/sessions/<task_id>/unpushed-work')
    def get_task_unpushed_work(task_id: str):
        """What deleting this task's workspace would lose — asked by the page
        before the delete dialog opens. Local git only, never the provider."""
        agent_service = app.config.get('AGENT_SERVICE')
        check = getattr(getattr(agent_service, 'publish', agent_service), 'task_unpushed_work', None)
        if not callable(check):
            # No service to ask is "could not tell", never "nothing to lose".
            return jsonify({
                'repositories': [],
                'unchecked': [{'repository_id': '', 'error': 'kato is not ready to check yet'}],
                'task_id': task_id,
            })
        state = check(task_id) or {}
        state['task_id'] = task_id
        return jsonify(state)

    @app.get('/api/sessions/<task_id>/search')
    def search_task_workspace_content(task_id: str):
        """Content (grep) search across the task's workspace repos."""
        query = str(request.args.get('q', '') or '').strip()
        agent_service = app.config.get('AGENT_SERVICE')
        search = _agent_method(agent_service, 'repositories.search_task_workspace')
        if not query or not callable(search):
            return jsonify({'matches': [], 'truncated': False, 'query': query})
        try:
            return jsonify(search(task_id, query))
        except Exception as exc:
            return jsonify({'error': str(exc), 'matches': [], 'query': query}), 500

    @app.delete('/api/sessions/<task_id>/workspace')
    def forget_task_workspace(task_id: str):
        """Manual escape hatch: wipe everything for ``task_id``.

        Operator-reported regression: clicking the tab × showed a
        red dot, the tab stayed in the strip, and ``~/.kato/
        workspaces/<task_id>/`` was still on disk. Causes:
          1. The live Claude subprocess wasn't terminated, so its
             open file handles in the clone blocked ``shutil.rmtree``
             on Windows (file-lock semantics).
          2. The session record (``~/.kato/sessions/<task_id>.json``)
             was never removed, so the tab kept reappearing on the
             next ``/api/sessions`` poll.
          3. ``workspace_manager.delete()`` swallows ``OSError``
             internally — the rmtree failure was logged at warning
             level but never surfaced to the UI.

        Fix order: terminate session FIRST (kills subprocess +
        removes record + deletes Claude transcript), THEN delete
        the workspace clone, THEN VERIFY the directory is actually
        gone before returning 200. If anything's left, the operator
        gets a concrete error message they can act on.

        ``?done=1`` (the forget dialog's "this task is done" checkbox)
        additionally moves the TICKET to the tracker's done column
        before any of that runs — see ``_move_task_to_done_or_error``
        for why that ordering is the safe one.

        A task that is a live plan's SOURCE cascades: every sub-task it
        created gets the exact same forget, first — see
        ``_forget_cascaded_sub_tasks``.
        """
        workspace_manager = app.config.get('WORKSPACE_MANAGER')
        if workspace_manager is None:
            return jsonify({'error': 'workspace manager not wired'}), 503
        mark_done = _truthy_arg(request.args.get('done'))
        sub_tasks = _forget_cascaded_sub_tasks(app, task_id)
        body, status = _forget_one_task_result(app, task_id, mark_done=mark_done)
        body['sub_tasks'] = sub_tasks
        return jsonify(body), status


def _forget_one_task_result(app: Flask, task_id: str, *, mark_done: bool) -> tuple[dict, int]:
    """Wipe everything for ``task_id`` — the single-task body
    ``forget_task_workspace`` returns, as a plain value so a cascading
    delete of a plan's sub-tasks can call it per sub-task too."""
    workspace_manager = app.config.get('WORKSPACE_MANAGER')
    if mark_done:
        done_error = _move_task_to_done_or_error(app, task_id)
        if done_error:
            return {
                'forgotten': False,
                'moved_to_done': False,
                'task_id': task_id,
                'error': done_error,
            }, 502
    errors: list[str] = []
    # 0. A review loop on this task: stop it and delete its rounds first,
    #    so it can neither send into the chat being torn down nor write
    #    its folder back after the task is gone.
    loops = getattr(app.config.get('AGENT_SERVICE'), 'review_loops', None)
    if loops is not None:
        try:
            loops.forget(task_id)
        except Exception as exc:
            errors.append(f'review loop: {exc}')
    # 0b. What the task used — read NOW, from the transcripts step 1 deletes.
    #     The Usage dialog counts from transcripts, so without this a
    #     deleted task's tokens would vanish from it.
    usage_snapshot = snapshot_task_usage(app, task_id)
    # 1. Kill the live subprocess + wipe the session record /
    #    Claude JSONL transcript. Best-effort: a missing session
    #    or terminate failure shouldn't block the workspace
    #    cleanup that's right after.
    session_manager = app.config.get('SESSION_MANAGER')
    if session_manager is not None:
        try:
            session_manager.terminate_session(
                task_id, remove_record=True,
            )
        except Exception as exc:
            errors.append(f'terminate_session: {exc}')
        else:
            # Only once the transcripts are really gone: a failed terminate
            # leaves them counted under the live task, and keeping the
            # snapshot too would count the same tokens twice.
            if usage_snapshot is not None:
                keep_deleted_task_usage(app, usage_snapshot)
    # 1b. The containers its agent started in the task folder: removed with
    #     the folder they ran from (and on Windows a running container's
    #     mount can hold the files the delete below needs). Never blocks
    #     the delete; what failed is reported with its answer.
    containers = _remove_task_containers(app, task_id)
    # Record the operator's intent FIRST so the platform poll (the
    # review-comment scan, which discovers in-review tasks from YouTrack/
    # Bitbucket — not from local records) doesn't resurrect this task on the
    # next tick or after a restart, even if the clone delete below partially
    # fails on a file lock. Cleared when the operator re-adopts the task.
    from kato_core_lib.helpers.forgotten_tasks_store import forget as _mark_forgotten
    _mark_forgotten(task_id)
    # ...and its cached Files tree, so nothing of it is served again.
    app.config['FILE_TREE_CACHE'].forget(task_id)
    # Drop any persisted plan-mode lock + its live override so a
    # forgotten task doesn't reappear plan-locked after a restart.
    from kato_core_lib.helpers.plan_mode_store import set_plan_mode
    set_plan_mode(task_id, False)
    _set_task_mode_of(app, task_id, '')
    # ...and its planning hold. Re-adopting a still-tagged task holds it
    # again on the next scan.
    from kato_core_lib.helpers.planning_hold_store import set_planning_hold
    set_planning_hold(task_id, False)
    # Same for Remote Control: a forgotten task must not come back
    # bridged to the Claude app the next time it is adopted.
    _store_remote_control(app, task_id, False)
    # Drop the task's registry state — PR contexts AND its persisted
    # processed-review-comment marks — so ~/.kato/processed_review_comments.json
    # never keeps marks for a task that no longer exists. Best-effort: this
    # secondary cleanup never blocks the workspace/session removal that IS the
    # point of DELETE (and the task is already marked forgotten above).
    agent_service = app.config.get('AGENT_SERVICE')
    if agent_service is not None:
        try:
            agent_service.forget_task_state(task_id)
        except Exception:
            app.logger.warning(
                'failed to drop registry state for deleted task %s '
                '(workspace/session removal still applies)', task_id,
            )
    # ...and the lesson candidates it staged. Nothing else ever removes
    # them once the task is gone: promotion needs a finished push or an
    # addressed comment, and a deleted task can have neither.
    _release_task_lesson_candidates(app, task_id, validated=mark_done)
    # 2. Wipe the per-task workspace clone(s). ``delete``
    #    silently swallows ``OSError``; we VERIFY after.
    try:
        workspace_manager.delete(task_id)
    except Exception as exc:
        errors.append(f'workspace.delete: {exc}')
    # 3. Verify nothing's left behind. The only reason a
    #    well-formed delete would leave the dir is a file lock
    #    (Windows antivirus, another process with handles open,
    #    a clone with read-only files). Surfacing this to the
    #    UI is the operator's escape hatch.
    try:
        workspace_dir = workspace_manager.workspace_path(task_id)
    except Exception:
        workspace_dir = None
    if workspace_dir is not None and workspace_dir.exists():
        errors.append(
            f'workspace directory still exists at {workspace_dir} '
            '(likely a file lock — close any process with files '
            'open in this clone and try again)'
        )
    if errors:
        return {
            'forgotten': False,
            'moved_to_done': mark_done,
            'task_id': task_id,
            'error': '; '.join(errors),
            'containers': containers,
        }, 500
    return {
        'forgotten': True,
        'moved_to_done': mark_done,
        'task_id': task_id,
        'containers': containers,
    }, 200


def _forget_cascaded_sub_tasks(app: Flask, task_id: str) -> list[dict]:
    """``task_id`` may be a live plan's SOURCE: every sub-task it created
    gets the exact same forget as the task itself, so none is left behind
    with its workspace, session and containers still on disk. A plan this
    kato only FOLLOWS is left alone — it has no authority to stop or alter
    another kato's plan.

    Never blocks or fails the parent's own delete: a problem here is
    reported per sub-task, the same precedent ``containers`` already sets
    in ``_forget_one_task_result`` (best-effort, reported, never blocking —
    one stuck sub-task must not make an otherwise-clean parent delete read
    as a failure)."""
    from kato_core_lib.data_layers.service.plan_queue.step_deletion import PlanStepDeletion
    from kato_webserver.driven_plan import plan_driven_from

    plan = plan_driven_from(app, task_id)
    if plan is None:
        return []
    agent_service = app.config.get('AGENT_SERVICE')
    queue = agent_service.plan_queue
    deletion = PlanStepDeletion(queue=queue, repository_service=getattr(agent_service, 'repository_service', None))
    cascaded = []
    for step in plan.steps:
        if not step.task_id:
            continue
        declined, decline_problems = deletion.decline_pull_requests(step)
        result, _status = _forget_one_task_result(app, step.task_id, mark_done=False)
        cascaded.append({
            'task_id': step.task_id,
            'forgotten': result['forgotten'],
            'error': result.get('error', ''),
            'declined': declined,
            'decline_problems': decline_problems,
        })
    if queue.get(plan.plan_id).status.has_steps_in_flight:
        try:
            queue.stop(plan.plan_id)
        except Exception:
            app.logger.exception(
                'could not stop plan %s after its source task %s was forgotten', plan.plan_id, task_id,
            )
    return cascaded


def _remove_task_containers(app: Flask, task_id: str) -> dict:
    """The task's containers removed, as the delete reports them. A Docker
    that cannot be asked has nothing of the task to remove: not a problem."""
    from kato_webserver.task_container_routes import task_containers_of
    containers = task_containers_of(app)
    try:
        if not containers.of_task(task_id)['containers']:
            return {'containers': [], 'networks': [], 'volumes': [], 'problems': [], 'ok': True}
        return containers.remove(task_id).to_dict()
    except Exception as exc:
        app.logger.exception('could not remove the containers of deleted task %s', task_id)
        return {'containers': [], 'networks': [], 'volumes': [], 'problems': [str(exc)], 'ok': False}


# ----- live status feed (SSE) -----


def _register_status_routes(app: Flask) -> None:

    # NOTE: no ``/api/status/recent``. It served ``broadcaster.recent()`` as a
    # one-shot poll, which ``/api/status/events`` below already ships as the
    # connect backlog before it starts streaming — and the SSE stream is what
    # the UI actually opens (hooks/useStatusFeed.js). Nothing called the poll.
    # It read as live because the module header above listed it.

    @app.get('/api/status/events')
    def status_events_stream():
        broadcaster = app.config.get('STATUS_BROADCASTER')
        if broadcaster is None:
            # Stream a single "disabled" event then close so the UI can
            # render a tasteful "no live feed" line instead of waiting.
            def _empty():
                yield _sse_message(SSE_EVENT_STATUS_DISABLED, {})
            return _sse_response(_empty(), accel=False)
        return _sse_response(_status_event_stream(broadcaster))


def _status_event_stream(broadcaster):
    """Yield SSE frames for live kato status entries.

    Pushes the buffered backlog up front (so a freshly-connecting browser
    sees the last 500 lines), then long-polls the broadcaster's condition
    variable for new entries. A periodic SSE comment keeps the connection
    alive through proxies that idle out silent streams.
    """
    # Flush response headers immediately so the browser's EventSource
    # transitions out of CONNECTING the moment it subscribes — otherwise
    # a freshly-booted kato with an empty broadcaster backlog leaves the
    # status bar stuck on "Connecting to kato…" until the first heartbeat.
    yield ': open\n\n'
    backlog = broadcaster.recent()
    last_sequence = backlog[-1].sequence if backlog else 0
    if backlog:
        for entry in backlog:
            yield _sse_message(SSE_EVENT_STATUS_ENTRY, entry.to_dict())
    else:
        # Empty backlog: synthesize a non-broadcaster entry so the UI
        # has *something* to render and never sits on "Connecting…".
        # The string sentinel keeps it distinct from any sequence number
        # the broadcaster will ever produce; the JS dedupe set treats
        # it as a normal key.
        yield _sse_message(SSE_EVENT_STATUS_ENTRY, {
            'sequence': 'synthetic-open',
            'epoch': time.time(),
            'level': 'INFO',
            'logger': 'webserver',
            'message': 'Live feed connected. Waiting for the first scan tick.',
        })
    last_heartbeat = time.monotonic()
    while True:
        new_entries = broadcaster.wait_for_new(
            since_sequence=last_sequence,
            timeout=_SSE_HEARTBEAT_SECONDS,
        )
        for entry in new_entries:
            yield _sse_message(SSE_EVENT_STATUS_ENTRY, entry.to_dict())
            last_sequence = entry.sequence
        if not new_entries and time.monotonic() - last_heartbeat >= _SSE_HEARTBEAT_SECONDS:
            yield ': ping\n\n'
            last_heartbeat = time.monotonic()


# ----- streaming routes (SSE + POST) -----


def _register_streaming_routes(app: Flask) -> None:
    """Register every per-task chat / SSE / control endpoint.

    Each route is wired by its own focused registrar so this function
    stays a flat checklist instead of a god-handler. Want to add a new
    streaming endpoint? Add a registrar next to the others and call it
    from here.
    """
    _register_session_events_route(app)
    _register_post_message_route(app)
    _register_stop_session_route(app)
    _register_post_permission_route(app)
    _register_get_pending_permissions_route(app)
    _register_tool_decisions_routes(app)
    _register_action_guard_audit_route(app)
    _register_agent_version_route(app)
    _register_agent_version_upgrade_route(app)


def _register_session_events_route(app: Flask) -> None:
    @app.get('/api/sessions/<task_id>/events')
    def session_events_stream(task_id: str):
        manager = app.config['SESSION_MANAGER']
        workspace_manager = app.config.get('WORKSPACE_MANAGER')
        agent_service = app.config.get('AGENT_SERVICE')
        return _sse_response(
            _event_stream_generator(
                manager, workspace_manager, task_id, agent_service, app=app,
            ),
        )


def _chat_runner_defaults(app: Flask, backend: str = ''):
    """The planning runner's spawn defaults (binary, model, effort, …) — of
    ``backend`` when named ('' = the configured backend) — or None.

    A backend with no set of its own gets none, never the configured
    backend's: Claude's model flagged on Codex's picker would be a model
    Codex refuses (the composer offered Claude models on the Codex tab).
    """
    runner = app.config.get('PLANNING_SESSION_RUNNER')
    if runner is None:
        return None
    pick = getattr(runner, 'defaults_for_backend', None)
    defaults = pick(backend) if callable(pick) else None
    if not backend:
        return defaults if defaults is not None else getattr(runner, '_defaults', None)
    from agent_backend_core_lib.agent_backend_core_lib.client.model_catalog_factory import platform_for_binary
    binary = str(getattr(defaults, 'binary', '') or '')
    return defaults if binary and platform_for_binary(binary) == platform_for_binary(backend) else None


# Concrete effort kato falls back to when neither a per-task override nor a
# configured default is set. The composer used to show "Auto" here, which hid
# the real effort — kato passed no --effort, so the CLI silently picked one and
# the operator couldn't tell which. Surfacing a concrete level (and passing it
# explicitly on spawn) means the effort actually used is always visible.
DEFAULT_CHAT_EFFORT = 'high'


def _configured_chat_effort(app: Flask, backend: str = '') -> str:
    defaults = _chat_runner_defaults(app, backend)
    configured = (
        str(getattr(defaults, 'effort', '') or '') if defaults is not None else ''
    )
    return configured or DEFAULT_CHAT_EFFORT


# ----- Remote Control (composer ``/`` menu, Claude only) -----
#
# Claude Code can hand a session it is already running to claude.ai / the
# Claude app, so the operator can pick the same conversation up from another
# device. Kato exposes that per task, because kato runs many sessions at once
# and "expose all of them" is a much bigger statement than the operator makes
# when they want to follow ONE task from their phone.
#
# It is not a spawn flag. The CLI takes it as a control request on the live
# subprocess (``claude_core_lib/helpers/remote_control.py``), which is why
# these helpers talk to the session object rather than to the spawn argv.


def _task_backend(app: Flask, task_id: str) -> str:
    """The chat backend a task is bound to ('' when unknown)."""
    manager = app.config.get('SESSION_MANAGER')
    resolver = getattr(manager, 'backend_for', None)
    if not callable(resolver):
        return str(getattr(manager, 'AGENT_BACKEND', '') or '').strip().lower()
    try:
        return str(resolver(task_id) or '').strip().lower()
    except Exception:
        return ''


def _remote_control_supported(app: Flask, task_id: str) -> bool:
    """Whether this task's agent can be remote-controlled at all.

    Two conditions, both required: the task is on Claude (Codex and OpenHands
    have no equivalent), and the installed Claude CLI advertises the feature.
    The second is probed from ``--help`` rather than compared against a
    version floor — see ``supports_remote_control``.
    """
    from claude_core_lib.claude_core_lib.helpers.remote_control import (
        supports_remote_control,
    )
    backend = _task_backend(app, task_id)
    if backend and backend != 'claude':
        return False
    return supports_remote_control(_claude_binary(app))


def _claude_binary(app: Flask) -> str:
    """The CLAUDE binary to probe — not whatever the default runner holds.

    On a multi-backend host the planning runner's ``binary`` is one backend's
    CLI, so a Claude task on a Codex-default host would have been probed with
    ``codex --help``, found no ``--remote-control``, and reported the feature
    unsupported on exactly the tab that can use it. ``AGENT_BINARIES`` is the
    per-backend map the readiness probe already keys on.
    """
    configured = str((app.config.get('AGENT_BINARIES') or {}).get('claude', '') or '')
    if configured.strip():
        return configured.strip()
    defaults = _chat_runner_defaults(app)
    binary = str(getattr(defaults, 'binary', '') or '') if defaults else ''
    # The default runner's binary is only usable when it IS the claude one.
    return binary.strip() if 'claude' in binary.lower() else 'claude'


def _remote_control_status(app: Flask, task_id: str) -> dict:
    store = app.config.get('TASK_REMOTE_CONTROL')
    enabled = bool(store is not None and task_id in store)
    live = {'enabled': False, 'session_url': '', 'connect_url': ''}
    manager = app.config.get('SESSION_MANAGER')
    if manager is not None:
        try:
            session = manager.get_session(task_id)
        except Exception:
            session = None
        state = getattr(session, 'remote_control', None) if session else None
        if isinstance(state, dict):
            live = state
    return {
        'supported': _remote_control_supported(app, task_id),
        'enabled': enabled,
        'live': bool(live.get('enabled')),
        'session_url': str(live.get('session_url', '') or ''),
        'connect_url': str(live.get('connect_url', '') or ''),
    }


def _store_remote_control(app: Flask, task_id: str, on: bool) -> None:
    store = app.config.get('TASK_REMOTE_CONTROL')
    if store is None:
        return
    if on:
        store.add(task_id)
    else:
        store.discard(task_id)
    # Best-effort persistence — a write failure must not fail the toggle the
    # operator just made on the live session.
    from kato_core_lib.helpers.remote_control_store import set_remote_control_enabled
    try:
        set_remote_control_enabled(task_id, on)
    except Exception:
        app.logger.warning(
            'task %s: could not persist the remote control preference', task_id,
        )


def _apply_remote_control(app: Flask, task_id: str, on: bool) -> tuple[bool, str]:
    """Push the toggle to the live subprocess. ``(applied, error_message)``.

    Synchronous, unlike the spawn-time path: the operator clicked the switch
    and is owed both the URL and any refusal. No live session is not an
    error — the preference is stored and the next spawn applies it, which is
    the common case for a tab nobody has typed in for a while.
    """
    from kato_core_lib.helpers.remote_control_store import apply_remote_control

    manager = app.config.get('SESSION_MANAGER')
    if manager is None:
        return False, ''
    try:
        session = manager.get_session(task_id)
    except Exception:
        session = None
    try:
        applied = apply_remote_control(session, task_id, on)
    except Exception as exc:
        app.logger.warning(
            'task %s: remote control %s failed: %s',
            task_id, 'enable' if on else 'disable', exc,
        )
        return False, str(exc)
    return bool(applied), ''


def _discover_chat_effort_levels(app: Flask, backend: str = '') -> list:
    """Effort levels the chat CLI advertises (discovered, with fallback) —
    ``backend``'s when named ('' = the configured backend's)."""
    from agent_backend_core_lib.agent_backend_core_lib.client.model_catalog_factory import (
        discover_effort_levels,
        platform_for_binary,
    )
    defaults = _chat_runner_defaults(app, backend)
    binary = str(getattr(defaults, 'binary', '') or '') if defaults else ''
    platform = platform_for_binary(backend or binary or 'claude')
    return list(discover_effort_levels(platform, binary or ('' if backend else 'claude')))


def _requested_backend() -> str:
    """``?backend=`` — the agent a request is about (the tab on show: its model
    and effort lists, its CLI version, its sessions); '' = not named."""
    return str(request.args.get('backend', '') or '').strip().lower()


def _truthy_arg(value: object) -> bool:
    """Whether a query-string flag (e.g. ``?refresh=1``) is set/affirmative."""
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _move_task_to_done_or_error(app: Flask, task_id: str) -> str:
    """Move ``task_id``'s ticket to done. Returns '' on success, else why not.

    Called BEFORE the forget endpoint destroys anything, and a failure
    aborts the whole delete. The ticket move is the only half of this
    operation that can't be redone from the UI afterwards — once the
    clone and the session record are gone the tab is gone with them, so
    an operator who saw "couldn't move to done" would have nothing left
    to retry from. Failing first leaves everything intact: they retry,
    or uncheck the box and delete locally anyway.
    """
    agent_service = app.config.get('AGENT_SERVICE')
    mark_done = getattr(agent_service, 'mark_task_done', None)
    if not callable(mark_done):
        return (
            'kato is not connected to a task platform, so '
            f'{task_id} cannot be moved to done (nothing was deleted)'
        )
    try:
        mark_done(task_id)
    except Exception as exc:
        app.logger.exception('failed to move task %s to done', task_id)
        reason = str(exc) or exc.__class__.__name__
        return (
            f'could not move {task_id} to done on the task tracker: '
            f'{reason} (nothing was deleted)'
        )
    return ''


def _discover_chat_models(app: Flask, force: bool = False, backend: str = '') -> list:
    """Models the chat backend offers (discovered, with fallback).

    Never hardcodes a version. Claude serves the stable CLI aliases
    (opus/sonnet/haiku) — which always resolve to the latest — with labels
    enriched by the live Anthropic models API when a credential is configured;
    Codex reads the codex CLI's own model cache. Any failure falls back to a
    sane static set so the picker always renders. ``force`` bypasses the
    discovery TTL cache so a refresh picks up a just-installed CLI's labels
    without waiting out the cache (or restarting kato).
    """
    from agent_backend_core_lib.agent_backend_core_lib.client.model_catalog_factory import (
        discover_models,
        platform_for_binary,
    )
    defaults = _chat_runner_defaults(app, backend)
    binary = str(getattr(defaults, 'binary', '') or 'claude') if defaults else 'claude'
    # WHICH backend answers is the factory lib's question, not this route's:
    # a ``'codex' in binary`` test here is a backend switch in the UI layer,
    # and it silently sends every unknown backend down the Claude path. A
    # named backend (the agent tab on show) answers for itself.
    models = discover_models(platform_for_binary(backend or binary), force=force)
    return _apply_configured_default(app, models, backend)


def _configured_chat_model(app: Flask, backend: str = '') -> str:
    """The model the chat runner falls back to when a task has no override.

    Empty string means the CLI picks its own default, which discovery flags.
    """
    defaults = _chat_runner_defaults(app, backend)
    return str(getattr(defaults, 'model', '') or '').strip() if defaults else ''


def _apply_configured_default(app: Flask, models: list, backend: str = '') -> list:
    """Re-point the ``default`` flag onto the model the runner actually falls back to.

    The composer shows the default-flagged model (instead of an ambiguous
    "Default" entry) when a task has no per-task override, so that flag must
    name the model spawn would really use: ``runner._defaults.model`` if
    configured, otherwise the CLI's own default (whatever discovery already
    flagged). A configured value that matches NO offered id is surfaced as
    its own flagged entry — spawn passes it verbatim, so leaving the
    discovery flag (e.g. sonnet) in place would make the picker claim a
    model that will not run (the no-ambiguous-picker rule).
    """
    configured = _configured_chat_model(app, backend)
    if not configured:
        return models
    target = _match_model_alias(configured, [m.get('id') for m in models])
    adjusted = []
    for model in models:
        model = dict(model)
        model.pop('default', None)
        if target and model.get('id') == target:
            model['default'] = True
        adjusted.append(model)
    if not target:
        adjusted.append({
            'id': configured,
            'label': f'{configured} (configured)',
            'default': True,
        })
    return adjusted


def _match_model_alias(configured: str, ids: list) -> str:
    """Map a configured model value to one of the offered option ids, or ''.

    Matches exactly first (``opus`` → ``opus``; a codex slug → itself), then by
    Claude family so a full id like ``claude-opus-4-8`` still resolves to the
    ``opus`` alias the picker offers. Family-level matching is truthful for
    EVERY family — including fable — because the picker now offers the stable
    CLI alias, which resolves to the latest of that family, rather than a
    pinned full id that could name a different concrete model than the one
    spawn would run.
    """
    candidate = (configured or '').strip().lower()
    if candidate in ids:
        return candidate
    for family in ('fable', 'opus', 'sonnet', 'haiku'):
        if family in ids and (candidate == family or candidate.startswith(f'claude-{family}')):
            return family
    return ''


def _discover_openrouter_models(app: Flask) -> list:
    """OpenRouter models for the settings autocomplete (discovered, with fallback).

    Mirrors ``_discover_chat_models``: returns ``[{id, label}]`` from the live
    public catalogue (cached), and an empty list on any failure so the settings
    page always renders.
    """
    try:
        from kato_core_lib.helpers.openrouter_model_discovery import (
            discover_openrouter_models,
        )
        return discover_openrouter_models()
    except Exception:
        app.logger.exception('openrouter model discovery failed')
        return []


def _register_post_message_route(app: Flask) -> None:
    def _log_message_routing(app, manager, task_id, payload):
        """Record the tab the caller named and the backend that will run it."""
        try:
            asked = _requested_chat_backend(payload) or '(none)'
            resolver = getattr(manager, 'backend_for', None)
            resolved = (
                str(resolver(task_id) or '') if callable(resolver) else '(unrouted)'
            )
            app.logger.info(
                'task %s: chat message from the %s tab → running on %s',
                task_id, asked, resolved or '(default)',
            )
        except Exception:
            # Instrumentation must never be able to fail a message send.
            app.logger.exception('could not log message routing for %s', task_id)

    def _align_backend_with_caller(app, manager, task_id, payload):
        """Make the record agree with the tab the message was typed into.

        A no-op when the caller names no backend (an older UI, or any
        non-chat caller) or when it already matches. Never raises: a chat
        message must not fail because the record could not be re-pointed.
        """
        wanted = _requested_chat_backend(payload)
        if not wanted:
            return
        resolver = getattr(manager, 'backend_for', None)
        if not callable(resolver):
            return
        try:
            if str(resolver(task_id) or '').strip().lower() == wanted:
                return
            available = getattr(manager, 'available_backends', None)
            wired = list(available()) if callable(available) else []
            if wired and wanted not in wired:
                return
            record = manager.get_record(task_id)
            if record is None:
                return
            from agent_core_lib.agent_core_lib.session.backend_chats import (
                switch_backend,
            )
            switch_backend(record, wanted)
            saver = getattr(manager, 'save_record', None)
            if callable(saver):
                saver(record)
            app.logger.info(
                'task %s: message sent from the %s tab; record re-pointed',
                task_id, wanted,
            )
        except Exception:
            app.logger.exception(
                'could not align the backend with the caller for task %s', task_id,
            )

    @app.post('/api/sessions/<task_id>/messages')
    def post_message(task_id: str):
        dependencies = getattr(app.config.get('AGENT_SERVICE'), 'task_dependencies', None)
        if dependencies:
            reason = dependencies.reason(owning_task(task_id))
            if isinstance(reason, str) and reason:
                return jsonify(error=reason), 409
        payload = request.get_json(silent=True) or {}
        text = text_from_mapping(payload, 'text')
        images = payload.get('images') or []
        if not isinstance(images, list):
            images = []
        if not text and not images:
            return jsonify({'error': 'text or images is required'}), 400
        resume_comment_queue = _agent_method(app.config.get('AGENT_SERVICE'), 'comment_runs.resume_queue')
        if callable(resume_comment_queue):
            resume_comment_queue(task_id)
        _capture_prompt_lesson_candidate(app, owning_task(task_id), text)
        manager = app.config['SESSION_MANAGER']
        # The TAB the operator typed into is authoritative. The backend used
        # to be re-derived from the record alone, so a UI whose session poll
        # had not caught up could send from the Claude tab into a record that
        # said Codex — and kato launched the wrong CLI (reported on Windows
        # as "failed to launch codex: [WinError 2]" from the CLAUDE tab).
        if not is_side_chat(task_id):
            _align_backend_with_caller(app, manager, task_id, payload)
        # WHICH agent this message will actually run on, every time. Routing
        # is decided across the browser, the record and the router, and when
        # an operator reports "it went to the wrong agent" there was no way
        # to tell where the disagreement was — only guesses. One line in the
        # activity log settles it.
        _log_message_routing(app, manager, task_id, payload)
        # The CLI bakes ``--model`` and ``--effort`` at spawn, so a
        # changed model / effort only takes hold on a fresh subprocess.
        # If the operator switched to a new explicit value and the live
        # session is idle, respawn it (via ``--resume``, conversation
        # preserved) at the new value instead of forwarding the message
        # into a subprocess that's still on the OLD value. The model
        # check is critical: without it, an operator who changes the
        # picker after a session was spawned with a model they can't
        # access (or that's broken) hits an immediate error on every
        # message until kato restarts.
        if (
            _model_change_needs_respawn(app, manager, task_id, images)
            or _effort_change_needs_respawn(app, manager, task_id, images)
            or _plan_mode_change_needs_respawn(app, manager, task_id, images)
            or _tool_floor_change_needs_respawn(app, manager, task_id, images)
        ):
            try:
                manager.terminate_session(task_id, remove_record=False)
            except Exception:
                app.logger.exception(
                    'failed to terminate session for model/effort/plan respawn (task %s)',
                    task_id,
                )
            return _spawn_or_reject_chat_session(app, task_id, text)
        delivered = _deliver_to_live_session(manager, task_id, text, images)
        if delivered is not None:
            return delivered
        # Respawn paths don't currently carry images — kato spawns
        # via ``--resume`` with the text as the first prompt, and
        # the session manager builds its own initial-prompt envelope.
        # Surfacing images here would require reshaping the runner's
        # ``resume_session_for_chat`` API. Defer until the operator
        # actually hits the idle-respawn-with-images case.
        return _spawn_or_reject_chat_session(app, task_id, text)


def _release_task_lesson_candidates(
    app: Flask, task_id: str, *, validated: bool,
) -> None:
    """Best-effort: settle a deleted task's staged lesson candidates."""
    service = app.config.get('AGENT_SERVICE')
    release = _agent_method(service, 'lessons.release_task_candidates')
    if not callable(release):
        return
    try:
        release(task_id, validated=validated)
    except Exception:
        app.logger.exception(
            'failed to release lesson candidates for deleted task %s',
            task_id,
        )


def _capture_prompt_lesson_candidate(app: Flask, task_id: str, text: str) -> None:
    """Best-effort early lesson candidate capture for chat prompts."""
    service = app.config.get('AGENT_SERVICE')
    capture = _agent_method(service, 'lessons.capture_prompt_lesson_candidate')
    if not callable(capture):
        return
    try:
        capture(task_id, text)
    except Exception:
        app.logger.exception(
            'failed to capture prompt lesson candidate for task %s',
            task_id,
        )


def _register_stop_session_route(app: Flask) -> None:
    @app.post('/api/sessions/<task_id>/stop')
    def stop_session(task_id: str):
        # The chat's Stop ends the review loop too (``stop_task_agent``): the
        # operator pressed Stop, so nothing kato started on this task keeps going.
        try:
            stopped = stop_task_agent(
                app, task_id, reason='the chat was stopped', source='webserver_stop_route',
            )
        except Exception as exc:
            return jsonify({'error': str(exc)}), 500
        if stopped == NO_AGENT:
            return jsonify({'error': 'session not found'}), 404
        return jsonify({'status': 'stopped'})


def _resolve_permission_decision(
    app: Flask,
    session,
    task_id: str,
    request_id: str,
    allow: bool,
    rationale: str,
    *,
    hook_tool_name: str = '',
) -> dict:
    """Core permission-resolution logic: re-derive the tool SERVER-SIDE
    (never trust a caller's claimed command), classify it via Action
    Guard, run the operator's ``pre_tool_use`` hook, deliver the
    decision, then audit + ``post_tool_use``.

    Shared by the operator-facing ``POST /permission`` route AND the
    server-side auto-resolve path for a remembered decision
    (``_maybe_auto_resolve_pending``) — routing both through the same
    function guarantees a remembered "allow" gets IDENTICAL enforcement
    to a human clicking Allow, never a shortcut around either check.

    Returns ``{'status': 'delivered', 'allow': ...}`` on success, or
    ``{'error': ...}`` if delivering the decision to the session failed.
    """
    # The operator's ORIGINAL intent, before a hard-block override flips it
    # below. Used to word the feed bubble correctly: "you approved, but this
    # is a hard floor" reads very differently from "you denied this".
    operator_approved = allow
    tool_name, tool_input = _pending_tool(session, request_id)
    guard_command = str(tool_input.get('command') or '')
    verdict = _classify_action_for(session, tool_name, tool_input)
    guard_blocked = (
        verdict is not None
        and _action_guard_enum_value(verdict.decision) == 'block'
    )
    if allow and guard_blocked:
        allow = False
        rationale = verdict.reason or rationale or 'blocked by Action Guard'
    elif allow:
        blocked, hook_rationale = _run_pre_tool_use_hook(app, task_id, {
            'request_id': request_id, 'tool': hook_tool_name, 'allow': allow,
        })
        if blocked:
            allow = False
            rationale = hook_rationale or rationale or 'blocked by pre_tool_use hook'
    try:
        session.send_permission_response(
            request_id=request_id,
            allow=allow,
            rationale=rationale,
        )
    except Exception as exc:
        return {'error': str(exc)}
    # A hard BLOCK becomes a loud bubble in the feed; every risky decision
    # (block / approved-ask / denied-ask) is recorded to the audit log.
    if guard_blocked:
        _publish_action_guard_block(
            session, verdict, operator_approved=operator_approved,
        )
    _audit_action_guard(app, task_id, request_id, verdict, guard_command, allow)
    # ``post_tool_use`` sees the final, post-hook decision so the
    # audit log reflects what actually got delivered to Claude.
    fire_webserver_hook(app, 'post_tool_use', {
        'task_id': task_id,
        'request_id': request_id,
        'allow': bool(allow),
        'rationale': rationale,
        'tool': hook_tool_name,
        'action_guard_category': (
            _action_guard_enum_value(verdict.category) if verdict else ''
        ),
    })
    return {'status': 'delivered', 'allow': allow}


def _remember_decision_for_pending(session, request_id: str, allow: bool) -> None:
    """Persist an "Allow always" / "Deny always" choice server-side.

    Never remembers an ``AskUserQuestion``-shaped ask — each question is
    a distinct clarification, never a repeat of a previously-approved
    action (mirrors the removed client-side carve-out).
    """
    from kato_core_lib.helpers.tool_decision_store import remember_command_decision
    from kato_core_lib.helpers.tool_decision_utils import (
        decision_programs_for,
        is_answerable_question,
    )
    tool_name, tool_input = _pending_tool(session, request_id)
    if not tool_name or is_answerable_question(tool_input):
        return
    # One entry PER PROGRAM. The whole-chain key made every new mix of
    # already-approved programs a fresh decision, so the store grew
    # combinatorially and never converged.
    remember_command_decision(
        tool_name, decision_programs_for(tool_name, tool_input), allow,
    )


def _positive_float(value) -> float:
    """``value`` as a positive float, else 0.0 — never raises on junk input."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if number > 0 else 0.0


def _timed_grant_may_cover_outside(tool_name: str, tool_input) -> bool:
    """May an out-of-workspace ask be auto-resolved by a LIVE timed grant?

    Only when the operator has opted in
    (``KATO_TIMED_GRANT_OUTSIDE_WORKSPACE``), only for a request that is
    timed-grant eligible to begin with (docker/podman, the network tools),
    and only while a grant is actually live.

    Returning True here does NOT approve anything: it lets the caller fall
    through to its remaining carve-outs — plan mode, ``ExitPlanMode``,
    high-risk Action Guard categories — every one of which still applies.
    And because the caller reaches the timed-grant branch only when NO
    remembered decision exists, an "Allow always" can still never
    auto-resolve out of workspace.
    """
    from kato_core_lib.helpers.timed_tool_grant_store import (
        timed_grant_active,
        timed_grant_allowed_outside_workspace,
    )
    from kato_core_lib.helpers.tool_decision_utils import decision_programs_for
    if not timed_grant_allowed_outside_workspace():
        return False
    # ``timed_grant_active`` is the whole gate. Eligibility does not need
    # re-checking here: ``grant_for`` refuses to record anything ineligible,
    # so an ineligible program can never have a live grant to be active. An
    # explicit ``timed_grant_eligible`` call read as defence-in-depth but was
    # unreachable — no mutation of it could fail a test, which on a security
    # path means an untested branch rather than a second line of defence.
    return timed_grant_active(tool_name, decision_programs_for(tool_name, tool_input))


def _grant_timed_for_pending(session, request_id: str, minutes: float) -> int:
    """Record a time-boxed "allow" for this request's programs.

    Same key as a remembered decision (tool + program), but held in memory
    with an expiry — see ``timed_tool_grant_store``. Returns the number of
    grants recorded so the caller can tell an eligible request from one that
    was silently ignored.
    """
    from kato_core_lib.helpers.timed_tool_grant_store import (
        grant_for, timed_grant_eligible,
    )
    from kato_core_lib.helpers.tool_decision_utils import (
        decision_programs_for,
        is_answerable_question,
    )
    tool_name, tool_input = _pending_tool(session, request_id)
    if not tool_name or is_answerable_question(tool_input):
        return 0
    programs = decision_programs_for(tool_name, tool_input)
    if not timed_grant_eligible(tool_name, programs):
        return 0
    return grant_for(tool_name, programs, minutes)


def _register_post_permission_route(app: Flask) -> None:
    @app.post('/api/sessions/<task_id>/permission')
    def post_permission(task_id: str):
        session, error = _resolve_writable_session(
            app.config['SESSION_MANAGER'], task_id,
        )
        if error is not None:
            return error
        payload = request.get_json(silent=True) or {}
        request_id = text_from_mapping(payload, 'request_id')
        if not request_id:
            return jsonify({'error': 'request_id is required'}), 400
        allow = bool(payload.get('allow', False))
        rationale = str(payload.get('rationale', '') or '')
        if bool(payload.get('remember', False)):
            _remember_decision_for_pending(session, request_id, allow)
        # A time-boxed allow. Only meaningful ON an approval — a deny that
        # silently lapses would re-run the thing the operator refused.
        grant_minutes = _positive_float(payload.get('grant_minutes'))
        if allow and grant_minutes:
            _grant_timed_for_pending(session, request_id, grant_minutes)
        result = _resolve_permission_decision(
            app, session, task_id, request_id, allow, rationale,
            hook_tool_name=str(payload.get('tool', '') or ''),
        )
        if 'error' in result:
            return jsonify(result), 500
        return jsonify(result)


def _register_action_guard_audit_route(app: Flask) -> None:
    @app.get('/api/action-guard/audit')
    def get_action_guard_audit():
        """Recent Action Guard decisions (newest first) + chain-verify status.

        Read-only history for the Action Guard settings tab. Best-effort: if
        the audit package is unavailable, return an empty (valid) feed rather
        than error. ``ok=false`` + ``first_bad_index`` flags a tampered log.
        """
        try:
            from kato_core_lib.helpers.action_guard_audit import (
                read_action_guard_audit,
                verify_action_guard_audit,
            )
        except Exception:
            return jsonify({'entries': [], 'ok': True, 'first_bad_index': -1})
        try:
            limit = int(request.args.get('limit', 200))
        except (TypeError, ValueError):
            limit = 200
        limit = max(1, min(limit, 1000))
        entries = list(reversed(read_action_guard_audit(limit=limit)))
        ok, first_bad = verify_action_guard_audit()
        return jsonify({
            'entries': entries,
            'ok': bool(ok),
            'first_bad_index': int(first_bad),
        })


def _context_usage_from_record(record, app: Flask | None = None) -> dict:
    """Last persisted context reading for a task (zeros when there is none).

    The live figure lives on the SUBPROCESS, so a sleeping session — or any
    session after a host restart — had nothing to report and the composer's
    indicator disappeared entirely. The record keeps the last value a live
    turn produced so the reading outlives the process that measured it.
    """
    empty = {'used_tokens': 0, 'limit_tokens': 0, 'model': '', 'baseline_tokens': 0}
    if record is None:
        return empty
    try:
        used = int(getattr(record, 'context_used_tokens', 0) or 0)
        model = str(getattr(record, 'context_model', '') or '')
        baseline = int(getattr(record, 'context_baseline_tokens', 0) or 0)
    except (TypeError, ValueError):
        return empty
    if used <= 0 or not model:
        return empty
    # A chat with a reading but no floor: recover it from the transcript and
    # keep it. Doing this ONLY on the live-session path (where the reading is
    # persisted) left a SLEEPING chat blank forever — and a sleeping chat is
    # exactly the one nobody is watching, which is who this indicator is for.
    if baseline <= 0 and app is not None:
        baseline = _ensure_recovered_baseline(app, record)
    return {
        'used_tokens': used,
        'limit_tokens': widen_window_to_observed(
            context_window_tokens(model), used,
        ),
        'model': model,
        # What this chat cost on its first measured turn. The UI divides
        # ``used`` by it to say how much more this session costs than
        # starting a fresh one — the signal the "% left" meter can't give:
        # a session at 490k of a 1M window looks half empty while charging
        # 490k on every single turn.
        'baseline_tokens': baseline,
    }


def _session_context_usage(app: Flask, session, record=None) -> dict:
    """Context-window usage for the composer indicator.

    Always the same shape so the UI has one branch, not three:
    ``{used_tokens, limit_tokens, model, baseline_tokens}``. Falls back to the last PERSISTED
    reading when there is no live subprocess, so the indicator survives a
    sleeping session instead of blinking out between turns. Zeros only when
    nothing has ever been measured, which the UI renders as "unknown" —
    never as 0% used, which would read as "plenty of room".
    """
    if session is None:
        return _context_usage_from_record(record, app)
    reader = getattr(session, 'context_usage', None)
    if not callable(reader):
        return _context_usage_from_record(record, app)
    try:
        usage = reader()
    except Exception:
        app.logger.exception('failed to read session context usage')
        return _context_usage_from_record(record, app)
    if not isinstance(usage, dict):
        return _context_usage_from_record(record, app)
    # A live session that has not seen an assistant turn YET (just spawned,
    # or resumed after a restart) reports zeros — fall back rather than blank
    # the indicator, then persist any real reading so it outlives this
    # subprocess.
    if int(usage.get('used_tokens', 0) or 0) <= 0:
        return _context_usage_from_record(record, app)
    _persist_context_usage(app, record, usage)
    # The baseline lives on the record (the session object only knows the
    # current turn), so stamp it onto the live reading the UI receives.
    usage = dict(usage)
    usage['baseline_tokens'] = int(
        getattr(record, 'context_baseline_tokens', 0) or 0,
    )
    return usage


# What a FRESH chat can plausibly cost on its first turn: system prompt +
# project instructions + whatever docs are injected. Comfortably above any
# real floor (those run to tens of thousands of tokens) and far below a
# conversation already in progress. A genuinely huge first turn simply gets
# no cost reading, which is the safe direction.
_MAX_PLAUSIBLE_BASELINE_TOKENS = 150_000


def _ensure_recovered_baseline(app: Flask, record) -> int:
    """Recover a missing floor from the transcript and persist it (or 0)."""
    recovered = _recovered_chat_floor(app, record)
    if recovered <= 0:
        return 0
    try:
        record.context_baseline_tokens = recovered
        manager = app.config.get('SESSION_MANAGER')
        saver = getattr(manager, 'save_record', None) or getattr(
            manager, 'update_record', None,
        )
        if callable(saver):
            saver(record)
    except Exception:
        # Not persisting just means we recover it again next time.
        app.logger.exception('failed to persist a recovered chat floor')
    return recovered


def _recovered_chat_floor(app: Flask, record) -> int:
    """First-turn context size for an in-progress chat, from its transcript."""
    try:
        from claude_core_lib.claude_core_lib.helpers.chat_floor import (
            chat_floor_tokens,
        )
        return chat_floor_tokens(
            str(getattr(record, 'agent_session_id', '') or ''),
            str(getattr(record, 'cwd', '') or ''),
        )
    except Exception:
        # Best-effort by design: the indicator hides itself when the floor
        # is unknown, which is the safe direction.
        app.logger.exception('failed to recover the chat floor from a transcript')
        return 0


def _persist_context_usage(app: Flask, record, usage: dict) -> None:
    """Mirror a live reading onto the record so it survives the subprocess."""
    if record is None:
        return
    used = int(usage.get('used_tokens', 0) or 0)
    model = str(usage.get('model', '') or '')
    if used <= 0 or not model:
        return
    # The FIRST reading of a chat is its floor: system prompt + project
    # instructions + injected docs, i.e. what a fresh chat would cost. Set
    # once per chat (start_new_chat clears it), never raised afterwards —
    # a later, larger reading is the growth we exist to report.
    #
    # …but ONLY if that first reading could actually BE a floor. A chat that
    # was already 490k tokens deep when this feature arrived would otherwise
    # adopt 490k as its baseline and report itself at 1.0x — a green light on
    # the single most expensive chat on the machine. Above the ceiling we
    # record nothing, the multiple stays unknown, and the indicator shows no
    # dot at all: "we cannot tell" is an honest answer, "safe" is not.
    baseline = int(getattr(record, 'context_baseline_tokens', 0) or 0)
    if baseline > 0:
        new_baseline = min(baseline, used)
    elif used <= _MAX_PLAUSIBLE_BASELINE_TOKENS:
        new_baseline = used
    else:
        # A chat already in progress. Its floor is not this reading — it is
        # the first turn of its own transcript, which the CLI has been
        # writing all along. Recovering it is what lets an EXISTING chat get
        # a cost reading instead of sitting blank until the operator starts a
        # new one. Still 0 when the transcript can't be found or read, and 0
        # means "show nothing", never "safe".
        new_baseline = _recovered_chat_floor(app, record)
    if (
        int(getattr(record, 'context_used_tokens', 0) or 0) == used
        and str(getattr(record, 'context_model', '') or '') == model
        and baseline == new_baseline
    ):
        return  # unchanged — don't rewrite the record on every poll
    try:
        record.context_used_tokens = used
        record.context_model = model
        record.context_baseline_tokens = new_baseline
        manager = app.config.get('SESSION_MANAGER')
        saver = getattr(manager, 'save_record', None) or getattr(
            manager, 'update_record', None,
        )
        if callable(saver):
            saver(record)
    except Exception:
        # Best-effort: a stale persisted reading is far better than losing
        # the live one, and this must never break the session payload.
        app.logger.exception('failed to persist context usage')


def _connection_problems(app: Flask) -> list[dict]:
    service = app.config.get('AGENT_SERVICE')
    health = getattr(service, 'connection_health', None)
    if health is None or not callable(getattr(health, 'problems', None)):
        return []
    try:
        return list(health.problems())
    except Exception:  # noqa: BLE001 - the status payload must always answer
        app.logger.exception('could not read the connection problems')
        return []


def _register_agent_version_route(app: Flask) -> None:
    @app.get('/api/agent-version')
    def get_agent_version():
        """Configured agent CLI version + capability flags (cached).

        Powers the "agent CLI out of date" banner and hides features the
        installed CLI can't run (e.g. the ultracode/workflow toggle). Probed
        once and cached; ``?refresh=1`` re-probes in place so the banner +
        upgrade button reflect a host-side CLI change (or a settings change)
        WITHOUT a kato restart — the UI's refresh control passes it.
        """
        # Per-backend: every task shows a tab per agent, so "is my CLI out of
        # date" is a question about the agent the operator is LOOKING at. A
        # single cached answer for the configured backend could never surface
        # a stale Codex CLI on a Claude-configured host.
        wanted = _requested_backend()
        cache_key = f'AGENT_VERSION_INFO::{wanted}' if wanted else 'AGENT_VERSION_INFO'
        # No ``?refresh``: re-probing runs ``<binary> --version`` and calls the
        # npm registry, so it is POST /api/refresh now. This stays a read.
        cached = app.config.get(cache_key)
        if cached is None:
            try:
                from kato_core_lib.helpers.agent_version_utils import (
                    agent_version_info,
                )
                cached = agent_version_info(backend=wanted)
            except Exception:
                app.logger.exception('agent version probe failed')
                cached = {
                    'backend': 'unknown', 'binary': '', 'found': True,
                    'version': None, 'version_raw': '', 'recommended_min': '',
                    'up_to_date': True, 'latest_version': None,
                    'update_available': False, 'supports_workflows': False,
                    'detail': '',
                }
            app.config[cache_key] = cached
        return jsonify(cached)


def _register_agent_version_upgrade_route(app: Flask) -> None:
    @app.post('/api/agent-version/upgrade')
    def post_agent_version_upgrade():
        """START the gated, FIXED CLI upgrade in the background.

        Returns immediately with the first progress snapshot; the UI polls the
        GET below for the bar and the live log. Running it inline used to hold
        the request open for the whole install, so a reload or a proxy timeout
        lost a command that was still modifying the host.

        The operator's per-use approval happens in the UI (confirm); the
        server-side gate (opt-in setting + supported backend + non-docker) is
        enforced in ``upgrade_plan``. Failures are reported in the body (not an
        HTTP error) so the UI can show the message.
        """
        try:
            from kato_core_lib.helpers import agent_cli_upgrade_job
        except Exception:
            app.logger.exception('agent upgrade helper unavailable')
            return jsonify({'ok': False, 'state': 'error',
                            'message': 'upgrade helper unavailable'})
        # Upgrade the CLI the operator is LOOKING at, not the configured
        # one — the request names it, the same way the banner did.
        payload = request.get_json(silent=True) or {}
        wanted = str(payload.get('backend', '') or '').strip().lower()
        app.config.pop('AGENT_VERSION_INFO', None)
        app.config.pop(f'AGENT_VERSION_INFO::{wanted}', None)
        return jsonify(agent_cli_upgrade_job.start(backend=wanted))

    @app.get('/api/agent-version/upgrade')
    def get_agent_version_upgrade():
        """Progress snapshot for the in-flight (or last) upgrade.

        ``{state, percent, step, command, lines, ok, message, version_before,
        version_after}``. Poll-friendly and reload-safe: the job lives on the
        server, so closing the modal never orphans it.
        """
        try:
            from kato_core_lib.helpers import agent_cli_upgrade_job
        except Exception:
            app.logger.exception('agent upgrade helper unavailable')
            return jsonify({'ok': False, 'state': 'error',
                            'message': 'upgrade helper unavailable'})
        snapshot = agent_cli_upgrade_job.status()
        if snapshot.get('state') in ('done', 'error'):
            # The binary may have just changed under us — force the next
            # version GET to re-probe instead of serving the pre-upgrade cache.
            app.config.pop('AGENT_VERSION_INFO', None)
        return jsonify(snapshot)


# Action Guard categories whose remembered "allow always" must never
# be auto-resolved server-side without asking a human ONE more time —
# mirrors the (removed) client-side ``isHighRiskActionGuard`` carve-out
# in permissionEnvelope.js. A signature remembered as safe in one
# context (e.g. a bare ``mvn``) must not silently ride through when
# Action Guard now flags the SAME program name as touching credentials,
# exfiltrating data, remote-executing, or escaping the sandbox.
#: Label for the pseudo-repo holding the TASK FOLDER's own files. Not a
#: repository id — kept out of ``repository_ids`` so nothing tries to run
#: git, resolve a diff base, or open a pull request against it.
TASK_FOLDER_TREE_ID = 'task files'

_HIGH_RISK_ACTION_GUARD_CATEGORIES = frozenset({
    'credential_read', 'network_exfil', 'remote_exec', 'sandbox_escape',
})
# Tools whose approval can NEVER be remembered or auto-resolved, because
# approving them changes the agent's PERMISSIONS rather than performing a
# single action. ``ExitPlanMode`` is the whole of plan mode's enforcement:
# plan mode passes only ``--permission-mode plan`` with no tool denial, so
# the exit prompt is the gate. Remembering it disarms the lock globally and
# permanently. Kept as a set so the next such tool has an obvious home.
_NEVER_AUTO_RESOLVED_TOOLS = frozenset({'ExitPlanMode'})

# The mutating tools, derived from the read-only split Explain already uses
# rather than re-listed here — a second copy would drift, and the copy that
# drifted would be the one deciding whether plan mode holds.
_MUTATING_TOOLS = frozenset(
    name.strip() for name in READ_ONLY_DISALLOWED_TOOLS.split(',') if name.strip()
)


def _task_is_plan_locked(app: Flask, task_id: str) -> bool:
    """Whether the operator has this task locked to Plan."""
    try:
        return _task_mode_of(app, task_id) == PLAN_PERMISSION_MODE
    except Exception:
        # Fail CLOSED is wrong here and fail-open is wrong too, so prefer the
        # answer that cannot silently weaken the lock: an unreadable override
        # map is treated as "not locked" only because every caller of this
        # already re-checks the real mode at spawn. It never grants a write.
        return False


def _edits_without_asking(app: Flask, session, task_id: str) -> bool:
    """Whether the task is on "Edit automatically".

    The running session's mode alone is not enough: a mode pick takes effect at
    the next spawn, and picking Manual must hold from that moment.
    """
    return (
        str(getattr(session, 'permission_mode', '') or '') == EDIT_AUTOMATICALLY_MODE
        and _task_mode_of(app, task_id) in ('', EDIT_AUTOMATICALLY_MODE)
    )


def _is_task_folder_edit(
    app: Flask, session, task_id: str, tool_name: str, tool_input: dict, verdict,
) -> bool:
    """Whether "Edit automatically" covers this ask with no click.

    Every write reaches the permission path, inside the task folder too (see
    ``write_scope_settings``), so the mode's promise is kept here. A guard that
    could not give a verdict is not a clean verdict.
    """
    if verdict is None or _action_guard_enum_value(verdict.category) != 'none':
        return False
    return _edits_without_asking(app, session, task_id) and is_plain_write(
        tool_name, tool_input,
        cwd=str(getattr(session, 'cwd', '') or ''),
        additional_dirs=_session_additional_dirs(session),
        allowed_paths=tuple(getattr(session, 'sandbox_allowed_paths', ()) or ()),
        reserved_prefixes=(KATO_TASK_FILE_PREFIX,),
    )


def _maybe_auto_resolve_pending(
    app: Flask, session, task_id: str, request_id: str, outside_sandbox: bool,
) -> bool:
    """Resolve a still-pending request from a remembered backend
    decision BEFORE it is ever surfaced to the browser. Returns True
    when resolved — callers must skip showing/yielding this request.

    This is the server-side replacement for the (removed) client-side
    "recall and auto-submit" logic: the CHOICE of whether a pending ask
    needs a human is now made here, not in the browser — the client
    only ever sees requests the backend has already decided need one.
    Preserves the same safety carve-outs the client used to apply:
    never for an ``AskUserQuestion``-shaped ask, an out-of-sandbox
    write, or a high-risk Action Guard category.
    """
    if not request_id:
        return False
    from kato_core_lib.helpers.timed_tool_grant_store import timed_grant_active
    from kato_core_lib.helpers.tool_decision_store import recall_command_decision
    from kato_core_lib.helpers.tool_decision_utils import (
        decision_programs_for,
        is_answerable_question,
    )
    tool_name, tool_input = _pending_tool(session, request_id)
    if not tool_name or is_answerable_question(tool_input):
        return False
    skill_path = shared_skill_edit_path(tool_name, tool_input, getattr(session, 'lessons_path', ''))
    if outside_sandbox and not skill_path and not _timed_grant_may_cover_outside(tool_name, tool_input):
        return False
    # Leaving plan mode is the operator's decision, every time. A remembered
    # decision here is stored under the bare tool key (no command signature
    # for a non-Bash tool), so it is GLOBAL across tasks and survives
    # restarts: one "Allow always" would silently take every future plan
    # session — including the autonomous wait-planning hold — out of plan
    # mode with no human in the loop and no popup to notice. A safety lock
    # that can be permanently disarmed by one click on an unrelated task is
    # not a lock.
    if tool_name in _NEVER_AUTO_RESOLVED_TOOLS:
        return False
    # Plan mode must not be edited around.
    #
    # Plan mode passes only ``--permission-mode plan`` — it denies no tools
    # — so the permission prompt IS the enforcement. A remembered decision
    # for a non-Bash tool is stored under the bare tool name, which makes it
    # global across tasks and durable across restarts: one earlier "Allow
    # always" on ``Edit`` therefore auto-approved edits inside a plan-locked
    # session, with no prompt and nothing on screen to explain it. Reported
    # as "he is starting to change in plan mode", and again as "remember
    # that claude/codex/agent will not start writing code in plan mode".
    #
    # Read-only tools still auto-resolve: planning needs to read widely, and
    # making the operator approve every Grep is how a safety prompt becomes
    # something people click through without looking.
    if tool_name in _MUTATING_TOOLS and _task_is_plan_locked(app, task_id):
        return False
    verdict = _classify_action_for(session, tool_name, tool_input)
    if skill_path and (
        _requested_restriction(_task_mode_of(app, task_id))
        or _live_restriction(session)
        or verdict is None
        or _action_guard_enum_value(verdict.category) != 'none'
    ):
        return False
    if (
        verdict is not None
        and _action_guard_enum_value(verdict.category) in _HIGH_RISK_ACTION_GUARD_CATEGORIES
    ):
        return False
    programs = decision_programs_for(tool_name, tool_input)
    remembered = recall_command_decision(tool_name, programs)
    if remembered is None:
        # No standing decision — but the operator may have granted a WINDOW
        # ("Allow for 10 min"). Checked last, and only after every carve-out
        # above, so a timed grant can never approve something a remembered
        # one would have been refused: it is the same permission with an
        # expiry, not a wider one.
        if timed_grant_active(tool_name, programs):
            rationale = 'auto-resolved: time-boxed approval'
        elif skill_path:
            rationale = 'auto-resolved: shared skill edit'
        elif _is_task_folder_edit(app, session, task_id, tool_name, tool_input, verdict):
            rationale = 'auto-resolved: edit inside the task folder'
        else:
            return False
        _resolve_permission_decision(
            app, session, task_id, request_id, True, rationale,
            hook_tool_name=tool_name,
        )
        return True
    _resolve_permission_decision(
        app, session, task_id, request_id, remembered,
        'auto-resolved: remembered decision', hook_tool_name=tool_name,
    )
    return True


def _register_get_pending_permissions_route(app: Flask) -> None:
    @app.get('/api/permissions/pending')
    def get_pending_permissions():
        """Every unanswered permission ask across ALL live sessions that
        still needs a human — the backend auto-resolves anything a
        remembered decision already covers before it ever appears here.

        The per-task SSE stream delivers a ``control_request`` only to the
        browser tab that has that session open, so a permission ask on a
        backgrounded task would otherwise wait until the operator clicked
        into it. The UI polls this so the modal pops no matter which task is
        in focus, each envelope tagged with the ``task_id`` it belongs to (the
        UI titles the modal with it). Best-effort: a session that can't report
        its pending asks is skipped, never fails the whole feed.
        """
        manager = app.config['SESSION_MANAGER']
        pending: list[dict] = []
        records = _session_records(manager) + side_records(manager)
        for record, session in _iter_live_sessions(manager, records):
            # A stopped/dead subprocess can't act on a permission, so never
            # surface its (now-stale) asks — otherwise the operator keeps
            # seeing approval popups for a session they already stopped.
            if getattr(session, 'is_alive', None) is False:
                continue
            probe = getattr(session, 'pending_control_requests', None)
            if not callable(probe):
                continue
            try:
                envelopes = probe() or []
            except Exception:
                # Best-effort by design (per docstring: one session's
                # failure must not fail the whole feed) — but silent,
                # unlike the auto-resolve-check failure a few lines
                # below, which already logs. If EVERY session's probe
                # starts failing (a real bug, not a one-off), this must
                # still be visible somewhere, or "no pending approvals"
                # becomes indistinguishable from "the poll is broken."
                app.logger.exception(
                    'pending_control_requests() failed for task %s',
                    record.task_id,
                )
                continue
            for envelope in envelopes:
                if not isinstance(envelope, dict):
                    continue
                envelope = dict(envelope)
                try:
                    resolved = _maybe_auto_resolve_pending(
                        app, session, record.task_id,
                        str(envelope.get('request_id') or ''),
                        bool(envelope.get('outside_sandbox')),
                    )
                except Exception:
                    resolved = False
                    app.logger.exception(
                        'auto-resolve check failed for a pending permission',
                    )
                if resolved:
                    continue
                _annotate_action_guard(envelope, session)
                envelope['task_id'] = record.task_id
                # Stamp the task summary alongside the id so the
                # cross-task permission modal can render the full
                # "<TASK-ID> — <summary>" title without a second
                # round-trip; the focused-task path gets the same
                # value from its SessionDetail prop.
                envelope['task_summary'] = str(
                    getattr(record, 'task_summary', '') or '',
                )
                # WHICH agent is asking. A task can hold a live chat with
                # each backend at once, so "wants permission" with no name
                # leaves the operator approving a command without knowing who
                # will run it — and the warning banner asserted "CLAUDE is
                # reaching outside the task folder" whoever asked.
                envelope['agent_backend'] = str(
                    getattr(record, 'agent_backend', '') or '',
                )
                pending.append(envelope)
        # Tagged like the diff: polled every 1.5s, and a waiting Write ask
        # carries the whole file it would write. The list is still built (and
        # auto-resolved) on every poll; only re-sending an unchanged one stops.
        return conditional_json_response(
            app, request, TaggedPayload.from_payload({'pending': pending}),
        )


def _register_tool_decisions_routes(app: Flask) -> None:
    """Manage backend-owned remembered permission decisions.

    Drives the Settings → Permissions panel, which used to read/write
    the browser's ``localStorage`` directly — the backend is now the
    only place a remembered decision lives (see ``tool_decision_store``
    module docstring), so the panel reads/mutates it through here.
    """
    @app.get('/api/tool-decisions')
    def get_tool_decisions():
        from kato_core_lib.helpers.tool_decision_store import list_tool_decisions
        return jsonify({'decisions': list_tool_decisions()})

    @app.post('/api/tool-decisions/set')
    def set_tool_decision_route():
        """Change the scope of an existing (or brand new) remembered
        decision — the Settings panel's allow/deny dropdown, which acts
        without a live pending permission to attach to."""
        from kato_core_lib.helpers.tool_decision_store import remember_tool_decision
        payload = request.get_json(silent=True) or {}
        tool_name = text_from_mapping(payload, 'tool_name')
        if not tool_name:
            return jsonify({'error': 'tool_name is required'}), 400
        command_signature = str(payload.get('command_signature', '') or '')
        remember_tool_decision(tool_name, command_signature, bool(payload.get('allow', False)))
        return jsonify({'saved': True})

    @app.post('/api/tool-decisions/forget')
    def forget_tool_decision_route():
        from kato_core_lib.helpers.tool_decision_store import forget_tool_decision
        payload = request.get_json(silent=True) or {}
        tool_name = text_from_mapping(payload, 'tool_name')
        if not tool_name:
            return jsonify({'error': 'tool_name is required'}), 400
        command_signature = str(payload.get('command_signature', '') or '')
        forget_tool_decision(tool_name, command_signature)
        return jsonify({'forgotten': True})

    @app.post('/api/tool-decisions/clear')
    def clear_tool_decisions_route():
        from kato_core_lib.helpers.tool_decision_store import clear_all_tool_decisions
        clear_all_tool_decisions()
        return jsonify({'cleared': True})


def _run_pre_tool_use_hook(app: Flask, task_id: str, payload: dict):
    """Fire ``pre_tool_use`` and translate the result into (blocked, rationale).

    Returns ``(False, '')`` when nothing is configured / no runner
    available, so the default path through the permission route is
    unchanged. ``(True, '<reason>')`` when the operator's hook
    explicitly blocks — the route flips allow→deny and uses the
    rationale (or the hook's stderr) in the response to Claude.
    """
    runner = app.config.get('HOOK_RUNNER')
    if runner is None:
        return False, ''
    try:
        from kato_core_lib.hooks.config import HookPoint
        results = runner.fire(HookPoint('pre_tool_use'), {
            'task_id': task_id,
            'request_id': str(payload.get('request_id', '') or ''),
            'tool': str(payload.get('tool', '') or ''),
            'allow': bool(payload.get('allow', False)),
        })
    except Exception:
        app.logger.exception('pre_tool_use hook fire failed')
        return False, ''
    if not results:
        return False, ''
    if runner.is_blocked(results):
        # Surface the first non-empty stderr/error as the rationale
        # so the operator's reason for blocking shows up in the
        # permission response Claude sees.
        rationale = ''
        for result in results:
            if result.blocked:
                rationale = (result.stderr or result.error or '').strip()
                if rationale:
                    break
        return True, rationale
    return False, ''


# --------------------------------------------------------------------------
# Action Guard (Layer B) — content-aware enforcement in the permission path.
#
# Resolved LIVE per decision (no kato restart) and kept entirely on the
# kato/webserver side so claude_core_lib carries zero action-guard logic.
# Everything below is best-effort and FAILS OPEN: a classifier/import error
# never breaks the permission pipeline — Layer A (the CLI denylist floor)
# and Docker containment remain the structural backstop.
# --------------------------------------------------------------------------
def _action_guard_enum_value(value) -> str:
    return str(getattr(value, 'value', value) or '')


def _session_additional_dirs(session) -> tuple:
    getter = getattr(session, 'allowed_additional_dirs', None)
    if not callable(getter):
        return ()
    try:
        return tuple(getter() or ())
    except Exception:
        return ()


def _pending_tool(session, request_id: str):
    """``(tool_name, tool_input)`` for a pending request, server-side only."""
    getter = getattr(session, 'pending_request_input', None)
    if not callable(getter):
        return '', {}
    try:
        tool_name, tool_input = getter(request_id)
        return tool_name, (tool_input if isinstance(tool_input, dict) else {})
    except Exception:
        return '', {}


def _classify_action_for(session, tool_name: str, tool_input: dict):
    """Run the Action Guard engine for one tool call. Returns a GuardVerdict
    or ``None`` (guard unavailable / disabled / error → fail open)."""
    if not tool_name and not tool_input:
        return None
    try:
        from kato_core_lib.helpers.action_guard_config import (
            resolve_action_guard_policy,
        )
        from agent_core_lib.agent_core_lib.helpers.command_policy import (
            classify_action,
        )
        from agent_core_lib.agent_core_lib.helpers.sandbox_scope import (
            classify_command_sandbox,
            classify_tool_input_sandbox,
        )
        skill_path = shared_skill_edit_path(tool_name, tool_input, getattr(session, 'lessons_path', ''))
        return classify_action(
            tool_name, tool_input,
            cwd=str(getattr(session, 'cwd', '') or ''),
            additional_dirs=_session_additional_dirs(session),
            allowed_paths=(*tuple(getattr(session, 'sandbox_allowed_paths', ()) or ()), skill_path),
            policy=resolve_action_guard_policy(),
            command_sandbox_classifier=classify_command_sandbox,
            tool_input_sandbox_classifier=classify_tool_input_sandbox,
            # The level this session's CLI floor was built at — a session
            # with no such attribute (Codex, an older object) is strict.
            git_access=str(getattr(session, 'git_access', '') or ''),
        )
    except Exception:
        return None


def _annotate_action_guard(raw: dict, session) -> None:
    """Annotate a ``control_request`` raw dict in place with an
    ``action_guard`` block so the permission modal can show the risk. Only
    BLOCK/ASK verdicts annotate; ALLOW/NONE leave the dict untouched."""
    try:
        if not isinstance(raw, dict) or raw.get('type') != CLAUDE_EVENT_CONTROL_REQUEST:
            return
        request = raw.get('request') if isinstance(raw.get('request'), dict) else {}
        tool_name = str(request.get('tool_name') or request.get('tool') or '')
        tool_input = request.get('input') if isinstance(request.get('input'), dict) else {}
        verdict = _classify_action_for(session, tool_name, tool_input)
        if verdict is None:
            return
        decision = _action_guard_enum_value(verdict.decision)
        if decision == 'allow' or _action_guard_enum_value(verdict.category) == 'none':
            return
        raw['action_guard'] = {
            'category': _action_guard_enum_value(verdict.category),
            'decision': decision,
            'reason': verdict.reason,
            'rule_id': verdict.rule_id,
        }
    except Exception:
        pass


def _publish_action_guard_block(session, verdict, operator_approved=False) -> None:
    """Surface a hard BLOCK as a loud system bubble in the session feed.

    ``operator_approved`` distinguishes the two ways a hard block reaches the
    feed so the bubble states what actually happened. When the operator
    clicked *Approve* on a floor category the message must NOT read "the agent
    was refused" as if they weren't involved — they approved; the block is a
    hard safety floor that overrides the approval. Either way it stays a loud
    (red) notice — only the wording changes.
    """
    publisher = getattr(session, 'publish_system_notice', None)
    if not callable(publisher):
        return
    category = _action_guard_enum_value(verdict.category)
    reason = verdict.reason or 'blocked by Action Guard'
    if operator_approved:
        message = (
            f'BLOCKED by Action Guard ({category}): {reason}. You approved this, '
            f'but it is a hard safety floor that can’t be overridden — the '
            f'action was refused and the agent was told why.'
        )
    else:
        message = (
            f'BLOCKED by Action Guard ({category}): {reason}. You denied this — '
            f'the action was refused and the agent was told why.'
        )
    try:
        publisher(
            CLAUDE_SYSTEM_SUBTYPE_ACTION_GUARD_BLOCK,
            message,
            {'action_guard': {
                'category': category,
                'decision': 'block',
                'reason': reason,
                'rule_id': verdict.rule_id,
                'operator_approved': bool(operator_approved),
            }},
        )
    except Exception:
        pass


def _audit_action_guard(app, task_id, request_id, verdict, command, allow) -> None:
    """Record the decision to the hash-chained audit log (best-effort)."""
    if verdict is None or _action_guard_enum_value(verdict.category) == 'none':
        return
    if _action_guard_enum_value(verdict.decision) == 'block':
        decision_label = 'block'
    else:
        decision_label = 'ask_approved' if allow else 'ask_denied'
    try:
        from kato_core_lib.helpers.action_guard_audit import (
            record_action_guard_decision,
        )
        record_action_guard_decision(
            task_id=task_id,
            category=_action_guard_enum_value(verdict.category),
            decision=decision_label,
            command=command,
            rule_id=verdict.rule_id,
            request_id=request_id,
            answered_by=os.environ.get('KATO_OPERATOR_EMAIL', ''),
        )
    except Exception:
        app.logger.exception('action guard audit failed')


def _effort_change_needs_respawn(app: Flask, manager, task_id: str, images) -> bool:
    """True when a live, idle session must respawn to apply a new effort.

    Only fires for an explicit override that differs from the running
    session's effort, with no live turn in flight and no images (the
    respawn path can't carry images, so those deliver at the current
    effort and the change applies on the next plain message).
    """
    if images:
        return False
    requested = str(_get_task_override(app, 'TASK_EFFORT_OVERRIDES', task_id) or '')
    if not requested:
        return False  # Auto / no override — never force a respawn
    session = manager.get_session(task_id) if manager is not None else None
    if session is None or not getattr(session, 'is_alive', False):
        return False  # no live session — the spawn path applies the effort
    if bool(getattr(session, 'is_working', False)):
        return False  # don't interrupt a turn
    return str(getattr(session, 'effort', '') or '') != requested


def _tool_floor_change_needs_respawn(app: Flask, manager, task_id: str, images) -> bool:
    """Respawn when kato's non-overridable tool floor changed under a session.

    ``--disallowedTools`` is baked into the subprocess at spawn time, so a
    session that started before a kato upgrade keeps the OLD floor for its
    whole life. When the floor is LOOSENED — the git denylist being narrowed
    to the commands the orchestrator actually owns, say — every task already
    in progress would go on refusing commands kato now permits, and the
    operator would have no way to tell why except restarting each one by
    hand.

    Compares what the live subprocess was spawned with against what a fresh
    spawn would use, and respawns on the next message if they differ.
    Deliberately symmetric: a TIGHTENED floor must reach a running session
    too, or an upgrade that closes a hole would leave every in-flight
    session still holding it open.

    Mid-turn is left alone (like the model/effort checks): interrupting a
    working agent to change a tool list it has not hit yet loses the turn
    for nothing. It applies on the next message instead.
    """
    session = manager.get_session(task_id) if manager else None
    if session is None or not getattr(session, 'is_alive', False):
        return False
    if getattr(session, 'is_working', False) or images:
        return False
    live = str(getattr(session, 'disallowed_tools', '') or '')
    if not live:
        # Nothing recorded (an older session object) — a respawn on a guess
        # would drop the operator's conversation for no proven reason.
        return False
    try:
        from claude_core_lib.claude_core_lib.cli_client import ClaudeCliClient
        from kato_core_lib.helpers.agent_git_access_utils import agent_git_access
        expected = ClaudeCliClient._merge_disallowed_with_floor(
            _configured_disallowed_tools(app),
            bypass_permissions=_session_is_bypass(session),
            # Strict git switched on or off since this chat spawned: the next
            # spawn uses the new level, so the sets differ and it respawns.
            git_access=agent_git_access(),
        )
    except Exception:
        return False
    return _tool_csv_set(live) != _tool_csv_set(expected)


def _tool_csv_set(value: str) -> frozenset:
    """Order-insensitive comparison — the floor is a SET, not a sequence."""
    return frozenset(
        entry.strip() for entry in str(value or '').split(',') if entry.strip()
    )


def _session_is_bypass(session) -> bool:
    return str(getattr(session, 'permission_mode', '') or '') == 'bypassPermissions'


def _configured_disallowed_tools(app: Flask) -> str:
    """The operator's own disallowed-tools setting (empty when unset)."""
    config = app.config.get('KATO_CONFIG') or {}
    try:
        return str(getattr(getattr(config, 'claude', None), 'disallowed_tools', '') or '')
    except Exception:
        return ''


def _model_change_needs_respawn(app: Flask, manager, task_id: str, images) -> bool:
    """True when a live, idle session must respawn to apply a new model.

    Same shape as ``_effort_change_needs_respawn``: the Claude CLI bakes
    ``--model`` at spawn time, so the operator changing the picker only
    takes effect on a fresh subprocess. Without this check the chat send
    route forwards the message into a subprocess still wired to the OLD
    model — and if that old model is no longer available to the
    operator's credentials the CLI errors out with "model X may not
    exist or you may not have access" (operator report: "I changed
    model to opus, why shutting").

    Only fires when an explicit override is set, differs from what the
    live session was spawned with, the session is idle, and there are no
    images (the respawn path can't carry them).
    """
    if images:
        return False
    requested = str(_get_task_override(app, 'TASK_MODEL_OVERRIDES', task_id) or '')
    if not requested:
        return False  # no override — never force a respawn
    session = manager.get_session(task_id) if manager is not None else None
    if session is None or not getattr(session, 'is_alive', False):
        return False  # no live session — the spawn path applies the model
    if bool(getattr(session, 'is_working', False)):
        return False  # don't interrupt a turn
    return str(getattr(session, 'model', '') or '') != requested


def _plan_mode_change_needs_respawn(app: Flask, manager, task_id: str, images) -> bool:
    """True when a live, idle session must respawn to apply the plan lock.

    Same shape as ``_effort_change_needs_respawn``: the Claude CLI bakes
    ``--permission-mode`` at spawn time, so flipping the composer's plan
    lock can't change a running subprocess. Without this, a session that
    was spawned able to edit keeps editing even after the operator locks
    it to planning-only — the opposite of "lock him so he never
    implements". Fires for any difference between the requested mode and
    the live session's, in either direction (lock on AND unlock), so
    turning the lock back off also respawns out of plan mode.

    Tightening (selecting Explain or Plan) fires immediately and
    interrupts a running turn — the operator is asking the agent to stop
    changing code, and deferring that is indistinguishable from ignoring
    it. Loosening waits for an idle session and lets images through,
    because letting a read-only turn finish costs nothing.
    """
    overrides = app.config.get('TASK_PLAN_MODE_OVERRIDES')
    if overrides is None:
        return False
    session = manager.get_session(task_id) if manager is not None else None
    if session is None or not getattr(session, 'is_alive', False):
        return False  # no live session — the spawn path applies the mode
    requested = _task_mode_of(app, task_id)
    # Compare RESTRICTION, not the raw mode string. There are two independent
    # ways a session can be locked down and they are baked at spawn time:
    # ``--permission-mode plan``, and Explain's read-only tool denial. A
    # comparison that looked only at ``permission_mode`` would see Explain's
    # resolved 'default' and call the session unchanged — forwarding the
    # message into a subprocess that can still edit.
    if _requested_restriction(requested) == _live_restriction(session):
        return False
    # TIGHTENING vs LOOSENING are not symmetric, and treating them as if
    # they were is what let a session keep editing under Explain.
    #
    # Selecting Explain (or Plan) is the operator saying "stop changing my
    # code". The old order deferred on ``is_working`` and on attached
    # images — both of which fall through to ``_deliver_to_live_session``,
    # i.e. straight into the subprocess that still holds every mutating
    # tool. Switching to Explain mid-turn therefore did nothing at all:
    # the CLI bakes the tool denial at spawn, so only a respawn can apply
    # it, and the one path that respawns had just declined to.
    #
    # So: a restriction takes effect NOW, interrupting the turn if one is
    # running. Removing a restriction still waits for idle and still lets
    # images through — continuing a read-only turn harms nothing.
    if _requested_restriction(requested):
        if images:
            app.logger.warning(
                'task %s: applying a mode restriction requires a respawn, '
                'which cannot carry attached images — the text is sent, the '
                'images are not', task_id,
            )
        return True
    if images:
        return False
    return not bool(getattr(session, 'is_working', False))


def _stop_live_session_on_restriction_change(
    app: Flask, task_id: str, requested: str,
) -> bool:
    """Kill the live subprocess when the operator changes a TOOL restriction.

    Selecting Plan or Explain is a safety decision, and it used to do
    nothing until the operator happened to send another message: the
    override was written, the running subprocess kept its spawn-time
    ``--permission-mode``, and the agent carried on editing files. That is
    the "I kept it on Plan but it is still editing" report — the lock was
    real, it just applied later than anyone would assume.

    LEAVING one of those modes has to stop the session too, and for a
    sharper reason. Plan and Explain are not permission prompts: they are
    baked into the spawn as a read-only TOOL SET, so ``Edit`` is not merely
    gated in that subprocess, it is absent from it. Loosening therefore
    cannot take effect on the live session at all — the operator picks
    "Edit automatically", the agent still reports that the tool does not
    exist, and nothing connects the two. This function used to return early
    unless the operator was tightening, which left exactly that dead end:
    "claude has write permission, he is in the edit automatically mode, but
    always fails to edit".

    A plain permission-mode change (acceptEdits ↔ bypassPermissions) still
    does NOT stop anything: both sides carry the same tools, so the running
    subprocess is already capable of what was asked and interrupting it
    would throw away an in-flight turn for nothing. That case falls out of
    the comparison below — neither side is a restriction, so they match.

    An agent cut off mid-turn by LEAVING a restriction is restarted in the new
    mode and told to carry on (``continue_after_mode_change``): nothing did, and
    approving a plan then picking Auto left a silent chat. Entering one only
    stops it, which is what the operator asked for.

    Returns whether a session was actually stopped, for the response body.
    """
    manager = app.config.get('SESSION_MANAGER')
    if manager is None:
        return False
    try:
        session = manager.get_session(task_id)
        if session is None or not getattr(session, 'is_alive', False):
            return False
        same_restriction = _live_restriction(session) == _requested_restriction(requested)
        requires_restart = (
            getattr(session, 'restart_on_permission_mode_change', False) is True
            and getattr(session, 'permission_mode', '') != requested
        )
        if same_restriction and not requires_restart:
            return False
        from kato_core_lib.data_layers.service.restart_resume.running_agents import is_mid_turn
        cut_off = not _requested_restriction(requested) and is_mid_turn(manager, task_id)
        # Keep the record: the mode change must not lose the chat history
        # or the resume id — the next message picks the session back up.
        manager.terminate_session(task_id, remove_record=False)
    except Exception:
        # A failed stop must not fail the operator's choice; the override is
        # already persisted and the next spawn honours it either way.
        return False
    if cut_off:
        _continue_after_mode_change(app, task_id)
    return True


def _continue_after_mode_change(app: Flask, task_id: str) -> None:
    """Best effort: the mode change itself already went through."""
    comment_runs = getattr(app.config.get('AGENT_SERVICE'), 'comment_runs', None)
    if comment_runs is None:
        return
    try:
        from kato_core_lib.data_layers.service.restart_resume.mode_change import (
            continue_after_mode_change,
        )
        continue_after_mode_change(
            task_id, session_manager=app.config['SESSION_MANAGER'],
            workspace_manager=app.config['WORKSPACE_MANAGER'], comment_runs=comment_runs,
        )
    except Exception:
        app.logger.exception('could not continue %s after its mode change', task_id)


def _requested_restriction(requested: str) -> str:
    """The restriction the operator's current selection asks for."""
    if requested == PLAN_PERMISSION_MODE:
        return PLAN_PERMISSION_MODE
    if is_explain_mode(requested):
        return EXPLAIN_MODE
    return ''


def _live_restriction(session) -> str:
    """The restriction actually baked into the running subprocess."""
    if str(getattr(session, 'permission_mode', '') or '') == PLAN_PERMISSION_MODE:
        return PLAN_PERMISSION_MODE
    if session_is_in_explain_mode(session):
        return EXPLAIN_MODE
    return ''


def _deliver_to_live_session(
    manager, task_id: str, text: str, images=None,
):
    """Send the user message to a live subprocess if one is running.

    Returns the Flask response on hit (delivered or 500 on send error)
    or ``None`` to signal the caller to fall through to the respawn
    path. Keeping this branch out of the route handler lets the
    "resume on idle" logic live in its own helper too.

    ``images`` is an optional list of ``{media_type, data}`` dicts —
    base64-encoded screenshots / pasted images. Forwarded as
    Anthropic image content blocks alongside the text.
    """
    session = manager.get_session(task_id) if manager is not None else None
    if session is None or not session.is_alive:
        return None
    try:
        session.send_user_message(text, images=images or [])
    except TypeError:
        # Older session implementation without an ``images`` kwarg —
        # fall back to text-only so a stale dependency doesn't break
        # the message path entirely.
        try:
            session.send_user_message(text)
        except Exception as exc:
            return jsonify({'error': str(exc)}), 500
    except Exception as exc:
        return jsonify({'error': str(exc)}), 500
    return jsonify({
        'status': 'delivered',
        'text': text,
        'image_count': len(images or []),
    })


def _spawn_or_reject_chat_session(app: Flask, task_id: str, text: str):
    """Lazy-respawn for idle tabs, or 409 if no runner is wired.

    Hits when the live-session path returned None — i.e. the tab is
    real but the subprocess has exited. Spawns a fresh Claude with
    ``--resume`` so the conversation continues without losing context.
    """
    runner = app.config.get('PLANNING_SESSION_RUNNER')
    if runner is None:
        return jsonify({'error': 'session is not running'}), 409
    manager = app.config['SESSION_MANAGER']
    workspace_manager = app.config.get('WORKSPACE_MANAGER')
    # A side chat works in its task's folder, on its task's branch.
    owner = owning_task(task_id)
    cwd, summary, description = _chat_resume_context(
        manager, workspace_manager, owner,
    )
    additional_dirs = _chat_additional_dirs(workspace_manager, owner)
    branch_name = _chat_branch_name(app, owner)
    model_override = _get_task_override(app, 'TASK_MODEL_OVERRIDES', task_id)
    # No per-task override (or it was cleared) → pass the concrete chat default
    # explicitly, so kato never falls through to the CLI's opaque built-in
    # effort (the old "Auto"). The operator always knows the level that ran.
    effort_override = (
        _get_task_override(app, 'TASK_EFFORT_OVERRIDES', task_id)
        or _configured_chat_effort(app, _task_backend(app, task_id))
    )
    # Mode lock: the operator's pick, or Plan while the planning tag holds the
    # task. Empty → '' so the runner falls back to its configured default mode
    # (the normal can-implement chat session).
    permission_mode = _task_mode_of(app, task_id)
    try:
        runner.resume_session_for_chat(
            task_id=task_id,
            message=text,
            cwd=cwd,
            task_summary=summary,
            task_description=description,
            # The TASK FOLDER — the boundary the operator means by "never
            # leave the task". It scopes the prompt's STRICT BOUNDARY block
            # and, in docker mode, is what the container bind-mounts (cwd is
            # one repo clone, so mounting that hides the task's other repos).
            workspace_root=task_workspace_root(workspace_manager, owner),
            additional_dirs=additional_dirs,
            model=model_override,
            effort=effort_override,
            permission_mode=permission_mode,
            branch_name=branch_name,
        )
    except ChatHistoryGoneError as exc:
        # The UI offers "Start new chat"; kato never starts one by itself.
        return jsonify({'error': str(exc), 'chat_history_gone': True}), 409
    except Exception as exc:
        return jsonify({'error': str(exc)}), 500
    return jsonify({'status': 'spawned', 'text': text})


_REVIEW_LOOP_BLOCKS_CHAT_SWITCH = (
    'a review loop is running on this task and posts its findings into the '
    'current chat; stop the loop before switching chats or agents'
)


def _task_review_loop_running(app, task_id: str) -> bool:
    """Is a review loop driving this task's chat right now?

    Switching chats (or agents) mid-loop would hand the loop's next findings
    to a different conversation than the one fixing the last ones. False on
    any failure: a broken loop service must not brick chat switching.
    """
    loops = getattr(app.config.get('AGENT_SERVICE'), 'review_loops', None)
    try:
        # Only an explicit True blocks: anything else (no service, a stub) is
        # "no loop", never a reason to refuse the operator's switch.
        return loops is not None and loops.is_running(task_id) is True
    except Exception:
        return False


def _collect_review_diffs(app, task_id: str) -> list:
    """Every repository's diff for a review round — read-only, in parallel.

    Same base resolution and per-file elision as the Changes tab, but never a
    checkout: a review runs in the background, possibly while the agent is
    mid-turn in those very clones.
    """
    from review_loop_core_lib.review_loop_core_lib.ports import RepoDiff

    workspace_manager = app.config.get('WORKSPACE_MANAGER')
    agent_service = app.config.get('AGENT_SERVICE')
    repo_cwds = [
        (repo_id, _repository_cwd(workspace_manager, task_id, repo_id))
        for repo_id in _task_repository_ids(workspace_manager, task_id)
    ]

    def read(entry):
        repo_id, cwd = entry
        if not cwd:
            return None
        payload = _read_repo_diff(repo_id, cwd, agent_service=agent_service)
        return RepoDiff(
            repo_id=repo_id,
            diff=str(payload.get('diff', '') or ''),
            base=str(payload.get('base', '') or ''),
            head=str(payload.get('head', '') or ''),
            cwd=cwd,
            error=str(payload.get('error', '') or ''),
        )

    return build_in_parallel(repo_cwds, read)


_COMMENT_RUN_BLOCKS_CHAT_SWITCH = (
    'kato is working on (or has queued) a review comment for this task; wait '
    'for it to finish before switching chats'
)


def _task_has_active_comment_run(app, task_id: str) -> bool:
    """Is a kato comment-run occupying — or queued to occupy — the session?

    QUEUED counts as blocking too: a fresh-chat detach leaves a blank
    record, and the comment watcher's next 2-second tick would dispatch
    the queued comment as a fresh spawn whose id gets pinned as the
    ACTIVE chat — the operator's "new chat" would open as a comment-fix
    conversation. Conservative on failure (False): the chats switch
    should not be bricked by a comment-store hiccup — the UI's own
    mid-turn confirm still stands between the operator and a blind kill.
    """
    agent_service = app.config.get('AGENT_SERVICE')
    list_comments = getattr(
        getattr(agent_service, 'comments', agent_service), 'list_task_comments', None)
    if not callable(list_comments):
        return False
    try:
        comments = list_comments(task_id)
    except Exception:
        return False
    return any(
        str(comment.get('kato_status', '') or '') in ('in_progress', 'queued')
        for comment in comments
        if isinstance(comment, dict)
    )


def _claude_session_metadata_by_id(wanted_ids):
    """Map session id → on-disk transcript metadata for the given ids.

    Best-effort: ids whose JSONL isn't on disk simply have no entry, and
    any index failure returns an empty map — the chats list still renders
    with bare ids. When one session id has multiple transcript copies on
    disk (cwd-drift snapshots, adopt copies), keep the NEWEST — the older
    snapshot would otherwise win the dict insert and show stale previews.
    """
    if not wanted_ids:
        return {}
    from claude_core_lib.claude_core_lib.session.index import list_sessions_by_id

    try:
        rows = list_sessions_by_id(wanted_ids, max_results=10000)
    except Exception:
        return {}
    best: dict = {}
    for row in rows:
        if row.agent_session_id not in wanted_ids:
            continue
        current = best.get(row.agent_session_id)
        if current is None or row.last_modified_epoch > current.last_modified_epoch:
            best[row.agent_session_id] = row
    return best


def _migrate_adopted_session_transcript(
    app, task_id: str, agent_session_id: str,
):
    """Copy the adopted session JSONL into kato's workspace cwd.

    Claude Code's session storage is keyed by cwd
    (``~/.claude/projects/<encoded-cwd>/<id>.jsonl``); ``--resume <id>``
    only finds the transcript if it lives under the SPAWN cwd's
    project directory. The dev's VS Code session was recorded against
    the dev's checkout path; kato spawns Claude at its per-task
    workspace clone — different paths. Without this copy, the next
    spawn silently starts a fresh conversation even though we passed
    ``--resume``. Returns the destination path or ``None``.
    """
    from claude_core_lib.claude_core_lib.session.index import (
        list_sessions_by_id,
        migrate_session_to_workspace,
    )

    session_manager = app.config['SESSION_MANAGER']
    workspace_manager = app.config.get('WORKSPACE_MANAGER')
    target_cwd, _summary, _description = _chat_resume_context(
        session_manager, workspace_manager, task_id,
    )
    if not target_cwd:
        return None
    transcript_path = ''
    for entry in list_sessions_by_id({agent_session_id}, max_results=1):
        if same_session_id(entry.agent_session_id, agent_session_id):
            transcript_path = entry.transcript_path
            break
    if not transcript_path:
        return None
    return migrate_session_to_workspace(
        transcript_path=transcript_path,
        target_cwd=target_cwd,
    )


def _chat_branch_name(app: Flask, task_id: str) -> str:
    """The branch this task's chat works on — best-effort, '' on failure.

    A chat's first-turn prompt never carried this: the one-shot
    implementation prompt names the branch via ``repository_scope_text``
    (it has repository objects to read a destination off), but a chat only
    ever had paths, so ``workspace_inventory_block`` named the repositories
    and never the branch. Plan mode, asked to propose a plan with nothing
    naming the branch, told the operator none was set — even though one had
    been given and was already checked out on disk, and the actual
    implementation worked on it correctly regardless.
    """
    repository_service = getattr(app.config.get('AGENT_SERVICE'), 'repository_service', None)
    if repository_service is None:
        return ''
    try:
        return str(repository_service.task_branch_name(task_id) or '')
    except Exception:
        return ''


def _chat_resume_context(
    session_manager, workspace_manager, task_id: str,
) -> tuple[str, str, str]:
    """Best-effort lookup of cwd + summary + description for a chat-respawn.

    Falls back across managers because either side might be missing
    (kato/sessions wiped, or workspace metadata not yet populated).

    The description comes from the workspace record only — the session record
    never carried one. It is cached at provision time precisely so this lookup
    stays offline; re-querying the tracker on every chat spawn would put the
    ticket API on the interactive path.
    """
    cwd = ''
    summary = ''
    description = ''
    if session_manager is not None:
        try:
            record = session_manager.get_record(task_id)
        except Exception:
            record = None
        if record is not None:
            cwd = str(getattr(record, 'cwd', '') or '')
            summary = str(getattr(record, 'task_summary', '') or '')
    if workspace_manager is not None:
        try:
            workspace = workspace_manager.get(task_id)
        except Exception:
            workspace = None
        if workspace is not None:
            cwd = cwd or str(getattr(workspace, 'cwd', '') or '')
            summary = summary or str(getattr(workspace, 'task_summary', '') or '')
            description = str(getattr(workspace, 'task_description', '') or '')
            if not cwd and getattr(workspace, 'repository_ids', None):
                first_repo = workspace.repository_ids[0]
                try:
                    cwd = str(workspace_manager.repository_path(task_id, first_repo))
                except Exception:
                    cwd = ''
    # The record's ``cwd`` is a HINT, not an authority. It won unconditionally
    # here, and a record poisoned by the old empty-cwd fallback (which took
    # kato's own working directory and persisted it) therefore respawned the
    # agent inside kato's sources on every nudge, forever. The resolver keeps
    # a cwd that is genuinely inside the task's workspace and replaces
    # anything else with the task's own clone.
    return (
        resolve_session_cwd(workspace_manager, task_id, cwd),
        summary,
        description,
    )


def _chat_additional_dirs(workspace_manager, task_id: str) -> list[str]:
    """Task-workspace-folder ``--add-dir`` path for the chat spawn.

    Thin alias over the shared ``sibling_repository_dirs`` helper so the
    chat-send route and the comment-run respawn surface the SAME scope
    (a multi-repo task's agent must reach every repo, not just ``cwd`` —
    including a repo attached to the task after this session spawned).
    """
    return sibling_repository_dirs(workspace_manager, task_id)


def _resolve_writable_session(manager, task_id: str):
    """Return (session, None) if writable; (None, error_response) otherwise.

    In workspace mode each task has its own clone so the old
    branch-safety check is gone. The only failure mode left is "no
    live subprocess for this task" — happens when kato has finished /
    terminated the task but the tab is still rendered.
    """
    session = manager.get_session(task_id)
    if session is None or not session.is_alive:
        return None, (jsonify({'error': 'session is not running'}), 409)
    return session, None


def _event_stream_generator(
    manager, workspace_manager, task_id: str, agent_service=None, app=None,
):
    """Yield SSE frames for one tab's session.

    Lifecycle outcomes:
      * `session_missing`  — no record AND no workspace exists for this task.
      * `session_idle`     — workspace/record exists but no live subprocess
        (history replayed from Claude's JSONL so the chat shows past turns).
      * (live stream + `session_closed`) — events flow until the
        subprocess exits and the buffer drains.
    """
    agent_session_id = _resolve_agent_session_id(
        manager, workspace_manager, task_id,
    )
    record = manager.get_record(task_id) if manager is not None else None
    workspace = (
        workspace_manager.get(task_id)
        if workspace_manager is not None
        else None
    )
    # A side chat that has not started yet exists wherever its task does.
    if record is None and workspace is None and not (
        is_side_chat(task_id) and workspace_manager is not None
        and workspace_manager.get(owning_task(task_id)) is not None
    ):
        yield _sse_message(SSE_EVENT_SESSION_MISSING, {})
        return
    session = manager.get_session(task_id) if manager is not None else None
    if session is None:
        # UNPACK the ``(epoch, frame)`` pairs — and merge them oldest-first,
        # for the same reason the live branch below does.
        #
        # ``yield from`` handed the TUPLES straight to WSGI, so werkzeug hit
        # ``assert isinstance(data, bytes)`` and killed the response with
        # ``applications must write bytes`` before a single frame reached the
        # browser. The EventSource then retried every ~3s, spamming that
        # traceback and leaving the tab stuck on "Connecting to session for
        # <task>…" with an empty chat — "he is not connecting to the old
        # chat".
        #
        # This is the NO-LIVE-SUBPROCESS path, so it fires for exactly the
        # tabs that most need their history: every session after a kato
        # restart (they are lazily resumed by design, so all of them are
        # idle) and any tab whose agent has finished. The live path merged
        # and unpacked correctly, which is why the bug stayed invisible
        # while an agent happened to be running.
        for _epoch, frame in heapq.merge(
            _replay_preflight_log(workspace_manager, task_id),
            _replay_history(record, agent_session_id),
            key=lambda pair: pair[0],
        ):
            yield frame
        if _drain_queued_task_comment(agent_service, task_id):
            session = manager.get_session(task_id) if manager is not None else None
            if session is not None:
                backlog = session.recent_events()
                for _epoch, frame in _replay_session_backlog(
                    session, backlog, agent_service=agent_service,
                    task_id=task_id, app=app,
                ):
                    yield frame
                yield _session_turn_state_frame(session)
                yield from _follow_live_session(
                    session, start_index=len(backlog),
                    agent_service=agent_service, task_id=task_id, app=app,
                )
                return
        idle_payload = _record_to_dict(record) if record is not None else {}
        yield _sse_message(SSE_EVENT_SESSION_IDLE, idle_payload)
        return
    # ONE ordered stream, not three concatenated ones.
    #
    # These used to be emitted back to back: the whole conversation, and
    # only then every kato-side event. So an Action Guard block or an
    # out-of-folder warning — recorded when it happened, in the middle of a
    # turn — replayed at the very BOTTOM of the chat, under the operator's
    # newest message, looking like it had just fired. "Why are you showing
    # me old messages at the bottom? Show them in their place."
    #
    # Each source is already oldest-first, so merging them needs no sort and
    # no per-type handling: these events are ordinary events, and they are
    # placed by the same timestamp as everything else.
    backlog = session.recent_events()
    for _epoch, frame in heapq.merge(
        _replay_preflight_log(workspace_manager, task_id),
        _replay_history(record, agent_session_id),
        _replay_session_backlog(
            session, backlog, agent_service=agent_service,
            task_id=task_id, app=app,
        ),
        key=lambda pair: pair[0],
    ):
        yield frame
    yield _session_turn_state_frame(session)
    yield from _follow_live_session(
        session, start_index=len(backlog),
        agent_service=agent_service, task_id=task_id, app=app,
    )


def _replay_preflight_log(workspace_manager, task_id: str):
    """Yield ``system { subtype: 'preflight' }`` events from the workspace's
    preflight log so the chat tab shows clone progress (``cloning 1/3:
    admin-client``, ``✓ cloned 1/3: admin-client``, ``✓ all 3 cloned —
    starting agent``). The log lives at
    ``<workspace>/.kato-preflight.log`` and is appended to as the
    workspace provisioner runs; replaying it here is what surfaces
    "kato is cloning" in the chat instead of only the right-pane
    activity feed.

    Best-effort: missing log / missing workspace_manager / unreadable
    file all degrade silently — the chat loads with whatever else is
    available (history-from-disk, idle, etc.).
    """
    if workspace_manager is None or not task_id:
        return
    read = getattr(workspace_manager, 'read_preflight_log', None)
    if not callable(read):
        return
    try:
        entries = read(task_id)
    except Exception:
        return
    # Logs written before the preparation stopped announcing reused clones
    # still hold a line per repository per restart; those never reach the chat.
    from kato_core_lib.helpers.preflight_log_utils import visible_preflight_entries
    for epoch, message in visible_preflight_entries(entries):
        # ``subtype: 'preflight'`` is what the SSE-history reducer in
        # ``useSessionStream.js`` keys on to render these as system
        # bubbles. The epoch is the line's REAL time: replay is merged
        # oldest-first across all sources, and dedupe keys on a content
        # fingerprint rather than the epoch, so there is nothing left for
        # a placeholder ``0`` to buy.
        raw = {
            'type': 'system',
            'subtype': 'preflight',
            'message': message,
        }
        yield epoch, _sse_message(
            SSE_EVENT_SESSION_HISTORY_EVENT,
            {'event': {'received_at_epoch': epoch, 'raw': raw}},
        )


# Resolver lives in claude_core_lib (reads the ``agent_session_id``
# field set by ClaudeSessionManager and feeds the downstream replay
# of Claude's JSONL transcripts).
from claude_core_lib.claude_core_lib.session.history import (
    resolve_agent_session_id as _resolve_agent_session_id,  # noqa: F401 — kept as alias for in-file callers
)
from claude_core_lib.claude_core_lib.helpers.context_window import (
    context_window_tokens,
    widen_window_to_observed,
)


def _replay_history(record, agent_session_id: str):
    """Replay a chat's transcript, from whichever CLI wrote it.

    Each backend persists its own way and none can read another's, so the
    record's backend picks the reader. A per-turn CLI (Codex, Grok, OpenCode)
    used to have NO reader at all: its events lived only in the session
    object's memory, so a chat survived a page reload but not a restart — the
    operator came back to an empty tab.
    """
    from agent_backend_core_lib.agent_backend_core_lib.client.session_manager_factory import (
        PER_TURN_CHAT_PLATFORMS,
    )
    backend = str(getattr(record, 'agent_backend', '') or '').strip().lower()
    if backend in {platform.value for platform in PER_TURN_CHAT_PLATFORMS}:
        yield from _replay_per_turn_history_from_disk(record, backend)
        return
    # Claude, and legacy records with no backend recorded (all Claude).
    yield from _replay_history_from_disk(agent_session_id)


def _replay_per_turn_history_from_disk(record, backend: str):
    """A per-turn CLI's own transcript, in the live stream's wire shape.

    Read from the record's OWN id rather than the resolver the persistent
    transport uses: that one deliberately answers '' for another backend's
    chat, so it can never hand Claude's transcript to another agent's tab.
    """
    from agent_backend_core_lib.agent_backend_core_lib.client.session_history_factory import (
        load_history_events,
    )
    session_id = str(getattr(record, 'agent_session_id', '') or '').strip()
    for raw in load_history_events(backend, session_id):
        epoch = _epoch_from_iso(raw.get('timestamp'))
        yield epoch, _sse_message(
            SSE_EVENT_SESSION_HISTORY_EVENT,
            {'event': {'received_at_epoch': epoch, 'raw': raw}},
        )


#: Fields of a replayed transcript record the chat never reads. A long chat's
#: replay was 14.6 MB on every connect, and more than half of it was these: the
#: CLI's second copy of every tool's output (``toolUseResult``, 22%), per-message
#: token counts (``message.usage``, 14%), tool-result bodies the chat never
#: displays (12%) and bookkeeping ids. Identity (``uuid``, ``message.id``,
#: ``tool_use_id``), timestamps, text and tool calls are kept.
#: ``webserver/ui/src/ChatReplayTrimmedFields.test.js`` fails if the UI starts
#: reading one of these — take it off this list first.
_HISTORY_FIELDS_THE_CHAT_NEVER_READS = frozenset({
    'toolUseResult', 'cwd', 'parentUuid', 'gitBranch', 'userType', 'slug',
    'promptId', 'sourceToolAssistantUUID', 'isSidechain',
})
_HISTORY_MESSAGE_FIELDS_THE_CHAT_NEVER_READS = frozenset({'usage'})

#: Payload fields inside a CONTENT BLOCK that the chat never renders. The block
#: itself always stays: the log counts image blocks to say "2 images" and pairs
#: a tool result by its id, so removing one would change what is displayed.
#:
#: Measured on a real 37.5 MB replay, AFTER the field trim above: image blocks
#: were 57.9% of it (one screenshot is ~368 KB of base64, re-sent in full on
#: every refresh) and ``thinking`` another 26.2% — almost all of it the
#: ``signature`` blob, not reasoning anyone could read. Neither is rendered:
#: the chat's block walk handles ``text`` and ``tool_use`` only.
_BLOCK_FIELDS_THE_CHAT_NEVER_READS = {
    'tool_result': ('content',),
    'thinking': ('thinking', 'signature'),
}


def _chat_content_block(block):
    """One content block with the parts the chat never renders removed."""
    if not isinstance(block, dict):
        return block
    dropped = _BLOCK_FIELDS_THE_CHAT_NEVER_READS.get(block.get('type'))
    if dropped:
        return {key: value for key, value in block.items() if key not in dropped}
    if block.get('type') == 'image':
        source = block.get('source')
        if isinstance(source, dict):
            # Keep the media type — it is small, and it says what the block
            # WAS. Only the base64 body goes.
            return {**block, 'source': {
                key: value for key, value in source.items() if key != 'data'
            }}
    return block


def _history_raw_for_chat(raw: dict) -> dict:
    """A copy of one transcript record with only what the chat reads."""
    trimmed = {
        key: value for key, value in raw.items()
        if key not in _HISTORY_FIELDS_THE_CHAT_NEVER_READS
    }
    message = raw.get('message')
    if isinstance(message, dict):
        message = {
            key: value for key, value in message.items()
            if key not in _HISTORY_MESSAGE_FIELDS_THE_CHAT_NEVER_READS
        }
        content = message.get('content')
        if isinstance(content, list):
            # Every block SURVIVES — only the payload the chat never renders is
            # taken out of it. See _BLOCK_FIELDS_THE_CHAT_NEVER_READS.
            message['content'] = [_chat_content_block(block) for block in content]
        trimmed['message'] = message
    return trimmed


def _current_chat_events(app: Flask, task_id: str) -> list:
    """The active chat's events: the live session's, else its transcript on disk.

    The disk read covers the Claude transcript only — the resolver answers ''
    for a Codex chat on purpose — so a Codex chat is read while it is live.
    """
    manager = app.config.get('SESSION_MANAGER')
    session = manager.get_session(task_id) if manager is not None else None
    if session is not None:
        try:
            events = list(session.recent_events())
        except Exception:
            events = []
        if events:
            return events
    agent_session_id = _resolve_agent_session_id(
        manager, app.config.get('WORKSPACE_MANAGER'), task_id,
    )
    if not agent_session_id:
        return []
    try:
        from claude_core_lib.claude_core_lib.session.history import load_history_events
        return list(load_history_events(agent_session_id))
    except Exception:
        return []


def _replay_history_from_disk(agent_session_id: str):
    if not agent_session_id:
        return
    try:
        from claude_core_lib.claude_core_lib.session.history import load_history_events
    except ImportError:
        return
    try:
        events = load_history_events(agent_session_id)
    except Exception:
        return
    # Emit under a distinct event type so the client doesn't run these
    # through the live-state reducer (otherwise an archived ``assistant``
    # event would set turnInFlight=true forever). Carry the JSONL line's
    # ``timestamp`` as ``received_at_epoch`` so replayed prompts show WHEN
    # they were asked (0 would hide the time after a reload). It is NOT the
    # dedupe key for history (a content fingerprint is — see keyForEntry),
    # so this is display-only.
    for raw in events:
        epoch = _epoch_from_iso(raw.get('timestamp'))
        yield epoch, _sse_message(
            SSE_EVENT_SESSION_HISTORY_EVENT,
            {'event': {'received_at_epoch': epoch, 'raw': _history_raw_for_chat(raw)}},
        )


def _epoch_from_iso(value) -> float:
    """Best-effort ISO-8601 → epoch seconds; 0.0 on anything unparseable.

    Claude JSONL lines carry a ``timestamp`` like
    ``2026-06-08T14:32:00.000Z`` (Python 3.11's ``fromisoformat`` accepts the
    trailing ``Z``)."""
    text = str(value or '').strip()
    if not text:
        return 0.0
    try:
        from datetime import datetime, timezone
        parsed = datetime.fromisoformat(text)
        # A naive (offset-less) timestamp would otherwise be read as LOCAL
        # time → wrong epoch. Claude always emits the trailing ``Z``, but assume
        # UTC if a future format ever drops it.
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (ValueError, OSError):
        return 0.0


def _session_event_frame(event, session, *, trim: bool = False) -> str:
    """Serialise a session event for SSE, annotating ``control_request``
    events with the Action Guard risk so the permission modal can render the
    category/reason. Annotates a COPY of the raw dict so the shared stored
    event is never mutated from the SSE thread.

    ``trim`` applies the same stripping the on-disk transcript replay already
    uses (:func:`_history_raw_for_chat`), and is for the CONNECT REPLAY only.

    The two halves of one conversation were treated differently: the disk half
    was trimmed, the live session's backlog was not — even though a browser
    re-reads BOTH in full on every refresh, and ``_recent_events`` is an
    unbounded list, so a long chat re-sent its whole tool output every time a
    tab reconnected. Measured on real transcripts, the same fields are 12% to
    44% of the bytes.

    The live tail stays untrimmed — it is one event at a time, not a replay.
    ``ChatReplayTrimmedFields.test.js`` guards that nothing in the chat reads
    the dropped fields.
    """
    payload = event.to_dict()
    raw = payload.get('raw') if isinstance(payload, dict) else None
    if isinstance(raw, dict) and raw.get('type') == CLAUDE_EVENT_CONTROL_REQUEST:
        raw = dict(raw)
        _annotate_action_guard(raw, session)
        payload = {**payload, 'raw': raw}
        # Never trimmed: the permission modal renders the tool's own input,
        # and the Action Guard annotation was just written onto it.
    elif trim and isinstance(raw, dict):
        payload = {**payload, 'raw': _history_raw_for_chat(raw)}
    return _sse_message(SSE_EVENT_SESSION_EVENT, {'event': payload})


def _session_turn_state_frame(session):
    """The server's OWN answer to "is this session mid-turn right now?".

    The connect backlog is replayed as ordinary ``session_event`` frames, so
    the browser's reducer walks it exactly as if it were happening now — and a
    trailing ``assistant`` whose ``result`` has already scrolled out of the
    bounded tail leaves the client believing a turn is in flight. Focusing a
    task then turned its green tab yellow on a session doing nothing.

    Emitted AFTER the replay so it always wins over whatever the replay
    inferred. The subprocess is the authority; the client stops guessing
    liveness from history it is merely re-reading.
    """
    return _sse_message(SSE_EVENT_SESSION_TURN_STATE, {
        'working': bool(getattr(session, 'is_working', False)),
    })


def _maybe_auto_resolve_live_event(app, session, task_id: str, event) -> bool:
    """Same server-side auto-resolve check as
    ``_maybe_auto_resolve_pending``, applied to a LIVE ``control_request``
    event about to be yielded over SSE. Returns True when resolved —
    callers must not yield this event to the browser.

    ``app`` is None for the direct-generator call sites used in tests
    (no Flask app in scope there) — auto-resolve is simply skipped, same
    as before this feature existed.
    """
    if app is None:
        return False
    payload = event.to_dict()
    raw = payload.get('raw') if isinstance(payload, dict) else None
    if not isinstance(raw, dict) or raw.get('type') != CLAUDE_EVENT_CONTROL_REQUEST:
        return False
    request_id = str(raw.get('request_id') or '')
    try:
        return _maybe_auto_resolve_pending(
            app, session, task_id, request_id, bool(raw.get('outside_sandbox')),
        )
    except Exception:
        app.logger.exception('auto-resolve check failed for a live permission event')
        return False


def _pending_control_request_ids(session):
    """The request_ids of control asks STILL awaiting an answer for this
    session (a resolved/answered ask is ``pop``'d from the session's pending
    map, so it won't appear here), or ``None`` when the session can't report.

    ``None`` is the fail-OPEN signal — the caller must then NOT suppress any
    ask, because dropping a genuinely-pending permission (the operator never
    sees it) is far worse than replaying an already-answered one."""
    probe = getattr(session, 'pending_control_requests', None)
    if not callable(probe):
        return None
    try:
        pending = probe() or []
    except Exception:
        return None
    return {
        str((item or {}).get('request_id') or '')
        for item in pending
        if isinstance(item, dict)
    }


def _control_request_already_answered(raw, pending_ids) -> bool:
    """True when ``raw`` is a ``control_request`` whose ask has ALREADY been
    answered — i.e. we have a definitive pending set and its request_id is not
    in it. Replaying such an event on reconnect (the operator switching back to
    the task's tab) re-pops the permission modal for a decision they already
    made, even on an idle session. ``pending_ids is None`` (can't tell) or a
    non-control_request event → False (replay it, never suppress)."""
    if pending_ids is None:
        return False
    if not isinstance(raw, dict) or raw.get('type') != CLAUDE_EVENT_CONTROL_REQUEST:
        return False
    request_id = str(raw.get('request_id') or '')
    if not request_id:
        return False
    return request_id not in pending_ids


def _replay_session_backlog(session, backlog=None, agent_service=None, task_id='', app=None):
    """Catch a freshly-connecting browser up on everything seen so far.

    UI catch-up ONLY — it must NOT drive comment completion. Replaying
    the backlog re-walks OLD ``result`` events (and a resumed session's
    history carries the prior turn's result too); feeding those into
    ``_advance_task_comments_after_result`` attributed a stale, unrelated
    answer to whatever comment was currently IN_PROGRESS and flipped its
    badge to ADDRESSED mid-work. Comment completion is driven only by
    LIVE results (``_follow_live_session``) and the server-side scan-loop
    fallback (``advance_finished_comment_runs``), both of which run while
    the session is idle and attach the comment's OWN result. ``agent_service``
    / ``task_id`` are accepted for call-site symmetry but intentionally unused.

    Already-ANSWERED ``control_request`` events are dropped from the replay:
    the backlog keeps the original ask, so without this switching back to a
    task's tab re-pops the permission modal for a decision the operator
    already made (even when the session is idle) — the "it asks for all the
    permissions again every time I switch to the task" report. A still-pending
    ask IS replayed so a genuinely-unanswered permission still surfaces.
    """
    # The caller passes the snapshot it also measures for the live tail's
    # start index; on its own the function takes its own.
    if backlog is None:
        backlog = session.recent_events()
    pending_ids = _pending_control_request_ids(session)
    for event in backlog:
        payload = event.to_dict()
        raw = payload.get('raw') if isinstance(payload, dict) else None
        if _control_request_already_answered(raw, pending_ids):
            continue
        if _maybe_auto_resolve_live_event(app, session, task_id, event):
            continue
        yield float(getattr(event, 'received_at_epoch', 0.0) or 0.0), \
            _session_event_frame(event, session, trim=True)


def _follow_live_session(
    session, start_index: int = 0, agent_service=None, task_id: str = '', app=None,
):
    """Tail new events as they arrive, plus a periodic SSE heartbeat.

    Polls the session every ``_SSE_POLL_INTERVAL_SECONDS`` and yields
    the new tail via ``events_after`` (cheap O(new) slice instead of
    the old O(total) snapshot copy). 100ms of latency is invisible
    to humans and the per-tick cost is bounded — see the comment on
    ``_SSE_POLL_INTERVAL_SECONDS`` for why we are not doing the
    Condition-based blocking wait this used to do.
    """
    last_index = max(0, int(start_index or 0))
    last_heartbeat = time.monotonic()
    while True:
        new_events, last_index = session.events_after(last_index)
        for event in new_events:
            if _maybe_auto_resolve_live_event(app, session, task_id, event):
                continue
            yield _session_event_frame(event, session)
            _advance_task_comments_after_result(event, agent_service, task_id)

        if not session.is_alive:
            # Drain any final events that landed between the slice
            # and ``is_alive`` flipping, then close.
            tail, last_index = session.events_after(last_index)
            for event in tail:
                if _maybe_auto_resolve_live_event(app, session, task_id, event):
                    continue
                yield _session_event_frame(event, session)
                _advance_task_comments_after_result(event, agent_service, task_id)
            yield _sse_message(SSE_EVENT_SESSION_CLOSED, {})
            return

        if time.monotonic() - last_heartbeat >= _SSE_HEARTBEAT_SECONDS:
            yield ': ping\n\n'
            last_heartbeat = time.monotonic()

        time.sleep(_SSE_POLL_INTERVAL_SECONDS)


def _advance_task_comments_after_result(event, agent_service, task_id: str) -> None:
    """On a turn-end RESULT: finish the in-progress comment, then
    release the next queued one.

    The turn that just ended is the one kato handed the in-progress
    comment to. Without the completion step a comment kato actually
    finished stayed on the "kato working" badge forever (and a
    restart would redo it). Completion runs BEFORE the drain so the
    next queued comment enters a clean state.
    """
    event_type = getattr(event, 'event_type', '')
    raw = getattr(event, 'raw', {}) or {}
    if event_type != CLAUDE_EVENT_RESULT and raw.get('type') != CLAUDE_EVENT_RESULT:
        return
    success = not bool(raw.get('is_error', False))
    result_text = str(raw.get('result') or '')
    _complete_in_progress_task_comments(
        agent_service,
        task_id,
        success,
        result_text=result_text,
        result_received_at_epoch=float(
            getattr(event, 'received_at_epoch', 0.0) or 0.0,
        ),
    )
    _drain_queued_task_comment(agent_service, task_id)


def _complete_in_progress_task_comments(
    agent_service,
    task_id: str,
    success: bool,
    result_text: str = '',
    result_received_at_epoch: float = 0.0,
) -> None:
    complete = getattr(
        getattr(agent_service, 'comment_runs', agent_service), 'complete_in_progress_task_comments', None,
    )
    if not callable(complete):
        return
    try:
        complete(
            task_id,
            success=success,
            result_text=result_text,
            result_received_at_epoch=result_received_at_epoch,
        )
    except Exception:
        logging.getLogger(__name__).exception(
            'completing in-progress comments failed for task %s', task_id,
        )


def _drain_queued_task_comment(agent_service, task_id: str) -> bool:
    drain = getattr(
        getattr(agent_service, 'comment_runs', agent_service), 'drain_next_queued_task_comment', None)
    if not callable(drain):
        return False
    try:
        result = drain(task_id)
    except Exception:
        logging.getLogger(__name__).exception(
            'queued comment drain failed for task %s', task_id,
        )
        return False
    if not isinstance(result, dict):
        return False
    return bool(result.get('started'))


def _sse_response(generator, *, accel: bool = True) -> Response:
    """Wrap an SSE generator in the standard ``text/event-stream`` Response.

    Always streams ``generator`` via ``stream_with_context`` with
    ``Cache-Control: no-cache, no-transform``. When ``accel`` is true
    (the live session + status feeds), also sets
    ``X-Accel-Buffering: no`` so nginx doesn't buffer the stream; the
    "feed disabled" one-shot stream passes ``accel=False`` to match its
    header set exactly.
    """
    headers = {'Cache-Control': 'no-cache, no-transform'}
    if accel:
        headers['X-Accel-Buffering'] = 'no'
    return Response(
        stream_with_context(generator),
        mimetype='text/event-stream',
        headers=headers,
    )


def _sse_message(event_type: str, data: dict[str, Any]) -> str:
    """Serialize one SSE message frame.

    Format follows the W3C SSE spec: an `event:` line names the event type
    (we route on this in JS), and a `data:` line carries the JSON payload.
    """
    body = dict(data)
    body['type'] = event_type
    return f'event: {event_type}\ndata: {json.dumps(body)}\n\n'


# ----- helpers -----


def _records_as_dicts(
    session_manager, workspace_manager, agent_service=None, app=None,
) -> list[dict[str, Any]]:
    """Tab list payload — one entry per known task.

    Source of truth: the workspace manager (folder-per-task). Each entry
    is enriched with ``live`` (is the Claude subprocess running?),
    ``agent_session_id`` (back-fill from session-manager records when
    older workspace metadata didn't capture it yet), and
    ``has_changes_pending`` (true when kato is paused awaiting push
    approval — the workspace has commits ready to push).
    """
    from kato_core_lib.helpers.lessons_path_utils import (
        is_reserved_workspace_dirname,
    )
    records = _session_records(session_manager)
    sessions = tuple(_iter_live_sessions(session_manager, records))
    live_session_ids = {record.task_id for record, session in sessions if getattr(session, 'is_alive', False)}
    working_session_ids = {record.task_id for record, session in sessions if getattr(session, 'is_working', False)}
    pending_permission_tool_by_task = _pending_permission_tool_by_task(session_manager, app=app, sessions=sessions)
    pending_permission_session_ids = set(pending_permission_tool_by_task.keys())
    if workspace_manager is None:
        return [
            _session_record_to_dict(
                record,
                live_session_ids,
                working_session_ids,
                pending_permission_session_ids,
                pending_permission_tool_by_task,
            )
            for record in _in_start_order(records)
        ]
    # Skip kato's own lessons-state dirs (``lessons/`` / ``lesson-candidates/``)
    # — they live inside KATO_WORKSPACES_ROOT next to the task clones, so the
    # workspace walk lists them, but they are NOT tasks and must never show as
    # tabs (the "lesson-candidates"/"lessons" phantom-tab bug). Lessons stay in
    # files; they just don't get a UI tab.
    workspace_records = _in_start_order(
        record for record in workspace_manager.list_workspaces()
        if not is_reserved_workspace_dirname(getattr(record, 'task_id', ''))
    )
    session_ids_by_task = {
        str(record.task_id): session_id
        for record in records
        if (session_id := read_session_id_from(record))
    }
    backend_by_task = _backend_by_task(session_manager, workspace_records)
    awaiting_push = getattr(getattr(agent_service, 'publish', agent_service), 'is_awaiting_push_approval', None)
    review_loop_by_task = _review_loop_summaries(agent_service)
    plan_queue_by_task = _plan_queue_summaries(agent_service)
    plan_finished_tasks = _plan_queue_finished(agent_service)
    plan_parent_by_task = _plan_parents(agent_service)
    automation_by_task = _automation_levels()
    ticket_state_by_task = _ticket_states(agent_service)
    dependencies = getattr(agent_service, 'task_dependencies', None)
    holds = dependencies.snapshot() if dependencies else {}
    if not isinstance(holds, dict):
        holds = {}
    return [
        _workspace_record_to_dict(
            record,
            live_session_ids,
            session_ids_by_task,
            awaiting_push,
            working_session_ids=working_session_ids,
            pending_permission_session_ids=pending_permission_session_ids,
            pending_permission_tool_by_task=pending_permission_tool_by_task,
            backend_by_task=backend_by_task,
            review_loop_by_task=review_loop_by_task,
            plan_queue_by_task=plan_queue_by_task,
            plan_finished_tasks=plan_finished_tasks,
            plan_parent_by_task=plan_parent_by_task,
            automation_by_task=automation_by_task,
            ticket_state_by_task=ticket_state_by_task,
        ) | holds.get(record.task_id, {})
        for record in workspace_records
    ]


def _ticket_states(agent_service) -> dict[str, str]:
    """Each task's state in its ticket system (lower-cased id), as last read —
    never a tracker call here (``TicketStates``). Unknown → none: a filter is
    never worth failing the tab list over."""
    ticket_states = getattr(agent_service, 'ticket_states', None)
    if ticket_states is None:
        return {}
    try:
        states = ticket_states.states()
    except Exception:
        return {}
    return states if isinstance(states, dict) else {}


def _automation_levels() -> dict[str, str]:
    """``kato:autopilot`` / ``kato:auto-wait`` per task (lower-cased id): the
    rail colours an auto-wait row. Unreadable → none: a colour is never worth
    failing the tab list over."""
    from kato_core_lib.helpers.autopilot_store import automation_levels
    try:
        return automation_levels()
    except Exception:
        return {}


def _in_start_order(records) -> list:
    """The tasks menu's order: the task started first at the top, the one
    started latest LAST.

    THE one place the rail's order is decided: the UI keeps this order (after
    the operator's pins and any rows they dragged), sub-tasks keep it inside
    their group, and Tab / Ctrl+Tab walk it. "Started" is when kato first made
    the task's record (``created_at_epoch``, kept by every later write). It
    used to be the workspace folders' names, so the rail read in task-number
    order. A record with no start time sorts first; equal times by task id.
    """
    return sorted(records, key=_start_order_key)


def _start_order_key(record) -> tuple[float, str]:
    def field(name: str):
        if isinstance(record, dict):
            return record.get(name)
        return getattr(record, name, None)

    try:
        started = float(field('created_at_epoch') or 0.0)
    except (TypeError, ValueError):
        started = 0.0
    return started, str(field('task_id') or '').lower()


def _review_loop_summaries(agent_service) -> dict[str, dict]:
    """``task_id -> review-loop summary`` for the tab list — memory only.

    Where each task's loop is (round, phase, since when, what it waits for)
    and how its last one ended. Rides the existing 5-second poll, so the
    header chip and tab badge need no timer of their own.
    """
    loops = getattr(agent_service, 'review_loops', None)
    if loops is None:
        return {}
    try:
        summaries = loops.summaries()
    except Exception:
        return {}
    return summaries if isinstance(summaries, dict) else {}


def _plan_queue_summaries(agent_service) -> dict[str, dict]:
    """``task_id -> its live plan queue`` for the tab list — memory only.

    The plan split from that task, while it is neither finished nor cancelled:
    its tab shows the split's mark without a timer of its own.
    """
    queue = getattr(agent_service, 'plan_queue', None)
    if queue is None:
        return {}
    try:
        live = queue.live_by_source()
    except Exception:
        return {}
    return live if isinstance(live, dict) else {}


def _plan_queue_finished(agent_service) -> set[str]:
    """The tasks whose newest split plan finished — memory only. Its row
    says the split is done (a live plan is in ``_plan_queue_summaries``)."""
    queue = getattr(agent_service, 'plan_queue', None)
    if queue is None:
        return set()
    try:
        return {str(task_id) for task_id in queue.finished_sources()}
    except Exception:
        return set()


def _plan_parents(agent_service) -> dict[str, str]:
    """``task id (lower-case) -> the task its plan was split from`` — memory
    only. The strip folds each sub-task's tab into its main task's."""
    queue = getattr(agent_service, 'plan_queue', None)
    if queue is None:
        return {}
    try:
        parents = queue.step_task_sources()
    except Exception:
        return {}
    return parents if isinstance(parents, dict) else {}


#: Record fields the tab list does NOT send. Nothing in the UI reads them, and
#: this list is polled every five seconds per open browser.
#:
#: ``task_description`` is the whole ticket body — on a six-task workspace it
#: measured 8.9 KB of a 13.6 KB response, two thirds of every poll, for text no
#: surface displays (the tab strip and task palette show ``task_summary``; the
#: agent gets the description server-side, never through this route).
#:
#: Dropped from the RESPONSE only. The field stays on the record and in
#: ``to_dict``, which is what persists the workspace metadata on disk and is
#: what the chat-resume and pull-request paths read.
_TAB_LIST_OMITTED_FIELDS = ('task_description',)


def _without_unread_tab_fields(payload: dict[str, Any]) -> dict[str, Any]:
    for field_name in _TAB_LIST_OMITTED_FIELDS:
        payload.pop(field_name, None)
    return payload


def _session_record_to_dict(
    record,
    live_session_ids: set[str],
    working_session_ids: set[str],
    pending_permission_session_ids: set[str],
    pending_permission_tool_by_task: dict[str, str] | None = None,
) -> dict[str, Any]:
    payload = _record_to_dict(record)
    task_id = str(payload.get('task_id') or getattr(record, 'task_id', '') or '')
    payload['live'] = task_id in live_session_ids
    payload['working'] = task_id in working_session_ids
    payload['has_pending_permission'] = task_id in pending_permission_session_ids
    # The tool name on the most recent un-answered request — empty
    # string when nothing is pending. Lets the UI suppress tab
    # orange when the operator has a remembered "Allow always"
    # decision for that tool (auto-allow path will handle silently;
    # showing orange would be misleading).
    payload['pending_permission_tool_name'] = (pending_permission_tool_by_task or {}).get(task_id, '')
    return _without_unread_tab_fields(payload)


def _session_records(session_manager):
    """Read the records for the task list or permission feed once."""
    if session_manager is None:
        return []
    try:
        return list(session_manager.list_records())
    except Exception:
        logging.getLogger(__name__).exception(
            'session_manager.list_records() failed — pending-permission '
            'poll and live-session visibility will see NO sessions this '
            'cycle, not just none needing approval',
        )
        return []


def _iter_live_sessions(session_manager, records):
    """Yield each record and its resolved session, skipping failed lookups."""
    for record in records:
        try:
            session = session_manager.get_session(record.task_id)
        except Exception:
            logging.getLogger(__name__).exception(
                'get_session(%s) failed while walking live sessions',
                record.task_id,
            )
            continue
        if session is None:
            continue
        yield record, session


def _pending_permission_tool_by_task(session_manager, app=None, *, sessions=None) -> dict[str, str]:
    """Per-task ``{task_id: pending_tool_name}`` for the tab-attention path.

    Returns the tool name on the most recent unanswered permission
    request so the UI can decide whether to mark the tab orange.
    Auto-resolves against a remembered decision first (same check the
    ``/api/permissions/pending`` poll and the SSE stream already run) —
    a request that gets silently allowed/denied must not flash the tab
    orange for the split second before the other paths catch up.
    ``app`` is None for the direct-call test sites; auto-resolve is
    then simply skipped (a request just stays "pending" until the
    other paths resolve it, same as before this feature existed).
    """
    if sessions is None:
        records = _session_records(session_manager) + side_records(session_manager)
        sessions = _iter_live_sessions(session_manager, records)
    pending: dict[str, str] = {}
    for record, session in sessions:
        tool_name = _session_pending_permission_tool(session)
        if not tool_name:
            continue
        if app is not None and _auto_resolve_newest_pending(app, session, record.task_id):
            continue
        # Empty-string tool name still marks pending (legacy
        # callers + back-compat) — the UI's filter just can't
        # match it to a remembered decision.
        pending[record.task_id] = tool_name
    return pending


def _auto_resolve_newest_pending(app, session, task_id: str) -> bool:
    """Best-effort: auto-resolve a session's most recent still-pending
    control request from a remembered decision, for the tab-attention
    path. Mirrors ``_maybe_auto_resolve_pending`` (used by the
    ``/api/permissions/pending`` poll and the SSE stream) so all THREE
    surfacing paths agree — the client never needs to reason about
    remembered decisions itself, even for the tab-attention indicator.
    """
    probe = getattr(session, 'pending_control_requests', None)
    if not callable(probe):
        return False
    try:
        envelopes = probe() or []
    except Exception:
        return False
    if not envelopes or not isinstance(envelopes[-1], dict):
        return False
    envelope = envelopes[-1]
    try:
        return _maybe_auto_resolve_pending(
            app, session, task_id,
            str(envelope.get('request_id') or ''),
            bool(envelope.get('outside_sandbox')),
        )
    except Exception:
        app.logger.exception(
            'auto-resolve check failed for tab-attention pending permission',
        )
        return False


def _session_pending_permission_tool(session) -> str:
    """Tool name on the live un-answered control request, or ''.

    Reads the streaming session's ``_pending_control_requests`` dict
    (via ``pending_control_request_tool()``). That dict is populated
    when a ``control_request`` event arrives and ``pop``'d when
    ``send_permission_response`` runs — so it flips false the
    instant the operator's reply (or auto-allow's reply) lands.
    Tab-orange tracks this; the operator never sees a stuck
    indicator from a request that's already been answered.

    Falls back to walking ``recent_events`` for sessions that
    don't expose the live state (older test stubs, or the
    permission_request shape that doesn't go through the
    control_request pipeline). The fallback was the only mode
    before — it sometimes left the orange "stuck" because a
    dedupe'd response or a request that the agent moved past
    without answering still appeared as the newest permission
    event in the history.
    """
    live_probe = getattr(session, 'pending_control_request_tool', None)
    if callable(live_probe):
        try:
            tool_name = str(live_probe() or '').strip()
        except Exception:
            tool_name = ''
        if tool_name:
            return tool_name
        # Live state says "nothing pending" — trust it. Don't fall
        # back to the history walk; that's what produced the stuck
        # orange in the first place.
        return ''
    # Legacy / test stub path: walk the history.
    for event in reversed(session.recent_events()):
        raw = getattr(event, 'raw', {}) or {}
        event_type = raw.get('type') if isinstance(raw, dict) else ''
        if event_type in (
            CLAUDE_EVENT_PERMISSION_REQUEST,
            CLAUDE_EVENT_CONTROL_REQUEST,
        ):
            tool_name = raw.get('tool_name') or raw.get('tool') or ''
            if not tool_name and isinstance(raw.get('request'), dict):
                nested = raw['request']
                tool_name = nested.get('tool_name') or nested.get('tool') or ''
            return str(tool_name or '<unknown>')
        if event_type in (CLAUDE_EVENT_PERMISSION_RESPONSE, CLAUDE_EVENT_RESULT):
            return ''
    return ''


def _backend_by_task(session_manager, records) -> dict[str, str]:
    """Which agent each task's chat runs on, resolved for the whole list.

    ``backend_for`` already answers "the record's backend, else the
    configured default", which is exactly what the operator needs to see: a
    task whose chat has never been started still runs on SOMETHING, and
    naming that is more useful than naming nothing.

    Never raises — a status chip must not be able to fail the session list.
    """
    resolver = getattr(session_manager, 'backend_for', None)
    if not callable(resolver):
        # Single-backend host: one manager, and it names itself.
        fallback = str(getattr(session_manager, 'AGENT_BACKEND', '') or '')
        return {
            str(getattr(r, 'task_id', '') or ''): fallback for r in records
        } if fallback else {}
    found = {}
    for record in records:
        task_id = str(getattr(record, 'task_id', '') or '')
        if not task_id:
            continue
        try:
            found[task_id] = str(resolver(task_id) or '').strip().lower()
        except Exception:
            found[task_id] = ''
    return found


def _workspace_record_to_dict(
    record,
    live_session_ids: set[str],
    session_ids_by_task: dict[str, str] | None = None,
    awaiting_push_check=None,
    *,
    working_session_ids: set[str] | None = None,
    pending_permission_session_ids: set[str] | None = None,
    pending_permission_tool_by_task: dict[str, str] | None = None,
    backend_by_task: dict[str, str] | None = None,
    review_loop_by_task: dict[str, dict] | None = None,
    plan_queue_by_task: dict[str, dict] | None = None,
    plan_finished_tasks: set[str] | None = None,
    plan_parent_by_task: dict[str, str] | None = None,
    automation_by_task: dict[str, str] | None = None,
    ticket_state_by_task: dict[str, str] | None = None,
) -> dict[str, Any]:
    payload = record.to_dict() if hasattr(record, 'to_dict') else dict(record)
    # The branch the task works on — the ONE answer (``task_branch``: a
    # ``kato:branch:`` tag in kato's own tags, else the task id). The UI had
    # only the task id, so a New task created on its own branch showed
    # ``LOCAL-n`` everywhere and its branch nowhere.
    try:
        payload['branch_name'] = task_branch(record.task_id, getattr(record, 'tags', None))
    except Exception:
        payload['branch_name'] = str(getattr(record, 'task_id', '') or '')
    payload['review_loop'] = (review_loop_by_task or {}).get(record.task_id)
    payload['plan_queue'] = (plan_queue_by_task or {}).get(record.task_id)
    # Its newest split plan finished: the row shows the split as done.
    payload['plan_queue_finished'] = record.task_id in (plan_finished_tasks or set())
    # The task this one's plan was split from ('' = no plan's sub-task).
    payload['plan_parent'] = (plan_parent_by_task or {}).get(str(record.task_id or '').strip().lower(), '')
    # How far kato takes it by itself: 'autopilot', 'auto-wait' or '' (the
    # rail draws an auto-wait row with a green border).
    payload['automation'] = (automation_by_task or {}).get(str(record.task_id or '').strip().lower(), '')
    # The task's state in its ticket system ('' = not known yet, or a tracker
    # that cannot say) — the tasks menu filters by it (``TicketStates``).
    payload['ticket_state'] = (ticket_state_by_task or {}).get(str(record.task_id or '').strip().lower(), '')
    # WORKSPACE records carry no backend — they predate agent tabs and are
    # about the clone on disk, not the chat. Without this the UI had nothing
    # to name the agent with and fell back to the literal word "Agent" on the
    # status chip, which tells the operator nothing: the whole question is
    # WHICH agent. The session layer knows, so it answers here.
    payload['agent_backend'] = (backend_by_task or {}).get(record.task_id, '')
    payload['live'] = record.task_id in live_session_ids
    payload['working'] = (
        record.task_id in working_session_ids
        if working_session_ids is not None else False
    )
    payload['has_pending_permission'] = (
        record.task_id in pending_permission_session_ids
        if pending_permission_session_ids is not None else False
    )
    payload['pending_permission_tool_name'] = (
        (pending_permission_tool_by_task or {}).get(record.task_id, '')
    )
    if not payload.get(AGENT_SESSION_ID) and session_ids_by_task:
        backfilled = session_ids_by_task.get(record.task_id, '')
        if backfilled:
            payload[AGENT_SESSION_ID] = backfilled
    has_pending = False
    if callable(awaiting_push_check):
        try:
            has_pending = bool(awaiting_push_check(record.task_id))
        except Exception:
            has_pending = False
    payload['has_changes_pending'] = has_pending
    return _without_unread_tab_fields(payload)


def _record_to_dict(record) -> dict[str, Any]:
    if hasattr(record, 'to_dict'):
        return dict(record.to_dict())
    if isinstance(record, dict):
        return dict(record)
    return {'task_id': str(getattr(record, 'task_id', '') or '')}


def _build_fallback_manager(fallback_state_dir: str):
    """Stand up a minimal manager so dev runs of the webserver don't crash."""
    try:
        from claude_core_lib.claude_core_lib.session.manager import ClaudeSessionManager
    except ImportError:                 # pragma: no cover — claude_core_lib is always installed in this repo; the fallback exists for embedded webserver use outside the kato monorepo
        from kato_webserver.session_registry import SessionRegistry

        class _RegistryAsManager:
            def __init__(self) -> None:
                self._registry = SessionRegistry()

            def list_records(self):
                return []

            def get_record(self, task_id: str):  # noqa: ARG002
                return None

            def get_session(self, task_id: str):  # noqa: ARG002
                return None

        return _RegistryAsManager()

    # Same resolver the orchestrator uses. These two must not drift: the
    # webserver can run without a live orchestrator, and if they disagree the
    # UI reads session metadata from a directory the agent never writes to.
    return ClaudeSessionManager(state_dir=kato_session_state_dir(fallback_state_dir))


def main() -> None:
    """Run the dev server. Use kato.main for a real run with shared state."""
    app = create_app()
    host = os.environ.get('KATO_WEBSERVER_HOST', '127.0.0.1')
    port = int(os.environ.get('KATO_WEBSERVER_PORT', '5050'))
    ssl_context = None
    if str(os.environ.get('KATO_WEBSERVER_HTTPS', '1')).strip().lower() not in {
        '0', 'false', 'no', 'off',
    }:
        from kato_core_lib.helpers.tls_cert_utils import ensure_local_tls_cert
        ssl_context = ensure_local_tls_cert(logger=app.logger, install_trust=True)
    scheme = 'https' if ssl_context else 'http'
    app.logger.info('dev server listening on %s://%s:%s', scheme, host, port)
    app.run(host=host, port=port, debug=False, threaded=True, ssl_context=ssl_context)


if __name__ == '__main__':  # pragma: no cover - module-as-script guard, never hit under import-based tests
    main()
