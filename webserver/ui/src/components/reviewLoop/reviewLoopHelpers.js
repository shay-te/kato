// Pure helpers for the review loop's UI: wording, the "where is it now" step
// tracker, elapsed times. No React, no fetching — every surface (header chip,
// header button, tab badge, tab tooltip, the centre-pane view) renders from
// these, so they can never describe the same loop two different ways.
//
// The input is the loop's SUMMARY as the 5-second session poll carries it
// (``session.review_loop``): { loop_id, status, phase, round, max_rounds,
// phase_started_at, started_at, finished_at, waiting_for, reason, counts }.
// See review_loop_core_lib → ReviewLoopState.summary().
//
// A separate axis from the agent's own status (utils/agentStatus.js): nothing
// here says the agent is "working" — it says where the LOOP is.

import { formatRelativeTime } from '../../utils/relativeTime.js';

export const REVIEW_LOOP_STATUS = Object.freeze({
  RUNNING: 'running',
  CLEAN: 'clean',
  NOTHING_TO_REVIEW: 'nothing_to_review',
  MAX_ROUNDS: 'max_rounds',
  STUCK: 'stuck',
  STOPPED: 'stopped',
  FAILED: 'failed',
  INTERRUPTED: 'interrupted',
});

export const REVIEW_LOOP_PHASE = Object.freeze({
  SELF_CHECK: 'self_check',
  WAITING_TO_REVIEW: 'waiting_to_review',
  REVIEWING: 'reviewing',
  WAITING_TO_SEND: 'waiting_to_send',
  AWAITING_FIX: 'awaiting_fix',
  VERIFYING: 'verifying',
  DONE: 'done',
});

const PHASE_SHORT = {
  [REVIEW_LOOP_PHASE.SELF_CHECK]: 'self-check',
  [REVIEW_LOOP_PHASE.VERIFYING]: 'testing',
  [REVIEW_LOOP_PHASE.WAITING_TO_REVIEW]: 'waiting',
  [REVIEW_LOOP_PHASE.REVIEWING]: 'reviewing',
  [REVIEW_LOOP_PHASE.WAITING_TO_SEND]: 'findings ready',
  [REVIEW_LOOP_PHASE.AWAITING_FIX]: 'fixing',
};

const PHASE_LONG = {
  [REVIEW_LOOP_PHASE.SELF_CHECK]: 'the main chat is reviewing and fixing its own change',
  [REVIEW_LOOP_PHASE.VERIFYING]: 'the main chat is running the tests',
  [REVIEW_LOOP_PHASE.WAITING_TO_REVIEW]: 'waiting for the chat before reviewing',
  [REVIEW_LOOP_PHASE.REVIEWING]: 'an independent reviewer is reading the whole change',
  [REVIEW_LOOP_PHASE.WAITING_TO_SEND]: 'findings ready — they go to the chat when it is free',
  [REVIEW_LOOP_PHASE.AWAITING_FIX]: 'the main chat is fixing the findings',
};

// While a clean round's failing tests are being fixed (``tests_failing``) —
// sent back, fixed, run again, all before any other review — the same phases
// are about the tests.
const TESTS_PHASE_SHORT = {
  [REVIEW_LOOP_PHASE.WAITING_TO_SEND]: 'tests failed',
  [REVIEW_LOOP_PHASE.AWAITING_FIX]: 'fixing tests',
  [REVIEW_LOOP_PHASE.VERIFYING]: 'testing again',
};

const TESTS_PHASE_LONG = {
  [REVIEW_LOOP_PHASE.WAITING_TO_SEND]: 'the tests failed — they go to the chat when it is free',
  [REVIEW_LOOP_PHASE.AWAITING_FIX]: 'the main chat is fixing the failing tests',
  [REVIEW_LOOP_PHASE.VERIFYING]: 'the main chat is running the tests again',
};

function phaseWords(loop, words, testsWords) {
  return (loop.tests_failing && testsWords[loop.phase]) || words[loop.phase];
}

// tone: good | warn | bad | neutral — the outcome's colour family.
const OUTCOMES = {
  [REVIEW_LOOP_STATUS.CLEAN]: { label: 'clean', sentence: 'finished clean', tone: 'good' },
  [REVIEW_LOOP_STATUS.NOTHING_TO_REVIEW]: {
    label: 'nothing to review', sentence: 'found nothing to review', tone: 'neutral',
  },
  [REVIEW_LOOP_STATUS.MAX_ROUNDS]: { label: 'round limit', sentence: 'hit its round limit', tone: 'warn' },
  [REVIEW_LOOP_STATUS.STUCK]: { label: 'stuck', sentence: 'got stuck', tone: 'warn' },
  [REVIEW_LOOP_STATUS.STOPPED]: { label: 'stopped', sentence: 'was stopped', tone: 'neutral' },
  [REVIEW_LOOP_STATUS.FAILED]: { label: 'failed', sentence: 'failed', tone: 'bad' },
  [REVIEW_LOOP_STATUS.INTERRUPTED]: { label: 'interrupted', sentence: 'was interrupted', tone: 'neutral' },
};

