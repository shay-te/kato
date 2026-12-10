from __future__ import annotations

import ast
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omegaconf import OmegaConf

from kato_core_lib.data_layers.service.done_announcements import DoneAnnouncements
from kato_core_lib.data_layers.service.shared_skills_publisher import SharedSkillsPublisher
from kato_core_lib.data_layers.service.task_publish_service import TaskPublishService
from kato_core_lib.data_layers.service.task_state_service import TaskStateService
from kato_core_lib.helpers.lessons_path_utils import AUTO_PUSH_SKILLS_KEY, SHARED_SKILLS_KEY


def _git(path, *args):
    return subprocess.check_output(['git', '-C', str(path), *args], text=True).strip()


class _TaskDataAccess:
    def __init__(self):
        self.moves = []

    def move_task_to_state(self, issue_id, field, state):
        self.moves.append((issue_id, field, state))


class _PublishedTask(TaskPublishService):
    def push_task(self, task_id):
        return {'pushed': True}

    def create_pull_request_for_task(self, task_id):
        return {'created': True}


class _RepositoryService:
    def plan_merge_branch(self, task_id):
        return ''


class SharedSkillsPublisherTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / 'skills'
        self.repo.mkdir()
        self.remote = self.root / 'upstream.git'
        self.remote.mkdir()
        self.publisher = SharedSkillsPublisher()

    def _init_checkout(self, *, upstream=True):
        _git(self.repo, 'init', '--initial-branch=main')
        _git(self.repo, 'config', 'user.name', 'Skills fixture')
        _git(self.repo, 'config', 'user.email', 'skills@example.test')
        (self.repo / 'old.md').write_text('Old rule\n', encoding='utf-8')
        (self.repo / 'existing.md').write_text('Previous wording\n', encoding='utf-8')
        _git(self.repo, 'add', '.')
        _git(self.repo, 'commit', '-m', 'Initial skills')
        if upstream:
            _git(self.remote, 'init', '--bare')
            _git(self.repo, 'remote', 'add', 'skills-remote', str(self.remote))
            _git(self.repo, 'push', '-u', 'skills-remote', 'main:published')

    def _settings(self, enabled='true'):
        return patch.dict(os.environ, {
            AUTO_PUSH_SKILLS_KEY: enabled, SHARED_SKILLS_KEY: str(self.repo),
        })

    def test_repository_has_to_be_a_custom_checkout_root(self):
        self.assertTrue(self.publisher.repository('')[1])
        self.assertTrue(self.publisher.repository(str(self.root / 'missing'))[1])
        self.assertTrue(self.publisher.repository(str(self.repo))[1])
        self._init_checkout(upstream=False)
        nested = self.repo / 'nested'
        nested.mkdir()
        self.assertTrue(self.publisher.repository(str(nested))[1])
        self.assertEqual(self.publisher.repository(str(self.repo)), (str(self.repo), ''))

    def test_done_commits_skills_and_pushes_to_the_explicit_upstream(self):
        self._init_checkout()
        (self.repo / 'old.md').unlink()
        (self.repo / 'existing.md').write_text('Revised skill\n', encoding='utf-8')
        (self.repo / 'topic').mkdir()
        (self.repo / 'topic' / 'new skill.md').write_text('New skill\n', encoding='utf-8')
        (self.repo / 'draft.json').write_text('{}', encoding='utf-8')
        _git(self.repo, 'add', 'draft.json')
        data_access = _TaskDataAccess()
        states = TaskStateService(
            OmegaConf.create({'done_state': 'Done'}), data_access,
            done_observer=DoneAnnouncements([self.publisher]),
        )
        with self._settings():
            states.move_task_to_done('TASK-1')
            states.move_task_to_done('TASK-2')
        self.assertEqual(len(data_access.moves), 2)
        self.assertEqual(_git(self.remote, 'rev-list', '--count', 'published'), '2')
        self.assertEqual(_git(self.remote, 'log', '-1', '--format=%s', 'published'),
                         'Update shared skills after TASK-1')
        self.assertEqual(_git(self.remote, 'ls-tree', '-r', '--name-only', 'published').splitlines(),
                         ['existing.md', 'topic/new skill.md'])
        self.assertEqual(_git(self.remote, 'show', 'published:existing.md'), 'Revised skill')
        self.assertEqual(_git(self.repo, 'diff', '--cached', '--name-only'), 'draft.json')

    def test_off_skips_and_missing_upstream_preserves_the_untracked_file(self):
        self._init_checkout(upstream=False)
        (self.repo / 'new.md').write_text('New skill\n', encoding='utf-8')
        with self._settings('false'):
            self.publisher.task_done('TASK-1')
        with self._settings(), self.assertLogs(self.publisher.logger, 'ERROR') as logs:
            self.publisher.task_done('TASK-1')
        self.assertIn('Set a Git upstream', logs.output[0])
        self.assertEqual(_git(self.repo, 'status', '--porcelain'), '?? new.md')

    def test_the_done_button_publishes_even_when_the_ticket_moves_to_review(self):
        self._init_checkout()
        (self.repo / 'new.md').write_text('Rule from the task\n', encoding='utf-8')
        states = TaskStateService(OmegaConf.create(), _TaskDataAccess())
        finish = _PublishedTask(
            repository_service=_RepositoryService(), task_service=None, task_state_service=states,
            task_publisher=None, workspace_manager=None, shared_skills_publisher=self.publisher,
        )
        with self._settings():
            self.assertTrue(finish.finish_task_planning_session('TASK-1')['moved_to_review'])
            self.assertEqual(_git(self.remote, 'rev-list', '--count', 'published'), '1')
            result = finish.finish_task_planning_session('TASK-1', by_operator=True)
        self.assertTrue(result['moved_to_review'])
        self.assertEqual(_git(self.remote, 'show', 'published:new.md'), 'Rule from the task')

    def test_push_failure_leaves_the_commit_available_to_retry(self):
        self._init_checkout()
        (self.repo / 'new.md').write_text('New skill\n', encoding='utf-8')
        _git(self.repo, 'remote', 'set-url', 'skills-remote', str(self.root / 'missing'))
        with self._settings(), self.assertLogs(self.publisher.logger, 'ERROR') as logs:
            self.publisher.task_done('TASK-1')
        self.assertIn('Could not push shared skills', logs.output[0])
        self.assertEqual(_git(self.repo, 'status', '--porcelain'), '')
        _git(self.repo, 'remote', 'set-url', 'skills-remote', str(self.remote))
        with self._settings():
            self.publisher.task_done('TASK-2')
        self.assertEqual(_git(self.remote, 'show', 'published:new.md'), 'New skill')

    def test_removed_checkout_is_skipped_even_when_the_setting_is_on(self):
        self.repo.rmdir()
        with self._settings(), self.assertLogs(self.publisher.logger, 'WARNING') as logs:
            self.publisher.task_done('TASK-1')
        self.assertIn('The shared skills folder does not exist.', logs.output[0])

    def test_publication_only_runs_through_the_done_observer(self):
        root = Path(__file__).resolve().parent.parent
        owner = root / 'kato_core_lib/data_layers/service/shared_skills_publisher.py'
        callers = []
        for package in ('kato_core_lib', 'webserver/kato_webserver'):
            for path in sorted((root / package).rglob('*.py')):
                if path.name.startswith('test_'):
                    continue
                tree = ast.parse(path.read_text(encoding='utf-8'))
                parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Attribute) or node.attr != '_publish_skills':
                        continue
                    scope = node
                    while scope in parents and not isinstance(scope, ast.FunctionDef):
                        scope = parents[scope]
                    if path != owner or getattr(scope, 'name', None) != 'task_done':
                        callers.append(f'{path.relative_to(root)}:{node.lineno}')
        self.assertEqual(callers, [], 'Skills publishing bypasses the Done observer')
