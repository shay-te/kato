"""Links and SKILL.md text."""

from __future__ import annotations

import unittest

from agent_skills_core_lib.agent_skills_core_lib import GitHubLink, SkillError, parse_github_link
from agent_skills_core_lib.agent_skills_core_lib.skill_text import cautions, head_of, names_used


class LinkTests(unittest.TestCase):
    def test_every_way_github_writes_the_same_skill(self) -> None:
        expected = GitHubLink('o', 'r', 'main', 'skills/tdd')
        for url in ('https://github.com/o/r/blob/main/skills%2Ftdd%2FSKILL.md',
                    ' https://www.github.com/o/r/blob/main/skills/tdd/SKILL.md?plain=1#L3 ',
                    'https://github.com/o/r/tree/main/skills/tdd/', expected.url):
            self.assertEqual(parse_github_link(url), expected)
        self.assertEqual(parse_github_link('https://github.com/o/my-skill/blob/v1.2/SKILL.md').name, 'my-skill')

    def test_anything_else_says_what_to_paste(self) -> None:
        for url, words in (
            (None, 'Only GitHub links'), ('http://github.com/o/r/blob/main/a/SKILL.md', 'Only GitHub links'),
            ('https://github.com.evil.example/o/r/blob/main/a/SKILL.md', 'Only GitHub links'),
            ('https://[bad', 'not a link'), ('https://github.com/o/r', 'one skill'),
            ('https://github.com/o/r/issues/3', 'one skill'),
            ('https://github.com/o/r/blob/main/a/README.md', 'not a skill'),
            ('https://github.com/o/r/blob/main', 'not a skill'),
            ('https://github.com/o/r/tree/main/a/../b', 'cannot be read'),
            ('https://github.com/o/../blob/main/a/SKILL.md', 'cannot be read'),
            ('https://github.com/o/r/tree/main/bad name', 'cannot be a skill'),
        ):
            with self.subTest(url=url), self.assertRaises(SkillError) as caught:
                parse_github_link(url)
            self.assertIn(words, str(caught.exception))


class TextTests(unittest.TestCase):
    def test_head(self) -> None:
        self.assertEqual(head_of('no head'), {})
        self.assertEqual(head_of('---\njust text\n---\n'), {})
        self.assertEqual(head_of('\ufeff---\r\nname: a\r\n---\r\nx')['name'], 'a')
        self.assertEqual(head_of('---\nname: "a"\ndescription: Use when: x\n---')['description'], 'Use when: x')

    def test_cautions(self) -> None:
        text = ('---\nhooks: {Stop: []}\nallowed-tools: [Bash(git *), Read]\n---\n'
                'Run !`git status` and !`git status` and !`a` !`b` !`c` !`d`. Not `x!`y`')
        text = text.replace('{Stop: []}', '{Stop: [x]}')
        found = cautions(text, {'SKILL.md': (b'', False), 'a/run.py': (b'', False), 'tool': (b'', True)})
        self.assertEqual(found, [
            'It runs commands on this computer every time it is used: git status, a, b, c and 1 more',
            'It has hooks: commands that run by themselves while the skill is in use.',
            'It asks to use these tools without your approval: Bash(git *), Read',
            'It comes with scripts the agent may run: a/run.py, tool',
        ])
        self.assertEqual(cautions('---\nallowed-tools: Read\n---\n', {}),
                         ['It asks to use these tools without your approval: Read'])
        self.assertEqual(cautions('plain', {'SKILL.md': (b'', False)}), [])

    def test_names_used(self) -> None:
        names = ['tdd', 'grilling', 'triage', 'spec', 'pr']
        text = 'Use "grilling", then /tdd. See docs/triage and `to-spec`. A pr is fine. Run /pr-check.'
        self.assertEqual(names_used(text, names), ['grilling', 'tdd'])


if __name__ == '__main__':
    unittest.main()
