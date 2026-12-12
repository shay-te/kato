"""Can each chat backend actually take a message right now?

Every chat backend (Claude, Codex, Grok, OpenCode) ALWAYS gets a tab in the
chat pane. A tab whose CLI
is missing is not hidden — it opens a setup panel instead of a chat, which
is the only way an operator ever discovers the backend exists. That trade
needs a cheap, honest readiness answer per backend, which is what this is.

The probe is the transport's OWN ``validate_connection()``: it already
carries the actionable install/login text (``npm install -g @openai/codex``,
``codex login``, …), so the UI shows the same words the boot-time validator
would, rather than a second copy that drifts.

Results are cached briefly — the chat pane asks on every mount, and
``which`` + ``<cli> --version`` per mount is real latency for an answer that
changes only when the operator installs something.
"""

from __future__ import annotations

import os
import threading
import time
from concurrent.futures import Future

from agent_core_lib.agent_core_lib.data.agent_backend import AgentBackend


# Long enough that tab-switching costs nothing; short enough that an operator
# who installs the CLI and comes back sees the tab go live without a restart.
PROBE_CACHE_SECONDS = 60.0

_LABELS = {
    AgentBackend.CLAUDE.value: 'Claude',
    AgentBackend.CODEX.value: 'Codex',
    AgentBackend.GROK.value: 'Grok',
    AgentBackend.OPENCODE.value: 'OpenCode',
    AgentBackend.BEDROCK.value: 'Amazon Bedrock',
}

# Backends that offer an interactive chat, in tab order. OpenHands is an API
# client with no session model, so it never gets a chat tab.
CHAT_BACKENDS = (
    AgentBackend.CLAUDE.value,
    AgentBackend.CODEX.value,
    AgentBackend.GROK.value,
    AgentBackend.OPENCODE.value,
    AgentBackend.BEDROCK.value,
)

_cache: dict[tuple[str, str], tuple[float, dict]] = {}
_probes: dict[tuple[str, str], Future] = {}
_lock = threading.Lock()


def backend_label(backend: str) -> str:
    key = str(backend or '').strip().lower()
    return _LABELS.get(key, key.title() or key)


def _build_probe_client(backend: str, binary: str):
    """A throwaway client wired with nothing but the binary path.

    Only ``validate_connection`` is called on it, and that reads the binary
    and nothing else — so none of the per-task config (model, tools, effort)
    is needed, and asking for it would make readiness depend on a fully
    resolved task config the chat pane does not have.
    """
    if backend not in CHAT_BACKENDS:
        return None
    from agent_backend_core_lib.agent_backend_core_lib.client.agent_client_factory import (
        cli_client_class,
        resolve_platform,
    )
    # Every CLI's default binary is its backend name (``claude``, ``grok``, …).
    client_class = cli_client_class(resolve_platform(backend))
    if backend == AgentBackend.BEDROCK.value:
        return client_class(model=os.environ.get('KATO_BEDROCK_MODEL', ''))
    return client_class(binary=binary or backend)


def probe_backend(backend: str, *, binary: str = '', now=None) -> dict:
    """``{'id', 'label', 'ready', 'error'}`` for one backend.

    Never raises: a probe that blows up in an unexpected way is reported as
    not-ready with the exception text, because the alternative is a 500 on
    the endpoint that draws the chat tabs.
    """
    backend = str(backend or '').strip().lower()
    cache_key = (backend, binary)
    clock = now or time.monotonic
    stamp = clock()
    with _lock:
        cached = _cache.get(cache_key)
        if cached and (stamp - cached[0]) < PROBE_CACHE_SECONDS:
            return dict(cached[1])
        pending = _probes.get(cache_key)
        if pending is None:
            owned = Future()
            _probes[cache_key] = owned
    if pending is not None:
        return dict(pending.result())

    try:
        result = _read_probe(backend, binary)
    except BaseException as exc:
        owned.set_exception(exc)
        raise
    else:
        with _lock:
            if _probes.get(cache_key) is owned:
                _cache[cache_key] = (stamp, dict(result))
        owned.set_result(result)
        return dict(result)
    finally:
        with _lock:
            if _probes.get(cache_key) is owned:
                del _probes[cache_key]


def _read_probe(backend: str, binary: str) -> dict:
    # ``logged_in``: None when it cannot be told (or does not apply) — never
    # read as signed out.
    result = {'id': backend, 'label': backend_label(backend), 'ready': False, 'error': '', 'logged_in': None}
    try:
        client = _build_probe_client(backend, binary)
        if client is None:
            result['error'] = f'unknown agent backend {backend!r}'
        else:
            client.validate_connection()
            result['ready'] = True
            result['logged_in'] = _logged_in(backend, binary)
    except Exception as exc:  # noqa: BLE001 - reported, never raised
        result['error'] = str(exc).strip() or exc.__class__.__name__
    return result


def _logged_in(backend: str, binary: str) -> bool | None:
    """Whether an installed CLI is signed in: installed is not usable, and a
    new user who never ran its login otherwise finds out at the first task.
    Only Claude can say so cheaply."""
    if backend != AgentBackend.CLAUDE.value:
        return None
    from claude_core_lib.claude_core_lib.helpers.auth_status import claude_login_status
    return claude_login_status(binary or 'claude')['logged_in']


def _configured_binary(backend: str) -> str:
    """What kato would actually launch for ``backend`` — settings included.

    Never raises: readiness must degrade to the bare CLI name, not 500 the
    endpoint that draws the chat tabs.
    """
    try:
        from kato_core_lib.helpers.agent_version_utils import binary_for_backend
        return binary_for_backend(backend)
    except Exception:
        return ''


def probe_chat_backends(binaries: dict | None = None, *, wired=()) -> list[dict]:
    """Readiness for every chat backend, in tab order.

    ``binaries`` is an OVERRIDE, not the source of truth. It used to be the
    only input, read from ``app.config['AGENT_BINARIES']`` — a key nothing in
    production ever set, so every probe ran against a bare ``claude`` on PATH
    and an operator who had already pointed ``KATO_CLAUDE_BINARY`` at an
    absolute path still got "Claude isn't set up on this host" on a host where
    the CLI was installed and working. Anything the caller does not name now
    falls back to the configured binary, which is the same answer the version
    probe and ``/api/config-status`` give.
    """
    resolved = binaries or {}
    bedrock_wired = AgentBackend.BEDROCK.value in wired
    return [
        probe_backend(
            backend,
            binary=(
                str(resolved.get(backend, '') or '').strip()
                or _configured_binary(backend)
            ),
        )
        for backend in CHAT_BACKENDS
        if backend != AgentBackend.BEDROCK.value or bedrock_wired
    ]


def readiness_error(backend: str, binary: str = '') -> str:
    """Why ``backend``'s CLI cannot take a message, read FRESH ('' = it can).

    The transport's own words (the install and sign-in commands included), for
    a screen that asks again while the operator installs something — the
    cached probe would hold the old answer for a minute.
    """
    key = str(backend or '').strip().lower()
    try:
        client = _build_probe_client(key, binary)
        if client is None:
            return f'unknown agent backend {key!r}'
        client.validate_connection()
    except Exception as exc:  # noqa: BLE001 - reported, never raised
        return str(exc).strip() or exc.__class__.__name__
    return ''


def reset_probe_cache() -> None:
    """Drop memoised results — used by tests and after a settings save."""
    with _lock:
        _cache.clear()
        # Let existing callers finish, but require the next caller to probe afresh.
        _probes.clear()
