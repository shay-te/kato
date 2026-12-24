"""Download a public GitHub repository's files, in memory.

The archive address, not the REST API: the API answers 60 calls an hour per
internet address (shared by a whole office), the archive has no such limit, and
one download also shows the other skills of the repository.
"""

from __future__ import annotations

import io
import re
import tarfile
from datetime import datetime
from urllib.parse import quote

import requests

from agent_skills_core_lib.agent_skills_core_lib.errors import SkillError
from agent_skills_core_lib.agent_skills_core_lib.github_link import GitHubLink

MAX_DOWNLOAD_BYTES = 60 * 1024 * 1024
MAX_UNPACKED_BYTES = 300 * 1024 * 1024
_CHUNK = 256 * 1024
_FEED_BYTES = 512 * 1024
_ENTRY_TIME = re.compile(r'<entry>.*?<updated>([^<]+)</updated>', re.DOTALL)


class GitHubArchive:
    def __init__(self, *, get=requests.get, timeout: int = 30) -> None:
        self._get = get
        self._timeout = timeout

    def files(self, link: GitHubLink) -> dict[str, tuple[bytes, bool]]:
        """``{path in the repository: (content, is executable)}``; symlinks are left out."""
        where = f'{link.owner}/{link.repository}'
        url = f'https://codeload.github.com/{where}/tar.gz/{quote(link.ref)}'
        status, content = self._read(url, MAX_DOWNLOAD_BYTES)
        if status == 404:
            raise SkillError(f'GitHub has no public {where} with a branch or tag “{link.ref}”. '
                             'A private repository cannot be read.')
        if status != 200:
            raise SkillError(f'GitHub answered {status} for {where}. Try again in a few minutes.')
        try:
            return _unpack(content)
        except (tarfile.TarError, OSError, EOFError):
            raise SkillError(f'What GitHub sent for {where} could not be opened. Try again.') from None

    def changed_at(self, link: GitHubLink) -> float | None:
        """When the skill's folder last changed on GitHub; ``None`` when it cannot be told."""
        path = quote('/'.join(part for part in (link.ref, link.folder) if part))
        try:
            status, content = self._read(
                f'https://github.com/{link.owner}/{link.repository}/commits/{path}.atom', _FEED_BYTES)
            found = _ENTRY_TIME.search(content.decode('utf-8', 'replace')) if status == 200 else None
            return datetime.fromisoformat(found.group(1).strip().replace('Z', '+00:00')).timestamp() if found else None
        except (SkillError, ValueError):
            return None

    def _read(self, url: str, limit: int) -> tuple[int, bytes]:
        try:
            with self._get(url, timeout=self._timeout, stream=True) as response:
                content = bytearray()
                for chunk in response.iter_content(_CHUNK):
                    content += chunk
                    if len(content) > limit:
                        raise SkillError('That repository is too large to download for one skill.')
                return response.status_code, bytes(content)
        except requests.RequestException as exc:
            raise SkillError(f'GitHub could not be reached ({type(exc).__name__}). '
                             'Check the internet connection and try again.') from None


def _unpack(content: bytes) -> dict[str, tuple[bytes, bool]]:
    files: dict[str, tuple[bytes, bool]] = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(content), mode='r:gz') as archive:
        for member in archive:
            # The first folder is GitHub's own "<repository>-<ref>".
            path = member.name.partition('/')[2]
            if not member.isfile() or not path:
                continue
            total += member.size
            if total > MAX_UNPACKED_BYTES:
                raise SkillError('That repository is too large to download for one skill.')
            files[path] = (archive.extractfile(member).read(), bool(member.mode & 0o100))
    return files