const ROUND_OUTCOMES = {
  sent: 'sent to the chat',
  tests_failed: 'tests failed — sent back',
  // Failing tests were fixed in this round and pass again; the fix is code no
  // review has read yet, so the next round reviews it.
  tests_fixed: 'tests fixed — the fix is reviewed next',
  // Clean, but the code changed after the reviewer read it: not accepted.
  changed: 'code changed since — not accepted',
  clean: 'clean',
  nothing_to_review: 'nothing to review',
  // The same blocking issues survived two fixes — the loop's reason names them.
  stuck: 'stuck — fixes didn\u2019t land',
  max_rounds: 'last round',
  stopped: 'stopped',
  failed: 'failed',
};

export const REVIEW_LOOP_EXPLAINER = (
  'Review loop — an independent reviewer reads the whole change and posts '
  + 'what it finds into this chat. The chat fixes each finding (with a test) '
  + 'or rejects it with evidence, and the next review is told those decisions. '
  + 'It repeats until a review comes back clean or the round limit is reached.'
);

// No loop yet: the header button opens the view, where the rounds are picked
// before anything starts.
export const REVIEW_LOOP_IDLE_TOOLTIP = `${REVIEW_LOOP_EXPLAINER} Click to pick how many rounds and start.`;

export const REVIEW_LOOP_EMPTY_TEXT = `${REVIEW_LOOP_EXPLAINER} Pick how many rounds above, then Start.`;

// "1 round", "5 rounds" — the round-limit picker's choices.
export function reviewLoopRoundsText(rounds) {
  return rounds === 1 ? '1 round' : `${rounds} rounds`;
}

// ``[{ taskId, tone }]`` for the open loop tabs — the tone is the loop's state
// colour (running / clean / …), read from each task's summary via ``loopFor``.
// Built here so the strip is handed ready-to-render entries, no lookups in JSX.
export function reviewLoopTabEntries(taskIds, loopFor) {
  return (taskIds || []).map((taskId) => {
    const chip = reviewLoopChip(loopFor(taskId), 0);
    return { taskId, tone: chip ? chip.tone : 'idle' };
  });
}

// The open loop tabs once ``closedIds`` close, and the one shown after: the
// same one unless it closed — then the tab that slid into its slot, else the
// nearest one before it ('' = none left: the centre falls back to the file
// view). One answer for a tab's own ✕ and for a deleted task's tab.
export function closeReviewLoopTabs(tabs, active, closedIds) {
  const closed = new Set([...(closedIds || [])].map(String));
  const list = tabs || [];
  const kept = list.filter((id) => !closed.has(id));
  if (!closed.has(active)) { return { tabs: kept, active }; }
  const index = list.indexOf(active);
  const after = list.slice(index + 1).find((id) => !closed.has(id));
  const before = list.slice(0, Math.max(index, 0)).reverse().find((id) => !closed.has(id));
  return { tabs: kept, active: after || before || '' };
}

// The view model for the loop tabs shown in the shared file-tab strip: for
// each ``{ taskId, tone }``, whether it is the active one and whether the
// strip draws a divider before it (``groupStarts``: the loops that come right
// after a file tab). Kept out of the component so the derivation is testable
// without mounting the strip.
export function buildReviewLoopTabModels(loopTabs, { activeTaskId = '', groupStarts = new Set() } = {}) {
  return (loopTabs || []).map((loop) => ({
    taskId: loop.taskId,
    tone: loop.tone,
    active: loop.taskId === activeTaskId,
    groupStart: groupStarts.has(loop.taskId),
  }));
}

export function isReviewLoopRunning(loop) {
  return loop?.status === REVIEW_LOOP_STATUS.RUNNING;
}

// What a loop looks like from the operator's click until kato answers
// (stores/reviewLoopPendingStore.js): running, with no phase yet — which every
// surface words as "starting". kato never sends a running loop without one.
export function startingReviewLoop({ maxRounds, stages = {}, model = '' }, nowSeconds) {
  return {
    loop_id: '',
    status: REVIEW_LOOP_STATUS.RUNNING,
    phase: '',
    round: 1,
    max_rounds: maxRounds,
    started_at: nowSeconds,
    phase_started_at: nowSeconds,
    finished_at: 0,
    waiting_for: '',
    reason: '',
    counts: null,
    ...stages,
    model,
    self_check_turn: 0,
    sweep: false,
    rechecked_files: 0,
    round_reviewed: false,
    tests_failing: false,
    tests_fixes: 0,
    resumes: 0,
    resume_note: '',
    resume: '',
  };
}

