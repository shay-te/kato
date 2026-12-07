// The review loop's wording and "where is it now" model, on real summaries
// shaped exactly like ``session.review_loop`` from the backend.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  reviewLoopEndNotice,
  blockingCount,
  blockingSectionTitle,
  countsParts,
  findingStatus,
  countsText,
  findingDecision,
  findingLocation,
  formatElapsed,
  isBlockingFinding,
  isOffTaskFinding,
  isReviewLoopRunning,
  latestTestRun,
  reviewLoopCard,
  reviewLoopChip,
  reviewLoopElapsed,
  recheckText,
  reviewLoopResumeTooltip,
  reviewLoopRoundsText,
  reviewLoopTabEntries,
  buildReviewLoopTabModels,
  closeReviewLoopTabs,
  reviewLoopSentence,
  reviewLoopSignature,
  reviewLoopSteps,
  resumingReviewLoop,
  roundOutcomeLabel,
  startingReviewLoop,
  roundTiming,
  reviewerModelChoice,
  reviewerModelName,
  findingRepeatNote,
  selfCheckRow,
  testsReportText,
  testsTone,
} from './reviewLoopHelpers.js';

const NOW = 10_000;

test('total elapsed follows the clock only while the loop is running', () => {
  const running = loop({ started_at: NOW - 600, finished_at: 0 });
  assert.equal(reviewLoopElapsed(running, NOW + 1), '10m 1s');
  const stopped = { ...running, status: 'stopped', finished_at: NOW };
  assert.equal(reviewLoopElapsed(stopped, NOW + 100), '10m 0s');
  assert.equal(reviewLoopElapsed({ ...stopped, finished_at: 0 }, NOW), '');
  assert.equal(reviewLoopElapsed({ ...stopped, started_at: NOW + 1 }, NOW), '');
  assert.equal(reviewLoopElapsed(null, NOW), '');
});

function loop(overrides = {}) {
  return {
    loop_id: 'a'.repeat(32),
    status: 'running',
    phase: 'awaiting_fix',
    round: 2,
    max_rounds: 5,
    started_at: NOW - 600,
    phase_started_at: NOW - 252,
    finished_at: 0,
    waiting_for: '',
    reason: '',
    counts: { BLOCKER: 1, MAJOR: 2, MINOR: 1, NIT: 3 },
    ...overrides,
  };
}

test('elapsed reads like a person would say it', () => {
  assert.equal(formatElapsed(45), '45s');
  assert.equal(formatElapsed(252), '4m 12s');
  assert.equal(formatElapsed(3780), '1h 3m');
  assert.equal(formatElapsed(-5), '0s');
});

test('counts: blocking first, zeros left out, an empty review says so', () => {
  assert.equal(blockingCount({ BLOCKER: 1, MAJOR: 2 }), 3);
  assert.equal(countsText({ BLOCKER: 1, MAJOR: 2, MINOR: 1, NIT: 3 }), '3 blocking · 1 minor · 3 nit');
  assert.equal(countsText({ BLOCKER: 0, MAJOR: 0, MINOR: 0, NIT: 0 }), 'no issues');
  assert.equal(countsText(null), '');
  assert.deepEqual(countsParts({ BLOCKER: 1, MAJOR: 2, MINOR: 1, NIT: 0, SETTLED: 1 }), [
    { key: 'blocking', text: '3 blocking', severity: 'blocker' },
    { key: 'minor', text: '1 minor', severity: 'minor' },
    { key: 'settled', text: '1 settled', severity: '' },
  ]);
  assert.equal(countsParts({ MAJOR: 2 })[0].severity, 'major');
  assert.deepEqual(countsParts(null), []);
  assert.equal(blockingCount(null), 0);
});

test('the chip says where a running loop is, and for how long', () => {
  assert.deepEqual(reviewLoopChip(loop(), NOW), {
    text: '2/5 · fixing · 4m 12s', tone: 'running', running: true,
  });
  assert.equal(reviewLoopChip(loop({ phase: 'reviewing' }), NOW).text, '2/5 · reviewing · 4m 12s');
  assert.equal(reviewLoopChip(loop({ phase: 'waiting_to_send' }), NOW).text, '2/5 · findings ready · 4m 12s');
  assert.equal(reviewLoopChip(null, NOW), null);
});

test('the chip names how a finished loop ended', () => {
  assert.deepEqual(reviewLoopChip(loop({ status: 'clean', phase: 'done' }), NOW),
    { text: 'clean', tone: 'good', running: false });
  assert.equal(reviewLoopChip(loop({ status: 'stuck' }), NOW).tone, 'warn');
  assert.equal(reviewLoopChip(loop({ status: 'max_rounds' }), NOW).tone, 'warn');
  assert.equal(reviewLoopChip(loop({ status: 'failed' }), NOW).tone, 'bad');
  assert.equal(reviewLoopChip(loop({ status: 'something-new' }), NOW), null);
});

test('one sentence for tooltips: position while running, outcome and reason after', () => {
  assert.equal(
    reviewLoopSentence(loop({ waiting_for: 'the agent is mid-turn', phase: 'waiting_to_send' }), NOW),
    'Round 2 of 5 · findings ready — they go to the chat when it is free (the agent is mid-turn) · 4m 12s',
  );
  assert.equal(
    reviewLoopSentence(loop({ status: 'clean', round: 2, reason: 'round 2 found no blocking issues' }), NOW),
    'The review loop finished clean after 2 rounds — round 2 found no blocking issues',
  );
  assert.equal(reviewLoopSentence(loop({ status: 'stopped', round: 1, reason: '' }), NOW),
    'The review loop was stopped after 1 round');
  assert.equal(reviewLoopSentence(null, NOW), '');
});

