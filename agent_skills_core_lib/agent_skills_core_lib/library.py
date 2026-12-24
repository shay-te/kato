"""Add, update, remove and list skills."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from utils_core_lib.utils_core_lib.atomic_write import atomic_write_json

from agent_skills_core_lib.agent_skills_core_lib.errors import ConfirmationNeeded, SkillError
from agent_skills_core_lib.agent_skills_core_lib.github_archive import GitHubArchive
from agent_skills_core_lib.agent_skills_core_lib.github_link import SKILL_FILE, GitHubLink, parse_github_link
from agent_skills_core_lib.agent_skills_core_lib.skill_folder import (
    files_on_disk, fingerprint, put_in_place, take_away,
)
from agent_skills_core_lib.agent_skills_core_lib.skill_inventory import FROM_FOLDER, skills_on_disk
from agent_skills_core_lib.agent_skills_core_lib.skill_text import cautions, names_used

FROM_GITHUB = 'github'
MAX_FILES = 300
MAX_SKILL_BYTES = 10 * 1024 * 1024
EDITED_HERE = 'You changed its files on this computer. Updating replaces your changes.'

UPDATED = 'updated'
NEWEST = 'newest'


class SkillLibrary:
    """``record_path`` remembers which skills came from which link; a skill it does
    not name was put there by someone else and is never changed or removed."""

    def __init__(self, *, skills_dir, plugins_dir, record_path, archive=None, clock=time.time) -> None:
        self._skills_dir = Path(skills_dir)
        self._plugins_dir = Path(plugins_dir)
        self._record_path = Path(record_path)
        self._archive = archive or GitHubArchive()
        self._clock = clock
        self._lock = threading.Lock()

    def installed(self) -> list[dict]:
        record = self._read_record()
        found = skills_on_disk(self._skills_dir, self._plugins_dir)
        here = {skill['name'] for skill in found}
        for skill in found:
            entry = record.get(skill['name'])
            if skill['source'] != FROM_FOLDER or entry is None:
                continue
            skill.update({
                'source': FROM_GITHUB,
                'source_label': f"{entry['owner']}/{entry['repository']}",
                'url': _link(entry).url,
                'added_at': entry['added_at'],
                'updated_at': entry['updated_at'],
                'checked_at': entry['checked_at'],
                'changed_at': entry.get('changed_at'),
                'cautions': entry.get('cautions', []),
                'missing': [
                    {'name': name, 'url': _link(entry).sibling(folder).url}
                    for name, folder in sorted(entry.get('uses', {}).items()) if name not in here
                ],
            })
        return found

    def add(self, url: str, *, confirmed: bool = False) -> dict:
        link = parse_github_link(url)
        with self._lock:
            record = self._read_record()
            target = self._target(link.name)
            entry = record.get(link.name)
            if target.exists() and (entry is None or _link(entry) != link):
                raise SkillError(f'You already have a skill named “{link.name}”. Remove that one first.')
            return self._fetch(record, link, self._archive.files(link), confirmed=confirmed)

    def update(self, name: str, *, confirmed: bool = False) -> dict:
        with self._lock:
            record = self._read_record()
            link = _link(self._entry(record, name))
            return self._fetch(record, link, self._archive.files(link), confirmed=confirmed)

    def remove(self, name: str) -> None:
        with self._lock:
            record = self._read_record()
            self._entry(record, name)
            try:
                take_away(self._target(name))
            except OSError as exc:
                raise SkillError(f'“{name}” could not be removed: {exc.strerror or exc}') from None
            del record[name]
            self._write_record(record)

    def _fetch(self, record: dict, link: GitHubLink, repository: dict, *, confirmed: bool) -> dict:
        files = _files_of(link, repository)
        text = files[SKILL_FILE][0].decode('utf-8', 'replace')
        entry = record.get(link.name) or {}
        target = self._target(link.name)
        on_disk = fingerprint(files_on_disk(target)) if target.exists() else ''
        fresh = fingerprint(files)
        warnings = cautions(text, files)
        if on_disk != fresh and not confirmed:
            # What was accepted before is not asked again; a new power is.
            reasons = [warning for warning in warnings if warning not in entry.get('cautions', [])]
            if on_disk and on_disk != entry.get('fingerprint'):
                reasons.append(EDITED_HERE)
            if reasons:
                raise ConfirmationNeeded(link.name, reasons)
        now = self._clock()
        if on_disk != fresh:
            try:
                put_in_place(target, files)
            except OSError as exc:
                raise SkillError(f'“{link.name}” could not be saved: {exc.strerror or exc}') from None
        record[link.name] = {
            'owner': link.owner, 'repository': link.repository, 'ref': link.ref, 'folder': link.folder,
            'fingerprint': fresh, 'cautions': warnings, 'uses': _uses(link, text, repository),
            'added_at': entry.get('added_at', now), 'checked_at': now,
            'updated_at': now if on_disk != fresh else entry.get('updated_at', now),
            'changed_at': self._archive.changed_at(link) or entry.get('changed_at'),
        }
        self._write_record(record)
        return {'name': link.name, 'status': UPDATED if on_disk != fresh else NEWEST}

    def _target(self, name: str) -> Path:
        target = self._skills_dir / name
        if target.is_symlink():
            raise SkillError(f'“{name}” is a link to another folder, so it is not changed here.')
        return target

    @staticmethod
    def _entry(record: dict, name: str) -> dict:
        if name not in record:
            raise SkillError(f'“{name}” was not added from a GitHub link here, so it is not changed here.')
        return record[name]

    def _read_record(self) -> dict:
        try:
            saved = json.loads(self._record_path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            # Never written over: that would forget where every skill came from.
            raise SkillError(f'The list of added skills cannot be read: {self._record_path}') from None
        return saved if isinstance(saved, dict) else {}

    def _write_record(self, record: dict) -> None:
        self._record_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self._record_path, record, raise_on_error=True)


def _link(entry: dict) -> GitHubLink:
    return GitHubLink(entry['owner'], entry['repository'], entry['ref'], entry['folder'])


def _files_of(link: GitHubLink, repository: dict) -> dict:
    prefix = f'{link.folder}/' if link.folder else ''
    files = {path[len(prefix):]: file for path, file in repository.items() if path.startswith(prefix)}
    if SKILL_FILE not in files:
        raise SkillError(f'There is no {SKILL_FILE} at that link any more. It may have been moved or deleted: {link.url}')
    if any(part in ('..', '.', '') or '\\' in part or ':' in part for path in files for part in path.split('/')):
        raise SkillError('That skill has a file name that is not safe to save.')
    if len(files) > MAX_FILES or sum(len(content) for content, _ in files.values()) > MAX_SKILL_BYTES:
        raise SkillError('That folder is too large to be one skill. Link to the skill\'s own folder.')
    return files


def _uses(link: GitHubLink, text: str, repository: dict) -> dict[str, str]:
    """Other skills of the same repository this one calls: ``{name: folder}``."""
    ending = f'/{SKILL_FILE}'
    folders = {path[:-len(ending)].rsplit('/', 1)[-1]: path[:-len(ending)]
               for path in repository if path.endswith(ending)}
    folders.pop(link.name, None)
    return {name: folders[name] for name in names_used(text, folders)}
