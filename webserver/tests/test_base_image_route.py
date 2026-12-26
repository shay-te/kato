"""The "before" of a changed picture, from a real git clone."""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from kato_webserver import app as app_module
from kato_webserver.app import create_app

PNG = b'\x89PNG\r\n\x1a\n\x00\xff\x00\xfe picture'


def _git(cwd, *args):
    subprocess.run(
        ['git', '-C', str(cwd), '-c', 'user.name=t', '-c', 'user.email=t@t', *args],
        check=True, capture_output=True,
    )


class BaseImageRouteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        _git(self.repo, 'init', '-q')
        (self.repo / 'logo.png').write_bytes(PNG)
        (self.repo / 'notes.txt').write_text('text', encoding='utf-8')
        _git(self.repo, 'add', '-A')
        _git(self.repo, 'commit', '-qm', 'one')
        (self.repo / 'logo.png').unlink()
        patched = mock.patch.object(
            app_module, '_repository_cwd', return_value=str(self.repo),
        )
        patched.start()
        self.addCleanup(patched.stop)
        manager = SimpleNamespace(list_records=lambda: [], get_record=lambda _task: None)
        self.client = create_app(session_manager=manager).test_client()

    def get(self, path):
        return self.client.get(f'/api/sessions/T-1/base-file/raw?repo=r&path={path}')

    def test_a_deleted_image_is_served_as_it_was(self):
        response = self.get('logo.png')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, PNG)
        self.assertEqual(response.mimetype, 'image/png')
        self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
        self.assertIn("default-src 'none'", response.headers['Content-Security-Policy'])

    def test_only_images_are_served(self):
        self.assertEqual(self.get('notes.txt').status_code, 415)

    def test_an_image_the_base_did_not_have_is_not_found(self):
        self.assertEqual(self.get('new.png').status_code, 404)

    def test_a_path_outside_the_clone_is_refused(self):
        self.assertEqual(self.get('../other.png').status_code, 403)


if __name__ == '__main__':
    unittest.main()