test('the tracker marks done, current and next steps for the current round', () => {
  const steps = reviewLoopSteps(loop(), NOW);
  assert.deepEqual(steps.map((s) => [s.key, s.state, s.label]), [
    ['review', 'done', 'Reviewed'],
    ['send', 'done', 'Sent to the chat'],
    ['fix', 'current', 'Fixing in the main chat'],
    ['next', 'todo', 'Review round 3'],
  ]);
  assert.equal(steps[0].detail, '3 blocking · 1 minor · 3 nit');
  assert.equal(steps[2].detail, '4m 12s');
});

test('the tracker says what a waiting step is waiting for', () => {
  const steps = reviewLoopSteps(loop({ phase: 'waiting_to_review', round: 1, waiting_for: 'a diff comment goes first' }), NOW);
  assert.deepEqual(steps.map((s) => s.state), ['current', 'todo', 'todo', 'todo']);
  assert.equal(steps[0].label, 'Waiting to review');
  assert.equal(steps[0].detail, 'a diff comment goes first · 4m 12s');
  const reviewing = reviewLoopSteps(loop({ phase: 'reviewing' }), NOW);
  assert.equal(reviewing[0].label, 'Reviewing the whole change');
  assert.equal(reviewing[1].label, 'Send the findings to the chat');
});

test('the last round leads to the end of the loop, not another review', () => {
  const steps = reviewLoopSteps(loop({ round: 5 }), NOW);
  assert.equal(steps[3].label, 'Loop ends');
});

test('a finished loop has no tracker', () => {
  assert.deepEqual(reviewLoopSteps(loop({ status: 'clean' }), NOW), []);
  assert.deepEqual(reviewLoopSteps(null, NOW), []);
  assert.equal(isReviewLoopRunning(loop({ status: 'clean' })), false);
});

test('a finding is located the way the reviewer reported it', () => {
  assert.equal(findingLocation({ repository: 'api', file: 'app.py', line: 42, symbol: 'run' }), 'api/app.py:42 (run)');
  assert.equal(findingLocation({ repository: '', file: 'app.py', line: 0, symbol: '' }), 'app.py');
  assert.equal(findingLocation({ repository: '', file: '', line: 3, symbol: 'x' }), ' (x)');
});

test('round outcomes in words', () => {
  assert.equal(roundOutcomeLabel({ outcome: 'sent' }), 'sent to the chat');
  assert.equal(roundOutcomeLabel({ outcome: 'stuck' }), 'stuck — fixes didn\u2019t land');
  assert.equal(roundOutcomeLabel({ outcome: '' }), 'in progress');
});

test('the signature moves only when the loop takes a new step', () => {
  const base = reviewLoopSignature(loop());
  assert.equal(reviewLoopSignature(loop({ phase_started_at: NOW, waiting_for: 'x' })), base);
  assert.notEqual(reviewLoopSignature(loop({ phase: 'reviewing' })), base);
  assert.notEqual(reviewLoopSignature(loop({ round: 3 })), base);
  assert.notEqual(reviewLoopSignature(loop({ status: 'clean' })), base);
  assert.equal(reviewLoopSignature(null), '');
});

test('the round-limit choices read as words', () => {
  assert.equal(reviewLoopRoundsText(1), '1 round');
  assert.equal(reviewLoopRoundsText(5), '5 rounds');
});

test('a settled finding is not blocking and is counted apart', () => {
  assert.equal(isBlockingFinding({ severity: 'MAJOR' }), true);
  assert.equal(isBlockingFinding({ severity: 'BLOCKER', settled_by: 'R1-2' }), false);
  assert.equal(isBlockingFinding({ severity: 'MINOR' }), false);
  assert.equal(isBlockingFinding(null), false);
  assert.equal(countsText({ BLOCKER: 0, MAJOR: 1, MINOR: 0, NIT: 0, SETTLED: 2 }), '1 blocking · 2 settled');
  assert.equal(countsText({ BLOCKER: 0, MAJOR: 0, MINOR: 0, NIT: 0, SETTLED: 0 }), 'no issues');
});

test('what the chat decided about a finding, in words', () => {
  const round = { responses: [
    { finding_id: 'R1-1', decision: 'fixed', test: 't::a', evidence: '' },
    { finding_id: 'R1-2', decision: 'fixed', test: '', evidence: 'changed it' },
    { finding_id: 'R1-3', decision: 'rejected', test: '', evidence: 'see go source' },
    { finding_id: 'R1-4', decision: 'out_of_scope', test: '', evidence: '' },
    { finding_id: 'R1-5', decision: 'something new', test: '', evidence: '' },
  ] };
  const decide = (id) => findingDecision(round, { id });
  assert.deepEqual(decide('R1-1'), { label: 'Fixed', tone: 'good', note: 'test: t::a' });
  assert.deepEqual(decide('R1-2'), { label: 'Fixed', tone: 'good', note: 'no test named · changed it' });
  assert.deepEqual(decide('R1-3'), { label: 'Rejected', tone: 'warn', note: 'see go source' });
  assert.deepEqual(decide('R1-4'), { label: 'Out of scope', tone: 'neutral', note: 'no evidence given, so not settled' });
  assert.deepEqual(decide('R1-5'), { label: 'Not answered', tone: 'bad', note: '' });
  assert.equal(decide('R1-9'), null);
  assert.equal(findingDecision({}, { id: 'R1-1' }), null);
});


