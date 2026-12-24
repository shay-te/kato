import json
import os
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from codex_core_lib.codex_core_lib.helpers.plan_limits import codex_plan_limits

LIMITS = {
    'limit_id': 'codex', 'plan_type': 'plus',
    'primary': {'used_percent': 12.0, 'window_minutes': 300, 'resets_at': 1798064041},
    'secondary': {'used_percent': 100.0, 'window_minutes': 10080, 'resets_at': 1798324030},
    'credits': {'has_credits': False, 'unlimited': False, 'balance': '0'},
}
EMPTY = {'limit_id': 'premium', 'primary': None, 'secondary': None, 'credits': None}


def _event(limits, timestamp='2026-12-23T17:14:31.168Z'):
    return json.dumps({'timestamp': timestamp, 'type': 'event_msg',
                       'payload': {'type': 'token_count', 'rate_limits': limits}})


class CodexPlanLimitsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def _rollout(self, name, lines, mtime):
        path = self.root / '2026' / '12' / '23' / f'rollout-{name}.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        os.utime(path, (mtime, mtime))
        return path

    def test_the_newest_recorded_windows_and_credits(self):
        self._rollout('old', [_event({**LIMITS, 'plan_type': 'free'})], 100)
        # The newest file's last record has no windows (another limit id): the one before it counts.
        self._rollout('new', ['not json "rate_limits"', _event(LIMITS), _event(EMPTY), '{"other": 1}'], 200)
        found = codex_plan_limits(self.root)
        self.assertEqual(found['plan'], 'plus')
        self.assertAlmostEqual(found['as_of'], 1798046071.168, places=2)
        self.assertEqual(found['windows'], [
            {'minutes': 300, 'used_percent': 12.0, 'resets_at': 1798064041},
            {'minutes': 10080, 'used_percent': 100.0, 'resets_at': 1798324030},
        ])
        self.assertEqual(found['credits'], {'balance': '0', 'unlimited': False, 'has_credits': False})

    def test_a_file_with_no_windows_falls_back_to_an_older_one(self):
        self._rollout('old', [_event({**LIMITS, 'credits': None, 'secondary': {'bad': 1}}, timestamp=7)], 100)
        self._rollout('new', [_event(EMPTY)], 200)
        found = codex_plan_limits(self.root)
        self.assertEqual([w['minutes'] for w in found['windows']], [300])
        self.assertIsNone(found['credits'])
        self.assertIsNone(found['as_of'])

    def test_nothing_recorded_is_none(self):
        self.assertIsNone(codex_plan_limits(self.root))
        self.assertIsNone(codex_plan_limits(self.root / 'missing'))
        self._rollout('a', [_event(EMPTY), _event('not a dict'), _event(LIMITS, timestamp='garbage')[:-1]], 1)
        self.assertIsNone(codex_plan_limits(self.root))

    def test_bad_timestamp_and_unreadable_file(self):
        path = self._rollout('a', [_event(LIMITS, timestamp='not a time')], 1)
        self.assertIsNone(codex_plan_limits(self.root)['as_of'])
        path.chmod(0)
        try:
            self.assertIsNone(codex_plan_limits(self.root))
        finally:
            path.chmod(0o600)

    def test_a_folder_that_cannot_be_walked_is_none(self):
        with mock.patch.object(Path, 'rglob', side_effect=OSError('denied')):
            self.assertIsNone(codex_plan_limits(self.root))

    def test_reads_codex_home(self):
        self.root = Path(tempfile.mkdtemp()) / 'sessions'
        self._rollout('a', [_event(LIMITS)], 1)
        self.assertEqual(codex_plan_limits(env={'CODEX_HOME': str(self.root.parent)})['plan'], 'plus')


if __name__ == '__main__':
    unittest.main()
