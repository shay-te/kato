"""A local, same-origin socket owns one isolated browser for its lifetime."""

import logging

from flask import Flask
from simple_websocket import ConnectionClosed

from kato_webserver.browser_session import BrowserSession
from kato_webserver.local_socket import local_socket

_LOG = logging.getLogger(__name__)


def register_browser_routes(app: Flask) -> None:
    @local_socket(app, '/api/browser/session')
    def browser_session(socket):
        try:
            BrowserSession(socket).run()
        except ConnectionClosed:
            if socket.connected:
                socket.send('{"error":"Chrome disconnected. Reload to start a new session."}')
        except FileNotFoundError:
            socket.send('{"error":"Install Chrome or Chromium on this computer, then reload the pane."}')
        except (OSError, RuntimeError, ValueError, StopIteration):
            _LOG.exception('Local browser session failed')
            socket.send('{"error":"The local browser could not load this page. Reload or open it externally."}')
