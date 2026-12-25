"""Which models does the ``claude`` CLI offer the signed-in account?

The CLI answers it itself: the ``initialize`` request a persistent chat starts
with returns the list its own ``/model`` menu shows. No message is sent, so it
costs no tokens (about half a second). It is the only source that names every
model the account has, gated ones included, before any was ever run — the
CLI's config file names only the extras on top of the built-in list, so a model
that becomes built in disappears from there.

A CLI that is NOT signed in lists the gated models too, so its answer proves
nothing and is ignored. Never raises: no CLI, an older one or a slow one is an
empty list, and the caller's other sources still apply.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile

OFFERED_MODELS_TIMEOUT_SECONDS = 15.0
_BINARY_ENV_KEY = 'CLAUDE_CLI_BINARY'

_REQUEST = json.dumps({
    'type': 'control_request',
    'request_id': 'offered-models',
    'request': {'subtype': 'initialize'},
}) + '\n'


def offered_model_ids(*, timeout: float = OFFERED_MODELS_TIMEOUT_SECONDS) -> list[str]:
    """The full ids (``claude-fable-5-2``) the account may pick; ``[]`` = unknown."""
    answer = _initialize_answer(timeout)
    if not _signed_in(answer.get('account')):
        return []
    models = answer.get('models')
    if not isinstance(models, list):
        return []
    ids = [
        str(model.get('resolvedModel') or model.get('value') or '')
        for model in models
        if isinstance(model, dict) and not model.get('disabled')
    ]
    return list(dict.fromkeys(model_id for model_id in ids if model_id))


def _initialize_answer(timeout: float) -> dict:
    binary = os.environ.get(_BINARY_ENV_KEY, '').strip() or 'claude'
    try:
        result = subprocess.run(
            [
                binary, '-p', '--input-format', 'stream-json',
                '--output-format', 'stream-json', '--verbose',
                '--no-session-persistence', '--strict-mcp-config',
                # Only a question: none of the operator's hooks should run for it.
                '--settings', '{"disableAllHooks": true}',
            ],
            input=_REQUEST, capture_output=True, text=True, encoding='utf-8',
            errors='replace', timeout=timeout, cwd=tempfile.gettempdir(),
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    for line in result.stdout.splitlines():
        answer = _answer_in(line)
        if answer:
            return answer
    return {}


def _answer_in(line: str) -> dict:
    try:
        event = json.loads(line)
    except ValueError:
        return {}
    if not isinstance(event, dict) or event.get('type') != 'control_response':
        return {}
    outer = event.get('response')
    answer = outer.get('response') if isinstance(outer, dict) else None
    return answer if isinstance(answer, dict) else {}


def _signed_in(account) -> bool:
    """False for no account, or one with neither a token nor an API key."""
    if not isinstance(account, dict) or not account:
        return False
    return account.get('tokenSource') != 'none' or account.get('apiKeySource') not in (None, '', 'none')