test('loop-tab entries carry each task\'s state colour', () => {
  const loopFor = (id) => ({
    'UNA-1': { status: 'running', phase: 'reviewing', round: 1, max_rounds: 3 },
    'UNA-2': { status: 'clean', phase: 'done', round: 2, max_rounds: 3 },
  }[id] || null);
  assert.deepEqual(reviewLoopTabEntries(['UNA-1', 'UNA-2', 'UNA-3'], loopFor), [
    { taskId: 'UNA-1', tone: 'running' },
    { taskId: 'UNA-2', tone: 'good' },
    { taskId: 'UNA-3', tone: 'idle' },
  ]);
  assert.deepEqual(reviewLoopTabEntries(null, loopFor), []);
});

test('loop-tab models mark the active tab and the group divider', () => {
  const tabs = [{ taskId: 'UNA-1', tone: 'running' }, { taskId: 'UNA-2', tone: 'good' }];
  const withFiles = buildReviewLoopTabModels(tabs, {
    activeTaskId: 'UNA-2', groupStarts: new Set(['UNA-1']),
  });
  assert.deepEqual(withFiles, [
    { taskId: 'UNA-1', tone: 'running', active: false, groupStart: true },
    { taskId: 'UNA-2', tone: 'good', active: true, groupStart: false },
  ]);
  // Leading the strip (no file tab before it) → no divider on any loop tab.
  assert.equal(buildReviewLoopTabModels(tabs)[0].groupStart, false);
  assert.deepEqual(buildReviewLoopTabModels(null), []);
});

test('the self-check and the test run have their own short tracks', () => {
  const base = { status: 'running', round: 1, max_rounds: 5, phase_started_at: NOW - 30 };
  const self = reviewLoopSteps({ ...base, phase: 'self_check', self_check_turn: 2 }, NOW);
  assert.deepEqual(self.map((s) => [s.label, s.state]), [
    ['Self-check in the main chat (turn 2)', 'current'],
    ['Independent review', 'todo'],
  ]);
  assert.equal(self[0].detail, '30s');

  // Before the round's review: the tests it waits for.
  const before = reviewLoopSteps({ ...base, phase: 'verifying', round: 2 }, NOW);
  assert.deepEqual(before.map((s) => [s.label, s.state]), [
    ['Running the tests before the review', 'current'],
    ['Review round 2', 'todo'],
  ]);
  assert.equal(before[0].detail, '30s');
  // After a clean review whose code moved on since they passed.
  const testing = reviewLoopSteps({
    ...base, phase: 'verifying', counts: { BLOCKER: 0, MAJOR: 0, MINOR: 1, NIT: 0 },
    extra_sweep: true, waiting_for: 'the agent is mid-turn', round_reviewed: true,
  }, NOW);
  assert.deepEqual(testing.map((s) => [s.label, s.state]), [
    ['Reviewed — no blocking issues', 'done'],
    ['Running the tests in the main chat', 'current'],
    ['Clean-room check', 'todo'],
  ]);
  assert.equal(testing[0].detail, '1 minor');
  assert.equal(testing[1].detail, 'the agent is mid-turn · 30s');
  const noSweep = reviewLoopSteps({ ...base, phase: 'verifying', counts: null, round_reviewed: true }, NOW);
  assert.equal(noSweep[2].label, 'Loop ends');
});

test('failing tests are fixed and run again in their round, before its review', () => {
  const base = {
    status: 'running', round: 2, max_rounds: 5, phase_started_at: NOW - 30, tests_failing: true,
    counts: { BLOCKER: 0, MAJOR: 0, MINOR: 1, NIT: 0 },
  };
  const track = (loop) => reviewLoopSteps(loop, NOW).map((s) => [s.label, s.state]);
  assert.deepEqual(track({ ...base, phase: 'awaiting_fix', tests_fixes: 1 }), [
    ['Failing tests sent to the chat', 'done'],
    ['Fixing the failing tests (attempt 1)', 'current'],
    ['Run the tests again', 'todo'],
    ['Review round 2', 'todo'],
  ]);
  assert.deepEqual(track({ ...base, phase: 'verifying', tests_fixes: 1 }), [
    ['Failing tests sent to the chat', 'done'],
    ['Fixed (attempt 1)', 'done'],
    ['Running the tests again', 'current'],
    ['Review round 2', 'todo'],
  ]);
  assert.equal(track({ ...base, phase: 'waiting_to_send' })[0][0], 'Send the failing tests to the chat');
});

