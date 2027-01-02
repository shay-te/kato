"""What a ticket tag selects, remembered per task.

A chat is spawned long after kato last read its ticket, so each read records
the selection here and every spawn asks by task id. One JSON file per tag,
``{task_id: value}``; ids match ignoring case.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from utils_core_lib.atomic_write import atomic_write_json
from kato_core_lib.helpers.kato_paths_utils import kato_home_path


def _norm(value: object) -> str:
    return str(value or '').strip()


def _key_for(values: dict[str, str], task: str) -> str:
    """The spelling ``task`` is already stored under, else ``task`` itself."""
    wanted = task.lower()
    return next((key for key in values if key.lower() == wanted), task)


class TaskTagValueStore(object):
    def __init__(self, filename: str, *, env_key: str) -> None:
        self._filename = filename
        self._env_key = env_key
        # Read-modify-write against the whole file.
        self._lock = threading.Lock()

    def _path(self) -> Path:
        return kato_home_path(self._filename, env_key=self._env_key)

    def _read(self) -> dict[str, str]:
        path = self._path()
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {_norm(k): _norm(v) for k, v in data.items() if _norm(k) and _norm(v)}

    def get(self, task_id: object) -> str:
        task = _norm(task_id)
        if not task:
            return ''
        values = self._read()
        return values.get(_key_for(values, task), '')

    def set(self, task_id: object, value: object) -> bool:
        """Record (or, with '', release). True when what is stored changed."""
        task = _norm(task_id)
        wanted = _norm(value)
        if not task:
            return False
        with self._lock:
            values = self._read()
            key = _key_for(values, task)
            if values.get(key, '') == wanted:
                return False
            if wanted:
                values[key] = wanted
            else:
                values.pop(key, None)
            path = self._path()
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            atomic_write_json(path, dict(sorted(values.items())))
        return True
