"""Persist Bedrock conversations, which Converse does not store for callers."""

from base64 import b64decode, b64encode
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from uuid import UUID

from agent_core_lib.agent_core_lib.session import turn_events
from utils_core_lib.utils_core_lib.atomic_write import atomic_write_json
from utils_core_lib.utils_core_lib.file_lock import exclusive_file_lock


def default_sessions_root(env=None):
    values = os.environ if env is None else env
    return Path(values.get('BEDROCK_SESSIONS_ROOT') or Path.home() / '.bedrock-agent' / 'sessions')


def _session_path(session_id, sessions_root):
    return Path(sessions_root or default_sessions_root()) / f'{UUID(session_id).hex}.json'


def lock_conversation(session_id):
    return exclusive_file_lock(_session_path(session_id, None))


def _convert_reasoning_blobs(conversation, convert):
    for message in conversation['messages']:
        for block in message['content']:
            reasoning = block.get('reasoningContent', {})
            if 'redactedContent' in reasoning:
                reasoning['redactedContent'] = convert(reasoning['redactedContent'])


def read_conversation(session_id, *, sessions_root=None):
    conversation = json.loads(_session_path(session_id, sessions_root).read_text(encoding='utf-8'))
    _convert_reasoning_blobs(conversation, b64decode)
    return conversation


def save_conversation(session_id, conversation, *, sessions_root=None):
    serialized = deepcopy(conversation)
    _convert_reasoning_blobs(serialized, lambda data: b64encode(data).decode('ascii'))
    atomic_write_json(_session_path(session_id, sessions_root), serialized, raise_on_error=True)


def load_history_events(agent_session_id, *, max_events=None, sessions_root=None):
    """Return raw chat events in the same shape as the live stream."""
    try:
        conversation = read_conversation(agent_session_id, sessions_root=sessions_root)
        # Saved Bedrock messages do not carry timestamps. Use the transcript's
        # save time to order them alongside workspace setup messages.
        saved_at = _session_path(agent_session_id, sessions_root).stat().st_mtime
    except (FileNotFoundError, ValueError):
        return []
    timestamp = datetime.fromtimestamp(saved_at, tz=timezone.utc).isoformat()
    events = []
    for message in conversation['messages']:
        for block in message['content']:
            if 'text' in block:
                builder = turn_events.user_message if message['role'] == 'user' else turn_events.agent_message
                events.append({**builder(block['text']), 'timestamp': timestamp})
    return events if max_events is None else events[max(0, len(events) - max_events):]
