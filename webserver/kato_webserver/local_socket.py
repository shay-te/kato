"""Register WebSocket routes restricted to the local UI before upgrading."""

from urllib.parse import urlsplit

from flask import abort, request
from flask_sock import Sock

_LOCAL = {'127.0.0.1', 'localhost', '::1'}


def local_socket(app, path):
    app.config['SOCK_SERVER_OPTIONS'] = {'max_message_size': 32768, 'ping_interval': 20}

    def register(handler):
        @app.before_request
        def guard():
            if request.endpoint != handler.__name__:
                return
            scheme = 'https' if request.is_secure else 'http'
            if (request.remote_addr not in _LOCAL or urlsplit(request.host_url).hostname not in _LOCAL
                    or request.headers.get('Origin') != f'{scheme}://{request.host}'
                    or 'Forwarded' in request.headers or 'X-Forwarded-For' in request.headers):
                abort(403)

        return Sock(app).route(path)(handler)

    return register
