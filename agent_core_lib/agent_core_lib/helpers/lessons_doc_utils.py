from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from agent_core_lib.agent_core_lib.helpers.cached_file_render import (
    cached_file_render,
)

_TIMESTAMP_PATTERN = re.compile(r'^<!-- last_compacted:.*-->$')
_SKILLS_INDEX_MARKER = '<!-- skills-index -->'
SHARED_SKILLS_DIRECTORY_ENV = 'AGENT_SHARED_SKILLS_DIRECTORY'
_SKILLS_INDEX_ROUTING = (
    'Put rules that every task needs in the shared conventions skill. '
    'Edit lessons.md only to keep the skills index up to date.\n\n'
    'After the index, read the applicable product and workspace repository map. '
    'Read each repository skill before working in that repository. Reuse unchanged reads. '
    'In writable tasks only, near completion, maintain a short Project Overview in each '
    'affected repository skill: purpose, responsibilities, consumers, dependencies and '
    'where to start. Keep cross-repo links in workspace-repository-map.md. '
    'Keep users, business workflows and confirmed decisions in one <product>-product.md '
    'per product. Reuse existing files. When missing, create them only for a confirmed '
    'scope. Index each with a row like | Product `shop-api`, `shop-web` | '
    '[Shop](skills/shop-product.md) | or | Repo `shop-api` | [API](skills/shop-api.md) |. '
    'Update only facts established or changed by this task. Preserve manual rules and '
    'lessons. Never include secrets, personal data, private URLs or ticket transcripts. '
    'Leave uncertain details out. Respect read-only and approval restrictions.'
)
_LEGACY_RULE_ROUTING = 'Put a rule in lessons.md only if every task needs it.'

# The background filing prompt still uses this budget.
LESSONS_BUDGET_CHARS = 80_000

_LESSONS_DIRECTIVE_TEMPLATE = (
    'Lessons index: {path} (about {size_kb:.1f} KB)\n'
    'BEFORE YOUR FIRST OTHER TOOL CALL, use the Read tool to read this '
    'file — all of it. Every other tool is blocked until every line has '
    'been read. Then read only the skill files in {skills_dir} whose '
    'rows in the index table match the task. Resolve the index\'s skills/ '
    'links from the skills folder named here. Never read the whole folder. '
    'Follow the shared rules and the relevant skills for this task.\n'
    '\n'
    'Record each durable rule once, in the skill file for its area. '
    '{rule_routing} For a repository or '
    'topic with no skill, create a skill file in {skills_dir} with YAML front '
    'matter and add a row to the lessons.md table. When referring to a '
    'section in another file, name the file too, for example '
    '(see "Secrets at boot" in skills/admin-backend.md).\n'
    '\n'
    'Before writing, Grep lessons.md and the whole skills folder for '
    'the same rule. Update it where it belongs or leave it as is. '
    'Replace superseded wording instead of leaving a second version. '
    'Edit at most once per file per task, near the end. Re-read each '
    'existing file immediately before editing it.\n'
    '\n'
    'Apply the size budget to each file: keep lessons.md a short index '
    'and each skill focused on its area. Merge or cut rather than grow. '
    'Write the durable rule, not the story of the incident.\n'
    '\n'
    'Outside the task folder, use only Read, Edit and Grep by absolute '
    'path on the lessons index or under {skills_dir}. Read and Grep '
    'are allowed throughout the skills folder, subject to the reading '
    'order above. Edit only the skill a rule belongs to and update '
    'lessons.md as directed above. Never cd into these locations '
    'or run shell commands against them. You must NEVER run git on '
    'the lessons index or skills folder.\n'
)


def lessons_skills_directory(path: str | Path) -> Path:
    """Resolve the shared skills folder, defaulting to the index's sibling."""
    override = os.environ.get(SHARED_SKILLS_DIRECTORY_ENV, '').strip()
    if override:
        return Path(override).expanduser().absolute()
    return Path(path).expanduser().absolute().with_name('skills')


def shared_skill_edit_path(tool_name: str, tool_input: dict, lessons_path: str) -> str:
    """Return the exact path eligible for automatic edits to shared skills."""
    if tool_name != 'Edit' or not isinstance(tool_input, dict):
        return ''
    if not isinstance(lessons_path, str) or not lessons_path.strip():
        return ''
    if tool_input.keys() - {'file_path', 'old_string', 'new_string', 'replace_all'}:
        return ''
    raw_path = tool_input.get('file_path')
    return existing_skill_path(raw_path, lessons_path)


def existing_skill_path(raw_path: object, lessons_path: str) -> str:
    """Accept only existing Markdown files without redirects inside the skills folder."""
    if not isinstance(raw_path, str) or not raw_path or raw_path != raw_path.strip():
        return ''
    try:
        target = Path(raw_path)
        if not target.is_absolute() or target.suffix.lower() != '.md':
            return ''
        skills = lessons_skills_directory(lessons_path)
        relative = target.relative_to(skills)
        if any(part.startswith('.') or ':' in part or part.endswith((' ', '.'))
               for part in relative.parts):
            return ''
        real_target = target.resolve(strict=True)
        if real_target != skills.parent.resolve(strict=True) / skills.name / relative:
            return ''
        return raw_path if real_target.is_file() else ''
    except (OSError, RuntimeError, ValueError):
        return ''


def is_skills_index(text: str) -> bool:
    """Whether the document is marked as a skills-only index."""
    return _strip_timestamp_header(text).startswith(_SKILLS_INDEX_MARKER)


def read_lessons_file(
    path: str,
    *,
    logger: logging.Logger | None = None,
) -> str:
    path = str(path or '').strip()
    if not path:
        return ''
    skills_directory = lessons_skills_directory(path)

    def render(file_path: Path) -> str:
        # A blank index must not inject a Read directive.
        try:
            raw = file_path.read_text(encoding='utf-8')
        except OSError as exc:
            if logger is not None:
                logger.warning('failed to read lessons file at %s: %s', file_path, exc)
            return ''
        body = _strip_timestamp_header(raw)
        if not body.strip():
            return ''
        return _LESSONS_DIRECTIVE_TEMPLATE.format(
            path=file_path.absolute(),
            skills_dir=skills_directory,
            size_kb=len(raw.encode('utf-8')) / 1000,
            rule_routing=_SKILLS_INDEX_ROUTING if is_skills_index(body) else _LEGACY_RULE_ROUTING,
        )

    return cached_file_render(path, render, variant=str(skills_directory))


def _strip_timestamp_header(text: str) -> str:
    if not text:
        return ''
    lines = text.splitlines()
    if lines and _TIMESTAMP_PATTERN.match(lines[0]):
        return '\n'.join(lines[1:]).lstrip('\n')
    return text
