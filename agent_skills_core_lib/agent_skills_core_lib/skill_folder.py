"""A skill's folder on disk: read it, fingerprint it, swap it in whole."""

from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from pathlib import Path

from agent_skills_core_lib.agent_skills_core_lib.github_link import SKILL_FILE

_LEFTOVERS = ('.DS_Store', 'Thumbs.db', '__pycache__')


def skill_text(folder: Path) -> str | None:
    try:
        return (folder / SKILL_FILE).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None


def fingerprint(files: dict[str, tuple[bytes, bool]]) -> str:
    digest = hashlib.sha256()
    for path in sorted(files):
        content = files[path][0]
        digest.update(f'{path}\0{len(content)}\0'.encode())
        digest.update(content)
    return digest.hexdigest()


def files_on_disk(folder: Path) -> dict[str, tuple[bytes, bool]]:
    return {
        path.relative_to(folder).as_posix(): (path.read_bytes(), False)
        for path in folder.rglob('*')
        if path.is_file() and not any(part in _LEFTOVERS for part in path.relative_to(folder).parts)
    }


def put_in_place(target: Path, files: dict[str, tuple[bytes, bool]]) -> None:
    """Write next to ``target`` first, then swap: an agent never sees half a skill."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fresh = _beside(target, 'new')
    try:
        for path, (content, runs) in files.items():
            file = fresh / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content)
            if runs:
                file.chmod(0o755)
        old = _move_aside(target)
        try:
            os.rename(fresh, target)
        except OSError:
            if old is not None:
                os.rename(old, target)
            raise
        if old is not None:
            shutil.rmtree(old, ignore_errors=True)
    finally:
        shutil.rmtree(fresh, ignore_errors=True)


def take_away(target: Path) -> None:
    old = _move_aside(target)
    if old is not None:
        shutil.rmtree(old, ignore_errors=True)


def _move_aside(target: Path) -> Path | None:
    if not target.exists():
        return None
    old = _beside(target, 'old')
    os.rename(target, old)
    return old


def _beside(target: Path, what: str) -> Path:
    # A leading dot: the agents' CLIs do not read it as a skill.
    return target.parent / f'.{target.name}.{what}-{uuid.uuid4().hex[:8]}'