// The same, for Resume: the SAME loop, running again, its next step unknown.
export function resumingReviewLoop(loop, nowSeconds) {
  return {
    ...loop,
    status: REVIEW_LOOP_STATUS.RUNNING,
    phase: '',
    phase_started_at: nowSeconds,
    finished_at: 0,
    waiting_for: '',
    reason: '',
    resume: '',
    resuming: true,
  };
}

// The loop's independent reviewer is reading the change right now — the one
// phase where nothing of it shows in the chat (agentStatus reads this).
export function isReviewLoopReviewing(loop) {
  return isReviewLoopRunning(loop) && loop.phase === REVIEW_LOOP_PHASE.REVIEWING;
}

export function reviewLoopOutcome(loop) {
  return OUTCOMES[loop?.status] || null;
}

// Resume's tooltip: the step the loop picks up at, in kato's own words
// (``summary.resume``, from ReviewLoopState.resume_point — the one place that
// decides it). '' = nothing to resume, and no Resume button.
export function reviewLoopResumeTooltip(loop) {
  if (isReviewLoopRunning(loop)) { return ''; }
  const step = String(loop?.resume || '');
  if (!step) { return ''; }
  return `Continue this loop where it stopped: ${step}. `
    + 'It keeps its rounds, decisions, stages and model.';
}

// The blocking count — what keeps a loop going (BLOCKER + MAJOR). Findings an
// earlier decision settled are counted apart (``SETTLED``), never in here.
export function blockingCount(counts) {
  if (!counts) { return 0; }
  return Number(counts.BLOCKER || 0) + Number(counts.MAJOR || 0);
}

// The counts one part at a time, each with the severity it stands for — so a
// collapsed round colours "2 blocking" the way its open findings colour their
// badges. "blocking" is BLOCKER + MAJOR: it takes BLOCKER's colour when there is
// one, else MAJOR's. Settled findings carry no severity colour.
export function countsParts(counts) {
  if (!counts) { return []; }
  const parts = [];
  const blocking = blockingCount(counts);
  if (blocking) {
    parts.push({
      key: 'blocking', text: `${blocking} blocking`,
      severity: Number(counts.BLOCKER || 0) ? 'blocker' : 'major',
    });
  }
  if (counts.MINOR) { parts.push({ key: 'minor', text: `${counts.MINOR} minor`, severity: 'minor' }); }
  if (counts.NIT) { parts.push({ key: 'nit', text: `${counts.NIT} nit`, severity: 'nit' }); }
  if (counts.SETTLED) { parts.push({ key: 'settled', text: `${counts.SETTLED} settled`, severity: '' }); }
  if (counts.OFF_TASK) { parts.push({ key: 'off_task', text: `${counts.OFF_TASK} off-task`, severity: '' }); }
  return parts;
}

// "2 blocking · 1 minor · 3 nit · 1 settled"; "no issues" when there is nothing.
export function countsText(counts) {
  if (!counts) { return ''; }
  const parts = countsParts(counts);
  return parts.length ? parts.map((part) => part.text).join(' · ') : 'no issues';
}

// True, but the reviewer says this task neither caused it nor needs it: shown
// here, never sent to the chat, and never keeps the loop going.
export function isOffTaskFinding(finding) {
  return finding?.relevance === 'unrelated';
}

// A finding that keeps the loop going: BLOCKER / MAJOR, not already settled by
// an earlier round's decision, and this task's to fix.
export function isBlockingFinding(finding) {
  const blockingSeverity = finding?.severity === 'BLOCKER' || finding?.severity === 'MAJOR';
  return blockingSeverity && !finding.settled_by && !isOffTaskFinding(finding);
}

// A round read only what moved since the last review, not the whole change.
export function recheckText(fileCount) {
  return `Re-check of ${fileCount} changed ${fileCount === 1 ? 'file' : 'files'}`;
}

// What the chat did with a finding it was sent — the round's decision ledger.
// tone: good | warn | neutral | bad, like the loop's outcomes.
const DECISIONS = {
  fixed: { label: 'Fixed', tone: 'good' },
  rejected: { label: 'Rejected', tone: 'warn' },
  out_of_scope: { label: 'Out of scope', tone: 'neutral' },
  unanswered: { label: 'Not answered', tone: 'bad' },
};

