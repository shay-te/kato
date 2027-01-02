"""The model a task's ``kato:model:`` tag selects, remembered per task.

A tag lives on the ticket, but a chat is spawned long after kato last read it —
the operator's next message after the session went idle, a comment run, a
restart. None of those has the ticket in hand. So whenever kato reads a task off
the tracker it records here what the tag selects (:func:`set_task_model_tag`),
and every spawn asks for it by task id (:func:`task_model_tag`).

This is the task's STARTING model, not a lock: the operator's own pick in the
chat's model picker outranks it, exactly as it outranks the configured default.
Removing the tag from the ticket releases it on the next read.

Stored at ``~/.kato/task_model_tags.json`` (override via
``KATO_TASK_MODEL_TAGS_PATH``) as ``{task_id: model}`` so it survives a restart.
Ids match case-insensitively, like the planning-hold store: the tracker and the
UI do not always agree on case.
"""
from __future__ import annotations

from kato_core_lib.helpers.task_tag_value_store import TaskTagValueStore

_store = TaskTagValueStore('task_model_tags.json', env_key='KATO_TASK_MODEL_TAGS_PATH')

#: The model ``task_id``'s tag selects, or ``''`` when it has none.
task_model_tag = _store.get
#: Record (or, with '', release) a task's model; True when that changed it.
set_task_model_tag = _store.set