test('after a clean review, failing tests show behind that review', () => {
  const base = {
    status: 'running', round: 2, max_rounds: 5, phase_started_at: NOW - 30, tests_failing: true,
    counts: { BLOCKER: 0, MAJOR: 0, MINOR: 1, NIT: 0 }, round_reviewed: true,
  };
  const track = (loop) => reviewLoopSteps(loop, NOW).map((s) => [s.label, s.state]);
  assert.deepEqual(track({ ...base, phase: 'waiting_to_send', tests_fixes: 1 }), [
    ['Reviewed — no blocking issues', 'done'],
    ['Send the failing tests to the chat', 'current'],
    ['Fixing the failing tests (attempt 2)', 'todo'],
    ['Run the tests again', 'todo'],
  ]);
  const fixing = reviewLoopSteps({ ...base, phase: 'awaiting_fix', tests_fixes: 2 }, NOW);
  assert.deepEqual(fixing.map((s) => [s.label, s.state]), [
    ['Reviewed — no blocking issues', 'done'],
    ['Failing tests sent to the chat', 'done'],
    ['Fixing the failing tests (attempt 2)', 'current'],
    ['Run the tests again', 'todo'],
  ]);
  assert.equal(fixing[0].detail, '1 minor');
  assert.equal(fixing[2].detail, '30s');
  assert.deepEqual(track({ ...base, phase: 'verifying', tests_fixes: 2 }), [
    ['Reviewed — no blocking issues', 'done'],
    ['Failing tests sent to the chat', 'done'],
    ['Fixed (attempt 2)', 'done'],
    ['Running the tests again', 'current'],
  ]);

  // The chip and the sentence say it is the tests, not findings.
  assert.equal(reviewLoopChip({ ...base, phase: 'awaiting_fix' }, NOW).text, '2/5 · fixing tests · 30s');
  assert.equal(reviewLoopSentence({ ...base, phase: 'verifying' }, NOW),
    'Round 2 of 5 · the main chat is running the tests again · 30s');
  assert.equal(reviewLoopSentence({ ...base, phase: 'waiting_to_send' }, NOW),
    'Round 2 of 5 · the tests failed — they go to the chat when it is free · 30s');
  // Not failing: the same phases are about findings, and the first run.
  assert.equal(reviewLoopChip({ ...base, tests_failing: false, phase: 'awaiting_fix' }, NOW).text,
    '2/5 · fixing · 30s');
  assert.equal(track({ ...base, tests_failing: false, phase: 'verifying' })[1][0],
    'Running the tests in the main chat');
  assert.equal(track({ ...base, tests_failing: false, round_reviewed: false, phase: 'verifying' })[0][0],
    'Running the tests before the review');
});

test('a round\'s latest test run is the one it went on from', () => {
  assert.equal(latestTestRun(null), null);
  assert.equal(latestTestRun({ test_runs: [] }), null);
  assert.deepEqual(latestTestRun({ test_runs: [{ passed: false }, { passed: true }] }), { passed: true });
});

test('a clean-room sweep says so while it reviews', () => {
  const steps = reviewLoopSteps(
    { status: 'running', phase: 'reviewing', round: 3, max_rounds: 5, sweep: true }, NOW,
  );
  assert.equal(steps[0].label, 'Clean-room check');
  assert.equal(roundOutcomeLabel({ outcome: 'tests_failed' }), 'tests failed — sent back');
  assert.equal(roundOutcomeLabel({ outcome: 'tests_fixed' }), 'tests fixed — the fix is reviewed next');
  assert.equal(roundOutcomeLabel({ outcome: 'changed' }), 'code changed since — not accepted');
});

test('test reports and self-check turns read as words', () => {
  assert.equal(testsReportText(null), '');
  assert.equal(testsReportText({ passed: true, summary: '41 passed', command: 'pytest' }),
    'Tests passed — 41 passed (pytest)');
  assert.equal(testsReportText({ passed: true }), 'Tests passed');
  assert.equal(testsReportText({ passed: false, failures: ['a', 'b'] }), 'Tests failed — 2 failing');
  assert.equal(testsReportText({ passed: false, failures: [], summary: 'crashed' }), 'Tests failed — crashed');
  assert.equal(testsReportText({ passed: false }), 'Tests failed — see the report');
  assert.equal(testsReportText({ passed: null }), 'Tests not reported');

});

test('a self-check turn reads like a round: what it fixed, how long, its outcome', () => {
  const pick = ({ name, summary, outcome, state, timing }) => [name, summary, outcome, state, timing?.text || ''];
  assert.deepEqual(
    pick(selfCheckRow({ number: 1, started_at: 10, finished_at: 200, clean: false, fixed: 2 })),
    ['Self-check 1', 'fixed 2', 'not clean yet', 'unclean', '3m 10s'],
  );
  assert.deepEqual(
    pick(selfCheckRow({ number: 2, started_at: 10, finished_at: 40, clean: true, fixed: 0 })),
    ['Self-check 2', 'nothing fixed', 'clean', 'clean', '30s'],
  );
  assert.deepEqual(
    pick(selfCheckRow({ number: 3, started_at: 10, finished_at: 15, clean: null })),
    ['Self-check 3', 'nothing fixed', 'no verdict', 'no_verdict', '5s'],
  );
  assert.deepEqual(
    pick(selfCheckRow({ number: 4, started_at: 10, finished_at: 0 })),
    ['Self-check 4', 'checking…', 'in progress', 'active', ''],
  );
  assert.equal(selfCheckRow({ number: 1, started_at: 10, finished_at: 70 }).timing.title, 'Self-check 1 took 1m 0s');
  assert.equal(selfCheckRow(null).name, 'Self-check ');
});

