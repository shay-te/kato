"""One interactive shell per local terminal tab."""

import importlib
import os
import re
import select

_ENV_KEYS = ('HOME', 'USER', 'LOGNAME', 'PATH', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TMPDIR', 'SHELL')

# Loaded when a terminal opens, never at import: the webserver imports this module
# while it boots, and an install older than a terminal dependency (pywinpty on
# Windows; an editable install does not pick up new ones) took the WHOLE UI down.
_PLATFORM_TERMINAL = 'kato_webserver.windows_terminal' if os.name == 'nt' else 'kato_webserver.posix_terminal'
_PACKAGE_OF_MODULE = {'winpty': 'pywinpty'}


class TerminalUnavailable(Exception):
    """This installation cannot open a terminal; the message says what to do."""


def _platform_shell():
    try:
        return importlib.import_module(_PLATFORM_TERMINAL).shell
    except ImportError as exc:
        package = _PACKAGE_OF_MODULE.get(exc.name, exc.name)
        raise TerminalUnavailable(
            f'The terminal needs the {package} package, which kato\'s Python does not have. '
            'Run `pip install -e ./webserver` with that Python, then restart kato.'
        ) from exc


def _dimensions(size):
    match = isinstance(size, str) and re.fullmatch(r'([1-9][0-9]{0,3})x([1-9][0-9]{0,3})', size)
    if not match:
        raise ValueError('Invalid terminal dimensions')
    cols, rows = map(int, match.groups())
    return rows, cols


class TerminalSession(object):
    """Relay binary keystrokes and output, reserving text frames for window sizes."""

    def __init__(self, socket):
        self._socket = socket

    def run(self, directory):
        shell = _platform_shell()
        size = _dimensions(self._socket.receive(timeout=10))
        env = {key: os.environ[key] for key in _ENV_KEYS if key in os.environ}
        env['TERM'] = 'xterm-256color'
        with shell(directory, size, env) as terminal:
            pending = b''
            while self._socket.connected:
                if not pending:
                    frame = self._socket.receive(timeout=0)
                    if isinstance(frame, bytes):
                        pending = frame
                    elif frame is not None:
                        terminal.resize(_dimensions(frame))
                readable, writable, _ = select.select([terminal], [terminal] if pending else [], [], 0.025)
                if readable:
                    data = terminal.read()
                    if not data:
                        return
                    self._socket.send(data)
                if writable:
                    pending = pending[terminal.write(pending):]
