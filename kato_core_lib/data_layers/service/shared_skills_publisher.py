from __future__ import annotations

import os
from pathlib import Path
from subprocess import SubprocessError
from threading import Lock

from git_core_lib.git_core_lib.client.git_client import GitClientMixin
from kato_core_lib.helpers.lessons_path_utils import AUTO_PUSH_SKILLS_KEY, SHARED_SKILLS_KEY
from kato_core_lib.helpers.logging_utils import configure_logger


_SKILLS_PATHSPEC = ':(icase,glob)**/*.md'


class SharedSkillsPublisher(GitClientMixin):
    """Publish Markdown changes to the shared skills checkout's upstream on Done."""

    GIT_SUBPROCESS_TIMEOUT_SECONDS = 20
    _publish_lock = Lock()

    def __init__(self) -> None:
        self.logger = configure_logger(type(self).__name__)

    def repository(self, configured: str) -> tuple[str, str]:
        """Resolve an explicit Git checkout root and explain unavailable paths."""
        if not configured.strip():
            return '', 'Set a custom shared skills folder first.'
        try:
            root = Path(configured.strip()).expanduser().resolve()
            if not root.is_dir():
                return '', 'The shared skills folder does not exist.'
            actual_root = self._git_stdout(
                str(root), ['rev-parse', '--show-toplevel'], 'Could not verify the skills checkout',
            )
            if Path(actual_root).resolve() == root:
                return str(root), ''
        except (OSError, RuntimeError, SubprocessError, ValueError):
            pass
        return '', 'The shared skills folder must be the root of a Git checkout.'

    def task_done(self, task_id: str) -> None:
        if os.environ.get(AUTO_PUSH_SKILLS_KEY, '').strip().lower() != 'true':
            return
        with self._publish_lock:
            root, reason = self.repository(os.environ.get(SHARED_SKILLS_KEY, ''))
            if reason:
                self.logger.warning('Could not publish shared skills after %s. %s', task_id, reason)
                return
            try:
                self._publish_skills(root, task_id)
            except (OSError, RuntimeError, SubprocessError):
                self.logger.exception('Could not publish shared skills after %s', task_id)

    def _publish_skills(self, root: str, task_id: str) -> None:
        status = self._git_stdout(
            root, ['status', '--porcelain', '--untracked-files=all', '--', _SKILLS_PATHSPEC],
            'Could not check for skills changes',
        )
        branch = self._git_stdout(
            root, ['symbolic-ref', 'HEAD'], 'The skills checkout must be on a branch',
        )
        upstream = self._git_stdout(
            root, ['for-each-ref', '--format=%(upstream:remotename)%00%(upstream:remoteref)', branch],
            'Could not read the skills branch upstream',
        )
        remote, _, remote_ref = upstream.partition('\0')
        if not remote or not remote_ref.startswith('refs/heads/'):
            raise RuntimeError('Set a Git upstream for the skills branch before automatic publishing.')
        if any(line.startswith('?? ') for line in status.splitlines()):
            self._run_git(
                root, ['add', '--intent-to-add', '--ignore-removal', '--', _SKILLS_PATHSPEC],
                'Could not prepare changed skills for commit',
            )
        if status:
            self._run_git(
                root, ['commit', '--only', '-m', f'Update shared skills after {task_id}', '--', _SKILLS_PATHSPEC],
                'Could not commit shared skills',
            )
        ahead = self._git_stdout(
            root, ['rev-list', '--count', '@{upstream}..HEAD'], 'Could not check unpublished skills commits',
        )
        if ahead != '0':
            self._run_git(
                root, ['push', '--', remote, f'{branch}:{remote_ref}'], 'Could not push shared skills',
            )
            self.logger.info('Pushed shared skills to %s after %s', remote_ref, task_id)
