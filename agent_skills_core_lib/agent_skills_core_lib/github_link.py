"""A link to a skill on GitHub → which folder of which repository."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

from agent_skills_core_lib.agent_skills_core_lib.errors import SkillError

SKILL_FILE = 'SKILL.md'
EXAMPLE = 'https://github.com/<owner>/<repository>/blob/main/<folder>/SKILL.md'
_NAME = re.compile(r'(?!\.+$)[A-Za-z0-9._-]+')
#: Also the folder it is installed in and what is typed after the slash.
_SKILL_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')


@dataclass(frozen=True)
class GitHubLink:
    owner: str
    repository: str
    ref: str
    #: The skill's folder in the repository ('' = the repository itself).
    folder: str

    @property
    def name(self) -> str:
        return self.folder.rsplit('/', 1)[-1] if self.folder else self.repository

    @property
    def url(self) -> str:
        path = '/'.join(part for part in (self.folder, SKILL_FILE) if part)
        return f'https://github.com/{self.owner}/{self.repository}/blob/{quote(self.ref)}/{quote(path)}'

    def sibling(self, folder: str) -> 'GitHubLink':
        return GitHubLink(self.owner, self.repository, self.ref, folder)


def parse_github_link(url: str) -> GitHubLink:
    """The page of a SKILL.md, or of the folder that holds one."""
    text = str(url or '').strip()
    try:
        parts = urlsplit(text)
        host = (parts.hostname or '').lower()
    except ValueError:
        raise SkillError(f'That is not a link. Paste one like {EXAMPLE}') from None
    if parts.scheme != 'https' or host not in ('github.com', 'www.github.com'):
        raise SkillError(f'Only GitHub links work here. Paste one like {EXAMPLE}')
    # GitHub's own share links can carry the path as one encoded piece (%2F).
    pieces = [piece for piece in unquote(parts.path).split('/') if piece]
    if len(pieces) < 4 or pieces[2] not in ('blob', 'tree'):
        raise SkillError(f'Link to one skill, not to a whole repository: open its {SKILL_FILE} on GitHub '
                         f'and copy that address, like {EXAMPLE}')
    owner, repository, kind, ref, *folder = pieces
    if kind == 'blob':
        if not folder or folder[-1] != SKILL_FILE:
            raise SkillError(f'That file is not a skill. Open the skill\'s {SKILL_FILE} and copy that address.')
        folder = folder[:-1]
    if not all(_NAME.fullmatch(piece) for piece in (owner, repository, ref)) or '..' in folder or '.' in folder:
        raise SkillError(f'That link cannot be read. Paste one like {EXAMPLE}')
    link = GitHubLink(owner, repository, ref, '/'.join(folder))
    if not _SKILL_NAME.fullmatch(link.name):
        raise SkillError(f'“{link.name}” cannot be a skill\'s name: use letters, digits, - and _.')
    return link