// { label, tone, note } for a sent finding; null until its fix turn ended.
export function findingDecision(round, finding) {
  const response = (round?.responses || []).find((item) => item.finding_id === finding?.id);
  if (!response) { return null; }
  const decision = DECISIONS[response.decision] || DECISIONS.unanswered;
  const notes = [];
  if (response.test) { notes.push(`test: ${response.test}`); }
  if (response.decision === 'fixed' && !response.test) { notes.push('no test named'); }
  if (response.evidence) { notes.push(response.evidence); }
  const disputed = response.decision === 'rejected' || response.decision === 'out_of_scope';
  if (disputed && !response.evidence) { notes.push('no evidence given, so not settled'); }
  return { label: decision.label, tone: decision.tone, note: notes.join(' · ') };
}

// Where a BLOCKING finding stands, for the line under it — so "is this fixed,
// in progress, or nothing?" never needs guessing. The chat's own decision when
// it gave one (``findingDecision``); otherwise what the loop did with it: sent
// and waiting for the fix, held back, or never sent — and why, with what the
// operator can do. Reported-only and settled findings need no line (their
// section says what happens to them). ``running``: the loop is still going.
export function findingStatus(round, finding, { running = false } = {}) {
  const decision = findingDecision(round, finding);
  if (decision) { return decision; }
  if (!isBlockingFinding(finding)) { return null; }
  const outcome = round?.outcome || '';
  if (round?.sent_at) {
    // ``sent`` is set the moment the findings go to the chat, so it alone
    // says nothing about the fix: only ``fixed_at`` means the chat replied.
    // Reading "sent" as replied labelled every finding "Not answered — the
    // next review checks it again" while the chat was still fixing it, and
    // after a loop that failed mid-fix (there was no reply, and no next review).
    if (!round.fixed_at && running && (!outcome || outcome === 'sent')) {
      return { label: 'In progress', tone: 'busy', note: 'sent to the chat — waiting for its fix' };
    }
    if (round.fixed_at) {
      // The last round's fix is never re-reviewed — say so instead of
      // promising a next review that will not happen.
      const note = outcome === 'max_rounds'
        ? 'the chat\u2019s reply did not say what it did about this — and this was the last round, so nothing reviews it again'
        : 'the chat\u2019s reply did not say what it did about this — the next review checks it again';
      return { label: DECISIONS.unanswered.label, tone: DECISIONS.unanswered.tone, note };
    }
    return { label: 'Not fixed', tone: 'bad', note: 'the loop stopped before the chat finished — Resume continues the fix' };
  }
  if (!outcome && running) {
    return { label: 'In progress', tone: 'busy', note: 'about to be sent to the chat' };
  }
  return { label: 'Not sent', ...(UNSENT[outcome] || UNSENT.stopped) };
}

// Why a blocking finding was never sent, and what the operator can do about it.
const UNSENT = {
  max_rounds: {
    tone: 'warn',
    note: 'this was the last round, and nothing is sent after it — fix it in the chat yourself, '
      + 'or run the loop again with more rounds',
  },
  stuck: {
    tone: 'warn',
    note: 'the loop stopped as stuck — this survived earlier fixes. Resume sends it once more, '
      + 'or fix it in the chat yourself',
  },
  changed: { tone: 'neutral', note: 'the code changed after this review, so it is reviewed again instead' },
  stopped: { tone: 'bad', note: 'the loop stopped before sending it — Resume sends it' },
};

// The blocking section's title: whether its findings went to the chat.
export function blockingSectionTitle(round, { running = false } = {}) {
  if (round?.sent_at) { return 'Blocking — sent to the chat to fix'; }
  if (!round?.outcome && running) { return 'Blocking'; }
  return 'Blocking — not sent to the chat';
}

