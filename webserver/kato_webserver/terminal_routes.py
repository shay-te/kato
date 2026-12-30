"""Open a local operator terminal only in an existing task directory."""

import logging
import os
from pathlib import Path

from kato_core_lib.helpers.workspace_repo_utils import task_workspace_root
from kato_webserver.local_socket import local_socket
from kato_webserver.terminal_session import TerminalSession, TerminalUnavailable

_LOG = logging.getLogger(__name__)


def register_terminal_routes(app):
    @local_socket(app, '/api/sessions/<task_id>/terminal')
    def terminal_session(socket, task_id):
        if os.name == 'posix' and os.geteuid() == 0:
            socket.send('Terminals require a non-root user.')
            return
        directory = task_workspace_root(app.config.get('WORKSPACE_MANAGER'), task_id)
        if not directory or Path(directory).is_symlink():
            socket.send('This task needs a local workspace folder before a terminal can open.')
            return
        try:
            TerminalSession(socket).run(directory)
        except TerminalUnavailable as exc:
            _LOG.warning('Task terminal unavailable: %s', exc)
            socket.send(str(exc))
        except (OSError, ValueError):
            _LOG.exception('Task terminal failed for %s', task_id)
            socket.send('The terminal could not continue. Open a new terminal tab to retry.')
