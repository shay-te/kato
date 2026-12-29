"""Persist standalone task prerequisites and release deferred local starts."""

import json
import logging
import threading
from graphlib import CycleError, TopologicalSorter

from utils_core_lib.utils_core_lib.atomic_write import atomic_write_json
from utils_core_lib.utils_core_lib.tick_thread import TickThread
from kato_core_lib.helpers.kato_paths_utils import kato_home_path
from kato_core_lib.helpers.late_binding import provider_for


class TaskDependencies(object):
    """Hold tasks until every prerequisite is done and merged."""

    def __init__(self, queue, workspaces, path=None):
        self._queue = queue
        self._workspaces = provider_for(workspaces)
        self._path = path or kato_home_path('task-dependencies.json', env_key='KATO_TASK_DEPENDENCIES_PATH')
        self._holds = json.loads(self._path.read_text()) if self._path.exists() else {}
        self._lock = threading.RLock()
        self._worker = TickThread(self.tick, interval_seconds=30, name='task-dependencies')
        self._launch = None

    def start(self, launch):
        self._launch = launch
        self._worker.start()

    def stop(self):
        self._worker.stop()

    def snapshot(self):
        with self._lock:
            return {key: dict(depends_on=row['depends_on'], waiting_for=row['waiting_for'])
                    for key, row in self._holds.items()}

    def reason(self, task_id):
        with self._lock:
            row = self._holds.get(task_id)
            return 'Waiting for ' + ', '.join(row['waiting_for']) if row else ''

    def validate(self, ids):
        if not isinstance(ids, list) or any(not isinstance(i, str) or not i for i in ids):
            raise ValueError('Select tasks from the task list.')
        known = {w.task_id for w in self._workspaces().list_workspaces()}
        if set(ids) - known:
            raise ValueError('A selected task is no longer available.')
        return list(dict.fromkeys(ids))

    def set_dependencies(self, task_id, ids, *, launch=None):
        with self._lock:
            selected = self.validate(ids)
            self.validate([task_id])
            graph = {key: row['depends_on'] for key, row in self._holds.items()}
            graph[task_id] = selected
            try:
                TopologicalSorter(graph).prepare()
            except CycleError as exc:
                raise ValueError('A task cannot depend on itself, even indirectly.') from exc
            previous = self._holds.get(task_id, {})
            row = dict(depends_on=selected, waiting_for=selected, launch=launch or previous.get('launch'),
                       created=self._workspaces().get(task_id).created_at_epoch)
            if selected:
                self._save(task_id, row)
            else:
                self._release(task_id, row)

    def _save(self, key, row):
        updated = self._holds.copy()
        if row:
            updated[key] = row
        else:
            updated.pop(key, None)
        atomic_write_json(self._path, updated)
        self._holds = updated

    def _release(self, key, row):
        self._save(key, None)
        if row['launch']:
            try:
                self._launch(key, **row['launch'])
            except Exception:
                self._save(key, row)
                raise

    def tick(self):
        with self._lock:
            pending = self._holds.copy()
        if not pending:
            return
        workspaces = self._workspaces()
        ids = {i for row in pending.values() for i in row['depends_on']}
        records = {i: workspaces.get(i) for i in ids}
        done = self._queue.completed_tasks({
            i: (record.repository_ids, record.created_at_epoch)
            for i, record in records.items() if record and i not in pending
        })
        for key, row in pending.items():
            with self._lock:
                if self._holds.get(key) is not row:
                    continue
                target = workspaces.get(key)
                waiting = [i for i in row['depends_on'] if i not in done]
                if not target or target.created_at_epoch != row['created']:
                    self._save(key, None)
                elif not waiting:
                    try:
                        self._release(key, row)
                    except Exception:
                        logging.getLogger(__name__).exception('Could not release task %s, will retry', key)
                elif waiting != row['waiting_for']:
                    self._save(key, dict(row, waiting_for=waiting))
