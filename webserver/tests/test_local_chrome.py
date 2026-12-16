"""Exercise the browser process boundary with isolated profile directories."""

import json
import os
import subprocess
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from kato_webserver.local_chrome import chrome_executable, local_chrome


class ChromeTarget(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps([{'type': 'page', 'id': 'session-1'}]).encode())


class ChromeProcess(object):
    """Stand in at the external process boundary for early exit and stalled shutdown."""

    def __init__(self, port):
        self.port = port
        self.started = False
        self.stopped = False
        self.killed = False
        self.profile = None

    def launch(self, args, **options):
        self.profile = Path(next(arg.split('=', 1)[1] for arg in args if arg.startswith('--user-data-dir=')))
        return self

    def poll(self):
        if not self.port:
            return 1
        if self.started:
            (self.profile / 'DevToolsActivePort').write_text(str(self.port))
        self.started = True
        return None

    def terminate(self):
        self.stopped = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        if timeout:
            raise subprocess.TimeoutExpired('chrome', timeout)


class ChromeSocket(object):
    def __init__(self, url):
        self.url = url
        self.connected = True

    def close(self):
        self.connected = False


class LocalChromeTests(unittest.TestCase):
    def test_finds_windows_chrome_outside_path_and_handles_missing_browser(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {'LOCALAPPDATA': root}):
            path = Path(root) / 'Google/Chrome/Application/chrome.exe'
            path.parent.mkdir(parents=True)
            path.touch(mode=0o755)
            with patch('kato_webserver.local_chrome.shutil.which', lambda name: name if name == str(path) else None):
                self.assertEqual(chrome_executable(), str(path))
            with patch('kato_webserver.local_chrome.shutil.which', lambda name: None):
                self.assertRaises(FileNotFoundError, chrome_executable)

    def test_unexpected_chrome_exit_removes_profile(self):
        process = ChromeProcess(None)
        with patch('kato_webserver.local_chrome.shutil.which', str), patch('subprocess.Popen', process.launch):
            with self.assertRaisesRegex(RuntimeError, 'did not start'), local_chrome():
                self.fail('A failed launch must not open a browser')
        self.assertFalse(process.profile.exists())

    def test_socket_and_temporary_profiles_released_even_if_shutdown_stalls(self):
        with HTTPServer(('127.0.0.1', 0), ChromeTarget) as server:
            port = server.server_port
            for disconnect in (True, False):
                process = ChromeProcess(port)
                thread = Thread(target=server.handle_request, daemon=True)
                thread.start()
                with patch('kato_webserver.local_chrome.shutil.which', str), patch('subprocess.Popen', process.launch), \
                        patch('kato_webserver.local_chrome.Client.connect', ChromeSocket), local_chrome() as chrome:
                    self.assertTrue(process.profile.is_dir())
                    self.assertEqual(chrome.url, f'ws://127.0.0.1:{port}/devtools/page/session-1')
                    if disconnect:
                        chrome.close()
                thread.join(timeout=2)
                self.assertFalse(chrome.connected)
                self.assertTrue(process.stopped and process.killed)
                self.assertFalse(process.profile.exists())
