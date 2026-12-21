"""Windows ConPTY adapter for the task terminal."""

import codecs
import os
from contextlib import contextmanager
from pathlib import Path

from winpty import Backend, PtyProcess, WinptyError

_ENV_KEYS = (
    'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'USERPROFILE', 'USERNAME', 'HOMEDRIVE', 'HOMEPATH',
    'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'PATHEXT', 'PROGRAMDATA', 'PROGRAMFILES',
    'PROGRAMFILES(X86)', 'PSMODULEPATH', 'PUBLIC',
)


@contextmanager
def shell(directory, size, env):
    env.update({key: os.environ[key] for key in _ENV_KEYS if key in os.environ})
    system = Path(env['SYSTEMROOT']) / 'System32'
    powershell = system / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    command = [str(powershell), '-NoLogo'] if powershell.is_file() else [str(system / 'cmd.exe')]
    try:
        process = PtyProcess.spawn(command, cwd=directory, dimensions=size, env=env, backend=Backend.ConPTY)
        try:
            yield WindowsTerminal(process)
        finally:
            process.close(force=True)
    except WinptyError as exc:
        raise OSError('Windows could not run the local terminal') from exc


class WindowsTerminal(object):
    """Adapt the Unicode ConPTY stream to the terminal's UTF-8 byte protocol."""

    def __init__(self, process):
        self._process = process
        self._input = codecs.getincrementaldecoder('utf-8')()

    def fileno(self):
        return self._process.fileno()

    def resize(self, size):
        self._process.setwinsize(*size)

    def read(self):
        try:
            return self._process.read(16384).encode()
        except EOFError:
            return b''

    def write(self, data):
        text = self._input.decode(data)
        if text:
            self._process.write(text)
        return len(data)
