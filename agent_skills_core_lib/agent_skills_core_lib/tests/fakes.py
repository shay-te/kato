"""GitHub, answering with a real archive built from a dict of files."""

from __future__ import annotations

import io
import tarfile

FEED = '<feed><updated>2020-01-01T00:00:00Z</updated><entry><updated>2026-12-14T16:37:01Z</updated></entry></feed>'
FEED_EPOCH = 1797266221.0


def archive_of(files: dict, *, top: str = 'skills-main', symlinks: dict | None = None) -> bytes:
    """``files``: path → text, or (text, True) for an executable one."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w:gz') as archive:
        folder = tarfile.TarInfo(top)
        folder.type = tarfile.DIRTYPE
        archive.addfile(folder)
        for path, value in files.items():
            text, runs = value if isinstance(value, tuple) else (value, False)
            info = tarfile.TarInfo(f'{top}/{path}')
            info.size, info.mode = len(text.encode()), 0o755 if runs else 0o644
            archive.addfile(info, io.BytesIO(text.encode()))
        for path, to in (symlinks or {}).items():
            info = tarfile.TarInfo(f'{top}/{path}')
            info.type, info.linkname = tarfile.SYMTYPE, to
            archive.addfile(info)
    return out.getvalue()


class _Response:
    def __init__(self, status: int, content: bytes) -> None:
        self.status_code, self._content = status, content

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_content(self, size):
        for start in range(0, len(self._content), size):
            yield self._content[start:start + size]


class FakeGitHub:
    """Pass ``get`` to ``GitHubArchive``; change ``files`` to publish a new version."""

    def __init__(self, files: dict) -> None:
        self.files, self.symlinks = files, {}
        self.status, self.feed_status, self.feed = 200, 200, FEED
        self.error = None
        self.raw = None
        self.asked: list[str] = []

    def get(self, url, *, timeout, stream):
        self.asked.append(url)
        if self.error:
            raise self.error
        if url.endswith('.atom'):
            return _Response(self.feed_status, self.feed.encode())
        return _Response(self.status, archive_of(self.files, symlinks=self.symlinks) if self.raw is None else self.raw)