// 45s · 4m 12s · 1h 3m
export function formatElapsed(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  if (total < 60) { return `${total}s`; }
  const minutes = Math.floor(total / 60);
  if (minutes < 60) { return `${minutes}m ${total % 60}s`; }
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

function phaseElapsed(loop, nowSeconds) {
  const since = Number(loop?.phase_started_at || 0);
  return since ? formatElapsed(nowSeconds - since) : '';
}

export function reviewLoopElapsed(loop, nowSeconds) {
  const finished = isReviewLoopRunning(loop) ? nowSeconds : loop?.finished_at;
  return span(Number(loop?.started_at), Number(finished));
}

// The header chip: "2/5 · fixing · 4m 12s" while running; the outcome after.
// null when the task has never had a loop.
export function reviewLoopChip(loop, nowSeconds) {
  if (!loop) { return null; }
  if (isReviewLoopRunning(loop)) {
    const elapsed = phaseElapsed(loop, nowSeconds);
    const parts = [
      `${loop.round || 1}/${loop.max_rounds}`,
      phaseWords(loop, PHASE_SHORT, TESTS_PHASE_SHORT) || 'starting',
    ];
    if (elapsed) { parts.push(elapsed); }
    return { text: parts.join(' · '), tone: 'running', running: true };
  }
  const outcome = reviewLoopOutcome(loop);
  if (!outcome) { return null; }
  return { text: outcome.label, tone: outcome.tone, running: false };
}

// One sentence for tooltips and the tab hover card.
export function reviewLoopSentence(loop, nowSeconds) {
  if (!loop) { return ''; }
  if (isReviewLoopRunning(loop)) {
    const elapsed = phaseElapsed(loop, nowSeconds);
    const waiting = loop.waiting_for ? ` (${loop.waiting_for})` : '';
    const forHowLong = elapsed ? ` · ${elapsed}` : '';
    const where = phaseWords(loop, PHASE_LONG, TESTS_PHASE_LONG) || 'starting';
    return `Round ${loop.round || 1} of ${loop.max_rounds} · ${where}${waiting}${forHowLong}`;
  }
  const outcome = reviewLoopOutcome(loop);
  if (!outcome) { return ''; }
  const after = loop.round ? ` after ${loop.round} round${loop.round === 1 ? '' : 's'}` : '';
  const reason = loop.reason ? ` — ${loop.reason}` : '';
  return `The review loop ${outcome.sentence}${after}${reason}`;
}

// The checks a loop ran with, short — the hover card's "Checks" row.
const STAGE_SHORT = [
  ['self_check', 'self-check first'],
  ['verify_tests', 'tests before each review'],
  ['confirm_clean', 'clean-room check'],
  ['extra_sweep', 'extra sweep'],
];

// The hover card's dot, in the colours the tasks menu's card already draws.
const CARD_DOT = { running: 'reviewing', good: 'done', warn: 'attention', bad: 'error' };

// The header chip's hover card: the run going on now, or how the last one went
// — rounds, what its last review found, when it ended and how long it took,
// the model, the checks. A model for the shared hover card (TabTooltip), the
// one a task's row uses. ``modelName``: the reviewer's model, named ('' = not
// known yet, row left out). null when the task has never had a loop.
export function reviewLoopCard(loop, nowSeconds, { modelName = '' } = {}) {
  const chip = reviewLoopChip(loop, nowSeconds);
  if (!chip) { return null; }
  const rows = [{ label: chip.running ? 'Round' : 'Rounds', value: `${loop.round || 1} of ${loop.max_rounds}` }];
  if (chip.running) {
    const where = phaseWords(loop, PHASE_LONG, TESTS_PHASE_LONG) || 'starting';
    const waiting = loop.waiting_for ? ` (${loop.waiting_for})` : '';
    rows.push({ label: 'Now', value: `${where}${waiting}` });
  }
  if (loop.counts) {
    rows.push({
      label: 'Last review', value: countsText(loop.counts),
      tone: blockingCount(loop.counts) ? 'warn' : '',
    });
  }
  const finished = Number(loop.finished_at || 0);
  if (!chip.running && finished) {
    rows.push({ label: 'Ended', value: formatRelativeTime(nowSeconds - finished) });
  }
  const elapsed = reviewLoopElapsed(loop, nowSeconds);
  if (elapsed) { rows.push({ label: chip.running ? 'Running for' : 'Took', value: elapsed }); }
  if (modelName) { rows.push({ label: 'Reviewed by', value: modelName }); }
  const checks = STAGE_SHORT.filter(([key]) => loop[key]).map(([, words]) => words);
  if (checks.length) { rows.push({ label: 'Checks', value: checks.join(' · ') }); }
  const resumes = Number(loop.resumes || 0);
  if (resumes) { rows.push({ label: 'Resumed', value: resumes === 1 ? 'once' : `${resumes} times` }); }
  if (!chip.running && loop.resume) { rows.push({ label: 'Resume', value: `picks up: ${loop.resume}` }); }
  return {
    title: `Review loop — ${chip.running ? 'running' : chip.text}`,
    statusKey: CARD_DOT[chip.tone] || '',
    summary: `${reviewLoopSentence(loop, nowSeconds)}. Click to see every round.`,
    rows,
  };
}

// Why a finished loop ended, and how to colour it. It needs a line of its own:
// beside the pickers and buttons a stopped loop shows, the header has no room
// left and its status text shrinks to nothing.
export function reviewLoopEndNotice(loop) {
  if (!loop?.reason || isReviewLoopRunning(loop)) { return null; }
  const outcome = reviewLoopOutcome(loop);
  if (!outcome) { return null; }
  return { text: reviewLoopSentence(loop, 0), tone: outcome.tone };
}

const STEP_ORDER = ['review', 'send', 'fix', 'next'];
const CURRENT_STEP = {
  [REVIEW_LOOP_PHASE.WAITING_TO_REVIEW]: 'review',
  [REVIEW_LOOP_PHASE.REVIEWING]: 'review',
  [REVIEW_LOOP_PHASE.WAITING_TO_SEND]: 'send',
  [REVIEW_LOOP_PHASE.AWAITING_FIX]: 'fix',
};

// The live "where is it now" tracker for the current round:
//   [✓ Reviewed (3 blocking · 2 minor)] → [✓ Sent to the chat] →
//   [● Fixing in the main chat · 4m 12s] → [○ Review round 3]
// The self-check and the test run have their own short tracks.
// Each step: { key, label, state: 'done' | 'current' | 'todo', detail }.
// Empty for a loop that is not running.
export function reviewLoopSteps(loop, nowSeconds) {
  if (!isReviewLoopRunning(loop)) { return []; }
  if (!loop.phase) {
    // Clicked, kato not answered yet (startingReviewLoop / resumingReviewLoop).
    const label = loop.resuming ? 'Picking up where it stopped' : 'Starting the loop';
    return trackSteps(['start'], { start: label }, 0, loop, nowSeconds);
  }
  if (loop.phase === REVIEW_LOOP_PHASE.SELF_CHECK) { return selfCheckSteps(loop, nowSeconds); }
  if (loop.tests_failing) { return testsFixSteps(loop, nowSeconds); }
  if (loop.phase === REVIEW_LOOP_PHASE.VERIFYING) { return verifyingSteps(loop, nowSeconds); }
  const current = CURRENT_STEP[loop.phase] || 'review';
  const currentIndex = STEP_ORDER.indexOf(current);
  const round = loop.round || 1;
  const isLastRound = round >= loop.max_rounds;
  const labels = {
    review: currentIndex > 0 ? 'Reviewed' : reviewingLabel(loop),
    send: currentIndex > 1 ? 'Sent to the chat' : 'Send the findings to the chat',
    fix: 'Fixing in the main chat',
    next: isLastRound ? 'Loop ends' : `Review round ${round + 1}`,
  };
  return trackSteps(STEP_ORDER, labels, currentIndex, loop, nowSeconds);
}

// ``order`` as steps, the one at ``currentIndex`` in progress.
function trackSteps(order, labels, currentIndex, loop, nowSeconds) {
  const elapsed = phaseElapsed(loop, nowSeconds);
  return order.map((key, index) => {
    let state = 'todo';
    if (index < currentIndex) { state = 'done'; }
    if (index === currentIndex) { state = 'current'; }
    return { key, label: labels[key], state, detail: stepDetail(key, state, loop, elapsed) };
  });
}

const TESTS_FIX_CURRENT = {
  [REVIEW_LOOP_PHASE.WAITING_TO_SEND]: 'send',
  [REVIEW_LOOP_PHASE.AWAITING_FIX]: 'fix',
  [REVIEW_LOOP_PHASE.VERIFYING]: 'rerun',
};

// A round's failing tests, fixed inside it — no review starts on code whose
// tests fail:
//   [✓ Failing tests sent to the chat] → [● Fixing the failing tests
//   (attempt 2) · 3m] → [○ Run the tests again] → [○ Review round 3]
// After a clean review (the code having moved on since they passed), the
// review leads instead, as done.
function testsFixSteps(loop, nowSeconds) {
  const order = loop.round_reviewed
    ? ['review', 'send', 'fix', 'rerun']
    : ['send', 'fix', 'rerun', 'next'];
  const currentIndex = order.indexOf(TESTS_FIX_CURRENT[loop.phase] || 'send');
  const at = (key) => order.indexOf(key);
  const fixes = Number(loop.tests_fixes || 0);
  // Counted as each fix goes out: before that, the one coming is the next.
  const attempt = currentIndex > at('send') ? fixes : fixes + 1;
  const labels = {
    review: 'Reviewed — no blocking issues',
    send: currentIndex > at('send') ? 'Failing tests sent to the chat' : 'Send the failing tests to the chat',
    fix: currentIndex > at('fix') ? `Fixed (attempt ${attempt})` : `Fixing the failing tests (attempt ${attempt})`,
    rerun: currentIndex === at('rerun') ? 'Running the tests again' : 'Run the tests again',
    next: `Review round ${loop.round || 1}`,
  };
  return trackSteps(order, labels, currentIndex, loop, nowSeconds);
}

function reviewingLabel(loop) {
  if (loop.phase !== REVIEW_LOOP_PHASE.REVIEWING) { return 'Waiting to review'; }
  if (loop.sweep) { return 'Clean-room check'; }
  return loop.rechecked_files ? recheckText(loop.rechecked_files) : 'Reviewing the whole change';
}

function selfCheckSteps(loop, nowSeconds) {
  const turn = Number(loop.self_check_turn || 1);
  return [
    { key: 'self', label: `Self-check in the main chat (turn ${turn})`, state: 'current', detail: currentDetail(loop, nowSeconds) },
    { key: 'review', label: 'Independent review', state: 'todo', detail: '' },
  ];
}

function verifyingSteps(loop, nowSeconds) {
  // Before its review — the tests every review waits for.
  if (!loop.round_reviewed) {
    return [
      { key: 'tests', label: 'Running the tests before the review', state: 'current', detail: currentDetail(loop, nowSeconds) },
      { key: 'next', label: `Review round ${loop.round || 1}`, state: 'todo', detail: '' },
    ];
  }
  const sweepNext = loop.extra_sweep || loop.confirm_clean;
  return [
    { key: 'review', label: 'Reviewed — no blocking issues', state: 'done', detail: countsText(loop.counts) },
    { key: 'tests', label: 'Running the tests in the main chat', state: 'current', detail: currentDetail(loop, nowSeconds) },
    { key: 'next', label: sweepNext ? 'Clean-room check' : 'Loop ends', state: 'todo', detail: '' },
  ];
}

function currentDetail(loop, nowSeconds) {
  return waitingThen(loop, phaseElapsed(loop, nowSeconds));
}

// "<what it waits for> · <elapsed>" — the detail of the step in progress.
function waitingThen(loop, elapsed) {
  const waiting = loop.waiting_for ? `${loop.waiting_for} · ` : '';
  return `${waiting}${elapsed}`;
}

// "Tests passed — 41 passed (pytest)" · "Tests failed — 2 failing" ·
// "Tests not reported"; '' when the round ran no tests.
export function testsReportText(tests) {
  if (!tests) { return ''; }
  if (tests.passed === true) {
    const detail = [tests.summary, tests.command && `(${tests.command})`].filter(Boolean).join(' ');
    const passed = detail ? `Tests passed — ${detail}` : 'Tests passed';
    const notRun = (tests.cannot_run || []).length;
    const older = (tests.already_failing || []).length;
    return [
      passed,
      notRun && `${notRun} could not run here`,
      older && `${older} already failing before this task`,
    ].filter(Boolean).join(' · ');
  }
  if (tests.passed === false) {
    const failing = (tests.failures || []).length;
    return failing ? `Tests failed — ${failing} failing` : `Tests failed — ${tests.summary || 'see the report'}`;
  }
  return 'Tests not reported';
}

// The test result's colour family: good | warn (passed, but some tests could
// not run here or already failed before this task) | bad | neutral (not reported).
export function testsTone(tests) {
  if (tests?.passed === true) {
    const setApart = (tests.cannot_run || []).length + (tests.already_failing || []).length;
    return setApart ? 'warn' : 'good';
  }
  if (tests?.passed === false) { return 'bad'; }
  return 'neutral';
}

// A self-check turn as a row, like a round: "Self-check 2 · fixed 1 · 3m 10s ·
// NOT CLEAN YET". ``state`` is its class — the clean turn reads green, as a
// clean round does.
export function selfCheckRow(turn) {
  const name = `Self-check ${turn?.number || ''}`;
  const took = span(turn?.started_at, turn?.finished_at);
  const timing = took ? { text: took, title: `${name} took ${took}` } : null;
  if (!turn?.finished_at) {
    return { name, summary: 'checking…', outcome: 'in progress', state: 'active', timing };
  }
  const fixed = Number(turn.fixed || 0);
  const summary = fixed ? `fixed ${fixed}` : 'nothing fixed';
  if (turn.clean === true) { return { name, summary, outcome: 'clean', state: 'clean', timing }; }
  if (turn.clean === false) { return { name, summary, outcome: 'not clean yet', state: 'unclean', timing }; }
  return { name, summary, outcome: 'no verdict', state: 'no_verdict', timing };
}

// The review loop's model choices: the chat models kato offers, plus the
// reviewer's own default when it isn't one of them (a pinned
// ``claude-opus-5-5[1m]`` beside the ``opus`` alias). ``value`` is the model
// the picker shows — the operator's pick while it is still offered, else the
// default, named as itself. ``stale``: a remembered pick no longer offered.
export function reviewerModelChoice({ models = [], defaultModel = null, picked = '' } = {}) {
  const offered = (models || []).map((model) => ({ id: model.id, name: model.label || model.id }));
  const configured = defaultModel?.model || '';
  if (configured && !offered.some((option) => option.id === configured)) {
    offered.unshift({ id: configured, name: defaultModel.label || configured });
  }
  const catalogDefault = (models || []).find((model) => model.default)?.id || '';
  const defaultId = configured || catalogDefault || offered[0]?.id || '';
  const options = offered.map((option) => ({
    ...option,
    label: option.id === defaultId ? `${option.name} — kato's default` : option.name,
  }));
  const stale = Boolean(picked) && options.length > 0 && !options.some((option) => option.id === picked);
  const value = picked && !stale ? picked : defaultId;
  return { options, value, defaultId, stale };
}

// "Still here — first reported as R2-1, survived 1 fix" for a finding a fix
// said it fixed and a later review found again; '' for any other.
export function findingRepeatNote(finding) {
  if (!finding?.repeat_of) { return ''; }
  const fixes = Number(finding.missed_fixes || 0);
  const survived = fixes === 1 ? '1 fix' : `${fixes} fixes`;
  return `Still here — first reported as ${finding.repeat_of}, survived ${survived}.`;
}

// The name of the model a loop ran on ('' = the reviewer's default then).
export function reviewerModelName(model, choice) {
  const id = model || choice.defaultId;
  return choice.options.find((option) => option.id === id)?.name || id;
}

// The view's options, as the labels its checkboxes show.
export const REVIEW_LOOP_STAGE_LABELS = Object.freeze({
  self_check: 'Self-check in the main chat first',
  verify_tests: 'Tests must pass before every review',
  confirm_clean: 'Clean-room check after the fixes',
  extra_sweep: 'One more sweep after any clean review',
});

function stepDetail(key, state, loop, elapsed) {
  if (state === 'current') { return waitingThen(loop, elapsed); }
  if (key === 'review' && state === 'done') { return countsText(loop.counts); }
  return '';
}

// Outcomes whose round ended on its review (or the tests after it).
const ENDED_ON_REVIEW = new Set(['clean', 'changed', 'stuck', 'max_rounds', 'tests_fixed']);

// The round's latest test run (the one it went on from); null before the first.
export function latestTestRun(round) {
  const runs = round?.test_runs || [];
  return runs.length ? runs[runs.length - 1] : null;
}

// When the round ended. kato stamps ``finished_at``; a round saved before it
// did ends at its last recorded step. A round cut off by a restart (stopped
// without a stamp) or still running has no known end.
function roundEnd(round) {
  if (round.finished_at) { return round.finished_at; }
  if (round.fixed_at && (round.outcome === 'sent' || round.outcome === 'tests_failed')) {
    return round.fixed_at;
  }
  if (ENDED_ON_REVIEW.has(round.outcome)) {
    return Math.max(round.reviewed_at || 0, latestTestRun(round)?.reported_at || 0);
  }
  return 0;
}

function span(from, to) {
  return from && to && to >= from ? formatElapsed(to - from) : '';
}

// How long a finished round took — ``{ text: '6m 12s', title }`` where the
// title breaks it down (review · tests · fix). The round still in progress of
// a RUNNING loop gets its clock instead (``now``, ticking, ``live: true``), as
// the step tracker's does; ``now`` is 0 when the loop is not running, so a
// round a restart cut off never shows a clock that is not really running.
export function roundTiming(round, now = 0) {
  const total = span(round?.started_at, round ? roundEnd(round) : 0);
  if (!total) { return liveRoundTiming(round, now); }
  const steps = [
    ['review', span(round.started_at, round.reviewed_at)],
    ['tests', span(round.reviewed_at, latestTestRun(round)?.reported_at)],
    ['fix', span(round.sent_at, round.fixed_at)],
  ].filter(([, took]) => took).map(([name, took]) => `${name} ${took}`);
  const breakdown = steps.length ? ` — ${steps.join(' · ')}` : '';
  return { text: total, title: `Round ${round.number} took ${total}${breakdown}` };
}

function liveRoundTiming(round, now) {
  if (!(now > 0) || !round?.started_at || round.outcome) { return null; }
  const running = span(round.started_at, now);
  return running
    ? { text: running, title: `Round ${round.number} has been running for ${running}`, live: true }
    : null;
}

export function roundOutcomeLabel(round) {
  // The last round's blocking findings are never sent: say so where the round
  // is collapsed, not only inside it.
  if (round?.outcome === 'max_rounds' && !round.sent_at && blockingCount(round.counts)) {
    return 'last round — not sent';
  }
  return ROUND_OUTCOMES[round?.outcome] || 'in progress';
}

// "api/app.py:42 (run)" — where a finding is.
export function findingLocation(finding) {
  const path = [finding.repository, finding.file].filter(Boolean).join('/');
  const line = path && finding.line ? `:${finding.line}` : '';
  const symbol = finding.symbol ? ` (${finding.symbol})` : '';
  return `${path}${line}${symbol}`;
}

// Changes whenever the loop moves to a new step — the moment the full loop
// (every round) is worth re-fetching for the view, and no other.
export function reviewLoopSignature(loop) {
  if (!loop) { return ''; }
  return [loop.loop_id, loop.status, loop.phase, loop.round].join(':');
}
