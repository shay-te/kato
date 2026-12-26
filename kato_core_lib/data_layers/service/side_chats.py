"""Side chats: more chats on a task, running beside its own.

They are kept by a session manager of their own, so nothing that walks the
tasks (the tab list, cleanup, restart resume, Done) ever sees one, and nothing
a side chat does can touch the task's own chat record. This class puts both
behind the one session-manager face everything else already uses: a side
chat's id goes to the side chats, every other call is the task's as before.
"""

from __future__ import annotations

from kato_core_lib.helpers.side_chat_utils import is_side_chat, owning_task

# Side chats run on Claude.
_BACKEND = 'claude'


class SessionsWithSideChats(object):
    def __init__(self, tasks, side_chats) -> None:
        self._tasks = tasks
        self._side_chats = side_chats

    def __getattr__(self, name):
        # Everything about tasks: list_records, done callback, workspaces…
        return getattr(self._tasks, name)

    def _owner_of(self, chat_id):
        return self._side_chats if is_side_chat(chat_id) else self._tasks

    def backend_for(self, task_id: str) -> str:
        if is_side_chat(task_id):
            return _BACKEND
        resolver = getattr(self._tasks, 'backend_for', None)
        return resolver(task_id) if callable(resolver) else _BACKEND

    def get_session(self, task_id: str):
        return self._owner_of(task_id).get_session(task_id)

    def get_record(self, task_id: str):
        return self._owner_of(task_id).get_record(task_id)

    def start_session(self, *args, **kwargs):
        task_id = kwargs.get('task_id') or (args[0] if args else '')
        if is_side_chat(task_id):
            kwargs.pop('agent_backend', None)
        return self._owner_of(task_id).start_session(*args, **kwargs)

    def save_record(self, record):
        return self._owner_of(getattr(record, 'task_id', '')).save_record(record)

    def update_status(self, task_id: str, *args, **kwargs):
        return self._owner_of(task_id).update_status(task_id, *args, **kwargs)

    def terminate_session(self, task_id: str, **kwargs):
        # Removing a task (its record and all) removes its side chats with it.
        if kwargs.get('remove_record') and not is_side_chat(task_id):
            for record in self.side_records(task_id):
                self._side_chats.terminate_session(record.task_id, remove_record=True)
        return self._owner_of(task_id).terminate_session(task_id, **kwargs)

    def side_records(self, task_id: str = '') -> list:
        """The side chats' records — of one task, or of every task."""
        wanted = str(task_id or '').casefold()
        return [
            record for record in self._side_chats.list_records()
            if not wanted or owning_task(record.task_id).casefold() == wanted
        ]

    def shutdown(self):
        try:
            self._side_chats.shutdown()
        finally:
            self._tasks.shutdown()


def side_records(session_manager, task_id: str = '') -> list:
    """``session_manager``'s side chat records; none when it keeps no side chats."""
    lister = getattr(session_manager, 'side_records', None)
    return list(lister(task_id)) if callable(lister) else []
