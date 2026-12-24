import unittest
from unittest import mock

from kato_core_lib.helpers.agent_plan_limits import agent_plan_limits


class AgentPlanLimitsTests(unittest.TestCase):
    def test_codex_reports_its_recorded_limits(self):
        limits = {'plan': 'plus', 'windows': [{'minutes': 300, 'used_percent': 1.0, 'resets_at': 5}]}
        self.assertEqual(agent_plan_limits(' Codex ', codex_limits=lambda: limits),
                         {'backend': 'codex', 'limits': limits, 'note': ''})

    def test_codex_with_nothing_recorded_or_a_failed_read_says_so(self):
        def broken():
            raise OSError('denied')
        for reader in (lambda: None, broken):
            answer = agent_plan_limits('codex', codex_limits=reader)
            self.assertIsNone(answer['limits'])
            self.assertIn('next run', answer['note'])

    def test_codex_reads_its_own_rollouts_by_default(self):
        with mock.patch('codex_core_lib.codex_core_lib.helpers.plan_limits.codex_plan_limits',
                        return_value={'plan': 'pro'}):
            self.assertEqual(agent_plan_limits('codex')['limits'], {'plan': 'pro'})

    def test_agents_that_keep_it_to_themselves_say_where_to_look(self):
        grok = agent_plan_limits('grok')
        self.assertIsNone(grok['limits'])
        self.assertIn('/usage', grok['note'])
        self.assertIn('try again later', grok['note'])
        self.assertIn('Claude Code', agent_plan_limits('claude')['note'])
        self.assertIn('does not tell other programs', agent_plan_limits('opencode')['note'])
        self.assertEqual(agent_plan_limits(None)['backend'], '')


if __name__ == '__main__':
    unittest.main()
