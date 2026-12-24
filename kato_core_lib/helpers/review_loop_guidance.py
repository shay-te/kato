"""Kato's built-in review loop prompts and per-stage operator instructions."""

from __future__ import annotations

from dataclasses import replace

from review_loop_core_lib.review_loop_core_lib.chat_prompts import (
    build_self_check_prompt, build_tests_prompt, build_tests_fix_prompt,
)
from review_loop_core_lib.review_loop_core_lib.data.state import FindingSeverity, ReviewFinding
from review_loop_core_lib.review_loop_core_lib.diff import RenderedDiff
from review_loop_core_lib.review_loop_core_lib.findings_prompt import build_findings_prompt
from review_loop_core_lib.review_loop_core_lib.ports import LoopWording, RepoDiff
from review_loop_core_lib.review_loop_core_lib.reviewer_prompt import build_reviewer_prompt
from review_loop_core_lib.review_loop_core_lib.runner import DEFAULT_MAX_ROUNDS, RunnerOptions
from review_loop_core_lib.review_loop_core_lib.verdict import ReviewVerdict
from sandbox_core_lib.sandbox_core_lib.workspace_delimiter import wrap_untrusted_workspace_content

from kato_core_lib.helpers.kato_settings_store_utils import live_setting
from kato_core_lib.data_layers.data.sentinels import KATO_TASK_DONE_SENTINEL

# The FIRST line of every message the loop posts into a task's chat. The UI
# keys off it to show the message as kato's ("Kato · review loop round 2/5")
# instead of "You asked" — keep it in step with
# ``webserver/ui/src/components/reviewLoop/reviewLoopPrompt.js`` (a test pins
# the two together).
REVIEW_LOOP_FINDINGS_HEADER = 'Kato review loop — round {round} of {max_rounds}'

# The FIRST line of the loop's other chat messages — the self-check and the
# test run ("Kato review loop — self-check 1 of 3", "… — run the tests",
# "… — fix the failing tests"). Same reason as the findings header: the UI
# labels them as kato's, not "You asked". Pinned to the same JS pattern.
REVIEW_LOOP_STAGE_HEADER = 'Kato review loop — {stage}'

# For the agent fixing the findings. The done marker matters most: printed
# here it would start kato's publish flow in the middle of a review cycle.
REVIEW_LOOP_FIXER_GUIDANCE = (
    f'- This is one round of an automated review loop, not the end of the task: '
    f'kato reviews the change again when you finish. Never print '
    f'{KATO_TASK_DONE_SENTINEL} in this reply.'
)

# For the independent reviewer.
REVIEW_LOOP_REVIEWER_GUIDANCE = (
    'If a lessons file is named in your system prompt, its rules are binding '
    'project rules too: a change that breaks one is a finding.'
)

BUILTIN_WORDING = LoopWording(
    wrap_untrusted=lambda text, source: wrap_untrusted_workspace_content(
        text, source_path=source,
    ),
    findings_header=REVIEW_LOOP_FINDINGS_HEADER,
    stage_header=REVIEW_LOOP_STAGE_HEADER,
    reviewer_guidance=REVIEW_LOOP_REVIEWER_GUIDANCE,
    findings_guidance=REVIEW_LOOP_FIXER_GUIDANCE,
)

REVIEW_TIMEOUT_ENV = 'KATO_REVIEW_LOOP_TIMEOUT_SECONDS'
REVIEWER_KEY = 'KATO_REVIEW_LOOP_REVIEWER_INSTRUCTIONS'
FIXER_KEY = 'KATO_REVIEW_LOOP_FIXER_INSTRUCTIONS'
SELF_CHECK_KEY = 'KATO_REVIEW_LOOP_SELF_CHECK_INSTRUCTIONS'
TESTING_KEY = 'KATO_REVIEW_LOOP_TESTING_INSTRUCTIONS'
REVIEW_LOOP_SETTINGS_KEYS = frozenset({
    REVIEW_TIMEOUT_ENV, REVIEWER_KEY, FIXER_KEY, SELF_CHECK_KEY, TESTING_KEY,
})
INSTRUCTIONS_MAX_CHARS = 4000


def _additional(key: str) -> str:
    text = live_setting(key)[:INSTRUCTIONS_MAX_CHARS]
    if not text:
        return ''
    return f'\n\nAdditional operator instructions (keep the required response format):\n{text}'


def with_review_loop_instructions(wording: LoopWording) -> LoopWording:
    """Snapshot the saved additions once per start or resume."""
    return replace(
        wording,
        reviewer_guidance=wording.reviewer_guidance + _additional(REVIEWER_KEY),
        fixer_guidance=_additional(FIXER_KEY),
        self_check_guidance=_additional(SELF_CHECK_KEY),
        testing_guidance=_additional(TESTING_KEY),
    )


def review_loop_prompt_fields() -> list[tuple]:
    """Render sample prompts through the same builders as a live loop."""
    task = '[task]'
    repo = RepoDiff(repo_id='[repository]', diff='[diff]')
    finding = ReviewFinding(severity=FindingSeverity.MAJOR, title='[finding]', id='R1-1')
    stages = [
        (REVIEWER_KEY, 'Reviewer instructions',
         'The independent reviewer checks the changes for issues in each round.',
         build_reviewer_prompt(
             task_id=task, task_summary='[summary]', task_description='[description]',
             diffs=[repo], rendered=RenderedDiff(text=repo.diff, repos=1, files=1, omitted_files=()),
             wording=BUILTIN_WORDING,
         )),
        (FIXER_KEY, 'Fixer instructions',
         'The task agent addresses blocking findings and reports what it changed.',
         build_findings_prompt(
             task_id=task, verdict=ReviewVerdict((finding,)), round_number=1,
             max_rounds=DEFAULT_MAX_ROUNDS, wording=BUILTIN_WORDING,
         )),
        (SELF_CHECK_KEY, 'Self-check instructions',
         'When self-check is on, the task agent checks its work before independent review.',
         build_self_check_prompt(
             turn=1, max_turns=RunnerOptions().self_check_turns, wording=BUILTIN_WORDING,
         )),
        (TESTING_KEY, 'Testing instructions',
         'When test verification is on, the task agent uses these for test runs and fixes.',
         build_tests_prompt(wording=BUILTIN_WORDING) + '\n\n' + build_tests_fix_prompt(
             task_id=task, failures=['[failure]'], wording=BUILTIN_WORDING,
         )),
    ]
    return [
        (key, 'textarea', label, help_text, {
            'panel': 'review-loop', 'group': 'Prompt instructions',
            'max_length': INSTRUCTIONS_MAX_CHARS, 'prompt_preview': preview,
        })
        for key, label, help_text, preview in stages
    ]
