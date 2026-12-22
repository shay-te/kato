"""Recognise an explicit review command before chat instructions are added."""

from __future__ import annotations

from agent_core_lib.agent_core_lib.data.agent_backend import AgentBackend


def native_review_args(message: str, backend: AgentBackend | None) -> str | None:
    """Return the optional target, or None for an ordinary message."""
    if backend not in (AgentBackend.CLAUDE, AgentBackend.CODEX):
        return None
    parts = message.split(maxsplit=1)
    if not parts or parts[0] not in ('/code-review', '/review'):
        return None
    return parts[1] if len(parts) == 2 else ''
