"""Asking the CLI which models its account has, against a real child process."""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from claude_core_lib.claude_core_lib.helpers.offered_models import offered_model_ids

_MODELS = [
    {'value': 'default', 'resolvedModel': 'claude-opus-5-6'},
    {'value': 'opus', 'resolvedModel': 'claude-opus-5-6'},
    {'value': 'fable', 'resolvedModel': 'claude-fable-5-2'},
    {'value': 'claude-sonnet-5'},
    {'value': 'haiku', 'resolvedModel': 'claude-haiku-5-5', 'disabled': True},
    'junk',
]

_FAKE_CLI = textwrap.dedent('''\
    #!{python}
    import json, sys, time
    request = json.loads(sys.stdin.readline())
    assert request["request"]["subtype"] == "initialize"
    time.sleep({delay})
    print("not json")
    print(json.dumps({{"type": "system"}}))
    print({answer!r})
''')


@unittest.skipIf(os.name == 'nt', 'the fake CLI is a POSIX script')
class OfferedModelsTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cli = Path(tmp.name) / 'claude'

    def _ask(self, response, *, delay: float = 0, timeout: float = 15) -> list[str]:
        answer = json.dumps({'type': 'control_response', 'response': response})
        self.cli.write_text(
            _FAKE_CLI.format(python=sys.executable, delay=delay, answer=answer), encoding='utf-8',
        )
        self.cli.chmod(self.cli.stat().st_mode | stat.S_IEXEC)
        with patch.dict(os.environ, {'CLAUDE_CLI_BINARY': str(self.cli)}):
            return offered_model_ids(timeout=timeout)

    def test_a_signed_in_cli_names_each_model_once_without_disabled_ones(self) -> None:
        ids = self._ask({'response': {'models': _MODELS, 'account': {'subscriptionType': 'x'}}})
        self.assertEqual(ids, ['claude-opus-5-6', 'claude-fable-5-2', 'claude-sonnet-5'])

    def test_an_api_key_counts_as_signed_in(self) -> None:
        account = {'tokenSource': 'none', 'apiKeySource': 'ANTHROPIC_API_KEY'}
        self.assertIn('claude-fable-5-2', self._ask({'response': {'models': _MODELS, 'account': account}}))

    def test_a_signed_out_cli_proves_nothing(self) -> None:
        # It lists the gated models too.
        for account in ({'tokenSource': 'none', 'apiProvider': 'firstParty'}, {}, None):
            with self.subTest(account=account):
                self.assertEqual(self._ask({'response': {'models': _MODELS, 'account': account}}), [])

    def test_an_answer_of_another_shape_is_unknown(self) -> None:
        for response in (None, {}, {'response': []}, {'response': {'account': {'a': 1}, 'models': {}}}):
            with self.subTest(response=response):
                self.assertEqual(self._ask(response), [])

    def test_a_slow_or_missing_cli_is_unknown(self) -> None:
        self.assertEqual(self._ask({}, delay=5, timeout=0.2), [])
        with patch.dict(os.environ, {'CLAUDE_CLI_BINARY': str(self.cli.parent / 'none')}):
            self.assertEqual(offered_model_ids(), [])
