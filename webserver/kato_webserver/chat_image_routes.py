"""HTTP route for an image pasted into a task's chat — the chat's thumbnails.

    GET /api/sessions/<task>/chat-image?record=<uuid>&index=<n>
        200  the image's bytes, typed (PNG / JPEG / GIF / WebP only)
        400  a record id or index that cannot be one
        404  no such image in any of the task's Claude transcripts

The chat's replay keeps every image block but drops its bytes (images were most
of a long chat's replay), so a prompt's thumbnail asks for its image here, by
the transcript record's ``uuid`` and the image's position among that record's
images — only once it is drawn. Looked up in every Claude transcript the task
owns (``task_transcripts.claude_transcripts``, the usage dialog's answer), so
an image from an earlier chat of the task is still found. A transcript record
never changes, so the browser may keep the answer.
"""

from __future__ import annotations

from flask import Flask, Response, jsonify, request

from claude_core_lib.claude_core_lib.helpers.transcript_images import find_transcript_image
from kato_webserver.task_transcripts import claude_transcripts

#: A record never changes once written, so neither does its image.
_CACHE_FOR_A_YEAR = 'private, max-age=31536000, immutable'


def register_chat_image_routes(app: Flask) -> None:

    @app.get('/api/sessions/<task_id>/chat-image')
    def get_chat_image(task_id: str):
        record_id = str(request.args.get('record') or '').strip()
        try:
            index = int(request.args.get('index', '0'))
        except ValueError:
            return jsonify({'error': 'index must be a number'}), 400
        if not record_id or index < 0:
            return jsonify({'error': 'record and index are required'}), 400
        image = find_transcript_image(_task_transcripts(app, task_id), record_id, index)
        if image is None:
            return jsonify({'error': f'no such image in the chats of {task_id}'}), 404
        response = Response(image.data, mimetype=image.media_type)
        response.headers['Cache-Control'] = _CACHE_FOR_A_YEAR
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response


def _task_transcripts(app: Flask, task_id: str) -> list[str]:
    return claude_transcripts(
        _lookup(app.config.get('SESSION_MANAGER'), 'get_record', task_id),
        _lookup(app.config.get('WORKSPACE_MANAGER'), 'get', task_id),
    )


def _lookup(owner, method: str, task_id: str):
    """``owner.<method>(task_id)``, or None — a missing service or a failed read
    is "no such task here", never a 500."""
    if owner is None:
        return None
    try:
        return getattr(owner, method)(task_id)
    except Exception:
        return None
