"""A saved chat that can never be continued, because its history is deleted."""

from __future__ import annotations


class ChatHistoryGoneError(RuntimeError):
    """The agent has no history for the chat's id and none is left on disk.

    Trying again cannot help, unlike any other refused resume. The id is still
    kept: starting a new chat is the operator's choice, never automatic.
    """
