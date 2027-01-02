import unittest

from agent_core_lib.helpers.agent_effort import AgentEffort, closest_effort
from kato_core_lib.helpers.kato_tag_utils import effort_from_tags, effort_tag


class AgentEffortTagTests(unittest.TestCase):
    def test_every_level_round_trips_through_its_tag(self):
        for effort in AgentEffort:
            self.assertEqual(effort_from_tags([effort_tag(effort.value)]), effort.value)

    def test_an_unknown_level_is_no_tag_and_selects_nothing(self):
        self.assertEqual(effort_tag('huge'), '')
        self.assertEqual(effort_from_tags(['kato:agent_effort:huge', 'kato:agent_effort:High']), 'high')

    def test_a_level_a_vendor_lacks_becomes_the_nearest_it_has(self):
        self.assertEqual(closest_effort('xhigh', ('low', 'high', 'max')), 'max')
        self.assertEqual(closest_effort('none', ('low', 'medium')), 'low')
        self.assertEqual(closest_effort('high', ()), '')


if __name__ == '__main__':
    unittest.main()
