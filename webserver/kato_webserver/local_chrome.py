"""Own Chrome and its disposable profile for a single preview tab."""

import json
import os
import shutil
import subprocess
import time
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory

from simple_websocket import Client


def chrome_executable():
    paths = ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', 'chrome.exe',
             '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
             '/Applications/Chromium.app/Contents/MacOS/Chromium']
    for root in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
        if os.environ.get(root):
            paths.append(str(Path(os.environ[root]) / 'Google/Chrome/Application/chrome.exe'))
    for path in paths:
        if executable := shutil.which(path):
            return executable
    raise FileNotFoundError('Chrome or Chromium is required for Google Search')


def _connect(profile, process):
    port_file = Path(profile) / 'DevToolsActivePort'
    deadline = time.monotonic() + 12
    while process.poll() is None and time.monotonic() < deadline:
        if port_file.exists() and (lines := port_file.read_text().splitlines()):
            break
        time.sleep(0.05)
    else:
        raise RuntimeError('Chrome did not start')
    port = int(lines[0])
    connection = HTTPConnection('127.0.0.1', port, timeout=4)
    try:
        connection.request('GET', '/json/list')
        pages = json.load(connection.getresponse())
    finally:
        connection.close()
    page = next(item for item in pages if item['type'] == 'page')
    return Client.connect(f"ws://127.0.0.1:{port}/devtools/page/{page['id']}")


@contextmanager
def local_chrome():
    executable = chrome_executable()
    with TemporaryDirectory(prefix='browser-profile-') as profile:
        process = subprocess.Popen([
            executable, '--headless', '--no-first-run', '--no-default-browser-check',
            '--disable-background-networking', '--disable-extensions', '--disable-sync',
            '--remote-debugging-port=0', f'--user-data-dir={profile}', 'about:blank',
        ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            chrome = _connect(profile, process)
            try:
                yield chrome
            finally:
                if chrome.connected:
                    chrome.close()
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
