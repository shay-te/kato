"""Settings → Skills over HTTP: the real library in a temp home, GitHub faked at the socket."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_skills_core_lib.agent_skills_core_lib import GitHubArchive
from agent_skills_core_lib.agent_skills_core_lib.tests.fakes import FakeGitHub
from kato_core_lib.data_layers.service.skill_library import build_skill_library

from kato_webserver.app import create_app
from kato_webserver.skill_routes import SKILL_LIBRARY_KEY

LINK = 'https://github.com/o/r/blob/main/skills%2Ftdd%2FSKILL.md'


class SkillRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        env = patch.dict(os.environ, {
            'CLAUDE_CONFIG_DIR': str(self.root / 'claude'),
            'KATO_ADDED_SKILLS_PATH': str(self.root / 'added.json'),
        })
        env.start()
        self.addCleanup(env.stop)
        self.github = FakeGitHub({'skills/tdd/SKILL.md': '---\ndescription: Test first.\n---\nGo.\n'})
        app = create_app(session_manager=None)
        app.config[SKILL_LIBRARY_KEY] = build_skill_library(archive=GitHubArchive(get=self.github.get))
        self.client = app.test_client()

    def test_add_update_and_remove(self) -> None:
        self.assertEqual(self.client.get('/api/skills').get_json(), {'skills': []})
        added = self.client.post('/api/skills', json={'url': LINK})
        self.assertEqual((added.status_code, added.get_json()['name']), (200, 'tdd'))
        self.assertTrue((self.root / 'claude/skills/tdd/SKILL.md').is_file())
        [skill] = self.client.get('/api/skills').get_json()['skills']
        self.assertEqual((skill['source'], skill['description']), ('github', 'Test first.'))
        self.assertEqual(self.client.post('/api/skills/tdd/update').get_json()['status'], 'newest')
        self.github.files['skills/tdd/SKILL.md'] += 'More.\n'
        self.assertEqual(self.client.post('/api/skills/tdd/update', json={}).get_json()['status'], 'updated')
        self.assertEqual(self.client.delete('/api/skills/tdd').get_json(), {'skills': []})

    def test_a_skill_with_scripts_waits_for_a_literal_yes(self) -> None:
        self.github.files['skills/tdd/run.sh'] = 'echo'
        for sent in ({'url': LINK}, {'url': LINK, 'confirmed': 'yes'}):
            asked = self.client.post('/api/skills', json=sent)
            self.assertEqual((asked.status_code, asked.get_json()['name']), (409, 'tdd'))
            self.assertIn('run.sh', asked.get_json()['reasons'][0])
        self.assertEqual(self.client.post('/api/skills', json={'url': LINK, 'confirmed': True}).status_code, 200)

    def test_refusals_say_why(self) -> None:
        for sent in ({}, [], {'url': 'https://example.com'}):
            refused = self.client.post('/api/skills', json=sent)
            self.assertEqual(refused.status_code, 400)
            self.assertIn('Only GitHub links', refused.get_json()['error'])
        self.assertEqual(self.client.delete('/api/skills/tdd').status_code, 400)
        with patch('agent_skills_core_lib.agent_skills_core_lib.library.atomic_write_json',
                   side_effect=PermissionError(13, 'Permission denied')):
            failed = self.client.post('/api/skills', json={'url': LINK})
        self.assertEqual(failed.status_code, 500)
        self.assertIn('Permission denied', failed.get_json()['error'])


if __name__ == '__main__':
    unittest.main()