test('a finished round says how long it took, and where the time went', () => {
  const sent = { number: 1, outcome: 'sent', started_at: 1000, reviewed_at: 1252, sent_at: 1260, fixed_at: 1380, finished_at: 1381 };
  assert.deepEqual(roundTiming(sent), {
    text: '6m 21s', title: 'Round 1 took 6m 21s — review 4m 12s · fix 2m 0s',
  });
  const clean = {
    number: 2, outcome: 'clean', started_at: 2000, reviewed_at: 2030,
    test_runs: [{ reported_at: 2090 }], finished_at: 2091,
  };
  assert.deepEqual(roundTiming(clean), {
    text: '1m 31s', title: 'Round 2 took 1m 31s — review 30s · tests 1m 0s',
  });
});

test('a round saved before kato stamped its end uses its last recorded step', () => {
  assert.equal(roundTiming({ number: 1, outcome: 'sent', started_at: 10, sent_at: 20, fixed_at: 70 }).text, '1m 0s');
  assert.equal(roundTiming({ number: 1, outcome: 'tests_failed', started_at: 10, fixed_at: 40 }).text, '30s');
  assert.equal(roundTiming({ number: 1, outcome: 'clean', started_at: 10, reviewed_at: 25 }).text, '15s');
  assert.equal(
    roundTiming({ number: 1, outcome: 'clean', started_at: 10, reviewed_at: 25, test_runs: [{ reported_at: 55 }] }).text,
    '45s',
  );
  // A round whose tests were fixed ended with its LAST run.
  assert.equal(roundTiming({
    number: 1, outcome: 'tests_fixed', started_at: 10, reviewed_at: 25,
    test_runs: [{ reported_at: 40 }, { reported_at: 130 }],
  }).text, '2m 0s');
  assert.equal(roundTiming({ number: 1, outcome: 'stuck', started_at: 10, reviewed_at: 12 }).text, '2s');
});

test('no time for a round still running or cut off without a known end', () => {
  assert.equal(roundTiming({ number: 2, outcome: '', started_at: 10, reviewed_at: 20 }), null);
  assert.equal(roundTiming({ number: 2, outcome: 'sent', started_at: 10, sent_at: 20 }), null);
  assert.equal(roundTiming({ number: 2, outcome: 'stopped', started_at: 10, reviewed_at: 20 }), null);
  assert.equal(roundTiming({ number: 2, outcome: 'clean', started_at: 30, finished_at: 20 }), null);
  assert.equal(roundTiming(null), null);
  // A round the loop itself stopped IS stamped, so it has a time.
  assert.equal(roundTiming({ number: 2, outcome: 'stopped', started_at: 10, finished_at: 25 }).text, '15s');
});

const MODELS = [{ id: 'opus', label: 'Opus 5.5', default: true }, { id: 'sonnet', label: 'Sonnet 5.5' }];
const PINNED = { model: 'claude-opus-5-5[1m]', label: 'Opus 5.5 (1M context)' };

test('the reviewer\'s default is offered by name, first when it is not in the catalogue', () => {
  const choice = reviewerModelChoice({ models: MODELS, defaultModel: PINNED });
  assert.deepEqual(choice.options.map((o) => [o.id, o.label]), [
    ['claude-opus-5-5[1m]', 'Opus 5.5 (1M context) — kato\'s default'],
    ['opus', 'Opus 5.5'],
    ['sonnet', 'Sonnet 5.5'],
  ]);
  assert.equal(choice.value, 'claude-opus-5-5[1m]');
  assert.equal(choice.defaultId, 'claude-opus-5-5[1m]');
  assert.equal(choice.stale, false);
});

test('a default already in the catalogue is marked there; none configured → the catalogue\'s', () => {
  const inCatalogue = reviewerModelChoice({ models: MODELS, defaultModel: { model: 'sonnet', label: 'Sonnet 5.5' } });
  assert.deepEqual(inCatalogue.options.map((o) => o.label), ['Opus 5.5', 'Sonnet 5.5 — kato\'s default']);
  const unset = reviewerModelChoice({ models: MODELS, defaultModel: { model: '', label: '' } });
  assert.equal(unset.value, 'opus');
  assert.equal(reviewerModelChoice({ models: [{ id: 'a' }] }).value, 'a');
  assert.deepEqual(reviewerModelChoice({ models: [{ id: 'a' }] }).options, [{ id: 'a', name: 'a', label: 'a — kato\'s default' }]);
});

test('a pick still offered is shown; one no longer offered is stale', () => {
  assert.equal(reviewerModelChoice({ models: MODELS, defaultModel: PINNED, picked: 'sonnet' }).value, 'sonnet');
  const gone = reviewerModelChoice({ models: MODELS, defaultModel: PINNED, picked: 'retired' });
  assert.deepEqual([gone.stale, gone.value], [true, 'claude-opus-5-5[1m]']);
  // Before anything has loaded nothing is stale: there is nothing to compare with.
  const loading = reviewerModelChoice({ picked: 'sonnet' });
  assert.deepEqual([loading.stale, loading.value, loading.options], [false, 'sonnet', []]);
  assert.deepEqual(reviewerModelChoice().options, []);
});

