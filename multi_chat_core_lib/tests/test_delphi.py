import json
import unittest

from multi_chat_core_lib.multi_chat_core_lib.delphi import decisions_from, plan_with_decisions, tally


class DelphiTests(unittest.TestCase):
    def test_agenda_accepts_fenced_json_and_excludes_arbitrary_metadata(self):
        data = {'decisions': [
            'junk', {'proposal': []},
            {'id': 99, 'model': 'agent', 'proposal': ' Keep tests ', 'for': 7, 'against': ' Cost '},
        ]}
        result = decisions_from('```json\n' + json.dumps(data) + '\n```')
        self.assertEqual(result, [{'id': 1, 'proposal': 'Keep tests', 'for': '', 'against': 'Cost'}])
        for malformed in ('[]', '{}', '{"decisions":{}}', 'invalid'):
            self.assertEqual(decisions_from(malformed), [])

    def test_votes_use_the_original_panel_size_and_reject_duplicates(self):
        decisions = [{'id': number, 'proposal': f'Proposal {number}'} for number in range(1, 6)]

        def vote(decision, position, reason='Evidence'):
            return {'id': decision, 'position': position, 'reason': reason}

        def ballot(*votes):
            return {'text': json.dumps({'votes': votes})}

        shared = (vote(1, 'support'), vote(2, 'support'), vote(3, 'support'))
        replies = [
            ballot(*shared, vote(4, 'support'), vote(4, 'support'), vote(5, 'support', '')),
            ballot(*shared, vote(4, 'abstain'), vote(True, 'oppose'), vote(77, 'support')),
            ballot(vote(1, 'support'), vote(2, 'support'), vote(3, 'oppose', 'Fails for old data')),
            ballot(vote(1, 'support'), vote(2, 'oppose', 'Too expensive'), vote(3, 'insufficient')),
        ]
        result = tally(decisions, replies)
        self.assertEqual([item['status'] for item in result],
                         ['consensus', 'majority', 'unresolved', 'unresolved', 'unresolved'])
        self.assertEqual([item['missing'] for item in result], [0, 0, 0, 4, 4])
        self.assertEqual(result[2]['insufficient'], 1)
        self.assertEqual(tally(decisions[:1], [{'text': 'unavailable'}] * 4)[0]['missing'], 4)
        self.assertEqual(tally(decisions[:1], [])[0]['status'], 'unresolved')
        plan = plan_with_decisions('# Plan\n\n## Progress\n- [ ] Verify', result)
        self.assertIn('Fails for old data', plan)
        self.assertIn('**Majority support**', plan)
        self.assertTrue(plan.endswith('## Progress\n- [ ] Verify'))
        self.assertTrue(plan_with_decisions('# Plan', result).startswith('# Plan\n\n## Delphi decisions'))
