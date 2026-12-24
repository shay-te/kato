"""Is the Grok CLI signed in?

Grok has no "status" command, and asking it to answer costs a model call. Its
own README says where a sign-in lives, so this reads that, and runs nothing:

* ``XAI_API_KEY`` (or a ``GROK_DEPLOYMENT_KEY``) in the environment: signed in
  — an API key wins over a browser sign-in.
* ``~/.grok/auth.json``, written by ``grok login``: signed in while it holds a
  credential. No file: signed out — the CLI then answers every prompt with
  "Not signed in".
* An ``auth_provider_command`` in ``~/.grok/config.toml`` mints a token on the
  fly with no ``auth.json``: cannot tell.

Only whether there is a credential is looked at — never the token itself.
``logged_in`` is None when it cannot tell (an unreadable file, an external
auth provider). A caller must never read None as "signed out". A stored token
can still have expired (after 7 days); the CLI refreshes it or asks again.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

#: Environment variables that sign Grok in without ``grok login``.
API_KEY_VARIABLES = ('XAI_API_KEY', 'GROK_DEPLOYMENT_KEY')
LOGIN_COMMAND = 'grok login'


def grok_login_status(environ: dict | None = None, home: Path | None = None) -> dict:
    """``{'logged_in': bool | None, 'method': 'api_key' | 'login' | ''}``."""
    environ = os.environ if environ is None else environ
    if any(str(environ.get(name) or '').strip() for name in API_KEY_VARIABLES):
        return {'logged_in': True, 'method': 'api_key'}
    grok_home = (home or Path.home()) / '.grok'
    try:
        stored = json.loads((grok_home / 'auth.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'logged_in': None if _external_auth(grok_home) else False, 'method': ''}
    except (OSError, ValueError):
        return {'logged_in': None, 'method': ''}
    if isinstance(stored, dict) and stored:
        return {'logged_in': True, 'method': 'login'}
    return {'logged_in': None if _external_auth(grok_home) else False, 'method': ''}


def _external_auth(grok_home: Path) -> bool:
    """An ``auth_provider_command`` mints tokens itself, with no auth.json."""
    try:
        return 'auth_provider_command' in (grok_home / 'config.toml').read_text(encoding='utf-8')
    except (OSError, ValueError):
        return False
