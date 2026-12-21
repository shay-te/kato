"""One interactive shell per local terminal tab."""

import os
import re
import select

if os.name == 'nt':
    from kato_webserver.windows_terminal import shell
else:
    from kato_webserver.posix_terminal import shell

_ENV_KEYS = ('HOME', 'USER', 'LOGNAME', 'PATH', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TMPDIR', 'SHELL')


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
