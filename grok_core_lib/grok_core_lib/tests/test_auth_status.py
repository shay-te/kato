import json
import tempfile
import unittest
from pathlib import Path

from grok_core_lib.grok_core_lib.helpers.auth_status import grok_login_status


class GrokLoginStatusTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.grok = self.home / '.grok'
        self.grok.mkdir()

    def status(self, environ=None):
        return grok_login_status(environ or {}, self.home)

    def test_no_auth_file_is_signed_out(self):
        # The state a fresh install is in: the CLI answers "Not signed in".
        self.assertEqual(self.status(), {'logged_in': False, 'method': ''})
        (self.grok / 'auth.json').write_text('{}')
        self.assertEqual(self.status(), {'logged_in': False, 'method': ''})

    def test_grok_login_signs_it_in(self):
        (self.grok / 'auth.json').write_text(json.dumps({'https://accounts.x.ai/sign-in': {'key': 'secret'}}))
        self.assertEqual(self.status(), {'logged_in': True, 'method': 'login'})

    def test_an_api_key_signs_it_in_with_no_file(self):
        for name in ('XAI_API_KEY', 'GROK_DEPLOYMENT_KEY'):
            with self.subTest(name=name):
                self.assertEqual(self.status({name: 'xai-1'}), {'logged_in': True, 'method': 'api_key'})
        self.assertFalse(self.status({'XAI_API_KEY': '  '})['logged_in'])

    def test_what_it_cannot_read_is_never_signed_out(self):
        (self.grok / 'auth.json').write_text('not json')
        self.assertIsNone(self.status()['logged_in'])
        (self.grok / 'auth.json').unlink()
        (self.grok / 'auth.json').mkdir()  # an OSError on read
        self.assertIsNone(self.status()['logged_in'])

    def test_an_external_auth_provider_cannot_be_told(self):
        (self.grok / 'config.toml').write_text('[model.x]\nauth_provider_command = "mint"\n')
        self.assertIsNone(self.status()['logged_in'])
        (self.grok / 'auth.json').write_text('[]')
        self.assertIsNone(self.status()['logged_in'])

    def test_the_real_home_and_environment_are_the_defaults(self):
        self.assertIn(grok_login_status()['logged_in'], (True, False, None))


if __name__ == '__main__':
    unittest.main()
