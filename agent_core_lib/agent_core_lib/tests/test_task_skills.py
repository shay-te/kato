import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_core_lib.agent_core_lib.helpers.agent_prompt_utils import WORKSPACES_ROOT_ENV
from agent_core_lib.agent_core_lib.helpers.lessons_doc_utils import (
    LESSONS_BUDGET_CHARS,
    SHARED_SKILLS_DIRECTORY_ENV,
)
from agent_core_lib.agent_core_lib.helpers.task_skills import required_skill_paths


class TaskSkillsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.task = self.root / 'tasks' / 'issue-1'
        self.index = self.root / 'lessons.md'
        self.skills = self.root / 'private'
        self.skills.mkdir()
        self.enterContext(patch.dict(os.environ, {
            WORKSPACES_ROOT_ENV: str(self.task.parent),
            SHARED_SKILLS_DIRECTORY_ENV: str(self.skills),
        }))
        self.index.write_text(
            '<!-- skills-index -->\n'
            '| every task | [Rules](skills/conventions.md) |\n'
            '| Dependencies | [Map](skills/workspace-repository-map.md) |\n'
            '| Product `shop-api`, `shop-ui` | [Shop](skills/shop-product.md) |\n'
            '| Product `other` | [Other](skills/other-product.md) |\n'
            '| Repo `shop-ui` | [UI](skills/client.md) |\n'
            '| API | [API](skills/shop-api.md) |\n'
            '| Feature | [API](skills/shop-api.md), [Other](skills/extra.md) |\n'
        )
        self.common = ['conventions', 'workspace-repository-map', 'shop-product']
        for name in (*self.common, 'client', 'shop-api', 'other-product', 'extra'):
            (self.skills / f'{name}.md').write_text('Reference')

    def _checkout(self, directory):
        subprocess.run(['git', 'init', '-q', str(directory)], check=True)
        return directory

    def _selected(self, cwd):
        return [Path(path).stem for path in required_skill_paths(str(self.index), str(cwd))]

    def test_task_or_nested_cwd_tracks_only_current_checkouts_and_deduplicates(self):
        ui = self._checkout(self.task / 'shop-ui')
        self._checkout(self.task.parent / 'issue-2' / 'other')
        (self.task / 'extra').mkdir()
        self.assertEqual(self._selected(ui), self.common + ['client'])
        self._checkout(self.task / 'shop_API')
        expected = self.common + ['client', 'shop-api']
        self.assertEqual(self._selected(self.task), expected)
        self.assertEqual(self._selected(ui / 'src'), expected)

    def test_adopted_checkout_excludes_siblings_and_partial_matches(self):
        self._checkout(self.root / 'shop-api')
        self.assertEqual(self._selected(self._checkout(self.root / 'shop-ui')), self.common + ['client'])
        self.assertEqual(self._selected(self._checkout(self.root / 'shop-ui-old')), [])

    def test_large_workspace_starts_with_shared_files_and_the_current_checkout(self):
        (self.skills / 'client.md').write_text('a' * LESSONS_BUDGET_CHARS)
        ui = self._checkout(self.task / 'shop-ui')
        self._checkout(self.task / 'shop-api')
        self.assertEqual(self._selected(self.task), self.common)
        self.assertEqual(self._selected(ui), self.common + ['client'])

    def test_optional_and_legacy_inputs(self):
        self.assertEqual(self._selected(''), [])
        with self.assertLogs(level='WARNING'):
            self.assertEqual(self._selected(self.task), [])
        self.index.write_text('| `shop-ui` | [UI](skills/client.md) |')
        self.assertEqual(self._selected(self._checkout(self.task / 'shop-ui')), [])

    def test_invalid_links_and_empty_files_never_become_required(self):
        self._checkout(self.task / 'shop-ui')
        (self.skills / 'empty.md').touch()
        (self.root / 'outside.md').write_text('Outside')
        with self.index.open('a') as stream:
            for ref in ('../outside.md', 'missing.md', 'empty.md', 'config.json', '/outside.md'):
                stream.write(f'| Repo `shop-ui` | [unsafe](skills/{ref}) |\n')
        self.assertEqual(self._selected(self.task), self.common + ['client'])
