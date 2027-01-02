import unittest

from kato_core_lib.helpers import kato_settings_schema_utils as schema


class AdvancedSettingsTests(unittest.TestCase):
    def test_every_advanced_name_still_names_something_in_the_schema(self) -> None:
        sections = {section['id']: section for section in schema.schema_for_api()}
        keys = {field['key'] for section in sections.values() for field in section['fields']}
        self.assertEqual(set(), schema._ADVANCED_KEYS - keys)
        for section_id, groups in schema._ADVANCED_GROUPS.items():
            present = {field.get('group') for field in sections[section_id]['fields']}
            self.assertEqual(set(), set(groups) - present, section_id)

    def test_the_model_is_everyday_and_the_run_limits_are_not(self) -> None:
        claude = next(s for s in schema.schema_for_api() if s['id'] == 'claude_agent')
        advanced = {f['key']: f.get('advanced', False) for f in claude['fields']}
        self.assertFalse(advanced['KATO_CLAUDE_MODEL'])
        self.assertTrue(advanced['KATO_CLAUDE_MAX_TURNS'])


if __name__ == '__main__':
    unittest.main()