test('a loop\'s model is named; no model means the default it ran on', () => {
  const choice = reviewerModelChoice({ models: MODELS, defaultModel: PINNED });
  assert.equal(reviewerModelName('sonnet', choice), 'Sonnet 5.5');
  assert.equal(reviewerModelName('', choice), 'Opus 5.5 (1M context)');
  assert.equal(reviewerModelName('gpt-x', choice), 'gpt-x');
});

test('a finding a fix said it fixed, found again, says so', () => {
  assert.equal(findingRepeatNote({ repeat_of: 'R2-1', missed_fixes: 1 }),
    'Still here — first reported as R2-1, survived 1 fix.');
  assert.equal(findingRepeatNote({ repeat_of: 'R1-3', missed_fixes: 2 }),
    'Still here — first reported as R1-3, survived 2 fixes.');
  assert.equal(findingRepeatNote({ repeat_of: '' }), '');
  assert.equal(findingRepeatNote(null), '');
});

test('Resume says what it will pick up — and is offered only for a loop that can', () => {
  const failed = { status: 'failed', resume: 'run round 7\u2019s review again' };
  assert.equal(
    reviewLoopResumeTooltip(failed),
    'Continue this loop where it stopped: run round 7\u2019s review again. '
      + 'It keeps its rounds, decisions, stages and model.',
  );
  for (const loop of [null, { status: 'clean', resume: '' }, { status: 'running', resume: 'stale' }]) {
    assert.equal(reviewLoopResumeTooltip(loop), '');
  }
});

test('only the running round of a running loop gets a live clock', () => {
  const running = { number: 2, started_at: 1000, outcome: '' };
  assert.deepEqual(roundTiming(running, 1095), {
    text: '1m 35s', title: 'Round 2 has been running for 1m 35s', live: true,
  });
  assert.equal(roundTiming(running), null);          // the loop is not running: no clock
  assert.equal(roundTiming({ ...running, outcome: 'stopped' }, 1095), null);  // cut off, not running
  assert.equal(roundTiming({ number: 2, started_at: 0, outcome: '' }, 1095), null);
  // A finished round keeps its fixed duration, whatever ``now`` says.
  const done = roundTiming({ number: 1, started_at: 1000, finished_at: 1060, outcome: 'clean' }, 9999);
  assert.equal(done.text, '1m 0s');
  assert.equal(done.live, undefined);
});

// ----- where a blocking finding stands -----

const MAJOR = { id: 'R4-1', severity: 'MAJOR', title: 'listing 500s' };

test('a blocking finding always says where it stands', () => {
  const status = (round, running = false) => findingStatus(round, MAJOR, { running });
  // The chat answered: its decision.
  assert.equal(status({ sent_at: 5, fixed_at: 9, outcome: 'sent',
    responses: [{ finding_id: 'R4-1', decision: 'fixed', test: 't' }] }).label, 'Fixed');
  // Sent, the chat still on it.
  assert.deepEqual(status({ sent_at: 5, fixed_at: 0, outcome: '' }, true),
    { label: 'In progress', tone: 'busy', note: 'sent to the chat — waiting for its fix' });
  // Reviewed, about to be sent.
  assert.equal(status({ sent_at: 0, outcome: '' }, true).note, 'about to be sent to the chat');
  // The fix turn ended without a word on this one.
  assert.equal(status({ sent_at: 5, fixed_at: 9, outcome: 'sent' }).label, 'Not answered');
  // Sent and fixed on the LAST round: still "Not answered" without a
  // decision, but never promising a next review that will not happen.
  const lastRound = status({ sent_at: 5, fixed_at: 9, outcome: 'max_rounds' });
  assert.equal(lastRound.label, 'Not answered');
  assert.match(lastRound.note, /this was the last round, so nothing reviews it again/);
  // Sent, but the loop stopped before the fix finished.
  assert.equal(status({ sent_at: 5, fixed_at: 0, outcome: 'stopped' }).label, 'Not fixed');
  // The runner marks a round 'sent' as it sends: while the chat is fixing it,
  // that is in progress — never "Not answered".
  assert.equal(status({ sent_at: 5, fixed_at: 0, outcome: 'sent' }, true).label, 'In progress');
  // The loop failed mid-fix (the round keeps 'sent'): no reply came, so it
  // was not fixed — not "the next review checks it again", there is none.
  const failedMidFix = status({ sent_at: 5, fixed_at: 0, outcome: 'sent' });
  assert.equal(failedMidFix.label, 'Not fixed');
  assert.match(failedMidFix.note, /Resume continues the fix/);
});

test('a blocking finding never sent says why, and what to do', () => {
  const status = (outcome, running = false) => findingStatus({ sent_at: 0, outcome }, MAJOR, { running });
  assert.equal(status('max_rounds').label, 'Not sent');
  assert.match(status('max_rounds').note, /last round.*fix it in the chat yourself.*more rounds/);
  assert.match(status('stuck').note, /Resume sends it once more/);
  assert.match(status('changed').note, /reviewed again/);
  assert.match(status('stopped').note, /Resume sends it/);
  // Cut off by a restart while still in progress: not running, so not "in progress".
  assert.equal(status('', false).label, 'Not sent');
});

test('reported-only and settled findings get no status line', () => {
  const round = { sent_at: 0, outcome: 'max_rounds' };
  assert.equal(findingStatus(round, { severity: 'MINOR' }), null);
  assert.equal(findingStatus(round, { severity: 'MAJOR', settled_by: 'R1-2' }), null);
});

