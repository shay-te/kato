import ast
import errno
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask
from werkzeug.exceptions import Forbidden

from kato_webserver import terminal_session
from kato_webserver.terminal_routes import register_terminal_routes
from kato_webserver.terminal_session import TerminalSession
from kato_webserver.posix_terminal import PosixTerminal, _read
from workspace_core_lib.workspace_core_lib.data_layers.data_access.workspace_data_access import (
    WorkspaceDataAccess,
)
from workspace_core_lib.workspace_core_lib.data_layers.service.workspace_service import WorkspaceService


class TerminalPeer(object):
    def __init__(self, *frames):
        self.connected = True
        self.frames = list(frames)
        self.data = b''
        self.messages = []
        self.deadline = time.monotonic() + 12

    def receive(self, timeout):
        if time.monotonic() > self.deadline:
            raise AssertionError(self.data[-500:])
        if self.frames:
            return self.frames.pop(0)

    def send(self, data):
        if isinstance(data, str):
            self.messages.append(data)
            return
        self.data += data
        if b'READY_OK' in self.data:
            self.connected = False


class TerminalTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.app = Flask(__name__)
        self.app.config['WORKSPACE_MANAGER'] = WorkspaceService(WorkspaceDataAccess(root=self.root))
        self.task = self.root / 'A'
        self.task.mkdir()
        register_terminal_routes(self.app)
        self.route = self.app.view_functions['terminal_session'].__wrapped__

    def test_a_missing_terminal_package_is_said_in_the_tab(self):
        # An install older than pywinpty (an editable install never picks up a new
        # dependency) must get words saying what to install, not a dead tab.
        with patch.dict(sys.modules, {'winpty': None}), \
                patch.object(terminal_session, '_PLATFORM_TERMINAL', 'kato_webserver.windows_terminal'), \
                patch.object(os, 'geteuid', return_value=1000, create=True), \
                self.assertLogs('kato_webserver.terminal_routes', 'WARNING'):
            sys.modules.pop('kato_webserver.windows_terminal', None)
            peer = TerminalPeer('80x24')
            self.route(peer, 'A')
        self.assertEqual(len(peer.messages), 1)
        self.assertIn('pywinpty', peer.messages[0])
        self.assertIn('pip install -e ./webserver', peer.messages[0])

    @unittest.skipUnless(os.name == 'posix', 'requires a POSIX user')
    def test_server_running_as_root_cannot_start_a_terminal(self):
        peer = TerminalPeer()
        with patch.object(os, 'geteuid', return_value=0, create=True):
            self.route(peer, 'A')
        self.assertIn('non-root', peer.messages[0])

    def test_guard_rejects_remote_and_forwarded_connections_before_upgrade(self):
        host = 'http://localhost:5050'
        for headers, peer in [
            ({'Origin': 'null'}, '127.0.0.1'), ({'Origin': host}, '192.0.2.1'),
            ({'Origin': host + '1'}, '127.0.0.1'), ({}, '::1'),
            ({'Origin': host, 'Forwarded': 'for=example'}, '::1'),
            ({'Origin': host, 'X-Forwarded-For': '192.0.2.1'}, '127.0.0.1'),
        ]:
            with self.subTest(headers=headers), self.app.test_request_context(
                '/api/sessions/A/terminal', base_url=host, environ_base={'REMOTE_ADDR': peer},
                headers={'Connection': 'Upgrade', 'Upgrade': 'websocket', **headers},
            ):
                with self.assertRaises(Forbidden):
                    self.app.preprocess_request()

    @unittest.skipUnless(os.name == 'posix' and os.geteuid() != 0, 'requires a non-root PTY')
    def test_missing_unsafe_or_linked_directory_never_falls_back_to_server_cwd(self):
        (self.root / 'link').symlink_to(self.task)
        for task in ('missing', '..', 'link'):
            peer = TerminalPeer()
            self.route(peer, task)
            self.assertIn('workspace folder', peer.messages[0])

    @unittest.skipUnless(os.name == 'posix' and os.geteuid() != 0, 'requires a non-root PTY')
    def test_invalid_start_and_resize_close_the_session(self):
        for frames in [(), ('0x10',), (b'pwd',), ('80x25', '90000x20')]:
            with self.subTest(frames=frames), self.assertLogs('kato_webserver.terminal_routes'):
                peer = TerminalPeer(*frames)
                self.route(peer, 'A')
                self.assertIn('retry', peer.messages[0])

    @unittest.skipUnless(os.name == 'posix' and os.geteuid() != 0, 'requires a non-root PTY')
    def test_workspace_removed_between_validation_and_launch(self):
        with self.assertRaises(FileNotFoundError):
            TerminalSession(TerminalPeer('80x24')).run(str(self.root / 'removed'))

    @unittest.skipUnless(os.name == 'posix' and os.geteuid() != 0, 'requires a non-root PTY')
    def test_interactive_shell_resize_input_output_and_disconnect(self):
        command = b'pwd; stty size; echo $$ > shell.pid; env; echo READY""_OK\n'
        peer = TerminalPeer('80x24', '94x32', command + b' ' * 1100)
        with patch.dict(os.environ, SHELL='/bin/sh', PRIVATE_TEST_TOKEN='dont-print-this'):
            self.route(peer, 'A')
        self.assertIn(bytes(self.task), peer.data)
        self.assertIn(b'32 94', peer.data)
        self.assertIn(b'READY_OK', peer.data)
        self.assertNotIn(b'dont-print-this', peer.data)
        pid = int((self.task / 'shell.pid').read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    @unittest.skipUnless(os.name == 'posix' and os.geteuid() != 0, 'requires a non-root PTY')
    def test_shell_exit_and_forced_shutdown(self):
        for command in (b'exit\n', b"trap '' HUP; echo READY\"\"_OK; sleep 2\n"):
            peer = TerminalPeer('80x24', command)
            with patch.dict(os.environ, SHELL='/bin/sh'):
                self.route(peer, 'A')
            self.assertFalse(peer.messages)

    @unittest.skipUnless(os.name == 'nt', 'requires Windows ConPTY')
    def test_windows_shell_resize_and_command_in_task_directory(self):
        (self.task / 'probe.txt').write_text('READY_OK', encoding='utf-8')
        peer = TerminalPeer('80x24', '96x30', b'type probe.txt\r')
        self.route(peer, 'A')
        self.assertIn(b'READY_OK', peer.data)
        self.assertFalse(peer.messages)

    @unittest.skipUnless(os.name == 'posix', 'requires a PTY')
    def test_a_full_pty_never_blocks_paste_or_disconnect(self):
        import tty

        master, slave = os.openpty()
        try:
            tty.setraw(slave)
            terminal = PosixTerminal(master)
            self.assertFalse(os.get_blocking(master))
            for _ in range(128):
                if terminal.write(b'x' * 1024) == 0:
                    return
            self.fail('The unread PTY never applied backpressure')
        finally:
            os.close(slave)
            os.close(master)

    @unittest.skipUnless(os.name == 'posix', 'requires a PTY')
    def test_eof_and_unexpected_read_errors(self):
        master, slave = os.openpty()
        os.close(slave)
        try:
            self.assertEqual(_read(master), b'')
        finally:
            os.close(master)
        # macOS returns an empty read instead of Linux's EIO.
        with patch.object(os, 'read', side_effect=OSError(errno.EIO, 'hangup')):
            self.assertEqual(_read(master), b'')
        with self.assertRaises(OSError) as caught:
            _read(-1)
        self.assertEqual(caught.exception.errno, errno.EBADF)


class TerminalGateTests(unittest.TestCase):
    def test_the_webserver_boots_without_loading_a_platform_terminal(self):
        # create_app imports the terminal routes while kato boots: a terminal
        # package missing there (pywinpty) crashed the whole UI, not one tab.
        code = (
            'import sys; sys.modules["winpty"] = None\n'
            'import kato_webserver.terminal_routes\n'
            'loaded = [m for m in ("kato_webserver.windows_terminal", "kato_webserver.posix_terminal")'
            ' if m in sys.modules]\n'
            'assert not loaded, loaded\n'
        )
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(path for path in sys.path if path))
        result = subprocess.run(
            [sys.executable, '-c', code], env=env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_only_the_terminal_service_owns_the_pty_and_routes_use_the_guard(self):
        owners = {
            'openpty': 'posix_terminal.py', 'shell': 'terminal_session.py',
            'TerminalSession': 'terminal_routes.py', 'Sock': 'local_socket.py',
            'PtyProcess.spawn': 'windows_terminal.py',
        }
        violations = []
        for path in (Path(__file__).parents[1] / 'kato_webserver').rglob('*.py'):
            source = path.read_text(encoding='utf-8')
            if not any(name in source for name in owners):
                continue
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.Call):
                    name = getattr(node.func, 'id', getattr(node.func, 'attr', None))
                    if name == 'spawn':
                        name = ast.unparse(node.func)
                    if name in owners and path.name != owners[name]:
                        violations.append(f'{path}:{node.lineno}')
        self.assertEqual(violations, [])
