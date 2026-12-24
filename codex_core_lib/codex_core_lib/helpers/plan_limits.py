"""How much of the Codex plan is used, and when each limit resets.

Codex has no command that prints it, but every turn it runs writes the plan's
state into its rollout (``$CODEX_HOME/sessions/**/rollout-*.jsonl``): a
``rate_limits`` object with one entry per window (``used_percent``,
``window_minutes``, ``resets_at`` in epoch seconds) and the credit balance.
The newest such record is the answer. It is as of Codex's last turn, so the
result says when that was.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from codex_core_lib.codex_core_lib.session.history import codex_home

_FILES_TO_READ = 30
_WINDOWS = ('primary', 'secondary')


def codex_plan_limits(sessions_root: Path | str | None = None, env: dict | None = None) -> dict | None:
    """The newest plan state Codex recorded, or None when it recorded none.

    ``{'plan': 'plus', 'as_of': <epoch>, 'windows': [{'minutes', 'used_percent',
    'resets_at'}], 'credits': {'balance', 'unlimited', 'has_credits'} | None}``
    """
    root = Path(sessions_root) if sessions_root is not None else codex_home(env) / 'sessions'
    for path in _newest_rollouts(root):
        found = _last_limits_in(path)
        if found is not None:
            return found
    return None


def _newest_rollouts(root: Path) -> list[Path]:
    try:
        files = [(path.stat().st_mtime, path) for path in root.rglob('rollout-*.jsonl')]
    except OSError:
        return []
    return [path for _, path in sorted(files, reverse=True)[:_FILES_TO_READ]]


def _last_limits_in(path: Path) -> dict | None:
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if '"rate_limits"' not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        limits = _find_rate_limits(record)
        found = _summary(limits, record.get('timestamp') if isinstance(record, dict) else None)
        if found is not None:
            return found
    return None


def _find_rate_limits(value):
    if isinstance(value, dict):
        if isinstance(value.get('rate_limits'), dict):
            return value['rate_limits']
        for item in value.values():
            found = _find_rate_limits(item)
            if found is not None:
                return found
    return None


def _summary(limits, timestamp) -> dict | None:
    if not isinstance(limits, dict):
        return None
    windows = [window for window in (_window(limits.get(name)) for name in _WINDOWS) if window]
    if not windows:
        return None
    credits = limits.get('credits')
    return {
        'plan': str(limits.get('plan_type') or ''),
        'as_of': _epoch(timestamp),
        'windows': windows,
        'credits': {
            'balance': str(credits.get('balance') or '0'),
            'unlimited': credits.get('unlimited') is True,
            'has_credits': credits.get('has_credits') is True,
        } if isinstance(credits, dict) else None,
    }


def _window(value) -> dict | None:
    if not isinstance(value, dict):
        return None
    try:
        return {
            'minutes': int(value['window_minutes']),
            'used_percent': float(value['used_percent']),
            'resets_at': int(value['resets_at']),
        }
    except (KeyError, TypeError, ValueError):
        return None


def _epoch(timestamp) -> float | None:
    if not isinstance(timestamp, str):
        return None
    try:
        return datetime.fromisoformat(timestamp.replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None
