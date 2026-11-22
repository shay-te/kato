"""An image pasted into a chat, read back out of the Claude transcript.

The chat's replay drops every image's bytes on purpose (one screenshot is
hundreds of KB of base64, and images were most of a long chat's replay) but
keeps the block itself, so the chat knows an image was there. To draw it, the
chat asks for it on its own: by the transcript record's ``uuid`` and the
image's position among that record's images. Nothing is sent until a
thumbnail is actually on screen.

Only the image types the chat accepts are ever answered — never SVG or
anything a browser could run.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from typing import Iterable

#: The image types a chat message may carry (the same list the session checks
#: before writing an image to the CLI).
IMAGE_MEDIA_TYPES = frozenset({'image/png', 'image/jpeg', 'image/gif', 'image/webp'})

#: A transcript record's ``uuid``. Checked before any file is read: it is also
#: the substring every line is matched against.
_RECORD_ID = re.compile(r'^[0-9A-Za-z][0-9A-Za-z-]{7,63}$')

#: More images than one message can hold is not a position worth looking for.
MAX_IMAGE_INDEX = 99


@dataclass(frozen=True)
class TranscriptImage(object):
    media_type: str
    data: bytes


def find_transcript_image(
    transcript_paths: Iterable[str], record_id: str, index: int,
) -> TranscriptImage | None:
    """The ``index``-th image of the record ``record_id``, or None.

    ``transcript_paths`` are searched in order; the first record with that id
    answers (a record id is unique across a task's chats). A line is parsed only
    when it contains the id, so a large transcript costs one pass of substring
    checks.
    """
    record_id = str(record_id or '').strip()
    if not _RECORD_ID.match(record_id):
        return None
    try:
        index = int(index)
    except (TypeError, ValueError):
        return None
    if index < 0 or index > MAX_IMAGE_INDEX:
        return None
    for path in transcript_paths or ():
        record = _record_in(path, record_id)
        if record is not None:
            return _image_of(record, index)
    return None


def _record_in(path: str, record_id: str) -> dict | None:
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            for line in handle:
                if record_id not in line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict) and record.get('uuid') == record_id:
                    return record
    except OSError:
        return None
    return None


def _image_of(record: dict, index: int) -> TranscriptImage | None:
    message = record.get('message')
    content = message.get('content') if isinstance(message, dict) else None
    if not isinstance(content, list):
        return None
    images = [block for block in content if isinstance(block, dict) and block.get('type') == 'image']
    if index >= len(images):
        return None
    source = images[index].get('source')
    if not isinstance(source, dict) or source.get('type') != 'base64':
        return None
    media_type = str(source.get('media_type') or '').strip().lower()
    if media_type not in IMAGE_MEDIA_TYPES:
        return None
    try:
        data = base64.b64decode(str(source.get('data') or ''), validate=True)
    except (binascii.Error, ValueError):
        return None
    if not data:
        return None
    return TranscriptImage(media_type=media_type, data=data)
