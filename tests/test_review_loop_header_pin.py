"""The UI recognises the review loop's chat message by its header — keep them in step.

``REVIEW_LOOP_FINDINGS_HEADER`` (Python) builds the first line of every message
the loop posts; ``reviewLoopPrompt.js`` (UI) finds that line to show the
message as kato's instead of "You asked". If either side's wording drifts, the
UI silently goes back to putting kato's words in the operator's mouth — so this
reads the JS pattern straight out of the source and runs it against what the
Python side really produces.
"""
from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

from review_loop_core_lib.review_loop_core_lib.chat_prompts import (
    build_continue_prompt,
    build_self_check_prompt,
    build_tests_fix_prompt,
    build_tests_prompt,
)
from review_loop_core_lib.review_loop_core_lib.findings_prompt import (
    build_findings_prompt,
)
from review_loop_core_lib.review_loop_core_lib.ports import LoopWording
from review_loop_core_lib.review_loop_core_lib.verdict import parse_review_verdict

from kato_core_lib.helpers.review_loop_guidance import (
    REVIEW_LOOP_FINDINGS_HEADER,
    REVIEW_LOOP_STAGE_HEADER,
)

_JS = (
    Path(__file__).resolve().parents[1]
    / 'webserver' / 'ui' / 'src' / 'components' / 'reviewLoop' / 'reviewLoopPrompt.js'
)


def _ui_pattern(name: str = 'REVIEW_LOOP_HEADER_PATTERN') -> re.Pattern:
    source = _JS.read_text(encoding='utf-8')
    match = re.search(name + r' = /(.+)/m;', source)
    assert match, f'{name} not found in reviewLoopPrompt.js'
    return re.compile(match.group(1), re.MULTILINE)


class HeaderPinTests(unittest.TestCase):

    def test_only_review_loop_guidance_builds_host_wording(self) -> None:
        root = Path(__file__).resolve().parents[1]
        violations = []
        for package in ('kato_core_lib', 'webserver/kato_webserver'):
            for path in (root / package).rglob('*.py'):
                if 'tests' in path.parts or path == root / 'kato_core_lib/helpers/review_loop_guidance.py':
                    continue
                source = path.read_text(encoding='utf-8')
                if 'LoopWording' not in source:
                    continue
                for node in ast.walk(ast.parse(source)):
                    if isinstance(node, ast.Call) and ast.unparse(node.func).split('.')[-1] == 'LoopWording':
                        violations.append(f'{path.relative_to(root)}:{node.lineno}')
        self.assertEqual(violations, [])

    def test_the_ui_pattern_matches_the_header_python_writes(self) -> None:
        header = REVIEW_LOOP_FINDINGS_HEADER.format(round=3, max_rounds=5)
        match = _ui_pattern().search(header)
        self.assertIsNotNone(match, header)
        self.assertEqual(match.groups(), ('3', '5'))

    def test_it_matches_a_real_findings_message_behind_a_preamble(self) -> None:
        verdict = parse_review_verdict(
            '<review-verdict>{"findings": [{"severity": "MAJOR", "title": "x"}]}</review-verdict>',
        )
        message = build_findings_prompt(
            task_id='T-1', verdict=verdict, round_number=2, max_rounds=5,
            wording=LoopWording(
                wrap_untrusted=lambda text, source: text,
                findings_header=REVIEW_LOOP_FINDINGS_HEADER,
            ),
        )
        respawned = 'WORKSPACE SCOPE — STRICT BOUNDARY\n...\n\n' + message
        self.assertEqual(_ui_pattern().search(respawned).groups(), ('2', '5'))


    def test_the_ui_recognises_every_stage_message_python_writes(self) -> None:
        wording = LoopWording(
            wrap_untrusted=lambda text, source: text,
            stage_header=REVIEW_LOOP_STAGE_HEADER,
        )
        pattern = _ui_pattern('REVIEW_LOOP_STAGE_PATTERN')
        for message, stage in (
            (build_self_check_prompt(turn=2, max_turns=3, wording=wording), 'self-check 2 of 3'),
            (build_tests_prompt(wording=wording), 'run the tests'),
            (build_tests_fix_prompt(task_id='T-1', failures=['x'], wording=wording),
             'fix the failing tests'),
            (build_continue_prompt(round_number=7, failing_tests=False, wording=wording),
             'continue round 7'),
        ):
            with self.subTest(stage=stage):
                respawned = 'WORKSPACE SCOPE — STRICT BOUNDARY\n...\n\n' + message
                self.assertEqual(pattern.search(respawned).group(1), stage)


if __name__ == '__main__':
    unittest.main()