test('the blocking section and the collapsed round say when nothing was sent', () => {
  assert.equal(blockingSectionTitle({ sent_at: 5 }), 'Blocking — sent to the chat to fix');
  assert.equal(blockingSectionTitle({ sent_at: 0, outcome: '' }, { running: true }), 'Blocking');
  assert.equal(blockingSectionTitle({ sent_at: 0, outcome: 'max_rounds' }), 'Blocking — not sent to the chat');
  assert.equal(roundOutcomeLabel({ outcome: 'max_rounds', sent_at: 0, counts: { MAJOR: 1 } }), 'last round — not sent');
  assert.equal(roundOutcomeLabel({ outcome: 'max_rounds', sent_at: 0, counts: { MINOR: 2 } }), 'last round');
});

test('a failed loop says why, on a line of its own', () => {
  assert.deepEqual(
    reviewLoopEndNotice({ status: 'failed', round: 1, reason: 'there are no changes to review' }),
    { text: 'The review loop failed after 1 round — there are no changes to review', tone: 'bad' },
  );
});

test('a stuck loop says why too, in its own tone', () => {
  const notice = reviewLoopEndNotice({ status: 'stuck', round: 2, reason: 'the tests still fail' });
  assert.equal(notice.tone, 'warn');
  assert.match(notice.text, /the tests still fail$/);
});

test('nothing to review reads as neither failed nor clean', () => {
  assert.deepEqual(
    reviewLoopEndNotice({ status: 'nothing_to_review', round: 0, reason: 'this task has no code changes' }),
    { text: 'The review loop found nothing to review — this task has no code changes', tone: 'neutral' },
  );
});

test('nothing to say: no reason, still running, or no loop', () => {
  assert.equal(reviewLoopEndNotice({ status: 'clean', round: 3, reason: '' }), null);
  assert.equal(reviewLoopEndNotice({ status: 'running', round: 1, reason: 'old' }), null);
  assert.equal(reviewLoopEndNotice(null), null);
});

test('a finding the task has nothing to do with never blocks, and is counted apart', () => {
  const unrelated = { severity: 'BLOCKER', relevance: 'unrelated' };
  assert.equal(isOffTaskFinding(unrelated), true);
  assert.equal(isBlockingFinding(unrelated), false);
  assert.equal(isOffTaskFinding({ severity: 'MAJOR', relevance: 'task' }), false);
  assert.equal(isBlockingFinding({ severity: 'MAJOR', relevance: 'regression' }), true);
  assert.equal(isOffTaskFinding(null), false);
  assert.equal(
    countsText({ BLOCKER: 0, MAJOR: 1, MINOR: 0, NIT: 0, SETTLED: 1, OFF_TASK: 2 }),
    '1 blocking · 1 settled · 2 off-task',
  );
  assert.deepEqual(countsParts({ OFF_TASK: 1 }), [{ key: 'off_task', text: '1 off-task', severity: '' }]);
});

test('a re-check is never described as reading the whole change', () => {
  assert.equal(recheckText(1), 'Re-check of 1 changed file');
  assert.equal(recheckText(4), 'Re-check of 4 changed files');
  const steps = reviewLoopSteps(
    { status: 'running', phase: 'reviewing', round: 2, max_rounds: 5, rechecked_files: 3 }, 100,
  );
  assert.ok(steps.some((step) => step.label === 'Re-check of 3 changed files'));
  assert.ok(!steps.some((step) => step.label === 'Reviewing the whole change'));
});


// UNA-3454: tests that already failed before the task never block a review —
// the round says how many, in amber, and the two kinds read apart.
test('a test run with tests that already failed before the task says how many, in amber', () => {
  const run = { passed: true, summary: '274 passed', command: 'jest',
    already_failing: ['a.test.js: name missing (same stashed)'],
    cannot_run: ['tests/test_b.py: core_lib is not installed'] };
  assert.equal(testsReportText(run),
    'Tests passed — 274 passed (jest) · 1 could not run here · 1 already failing before this task');
  assert.equal(testsTone(run), 'warn');
  assert.equal(testsTone({ passed: true, already_failing: ['a'] }), 'warn');
  assert.equal(testsReportText({ passed: true, already_failing: ['a', 'b'] }),
    'Tests passed · 2 already failing before this task');
});

// UNA-3406: tests that could not start in the task's folder never blocked a
// review again — and the round says so, in amber, not as a clean pass.
test('a test run with tests that could not run here says how many, in amber', () => {
  const run = { passed: true, summary: '38 passed', command: 'pytest',
    cannot_run: ["tests.test_pdf: No module named 'cloudinary'", 'tests.test_export: needs the live stack'] };
  assert.equal(testsReportText(run), 'Tests passed — 38 passed (pytest) · 2 could not run here');
  assert.equal(testsTone(run), 'warn');
  assert.equal(testsTone({ passed: true, cannot_run: [] }), 'good');
  assert.equal(testsReportText({ passed: true }), 'Tests passed');
});


