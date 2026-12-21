"""Local POSIX pseudo-terminal with job control."""

import errno
import os
import struct
import subprocess
from contextlib import contextmanager


def _resize(fd, size):
    import fcntl
    import termios

    rows, cols = size
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))


@contextmanager
def shell(directory, size, env):
    master, slave = os.openpty()
    process = None
    try:
        try:
            _resize(slave, size)
            # Reopen the slave after setsid to acquire a controlling tty without
            # running a Python preexec_fn in the threaded server.
            process = subprocess.Popen(
                ['/bin/sh', '-c', 'exec 0<>"$1" >&0 2>&0; exec "$2" -i',
                 'terminal', os.ttyname(slave), env.get('SHELL') or '/bin/sh'],
                stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                cwd=directory, env=env,
            )
        finally:
            os.close(slave)
        yield PosixTerminal(master)
    finally:
        os.close(master)
        if process is not None:
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def _read(master):
    try:
        return os.read(master, 16384)
    except OSError as exc:
        if exc.errno != errno.EIO:
            raise
        # Linux signals the last slave closing with EIO.
        return b''


class PosixTerminal(object):
    """Bound each write so a large paste cannot starve terminal output."""

    def __init__(self, master):
        os.set_blocking(master, False)
        self._master = master

    def fileno(self):
        return self._master

    def resize(self, size):
        _resize(self._master, size)

    def read(self):
        return _read(self._master)

    def write(self, data):
        try:
            return os.write(self._master, data[:1024])
        except BlockingIOError:
            # The slave can fill after select. Retry after draining output.
            return 0
