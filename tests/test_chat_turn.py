import ast
import unittest
from pathlib import Path


class ChatTurnGateTests(unittest.TestCase):
    def test_composer_turns_go_through_send_chat_turn(self):
        root = Path(__file__).resolve().parents[1]
        owner = root / 'kato_core_lib/helpers/chat_turn_utils.py'
        violations = []
        for folder in ('kato_core_lib', 'webserver/kato_webserver'):
            for path in (root / folder).rglob('*.py'):
                if path == owner:
                    continue
                source = path.read_text(encoding='utf-8')
                if 'send_user_message' not in source:
                    continue
                for node in ast.walk(ast.parse(source)):
                    if isinstance(node, ast.Call) and getattr(node.func, 'attr', '') == 'send_user_message':
                        violations.append(f'{path.relative_to(root)}:{node.lineno}')
        self.assertEqual(violations, [], 'Send text and images together through send_chat_turn')
