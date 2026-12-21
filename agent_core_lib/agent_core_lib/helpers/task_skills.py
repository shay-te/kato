"""Select required skill documents from the index and this task's checkouts."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from agent_core_lib.agent_core_lib.helpers.agent_prompt_utils import task_folder_for
from agent_core_lib.agent_core_lib.helpers.lessons_doc_utils import (
    LESSONS_BUDGET_CHARS,
    existing_skill_path,
    is_skills_index,
    lessons_skills_directory,
)
from agent_core_lib.agent_core_lib.helpers.sandbox_scope import candidate_paths

_LINK = re.compile(r'\[[^\]]+\]\(skills/([\w./-]+\.md)\)')
_REPO = re.compile(r'`([\w.-]+)`')
_MAP = 'workspace-repository-map.md'


def _key(name: str) -> str:
    return name.casefold().replace('_', '-')


def _repositories(cwd: str) -> set[str]:
    # A standalone checkout never authorizes looking through its parent.
    folder = task_folder_for(cwd)
    candidates = Path(folder).iterdir() if folder else [Path(cwd)]
    return {
        _key(repo.name) for repo in candidates
        if not repo.is_symlink() and (repo / '.git').exists()
    }


def _matched_links(index: str, repositories: set[str]) -> dict[str, set[str]]:
    """Map each link to the checkouts it covers. An empty set means shared."""
    shared = {}
    matched = {}
    for line in index.splitlines():
        cells = line.strip().strip('|').split('|')
        if len(cells) != 2:
            continue
        scope, links = (cell.strip() for cell in cells)
        aliases = {_key(name) for name in _REPO.findall(scope)}
        for link in _LINK.findall(links):
            if scope.casefold() == 'every task' or link == _MAP:
                shared[link] = set()
                continue
            owners = repositories & (aliases | {_key(Path(link).stem)})
            if owners:
                matched.setdefault(link, set()).update(owners)
    if not matched:
        return {}
    for link, owners in matched.items():
        shared.setdefault(link, set() if link.endswith('-product.md') else owners)
    return shared


def required_skill_paths(lessons_path: str, cwd: str, *, tool_input=None, reading=False) -> list[str]:
    """Return only the applicable, readable links of an opted-in skills index."""
    if not cwd or not lessons_path:
        return []
    try:
        index = Path(lessons_path).expanduser().read_text(encoding='utf-8')
        if not is_skills_index(index):
            return []
        links = _matched_links(index, _repositories(cwd))
        skills = lessons_skills_directory(lessons_path)
        paths = {}
        size = 0
        for link, owners in links.items():
            path = existing_skill_path(str(skills / link), lessons_path)
            if path and (length := Path(path).stat().st_size):
                paths[path] = owners
                size += length
        # Count early reads even when a large workspace defers individual skills.
        if reading or size <= LESSONS_BUDGET_CHARS:
            return list(paths)
        active = {_key(part) for path in [cwd, *candidate_paths(tool_input)] for part in Path(path).parts}
        if isinstance(tool_input, dict):
            active.update(_key(word) for word in re.findall(r'[\w.-]+', str(tool_input.get('command', ''))))
        return [path for path, owners in paths.items() if not owners or owners & active]
    except (OSError, UnicodeError) as exc:
        logging.getLogger(__name__).warning('Cannot select task skills for %s: %s', cwd, exc)
        return []
