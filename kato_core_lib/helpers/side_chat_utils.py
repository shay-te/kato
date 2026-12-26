"""What a side chat's id is: ``<task>~chat<n>``.

A side chat is another chat on the same task, opened in the right-hand pane
and running beside the task's own. It has its own session and history, and
works in the task's folder; every lookup of that folder (or of anything else
that belongs to the TASK) asks ``owning_task``.
"""

from __future__ import annotations

import re

_SIDE_CHAT_ID = re.compile(r'^(?P<task>.+)~chat[1-9][0-9]*$')


def is_side_chat(chat_id: object) -> bool:
    return bool(_SIDE_CHAT_ID.match(str(chat_id or '')))


def owning_task(chat_id: object) -> str:
    """The task ``chat_id`` belongs to — itself, unless it is a side chat."""
    text = str(chat_id or '')
    match = _SIDE_CHAT_ID.match(text)
    return match.group('task') if match else text
