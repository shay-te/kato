"""One review loop for one task, driven on its own thread.

    [self_check] the main chat reviews + fixes its own change (≤ N turns)
    begin round n
      [verify_tests] no review starts on code whose tests fail: the chat runs
                     them (unless they passed on exactly this code) ─▶ failing:
                     sent back ─▶ fixed ─▶ run again, until they pass. Still
                     failing after ``tests_fix_attempts`` fixes ─▶ done: STUCK
      ─▶ wait for the chat to settle ─▶ review: the whole diff the first
                     time, then only what moved since the last review (told the
                     decisions so far; settled repeats and findings the task has
                     nothing to do with don't block; a clean-room confirmation
                     reads the whole diff, told only what was ruled out)
      no blocking finding:
        [verify_tests] the code moved on since its tests passed ─▶ the same,
                       after the review; a fix ─▶ round n+1 reviews it
        [confirm_clean] the reviewer saw the ledger ─▶ clean-room round n+1
        otherwise ........................... done: CLEAN
      claimed fixes all still there ........ done: STUCK       (nothing sent)
      otherwise ─▶ wait for the chat ─▶ send the findings ─▶ wait for the fix
                 ─▶ read its decisions
      n is the last round .................. done: MAX_ROUNDS  (sent; no round
                                                                  left to re-review it)
      otherwise ─▶ begin round n+1
    any cancel ─▶ STOPPED (or INTERRUPTED)    anything broken ─▶ FAILED

A loop cut off part-way (stopped, failed, interrupted or stuck) can be RESUMED:
it finishes the step it was cut off in — the round's review run again, a
"continue" nudge to a chat that was mid-fix, findings not yet sent — and goes
on as if it had never stopped (``ReviewLoopState.resume_point``).

Every wait is a ``cancel_event`` wait, so a Stop ends the loop within one poll
and a running review is killed through the reviewer's own cancel handling. The
state is saved after every step, so what an operator sees is never more than
one step behind.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Callable

from review_loop_core_lib.review_loop_core_lib.chat_prompts import (
    build_continue_prompt,
    build_self_check_prompt,
    build_tests_fix_prompt,
    build_tests_prompt,
)
from review_loop_core_lib.review_loop_core_lib.data.state import (
    ResumePoint,
    ResumeStage,
    ReviewLoopPhase,
    ReviewLoopState,
    ReviewLoopStatus,
    ReviewRound,
    SelfCheckTurn,
    TestReport,
    TestsStep,
)
from review_loop_core_lib.review_loop_core_lib.diff import (
    DEFAULT_BUDGET_CHARS,
    RenderedDiff,
    candidate_digest,
    file_digests,
    render_changes_since,
    render_review_diff,
)
from review_loop_core_lib.review_loop_core_lib.findings_prompt import (
    build_findings_prompt,
)
from review_loop_core_lib.review_loop_core_lib.older_failures import changed_paths, hold_to_the_task
from review_loop_core_lib.review_loop_core_lib.progress import LoopMemory, loop_memory
from review_loop_core_lib.review_loop_core_lib.ports import (
    ChatChannel,
    ChatTurnEnd,
    LoopObserver,
    LoopWording,
    Readiness,
    RepoDiff,
    Reviewer,
    TaskDiffSource,
)
from review_loop_core_lib.review_loop_core_lib.response import (
    parse_fix_response,
    parse_self_check,
    parse_test_report,
)
from review_loop_core_lib.review_loop_core_lib.reviewer_prompt import (
    build_reviewer_prompt,
    build_verdict_repair_prompt,
)
from review_loop_core_lib.review_loop_core_lib.store import (
    ArtifactKind,
    ReviewLoopStore,
)
from review_loop_core_lib.review_loop_core_lib.verdict import (
    STUCK_AFTER_MISSED_FIXES,
    ReviewVerdict,
    ReviewVerdictError,
    count_missed_fixes,
    is_stuck,
    mark_repeats,
    parse_review_verdict,
    settle_findings,
)

DEFAULT_MAX_ROUNDS = 5
# The most reviews one loop may run, whatever is asked for. Hard changes take
# many rounds (a security hardening pass can take dozens); the operator picks.
MAX_ROUNDS_LIMIT = 30


NO_CHANGES_REASON = 'this task has no code changes'


@dataclass(frozen=True)
class RunnerOptions(object):
    """Timing knobs. The defaults are for real use; tests shrink them."""

    poll_seconds: float = 2.0
    # The chat must stay free this long before the loop uses it, so the
    # operator's own queued message (sent the moment a turn ends) goes first.
    settle_seconds: float = 5.0
    chat_wait_timeout_seconds: float = 7200.0
    fix_turn_timeout_seconds: float = 7200.0
    # A chat with no session at all for this long during a fix has ended.
    session_gone_grace_seconds: float = 90.0
    diff_budget_chars: int = DEFAULT_BUDGET_CHARS
    # The most self-check turns before the independent review starts anyway.
    self_check_turns: int = 3
    # The most times one round's failing tests go back to the chat before the
    # loop stops as STUCK instead of reviewing on (a resume gives one more).
    tests_fix_attempts: int = 3


class _Finish(Exception):
    """Unwinds the loop to its end with a final status."""

    def __init__(self, status: ReviewLoopStatus, reason: str = '') -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


def _nothing_to_review(diffs: list[RepoDiff]) -> _Finish:
    """How an empty diff ends the loop.

    Only a diff that was really read counts as empty: a repository that could
    not be read has zero files too, and calling that "no changes" would hide it.
    """
    for repo in diffs:
        if repo.error:
            return _Finish(
                ReviewLoopStatus.FAILED,
                f'could not read the changes in {repo.repo_id}: {repo.error}',
            )
    return _Finish(ReviewLoopStatus.NOTHING_TO_REVIEW, NO_CHANGES_REASON)


#: How much of a failed turn's own words a reason carries.
_TURN_ERROR_MAX_CHARS = 600


def _turn_failed(what: str, turn: ChatTurnEnd) -> str:
    """"the chat's test run turn ended with an error: <why>" — the agent's
    own words when it gave any, shortened to one line."""
    why = ' '.join(str(turn.error or '').split())
    if len(why) > _TURN_ERROR_MAX_CHARS:
        why = why[:_TURN_ERROR_MAX_CHARS - 1].rstrip() + '…'
    head = f'the chat\'s {what} turn ended with an error'
    return f'{head}: {why}' if why else head


def _round_outcome(status: ReviewLoopStatus) -> str:
    """What a round still open when the loop ended is recorded as."""
    if status in (ReviewLoopStatus.STOPPED, ReviewLoopStatus.INTERRUPTED):
        return 'stopped'
    if status is ReviewLoopStatus.NOTHING_TO_REVIEW:
        return 'nothing_to_review'
    return 'failed'


class ReviewLoopRunner(object):
    """Drives ``state`` to a final status; see the module docstring."""

    def __init__(
        self,
        state: ReviewLoopState,
        *,
        diff_source: TaskDiffSource,
        reviewer: Reviewer,
        chat: ChatChannel,
        store: ReviewLoopStore,
        wording: LoopWording,
        task_summary: str = '',
        task_description: str = '',
        observer: LoopObserver | None = None,
        on_finished: Callable[[ReviewLoopRunner], None] | None = None,
        options: RunnerOptions | None = None,
        clock: Callable[[], float] = time.time,
        logger: logging.Logger | None = None,
    ) -> None:
        self._state = state
        # Where a resumed loop picks up (see ``start``); None = a new loop.
        self._resume: ResumePoint | None = None
        self._task_id = state.task_id
        self._diff_source = diff_source
        self._reviewer = reviewer
        self._chat = chat
        self._store = store
        self._wording = wording
        self._task_summary = task_summary
        self._task_description = task_description
        self._observer = observer
        self._on_finished = on_finished
        self._options = options or RunnerOptions()
        self._clock = clock
        self._logger = logger or logging.getLogger('ReviewLoopRunner')
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._cancel_status = ReviewLoopStatus.STOPPED
        self._cancel_reason = ''
        self._thread: threading.Thread | None = None

    # ----- control -----

    @property
    def task_id(self) -> str:
        return self._task_id

    def start(self, *, resume: ResumePoint | None = None) -> None:
        """Run the loop on its own thread. ``resume``: pick a cut-off loop up
        at that point — ``ReviewLoopState.reopen`` has already put the state
        back to RUNNING there."""
        self._resume = resume
        self._save()
        self._notify('resumed' if resume is not None else 'started')
        self._thread = threading.Thread(
            target=self._run, name=f'review-loop-{self._task_id}', daemon=True,
        )
        self._thread.start()

    def cancel(
        self, reason: str, *, status: ReviewLoopStatus = ReviewLoopStatus.STOPPED,
    ) -> None:
        with self._lock:
            if self._state.is_terminal or self._cancel.is_set():
                return
            self._cancel_status = status
            self._cancel_reason = reason
        self._cancel.set()

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    @property
    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def snapshot(self) -> ReviewLoopState:
        with self._lock:
            return self._state.copy()

    # ----- the loop -----

    def _run(self) -> None:
        try:
            self._loop()
        except _Finish as finish:
            self._finish(finish.status, finish.reason)
        except Exception as exc:
            self._logger.exception('review loop for %s broke', self._task_id)
            # The type too: ``str(KeyError())`` can be a bare quote, or nothing.
            self._finish(
                ReviewLoopStatus.FAILED, f'unexpected error: {exc.__class__.__name__}: {exc}'.rstrip(': '),
            )
        finally:
            if self._on_finished is not None:
                self._on_finished(self)

    def _loop(self) -> None:
        """Rounds until one of them ends the loop — the last always does."""
        if self._resume is not None:
            review_round = self._resume_step(self._resume)
        else:
            self._stop_if_nothing_to_review()
            if self._state.self_check:
                self._self_check_phase()
            review_round = None
        while True:
            if review_round is None:
                review_round = self._begin_round(self._state.round + 1)
            self._run_round(review_round)
            review_round = None

    def _run_round(self, review_round: ReviewRound) -> None:
        """Review the change, then act on the verdict. Returns when the loop
        goes on to another round; raises ``_Finish`` when it ends."""
        # What the rounds before this one taught the loop. Derived from them
        # each time, never carried along, so a resumed loop judges this review
        # exactly as an uninterrupted one would (``progress.py``).
        memory = self._memory_before(review_round)
        if self._state.verify_tests:
            # No review starts on code whose tests fail — the last round's
            # included: its review comes after, so it sees the fix.
            self._settle_tests(review_round, memory, review_follows=True)
        self._wait_for_chat(ReviewLoopPhase.WAITING_TO_REVIEW)
        # This round is the clean-room sweep asked for by the last one.
        verdict = self._review(review_round, clean_room=memory.confirm_next)
        if verdict.is_clean:
            self._after_clean_review(review_round, verdict, memory)
        else:
            self._after_blocking_review(review_round, verdict, memory)

    def _after_clean_review(
        self, review_round: ReviewRound, verdict: ReviewVerdict, memory: LoopMemory,
    ) -> None:
        """No blocking finding: the tests, a confirming sweep, then CLEAN."""
        number = review_round.number
        max_rounds = self._state.max_rounds
        confirming = review_round.sweep
        # The tests passed before the review; if the code moved on since, they
        # run again on it (and a round resumed in them goes on with them).
        if self._state.verify_tests:
            fixed = self._settle_tests(review_round, memory, review_follows=False)
            if fixed and self._code_changed_since(review_round):
                # The fix is code this round's review never saw.
                self._close_round(review_round, 'tests_fixed')
                self._notify('tests_fixed')
                return
        # A clean verdict from a reviewer told the fix ping-pong
        # (``confirm_clean``) — or ANY clean verdict (``extra_sweep``) — needs
        # one more reviewer, told nothing, to agree. The sweep it asks for is
        # the last word.
        wants_sweep = not confirming and (
            self._state.extra_sweep
            or (self._state.confirm_clean and not review_round.blind)
        )
        if wants_sweep and number < max_rounds:
            self._close_round(review_round, 'clean')
            return
        # A clean verdict covers the code that reviewer saw — nothing else. If
        # the tree moved on meanwhile, review it again (the same kind of
        # review: a sweep is redone as a sweep).
        if self._code_changed_since(review_round):
            self._close_round(review_round, 'changed')
            self._notify('changed')
            if number == max_rounds:
                raise _Finish(
                    ReviewLoopStatus.MAX_ROUNDS,
                    f'the code changed after round {number} found it clean, '
                    'and no round was left to review it again',
                )
            return
        self._close_round(review_round, 'clean')
        raise _Finish(ReviewLoopStatus.CLEAN, self._clean_reason(
            review_round, verdict, confirmed=confirming, no_room=wants_sweep,
        ))

    def _after_blocking_review(
        self, review_round: ReviewRound, verdict: ReviewVerdict, memory: LoopMemory,
    ) -> None:
        """Blocking findings: stuck, or sent to be fixed — the last round too.

        A finding left unfixed only because no round remained to re-review it
        is worse than a fix no one re-checked: the last round still gets its
        chance (:meth:`_after_fix_for_blocking_round` ends the loop once that
        fix turn is in, since there is no round n+1 to read it).
        """
        current = review_round.blocking_fingerprints
        missed = memory.missed
        if memory.previous is not None:
            missed = count_missed_fixes(missed, memory.previous, current)
        verdict = self._mark_repeats(review_round, verdict, missed, memory.first_ids)
        # Stuck only when every blocking issue left has survived
        # STUCK_AFTER_MISSED_FIXES fixes: anything new, or a repeat that has
        # missed only once, goes back to the chat.
        if is_stuck(current, missed):
            self._close_round(review_round, 'stuck')
            raise _Finish(ReviewLoopStatus.STUCK, _stuck_reason(verdict))
        prompt, dispatched_at = self._send_findings(review_round, verdict)
        self._await_fix(review_round, prompt, dispatched_at)
        self._after_fix_for_blocking_round(review_round)

    def _after_fix_for_blocking_round(self, review_round: ReviewRound) -> None:
        """A blocking round's fix turn just ended. The last round ends the
        loop here — there is no round left to read the fix back — every
        other round goes on to review it (the caller's loop continues)."""
        if review_round.number != self._state.max_rounds:
            return
        blocking = len(review_round.blocking_fingerprints)
        self._close_round(review_round, 'max_rounds')
        raise _Finish(
            ReviewLoopStatus.MAX_ROUNDS,
            f'sent {blocking} blocking issue(s) found on the last round for a fix — '
            'no round is left to confirm it landed',
        )

    def _memory_before(self, review_round: ReviewRound) -> LoopMemory:
        return loop_memory(
            earlier for earlier in self.snapshot().rounds
            if earlier.number < review_round.number
        )

    # ----- resuming -----

    def _resume_step(self, point: ResumePoint) -> ReviewRound | None:
        """Finish the step the loop was cut off in.

        Returns the round to review when that step IS the review (its own,
        run again); None when the loop goes on with a new round.
        """
        stage = point.stage
        if stage is ResumeStage.SELF_CHECK:
            self._self_check_phase(first_turn=point.number)
            return None
        review_round = self._state.current_round
        if review_round is None or review_round.number != point.number:
            return None  # the review of a round not begun yet
        if stage is ResumeStage.REVIEW:
            return review_round
        if stage is ResumeStage.CONTINUE_FIX:
            prompt, dispatched_at = self._nudge(review_round, failing_tests=False)
            self._await_fix(review_round, prompt, dispatched_at)
            self._after_fix_for_blocking_round(review_round)
            return None
        if stage is ResumeStage.SEND_FINDINGS:
            # Sent as saved — with the repeat marks a stuck round was judged by.
            prompt, dispatched_at = self._send_findings(review_round, _saved_verdict(review_round))
            self._await_fix(review_round, prompt, dispatched_at)
            self._after_fix_for_blocking_round(review_round)
            return None
        if stage is ResumeStage.SEND_TESTS_FIX:
            # Sent even past ``tests_fix_attempts``: resuming a loop stuck on
            # its tests is the operator asking for one more try.
            self._fix_tests(review_round, review_round.tests)
        # The round's tests go on from their next step (a fix still running is
        # nudged), then — before its review — the review, or its clean
        # review concludes.
        if not review_round.reviewed_at:
            return review_round
        self._after_clean_review(
            review_round, _saved_verdict(review_round), self._memory_before(review_round),
        )
        return None

    def _nudge(self, review_round: ReviewRound, *, failing_tests: bool) -> tuple[str, float]:
        """The loop's own "continue": the round's message is already in the
        chat, so the chat is asked to carry on, not sent it again."""
        prompt = build_continue_prompt(
            round_number=review_round.number, failing_tests=failing_tests, wording=self._wording,
        )
        dispatched_at = self._deliver(
            prompt, wait_phase=ReviewLoopPhase.WAITING_TO_SEND, label='continue nudge',
        )
        self._set_phase(ReviewLoopPhase.AWAITING_FIX)
        self._notify('nudged')
        return prompt, dispatched_at

    def _mark_repeats(
        self, review_round: ReviewRound, verdict: ReviewVerdict,
        missed: dict[str, int], first_ids: dict[str, str],
    ) -> ReviewVerdict:
        """Mark the round's repeats (``mark_repeats``) on the saved round too,
        so the view shows them as well as the chat's message."""
        findings = mark_repeats(verdict.findings, missed, first_ids)
        with self._lock:
            review_round.findings = list(findings)
        self._save()
        return replace(verdict, findings=findings)

    def _clean_reason(
        self, review_round: ReviewRound, verdict: ReviewVerdict, *,
        confirmed: bool, no_room: bool,
    ) -> str:
        """Why the loop ended clean, with what backs it up."""
        reason = f'round {review_round.number} found no blocking issues'
        if review_round.rechecked_files:
            reason += ' in what changed since the last review'
        asides = []
        if verdict.settled:
            asides.append(f'{len(verdict.settled)} raised again were settled earlier')
        if verdict.off_task:
            asides.append(f'{len(verdict.off_task)} not part of this task')
        if asides:
            reason += f' ({"; ".join(asides)})'
        notes = []
        if confirmed:
            notes.append('confirmed by a clean-room review')
        elif no_room:
            notes.append('no round left for a clean-room review')
        tests = review_round.tests or self._latest_tests()
        if self._state.verify_tests:
            notes.append(_tests_note(tests))
        return reason + ''.join(f'; {note}' for note in notes)

    def _code_changed_since(self, review_round: ReviewRound) -> bool:
        """Whether the task's change is no longer the one this round reviewed."""
        return candidate_digest(self._diff_source(self._task_id)) != review_round.diff_digest

    def _latest_tests(self) -> TestReport | None:
        with self._lock:
            for earlier in reversed(self._state.rounds):
                if earlier.tests is not None:
                    return earlier.tests
        return None

    def _begin_round(self, number: int) -> ReviewRound:
        review_round = ReviewRound(number=number, started_at=self._clock())
        with self._lock:
            self._state.rounds.append(review_round)
            # In the same step: round N must never read as still in round N-1's
            # phase ("awaiting fix") — a stop seen there is not a fix cut off.
            self._state.phase = ReviewLoopPhase.WAITING_TO_REVIEW
            self._state.phase_started_at = review_round.started_at
            self._state.waiting_for = ''
        self._save()
        return review_round

    def _render(self, diffs: list[RepoDiff]) -> RenderedDiff:
        return render_review_diff(diffs, budget_chars=self._options.diff_budget_chars)

    def _stop_if_nothing_to_review(self) -> None:
        """Say so at once, before a self-check or a test run spends a turn on it."""
        diffs = self._diff_source(self._task_id)
        if self._render(diffs).is_empty:
            raise _nothing_to_review(diffs)

    def _review(self, review_round: ReviewRound, *, clean_room: bool = False) -> ReviewVerdict:
        """One independent review: of the whole change, or a re-check of what
        moved since the last review (``_changes_since_last_review``).

        ``clean_room``: a sweep of the whole change by a reviewer told nothing
        of how the fixes went, so it cannot lean on them. It IS told what was
        ruled out with evidence: those rulings are about the task, not the
        fixes, and a reader who never saw them reopens them in new words that
        the fingerprints below cannot match. Settled findings stay settled
        either way: that is the loop's call on the evidence, not something the
        reviewer decides.
        """
        self._set_phase(ReviewLoopPhase.REVIEWING)
        diffs = self._diff_source(self._task_id)
        rendered = self._render(diffs)
        with self._lock:
            review_round.diff_repos = rendered.repos
            review_round.diff_files = rendered.files
            review_round.diff_omitted = len(rendered.omitted_files)
            review_round.diff_digest = candidate_digest(diffs)
        if rendered.is_empty:
            raise _nothing_to_review(diffs)
        recheck = None if clean_room else self._changes_since_last_review(review_round, diffs)
        state = self.snapshot()
        self._store.write_artifact(state, review_round.number, ArtifactKind.DIFF, rendered.text)
        self._store.write_artifact(
            state, review_round.number, ArtifactKind.FILES, json.dumps(file_digests(diffs)),
        )
        if recheck is not None:
            self._store.write_artifact(
                state, review_round.number, ArtifactKind.CHANGES, recheck.text,
            )
        ledger = state.ledger()
        with self._lock:
            review_round.blind = clean_room or not ledger
            review_round.sweep = clean_room
            review_round.rechecked_files = recheck.files if recheck is not None else 0
        self._notify('reviewing')
        prompt = build_reviewer_prompt(
            task_id=self._task_id,
            task_summary=self._task_summary,
            task_description=self._task_description,
            diffs=diffs,
            rendered=rendered,
            wording=self._wording,
            ledger=[entry for entry in ledger if entry.response.settles] if clean_room else ledger,
            recheck=recheck,
        )
        try:
            reply = self._reviewer.review(
                prompt, task_id=self._task_id, cancel_event=self._cancel,
                model=self._state.model,
            )
        except Exception as exc:
            self._raise_if_cancelled()  # a Stop mid-review is a stop, not a failure
            raise _Finish(ReviewLoopStatus.FAILED, f'the review run failed: {exc}') from exc
        self._raise_if_cancelled()
        self._store.write_artifact(state, review_round.number, ArtifactKind.REVIEW, reply)
        try:
            verdict = parse_review_verdict(reply, round_number=review_round.number)
        except ReviewVerdictError as exc:
            if not reply.strip():
                raise _Finish(
                    ReviewLoopStatus.FAILED, f'the reviewer\'s reply had no usable verdict ({exc})',
                ) from exc
            verdict = self._repair_verdict(state, review_round.number, reply)
        verdict = settle_findings(verdict, ledger)
        with self._lock:
            review_round.findings = list(verdict.findings)
            review_round.reviewed_at = self._clock()
        self._save()
        self._notify('reviewed')
        return verdict

    def _repair_verdict(self, state: ReviewLoopState, round_number: int, report: str) -> ReviewVerdict:
        self._raise_if_cancelled()
        self._set_waiting('formatting the saved review report')
        try:
            repaired = self._reviewer.review(
                build_verdict_repair_prompt(report, wording=self._wording),
                task_id=self._task_id, cancel_event=self._cancel, model=state.model,
            )
            self._raise_if_cancelled()
            self._store.write_artifact(state, round_number, ArtifactKind.REVIEW_REPAIR, repaired)
            verdict = parse_review_verdict(repaired, round_number=round_number)
            if not verdict.findings:
                raise ReviewVerdictError('the formatting retry did not preserve any findings')
        except _Finish:
            raise
        except Exception as exc:
            self._raise_if_cancelled()
            raise _Finish(
                ReviewLoopStatus.FAILED,
                f'the reviewer\'s reply had no usable verdict after one formatting retry ({exc})',
            ) from exc
        self._set_waiting('')
        return verdict

    def _changes_since_last_review(
        self, review_round: ReviewRound, diffs: list[RepoDiff],
    ) -> RenderedDiff | None:
        """How the change moved since the last finished review; None when this
        round must read all of it: no review came before (or one saved before
        re-checks existed), nothing moved, or a repository cannot be read."""
        state = self.snapshot()
        reviewed = [
            earlier.number for earlier in state.rounds
            if earlier.number < review_round.number and earlier.reviewed_at
        ]
        if not reviewed or any(repo.error for repo in diffs):
            return None
        digests, seen = (
            self._store.read_artifact(self._task_id, state.loop_id, reviewed[-1], kind)
            for kind in (ArtifactKind.FILES, ArtifactKind.DIFF)
        )
        if digests is None or seen is None:
            return None
        changes = render_changes_since(
            diffs, json.loads(digests), seen, budget_chars=self._options.diff_budget_chars,
        )
        return None if changes.is_empty else changes

    def _send_findings(
        self, review_round: ReviewRound, verdict: ReviewVerdict,
    ) -> tuple[str, float]:
        prompt = build_findings_prompt(
            task_id=self._task_id,
            verdict=verdict,
            round_number=review_round.number,
            max_rounds=self._state.max_rounds,
            wording=self._wording,
        )
        self._store.write_artifact(
            self.snapshot(), review_round.number, ArtifactKind.PROMPT, prompt,
        )
        dispatched_at = self._deliver(
            prompt, wait_phase=ReviewLoopPhase.WAITING_TO_SEND, label='findings',
        )
        with self._lock:
            review_round.sent_at = dispatched_at
            # A fix of the tests before the review may have set it.
            review_round.fixed_at = 0.0
            review_round.outcome = 'sent'
        self._set_phase(ReviewLoopPhase.AWAITING_FIX)
        self._notify('sent')
        return prompt, dispatched_at

    def _await_fix(
        self, review_round: ReviewRound, prompt: str, dispatched_at: float,
        *, decisions: bool = True,
    ) -> None:
        """Wait for the fix turn; read its decisions on the findings it was
        sent (``decisions``) — a failing-tests fix has none to give, and is
        not the round's last step: its tests run again."""
        turn = self._await_turn(prompt, dispatched_at, what='fix')
        if decisions:
            self._record_responses(review_round, turn.text)
        with self._lock:
            review_round.fixed_at = turn.received_at
            if decisions:
                review_round.finished_at = self._clock()
        self._save()
        self._notify('fixed')

    def _self_check_phase(self, first_turn: int = 1) -> None:
        """The main chat reviews and fixes its own change, before any reviewer.

        Up to ``self_check_turns`` turns, until the chat says this pass found
        nothing more. A reply without a readable block ends the phase too — a
        chat that cannot say it is done is not asked again and again; the
        independent review that follows catches what is left. A resumed loop
        starts at the turn it was cut off in (``first_turn``).
        """
        max_turns = max(1, int(self._options.self_check_turns))
        for number in range(first_turn, max_turns + 1):
            turn = SelfCheckTurn(number=number, started_at=self._clock())
            with self._lock:
                self._state.self_checks.append(turn)
            self._save()
            prompt = build_self_check_prompt(turn=number, max_turns=max_turns, wording=self._wording)
            dispatched_at = self._deliver(
                prompt, wait_phase=ReviewLoopPhase.SELF_CHECK, label='self-check request',
            )
            self._notify('self_check')
            reply = self._await_turn(prompt, dispatched_at, what='self-check')
            if reply.text:
                self._store.write_artifact(
                    self.snapshot(), number, ArtifactKind.SELF_CHECK, reply.text,
                )
            clean, fixed, summary = parse_self_check(reply.text)
            with self._lock:
                turn.finished_at = reply.received_at
                turn.clean = clean
                turn.fixed = fixed
                turn.summary = summary
            self._save()
            self._notify('self_checked')
            if clean is not False:
                return

    def _settle_tests(
        self, review_round: ReviewRound, memory: LoopMemory, *, review_follows: bool,
    ) -> bool:
        """Have the tests pass on the code as it is now, fixing them inside
        this round: run ─▶ failing: sent back ─▶ the chat's fix ─▶ run again.

        Not run when they passed on exactly this code (an earlier round's run,
        or this round's). Each step is read off the round
        (``ReviewRound.tests_step``), so a resumed loop takes the one it was
        cut off in. Ends the loop when the fixes stop landing (STUCK) — or,
        with no review to follow (``review_follows``) on the last round, when
        a fix could never be reviewed (MAX_ROUNDS). Returns whether a fix was
        sent here.
        """
        fixes_before = review_round.tests_fixes
        while True:
            diffs = self._diff_source(self._task_id)
            digest = candidate_digest(diffs)
            if not review_round.test_runs and memory.tests_digest == digest:
                return False
            step = review_round.tests_step(digest)
            if step is TestsStep.DONE:
                return review_round.tests_fixes > fixes_before
            if step is TestsStep.RUN:
                self._verify_tests(review_round, digest, changed=changed_paths(diffs))
            elif step is TestsStep.AWAIT_FIX:
                prompt, dispatched_at = self._nudge(review_round, failing_tests=True)
                self._await_fix(review_round, prompt, dispatched_at, decisions=False)
            else:
                self._send_failing_tests(review_round, review_follows=review_follows)

    def _verify_tests(
        self, review_round: ReviewRound, digest: str, *, changed: Iterable[str] = (),
    ) -> TestReport:
        """Have the main chat run the tests on the current tree — the change
        ``digest`` names, which a pass covers and nothing else — and report.

        ``changed``: the files that change touches. A test the chat calls
        "already failing" that names one of them is held to the task
        (``older_failures``)."""
        latest = review_round.tests
        prompt = build_tests_prompt(
            wording=self._wording,
            after_fix=latest is not None and latest.passed is False,
            before_review=not review_round.reviewed_at,
        )
        dispatched_at = self._deliver(
            prompt, wait_phase=ReviewLoopPhase.VERIFYING, label='test request',
        )
        self._notify('verifying')
        reply = self._await_turn(prompt, dispatched_at, what='test run')
        if reply.text:
            self._store.write_artifact(
                self.snapshot(), review_round.number, ArtifactKind.TESTS, reply.text,
            )
        report = hold_to_the_task(parse_test_report(reply.text, now=reply.received_at), changed)
        report.diff_digest = digest
        with self._lock:
            review_round.test_runs.append(report)
        self._save()
        self._notify('verified')
        return report

    def _send_failing_tests(self, review_round: ReviewRound, *, review_follows: bool) -> None:
        """The latest run failed: send it back to be fixed — unless the fixes
        have stopped landing, or no review is left to look at the fix."""
        number = review_round.number
        if not review_follows and number >= self._state.max_rounds:
            self._close_round(review_round, 'max_rounds')
            raise _Finish(
                ReviewLoopStatus.MAX_ROUNDS, f'the tests still fail after {number} reviews',
            )
        if review_round.tests_fixes >= max(1, int(self._options.tests_fix_attempts)):
            self._close_round(review_round, 'stuck')
            raise _Finish(ReviewLoopStatus.STUCK, _tests_stuck_reason(review_round))
        self._fix_tests(review_round, review_round.tests)

    def _fix_tests(self, review_round: ReviewRound, report: TestReport) -> None:
        """Send the failing tests back to the chat, and wait for its fix."""
        failures = report.failures or [report.summary or 'the tests failed']
        attempt = review_round.tests_fixes + 1
        prompt = build_tests_fix_prompt(
            task_id=self._task_id, failures=failures, attempt=attempt, wording=self._wording,
        )
        self._store.write_artifact(
            self.snapshot(), review_round.number, ArtifactKind.PROMPT, prompt,
        )
        dispatched_at = self._deliver(
            prompt, wait_phase=ReviewLoopPhase.WAITING_TO_SEND, label='failing tests',
        )
        with self._lock:
            review_round.sent_at = dispatched_at
            review_round.fixed_at = 0.0
            review_round.tests_fixes = attempt
            review_round.outcome = 'tests_failed'
        self._set_phase(ReviewLoopPhase.AWAITING_FIX)
        self._notify('tests_sent')
        self._await_fix(review_round, prompt, dispatched_at, decisions=False)

    def _deliver(self, prompt: str, *, wait_phase: ReviewLoopPhase, label: str) -> float:
        """Wait until the chat is free, then send ``prompt`` under its lock.

        Returns when it was sent. ``label`` names the message in the failure.
        """
        while True:
            self._wait_for_chat(wait_phase)
            with self._chat.dispatch_lock(self._task_id):
                # Re-checked under the lock every sender holds: another one
                # may have taken the idle moment we waited for.
                readiness = self._chat.readiness(self._task_id)
                if readiness.state is Readiness.REFUSE:
                    raise _Finish(ReviewLoopStatus.STOPPED, readiness.reason)
                if readiness.state is not Readiness.READY:
                    continue
                stalled = self._chat.is_stalled(self._task_id)
                dispatched_at = self._clock()
                delivered = self._chat.deliver(self._task_id, prompt, force_respawn=stalled)
            break
        if not delivered:
            raise _Finish(
                ReviewLoopStatus.FAILED, f'the {label} could not be delivered to the chat',
            )
        return dispatched_at

    def _await_turn(self, prompt: str, dispatched_at: float, *, what: str) -> ChatTurnEnd:
        """Wait for the chat turn that ``prompt`` started to end; return it.

        ``what`` names the turn ("fix", "self-check", "test run") in the
        failure reasons.
        """
        options = self._options
        deadline = dispatched_at + options.fix_turn_timeout_seconds
        gone_since: float | None = None
        redelivered = False
        while True:
            self._raise_if_cancelled()
            turn = self._chat.turn_end_since(self._task_id, dispatched_at)
            if turn is not None:
                if turn.is_error:
                    raise _Finish(ReviewLoopStatus.FAILED, _turn_failed(what, turn))
                readiness = self._chat.readiness(self._task_id)
                if readiness.state is Readiness.READY:
                    self._set_waiting('')
                    return turn
                if readiness.state is Readiness.REFUSE:
                    raise _Finish(ReviewLoopStatus.STOPPED, readiness.reason)
                # The turn ended but the chat is still busy (background work
                # it started, or a message right behind it): wait for all of it.
                self._set_waiting(readiness.reason)
            elif not self._chat.session_alive(self._task_id):
                now = self._clock()
                gone_since = gone_since if gone_since is not None else now
                if now - gone_since >= options.session_gone_grace_seconds:
                    raise _Finish(
                        ReviewLoopStatus.FAILED,
                        f'the chat session ended before the {what} finished',
                    )
            else:
                gone_since = None
                approval = self._chat.pending_approval(self._task_id)
                # Checked BEFORE "stalled": a turn waiting on a person is
                # neither stuck nor to be respawned out from under them.
                self._set_waiting(
                    f'waiting for your approval in the chat ({approval})' if approval else '',
                )
                if not approval and self._chat.is_stalled(self._task_id):
                    if redelivered:
                        raise _Finish(
                            ReviewLoopStatus.FAILED,
                            f'the chat stopped reading its input twice during the {what}',
                        )
                    redelivered = True
                    with self._chat.dispatch_lock(self._task_id):
                        self._chat.deliver(self._task_id, prompt, force_respawn=True)
            if self._clock() >= deadline:
                raise _Finish(
                    ReviewLoopStatus.FAILED,
                    f'the {what} took longer than {int(options.fix_turn_timeout_seconds)}s',
                )
            self._sleep()

    def _record_responses(self, review_round: ReviewRound, reply: str) -> None:
        """The fix turn's answer to each finding it was sent — the ledger."""
        responses = parse_fix_response(reply, review_round.blocking)
        with self._lock:
            review_round.responses = responses
        if reply:
            self._store.write_artifact(
                self.snapshot(), review_round.number, ArtifactKind.RESPONSE, reply,
            )

    def _wait_for_chat(self, phase: ReviewLoopPhase) -> None:
        """Return once the chat has been free for ``settle_seconds``."""
        self._set_phase(phase)
        options = self._options
        deadline = self._clock() + options.chat_wait_timeout_seconds
        ready_since: float | None = None
        while True:
            self._raise_if_cancelled()
            readiness = self._chat.readiness(self._task_id)
            if readiness.state is Readiness.REFUSE:
                raise _Finish(ReviewLoopStatus.STOPPED, readiness.reason)
            now = self._clock()
            if readiness.state is Readiness.READY:
                ready_since = ready_since if ready_since is not None else now
                if now - ready_since >= options.settle_seconds:
                    self._set_waiting('')
                    return
                self._set_waiting('letting the chat settle')
            else:
                ready_since = None
                self._set_waiting(readiness.reason or 'the chat is busy')
            if now >= deadline:
                # What it was busy with: the operator's next step depends on it.
                busy_with = '' if readiness.state is Readiness.READY else (readiness.reason or '')
                raise _Finish(
                    ReviewLoopStatus.FAILED,
                    f'the chat was not free for {int(options.chat_wait_timeout_seconds)}s'
                    + (f' ({busy_with})' if busy_with else ''),
                )
            self._sleep()

    # ----- state -----

    def _finish(self, status: ReviewLoopStatus, reason: str) -> None:
        now = self._clock()
        with self._lock:
            if self._state.is_terminal:
                return
            current = self._state.current_round
            if current is not None and not current.outcome:
                current.outcome = _round_outcome(status)
            if current is not None and not current.finished_at:
                current.finished_at = now
            self._state.status = status
            self._state.phase = ReviewLoopPhase.DONE
            self._state.phase_started_at = now
            self._state.finished_at = now
            self._state.reason = reason
            self._state.waiting_for = ''
        self._save()
        self._store.prune(self._task_id)
        self._notify('finished')

    def _close_round(self, review_round: ReviewRound, outcome: str) -> None:
        with self._lock:
            review_round.outcome = outcome
            review_round.finished_at = self._clock()

    def _set_phase(self, phase: ReviewLoopPhase) -> None:
        with self._lock:
            if self._state.phase is phase:
                return
            self._state.phase = phase
            self._state.phase_started_at = self._clock()
            self._state.waiting_for = ''
        self._save()

    def _set_waiting(self, text: str) -> None:
        with self._lock:
            if self._state.waiting_for == text:
                return
            self._state.waiting_for = text
        self._save()

    def _save(self) -> None:
        self._store.save(self.snapshot())

    def _notify(self, event: str) -> None:
        if self._observer is None:
            return
        try:
            self._observer(self.snapshot(), event)
        except Exception:
            # An observer is a side channel (logging, notifications); it must
            # never be able to break the loop it is watching.
            self._logger.exception('review loop observer failed on %s', event)

    def _raise_if_cancelled(self) -> None:
        if self._cancel.is_set():
            raise _Finish(self._cancel_status, self._cancel_reason or 'stopped')

    def _sleep(self) -> None:
        if self._cancel.wait(self._options.poll_seconds):
            self._raise_if_cancelled()


def _saved_verdict(review_round: ReviewRound) -> ReviewVerdict:
    """The verdict a round recorded, for a resumed loop to act on."""
    return ReviewVerdict(findings=tuple(review_round.findings))


def _tests_note(report: TestReport | None) -> str:
    if report is None or report.passed is None:
        return 'the tests were not reported'
    detail = report.summary or report.command
    return f'tests passed ({detail})' if detail else 'tests passed'


def _tests_stuck_reason(review_round: ReviewRound) -> str:
    """"the tests still fail after 3 fixes in round 2 (test_a: …; test_b: …)"."""
    fixes = review_round.tests_fixes
    report = review_round.tests
    failing = '; '.join(report.failures[:3]) or report.summary
    reason = (
        f'the tests still fail after {fixes} fix{"" if fixes == 1 else "es"} '
        f'in round {review_round.number}'
    )
    return f'{reason} ({failing})' if failing else reason


def _stuck_reason(verdict: ReviewVerdict) -> str:
    """Which issues the chat could not fix: "R2-1 still found after 2 fixes"."""
    ids = sorted({finding.repeat_of or finding.id for finding in verdict.blocking})
    return f'{", ".join(ids)} still found after {STUCK_AFTER_MISSED_FIXES} fixes'

