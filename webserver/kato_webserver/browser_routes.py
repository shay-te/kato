"""A local, same-origin socket owns one isolated browser for its lifetime."""

import logging
from urllib.parse import urlsplit

from flask import Flask, abort, request
from flask_sock import Sock
from simple_websocket import ConnectionClosed

from kato_webserver.browser_session import BrowserSession

_LOG = logging.getLogger(__name__)
_LOCAL = {'127.0.0.1', 'localhost', '::1'}


def register_browser_routes(app: Flask) -> None:
    app.config['SOCK_SERVER_OPTIONS'] = {'max_message_size': 32768, 'ping_interval': 20}

    @app.before_request
    def browser_guard():
        if request.endpoint != 'browser_session':
            return
        scheme = 'https' if request.is_secure else 'http'
        if (request.remote_addr not in _LOCAL or urlsplit(request.host_url).hostname not in _LOCAL
                or request.headers.get('Origin') != f'{scheme}://{request.host}'):
            abort(403)

    @Sock(app).route('/api/browser/session')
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
