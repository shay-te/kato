"""The effort a task's ``kato:agent_effort:`` tag selects, remembered per task."""
from kato_core_lib.helpers.task_tag_value_store import TaskTagValueStore

_store = TaskTagValueStore('task_effort_tags.json', env_key='KATO_TASK_EFFORT_TAGS_PATH')

task_effort_tag = _store.get
set_task_effort_tag = _store.set
