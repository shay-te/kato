"""The chat runner and Codex transport share one review command parser."""

import ast
from pathlib import Path
import tempfile
import unittest

from agent_core_lib.agent_core_lib.data.agent_backend import AgentBackend
from agent_core_lib.agent_core_lib.helpers.native_review import native_review_args
from codex_core_lib.codex_core_lib.session.streaming import StreamingCodexSession
from kato_core_lib.data_layers.service.agent_session_router import AgentSessionRouter
from kato_core_lib.data_layers.service.planning_session_runner import (
    PlanningSessionRunner, StreamingSessionDefaults,
)
from tests.test_planning_session_runner import _FakeManager, _terminal


class NativeReviewTests(unittest.TestCase):
    def test_only_whole_commands_in_supported_chats(self):
        for text in ('', 'please /review', '/reviewer', '/code-review.md', '/review/path'):
            self.assertIsNone(native_review_args(text, AgentBackend.CLAUDE))
        for backend in (None, AgentBackend.GROK, AgentBackend.OPENCODE, AgentBackend.BEDROCK):
            self.assertIsNone(native_review_args('/review', backend))
        self.assertEqual(native_review_args('/code-review', AgentBackend.CODEX), '')
        self.assertEqual(native_review_args('/review\nhigh main', AgentBackend.CLAUDE), 'high main')

    def test_active_tab_controls_review_and_preserves_explain_restrictions(self):
        for backend in ('claude', 'codex', 'grok'):
            manager = _FakeManager(_terminal())
            router = AgentSessionRouter(
                managers={backend: manager}, record_manager=manager, default_backend=backend,
            )
            runner = PlanningSessionRunner(session_manager=router, defaults=StreamingSessionDefaults())
            runner.resume_session_for_chat(
                task_id='R1', message='/code-review', cwd='/tmp/R1', permission_mode='explain',
            )
            spawn = manager.start_kwargs
            self.assertEqual(spawn['initial_prompt'] == '/code-review', backend != 'grok')
            self.assertEqual(spawn['allowed_tools'], 'Read,Glob,Grep')

    def test_codex_custom_instructions_cannot_become_cli_options(self):
        session = StreamingCodexSession(task_id='R1')
        for text in ('--base', '--base main --model x', '--sandbox danger-full-access', 'check\npaths'):
            argv, stdin = session._standalone_turn('/review ' + text)
            self.assertEqual(argv[-1], '-')
            self.assertNotIn(text, argv)
            self.assertEqual(stdin, text)
        self.assertIsNone(session._standalone_turn('/reviewer'))


def _review_bypasses(root):
    violations = []
    parser = 'agent_core_lib/agent_core_lib/helpers/native_review.py'
    transport = 'codex_core_lib/codex_core_lib/session/streaming.py'
    for source in [*root.glob('*_core_lib'), root / 'webserver/kato_webserver']:
        for path in source.rglob('*.py'):
            relative = path.relative_to(root).as_posix()
            if '/tests/' in relative:
                continue
            code = path.read_text(encoding='utf-8')
            if 'review' not in code:
                continue
            for node in ast.walk(ast.parse(code, filename=relative)):
                if isinstance(node, ast.Constant) and node.value in ('/review', '/code-review'):
                    if relative != parser:
                        violations.append(f'{relative}:{node.lineno} use native_review_args')
                if isinstance(node, (ast.List, ast.Tuple)) and relative != transport:
                    args = [item.value for item in node.elts if isinstance(item, ast.Constant)]
                    if 'review' in args and ('exec' in args or '--json' in args):
                        violations.append(f'{relative}:{node.lineno} use StreamingCodexSession')
    return violations


class NativeReviewGateTests(unittest.TestCase):
    def test_only_the_parser_and_transport_define_native_review(self):
        self.assertEqual(_review_bypasses(Path(__file__).resolve().parents[1]), [])

    def test_gate_reports_a_second_parser_or_launcher(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'agent_core_lib/chat.py'
            source.parent.mkdir()
            source.write_text("if text == '/review':\n    run(['codex', 'exec', 'review'])\n", encoding='utf-8')
            self.assertCountEqual(_review_bypasses(root), [
                'agent_core_lib/chat.py:1 use native_review_args',
                'agent_core_lib/chat.py:2 use StreamingCodexSession',
            ])
