import ast
from pathlib import Path
import unittest

from tests.agent_libs import core_lib_dirs


class BedrockConverseGateTests(unittest.TestCase):
    def test_all_direct_converse_calls_go_through_context(self):
        root = Path(__file__).resolve().parents[1]
        owner = root / 'agent-core-lib/bedrock_core_lib/session/context.py'
        packages = [*core_lib_dirs(root), root / 'webserver/kato_webserver']
        violations = []
        for package in packages:
            for path in package.rglob('*.py'):
                if path == owner or 'tests' in path.relative_to(root).parts:
                    continue
                source = path.read_text(encoding='utf-8')
                if 'converse' not in source:
                    continue
                for node in ast.walk(ast.parse(source, filename=str(path))):
                    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                            and node.func.attr == 'converse'):
                        violations.append(f'{path.relative_to(root)}:{node.lineno}')
        self.assertEqual(violations, [], 'Route Converse through ConverseContext.')
