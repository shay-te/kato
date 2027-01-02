"""Keep skill selection shared by the prompt and the read gate."""

import ast
import unittest
from pathlib import Path

from tests.agent_libs import core_lib_dirs


class TaskSkillsGateTests(unittest.TestCase):
    def test_only_the_selector_resolves_required_skills(self):
        root = Path(__file__).resolve().parents[1]
        helpers = root / 'agent-core-lib' / 'agent_core_lib' / 'helpers'
        selector = helpers / 'task_skills.py'
        hook = helpers / 'lessons_gate.py'
        filer = root / 'kato_core_lib/data_layers/service/skill_lesson_filer.py'
        spawn = root / 'agent-core-lib/claude_core_lib/helpers/spawn_utils.py'
        owners = {
            'lessons_skills_directory': {selector, helpers / 'lessons_doc_utils.py', spawn, filer},
            '_matched_links': {selector},
            'existing_skill_path': {selector, helpers / 'lessons_doc_utils.py'},
            '_record_read': {hook},
            '_first_unread_line': {hook},
        }
        violations = []
        consumers = set()
        for package in (*core_lib_dirs(root), root / 'webserver' / 'kato_webserver'):
            for path in package.rglob('*.py'):
                if 'tests' in path.parts:
                    continue
                source = path.read_text(encoding='utf-8')
                if not any(name in source for name in (*owners, 'required_skill_paths')):
                    continue
                for node in ast.walk(ast.parse(source)):
                    if not isinstance(node, ast.Call):
                        continue
                    name = getattr(node.func, 'id', None) or getattr(node.func, 'attr', None)
                    if name in owners and path not in owners[name]:
                        violations.append(f'{path.relative_to(root)}:{node.lineno} {name}')
                    if name == 'required_skill_paths':
                        consumers.add(path)
        self.assertEqual(violations, [], 'Use required_skill_paths and the lessons gate')
        self.assertTrue({hook, spawn} <= consumers)
