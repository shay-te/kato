"""Every skill the agent finds on this computer, and where each came from."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from agent_skills_core_lib.agent_skills_core_lib.github_link import SKILL_FILE
from agent_skills_core_lib.agent_skills_core_lib.skill_folder import skill_text
from agent_skills_core_lib.agent_skills_core_lib.skill_text import can_be_typed, description_of, head_of

FROM_FOLDER = 'folder'
FROM_ACCOUNT = 'account'
FROM_PLUGIN = 'plugin'
#: Skills the CLI copies down from the signed-in account, and their prefix.
_ACCOUNT_FOLDER = 'synced'
_ACCOUNT_PREFIX = 'anthropic-skills'


def skills_on_disk(skills_dir: Path, plugins_dir: Path) -> list[dict]:
    found = [_described(folder, folder.name, FROM_FOLDER, 'Added by hand') for folder in _folders(skills_dir)]
    for account in _folders(skills_dir / _ACCOUNT_FOLDER):
        found += [_described(folder, f'{_ACCOUNT_PREFIX}:{folder.name}', FROM_ACCOUNT, 'Your Claude account')
                  for folder in _folders(account)]
    for plugin, folder, updated_at in _plugins(plugins_dir):
        found += [_described(skill, f'{plugin}:{skill.name}', FROM_PLUGIN, f'Plugin {plugin}', updated_at)
                  for skill in _folders(folder / 'skills')]
    return sorted((skill for skill in found if skill), key=lambda skill: skill['name'].lower())


def _described(folder: Path, name: str, source: str, source_label: str, updated_at: float | None = None):
    text = skill_text(folder)
    if text is None:
        return None
    head = head_of(text)
    return {
        'name': name, 'description': description_of(head), 'typed': can_be_typed(head),
        'source': source, 'source_label': source_label,
        'updated_at': updated_at or (folder / SKILL_FILE).stat().st_mtime,
    }


def _folders(parent: Path) -> list[Path]:
    try:
        return sorted(path for path in parent.iterdir() if path.is_dir() and not path.name.startswith('.'))
    except OSError:
        return []


def _plugins(plugins_dir: Path):
    try:
        plugins = json.loads((plugins_dir / 'installed_plugins.json').read_text(encoding='utf-8'))['plugins']
        entries = [(str(key).partition('@')[0], entry) for key, versions in plugins.items() for entry in versions]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return
    for name, entry in entries:
        if isinstance(entry, dict) and entry.get('installPath'):
            yield name, Path(str(entry['installPath'])), _epoch(entry.get('lastUpdated'))


def _epoch(text) -> float | None:
    try:
        return datetime.fromisoformat(str(text).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None
