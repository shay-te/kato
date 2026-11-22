"""The Claude transcript files a task owns — ONE answer for every reader.

Read by the usage dialog (tokens per task, summed over every chat) and by the
chat's image thumbnails (an image pasted into an earlier chat of the task is
still the task's). Both used to need their own walk over the session record;
this is the one.
"""

from __future__ import annotations

from agent_core_lib.agent_core_lib.data.agent_backend import AgentBackend
from agent_core_lib.agent_core_lib.session.backend_chats import parked_chat
from claude_core_lib.claude_core_lib.session.history import find_session_file

_CLAUDE = AgentBackend.CLAUDE.value


def claude_transcripts(record, workspace) -> list[str]:
    """Every distinct Claude transcript file this task owns, oldest chat first."""
    ids: list[str] = []
    if record is not None:
        ids.extend(_claude_session_ids(record))
    # The workspace metadata keeps the id of the chat it last ran, which a
    # session record can lack (a task adopted, or a record lost in a restart).
    if workspace is not None:
        ids.append(str(getattr(workspace, 'agent_session_id', '') or ''))
    paths: list[str] = []
    for session_id in ids:
        found = find_session_file(session_id) if session_id else None
        if found is not None and str(found) not in paths:
            paths.append(str(found))
    return paths


def _claude_session_ids(record) -> list[str]:
    """Claude's chat ids on ``record``: earlier ones first, the current last."""
    chat = _claude_chat(record)
    return [*chat['previous_session_ids'], chat['agent_session_id']]


def _claude_chat(record) -> dict:
    # A record written before backends were tracked has an EMPTY backend and
    # its top-level chat is Claude's; ``parked_chat`` only knows that for ''.
    active = str(getattr(record, 'agent_backend', '') or '').strip().lower()
    return parked_chat(record, '' if active in ('', _CLAUDE) else _CLAUDE)