// The click shows the loop at once (stores/reviewLoopPendingStore.js): a
// running loop with no phase yet, which every surface words "starting".
test('a loop just started reads "starting" on the chip, the sentence and the tracker', () => {
  const stages = { self_check: false, verify_tests: true, confirm_clean: true, extra_sweep: false };
  const loop = startingReviewLoop({ maxRounds: 3, stages, model: 'sonnet' }, NOW);
  assert.equal(isReviewLoopRunning(loop), true);
  assert.equal(loop.loop_id, '');
  assert.equal(loop.verify_tests, true);
  assert.equal(loop.model, 'sonnet');
  assert.equal(reviewLoopChip(loop, NOW + 2).text, '1/3 · starting · 2s');
  assert.equal(reviewLoopSentence(loop, NOW + 2), 'Round 1 of 3 · starting · 2s');
  assert.deepEqual(reviewLoopSteps(loop, NOW + 2).map(({ label, state }) => [label, state]),
    [['Starting the loop', 'current']]);
  assert.deepEqual(startingReviewLoop({ maxRounds: 5 }, NOW).model, '');
});

test('a loop just resumed keeps its rounds and id, and picks up — never its last step', () => {
  const stuck = {
    loop_id: 'L', status: 'stuck', phase: 'done', round: 1, max_rounds: 3, reason: 'tests still fail',
    tests_failing: true, tests_fixes: 4, resume: "send round 1's failing tests to the chat",
    started_at: NOW - 600, phase_started_at: NOW - 60, finished_at: NOW - 30,
  };
  const loop = resumingReviewLoop(stuck, NOW);
  assert.equal(loop.loop_id, 'L');
  assert.equal(isReviewLoopRunning(loop), true);
  assert.equal(loop.reason, '');
  assert.equal(loop.resume, '');
  assert.equal(reviewLoopSignature(loop) === reviewLoopSignature(stuck), false);
  assert.deepEqual(reviewLoopSteps(loop, NOW).map(({ label }) => label), ['Picking up where it stopped']);
});

test('closing loop tabs: the shown one moves to the tab that slid into its slot, else the one before', () => {
  // Not the shown one: the shown one stays.
  assert.deepEqual(closeReviewLoopTabs(['A', 'B', 'C'], 'A', ['B']), { tabs: ['A', 'C'], active: 'A' });
  // The shown one: the next tab, else the one before, else none.
  assert.deepEqual(closeReviewLoopTabs(['A', 'B', 'C'], 'B', ['B']), { tabs: ['A', 'C'], active: 'C' });
  assert.deepEqual(closeReviewLoopTabs(['A', 'B', 'C'], 'C', ['C']), { tabs: ['A', 'B'], active: 'B' });
  assert.deepEqual(closeReviewLoopTabs(['A'], 'A', ['A']), { tabs: [], active: '' });
  // Several at once (a deleted task and the sub-tasks its plan took): never
  // lands on another tab that is closing too.
  assert.deepEqual(closeReviewLoopTabs(['A', 'B', 'C', 'D'], 'B', ['B', 'C']), { tabs: ['A', 'D'], active: 'D' });
  assert.deepEqual(closeReviewLoopTabs(['A', 'B', 'C'], 'B', ['B', 'C']), { tabs: ['A'], active: 'A' });
  // Nothing on show stays nothing; a set works as well as a list.
  assert.deepEqual(closeReviewLoopTabs(['A', 'B'], '', new Set(['A'])), { tabs: ['B'], active: '' });
});

test('the chip\'s hover card: the run going on now, or how the last one went', () => {
  const rows = (card) => Object.fromEntries(card.rows.map((row) => [row.label, row.value]));
  const now = 10_000;
  const running = {
    loop_id: 'x', status: 'running', phase: 'awaiting_fix', round: 2, max_rounds: 5,
    started_at: now - 600, phase_started_at: now - 30, finished_at: 0, waiting_for: '',
    reason: '', counts: { BLOCKER: 1, MAJOR: 0, MINOR: 0, NIT: 0 }, verify_tests: true,
  };
  const live = reviewLoopCard(running, now, { modelName: 'Opus 5.5' });
  assert.equal(live.title, 'Review loop — running');
  assert.equal(live.statusKey, 'reviewing');
  assert.deepEqual(rows(live), {
    Round: '2 of 5', Now: 'the main chat is fixing the findings', 'Last review': '1 blocking',
    'Running for': '10m 0s', 'Reviewed by': 'Opus 5.5', Checks: 'tests before each review',
  });
  assert.equal(live.rows.find((row) => row.label === 'Last review').tone, 'warn');

  const stuck = {
    ...running, status: 'stuck', phase: 'done', round: 3, started_at: now - 9000, finished_at: now - 7200,
    reason: 'R1-1 survived 2 fixes', resumes: 2, resume: 'send the findings again', verify_tests: false,
  };
  const ended = reviewLoopCard(stuck, now);
  assert.equal(ended.title, 'Review loop — stuck');
  assert.equal(ended.statusKey, 'attention');
  assert.match(ended.summary, /^The review loop got stuck after 3 rounds — R1-1 survived 2 fixes\. Click/);
  assert.deepEqual(rows(ended), {
    Rounds: '3 of 5', 'Last review': '1 blocking', Ended: '2h ago', Took: '30m 0s',
    Resumed: '2 times', Resume: 'picks up: send the findings again',
  });
  // No model known yet, no checks, no counts: those rows are left out, never "undefined".
  assert.deepEqual(Object.keys(rows(reviewLoopCard({ ...stuck, counts: null, resumes: 0, resume: '' }, now))),
    ['Rounds', 'Ended', 'Took']);
  assert.equal(reviewLoopCard(null, now), null);
});
