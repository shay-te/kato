// The review loop's UI, rendered for real. The ONE stand-in is the network:
// ``fetch`` answers from an in-memory kato that serves the review-loop routes
// with the same JSON shapes the backend returns — everything from the hook
// down to the DOM is the real code.
import TooltipLayer from '../TooltipLayer.jsx';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

import EventLog from '../EventLog.jsx';
import ReviewLoopButton from './ReviewLoopButton.jsx';
import ReviewLoopChip from './ReviewLoopChip.jsx';
import ReviewLoopPane from './ReviewLoopPane.jsx';
import ReviewLoopTabBadge from './ReviewLoopTabBadge.jsx';
import {
  markReviewLoopSeen,
  readReviewLoopTabs,
  reviewLoopView,
  writeReviewLoopTabs,
} from './reviewLoopViewStore.js';
import { _resetReviewLoopRounds, readReviewLoopRounds } from './reviewLoopRoundsPref.js';
import { _resetReviewLoopStages, readReviewLoopStages } from './reviewLoopStagesPref.js';
import { _resetReviewLoopModel, readReviewLoopModel, writeReviewLoopModel } from './reviewLoopModelPref.js';
import { toastStore } from '../../stores/toastStore.js';
import { _resetReviewLoopPending } from '../../stores/reviewLoopPendingStore.js';
import { useSessions } from '../../hooks/useSessions.js';
import { forgetLoopExpansion } from '../../utils/reviewLoopExpandMemory.js';

const ROUNDS_KEY = 'kato.reviewLoopRounds.v1';
const STAGES_KEY = 'kato.reviewLoopStages.v2';
// The self-check is off until ticked; the other stages are on until unticked.
const DEFAULT_STAGES = {
  self_check: false, verify_tests: true, confirm_clean: true, extra_sweep: true,
};

const LOOP_ID = 'b'.repeat(32);
const NOW = Date.now() / 1000;

function summary(overrides = {}) {
  return {
    loop_id: LOOP_ID, status: 'running', phase: 'awaiting_fix', round: 2, max_rounds: 5,
    started_at: NOW - 600, phase_started_at: NOW - 30, finished_at: 0,
    waiting_for: '', reason: '', counts: { BLOCKER: 0, MAJOR: 1, MINOR: 1, NIT: 0 },
    ...overrides,
  };
}

function round(number, overrides = {}) {
  return {
    number, started_at: NOW - 500, reviewed_at: NOW - 400, sent_at: NOW - 300, fixed_at: 0,
    findings: [
      { severity: 'MAJOR', title: `bug in round ${number}`, file: 'app.py', repository: 'api', line: 7, symbol: 'run', category: 'correctness', detail: 'return the right value' },
      { severity: 'NIT', title: 'rename x', file: 'app.py', repository: 'api', line: 1, symbol: '', category: 'other', detail: '' },
    ],
    counts: { BLOCKER: 0, MAJOR: 1, MINOR: 0, NIT: 1 },
    diff_repos: 1, diff_files: 2, diff_omitted: 0, outcome: 'sent',
    ...overrides,
  };
}

// An in-memory kato: the routes, their JSON, and a log of what was asked.
function fakeKato() {
  const kato = {
    loop: null, artifacts: {}, requests: [], startBodies: [],
    // ``listed``: the loop the 5-second session list carries. ``hold``: a
    // promise Start / Resume wait on before kato answers them.
    listed: null, hold: null,
    // The chat's model catalogue, and the reviewer's own default — pinned,
    // so not one of the catalogue's aliases.
    models: [{ id: 'opus', label: 'Opus 5.5', default: true }, { id: 'sonnet', label: 'Sonnet 5.5' }],
    defaultModel: { model: 'claude-opus-5-5[1m]', label: 'Opus 5.5 (1M context)' },
  };
  vi.stubGlobal('fetch', async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    kato.requests.push(`${method} ${url}`);
    const respond = (status, body) => ({ ok: status < 400, status, statusText: '', json: async () => body });
    const artifact = /\/review-loop\/([0-9a-f]+)\/rounds\/(\d+)\/(\w+)$/.exec(url);
    if (artifact) {
      const text = kato.artifacts[`${artifact[2]}/${artifact[3]}`];
      return text === undefined ? respond(404, { error: 'no such round or artifact' }) : respond(200, { text });
    }
    if (url.endsWith('/review-loop/stop')) { return respond(200, { stopped: true }); }
    if (url === '/api/sessions') { return respond(200, [session(kato.listed)]); }
    if (url.endsWith('/review-loop/resume')) {
      if (kato.hold) { await kato.hold; }
      if (!kato.loop?.resume) { return respond(409, { error: 'there is nothing to resume' }); }
      const resumed = summary({ resumes: 1, resume_note: kato.loop.resume, resume: '' });
      return respond(202, { loop: { ...resumed, rounds: kato.loop.rounds } });
    }
    if (url.endsWith('/review-loop') && method === 'POST') {
      if (kato.hold) { await kato.hold; }
      const body = JSON.parse(init.body || '{}');
      kato.startBodies.push(body);
      const started = summary({ round: 1, phase: 'reviewing', max_rounds: body.max_rounds || 5 });
      return respond(202, { loop: { ...started, rounds: [] } });
    }
    if (url.endsWith('/review-loop')) { return respond(200, { loop: kato.loop }); }
    if (url === '/api/models') { return respond(200, { models: kato.models }); }
    if (url === '/api/review-loop/default-model') { return respond(200, kato.defaultModel); }
    return respond(404, { error: 'unknown route' });
  });
  return kato;
}

let kato;
beforeEach(() => {
  kato = fakeKato();
  window.localStorage.removeItem(ROUNDS_KEY);
  window.localStorage.removeItem(STAGES_KEY);
  _resetReviewLoopRounds();
  _resetReviewLoopStages();
  window.localStorage.removeItem('kato.reviewLoopModel.v1');
  _resetReviewLoopModel();
  // What one test opened must not decide what the next one sees first.
  forgetLoopExpansion('UNA-1');
  _resetReviewLoopPending();
});
afterEach(() => { vi.unstubAllGlobals(); });

function session(loop) {
  return { task_id: 'UNA-1', task_summary: 'Audit log', review_loop: loop };
}

function openRequests() {
  const seen = [];
  const unsubscribe = reviewLoopView.subscribe((request) => { seen.push(request); });
  return { seen: () => seen.slice(1), unsubscribe };  // drop the replay on subscribe
}

describe('ReviewLoopPane — where the loop is and every round', () => {
  test('shows a total timer alongside the phase timer and freezes it at the recorded end', async () => {
    vi.useFakeTimers();
    try {
      vi.setSystemTime(NOW * 1000);
      const running = summary();
      const { rerender } = render(<ReviewLoopPane session={session(running)} onClose={() => {}} />);
      const total = () => { return screen.getByText('Total elapsed').textContent; };
      const tracker = screen.getByRole('list', { name: 'Round 2 of 5' });
      expect(total()).toBe('Total elapsed 10m 0s');
      expect(within(tracker).getByText('30s')).toBeInTheDocument();
      await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
      expect(total()).toBe('Total elapsed 10m 3s');

      const finished = summary({ status: 'clean', phase: 'done', finished_at: NOW + 2 });
      rerender(<ReviewLoopPane session={session(finished)} onClose={() => {}} />);
      await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
      expect(total()).toBe('Total elapsed 10m 2s');
    } finally {
      vi.useRealTimers();
    }
  });

  test('a running loop shows its live position and its rounds', async () => {
    kato.loop = { ...summary(), rounds: [round(1), round(2, { outcome: '', sent_at: 0, reviewed_at: NOW - 60 })] };
    render(<ReviewLoopPane session={session(summary())} onClose={() => {}} />);

    const tracker = screen.getByRole('list', { name: 'Round 2 of 5' });
    const current = within(tracker).getByText('Fixing in the main chat').closest('li');
    expect(current).toHaveClass('is-current');
    expect(within(tracker).getByText('Reviewed').closest('li')).toHaveClass('is-done');
    expect(within(tracker).getByText('Review round 3').closest('li')).toHaveClass('is-todo');

    await screen.findByText('Round 1');
    expect(screen.getByText('Round 2')).toBeInTheDocument();
    expect(kato.requests).toContain('GET /api/sessions/UNA-1/review-loop');
  });

  test('a finding a fix said it fixed, found again, is marked as still here', async () => {
    const repeated = round(3, {
      outcome: 'stuck',
      findings: [{
        id: 'R3-1', severity: 'MAJOR', title: 'empty list crashes average', file: 'app.py',
        repository: 'api', line: 7, symbol: 'average', category: 'correctness', detail: '',
        repeat_of: 'R2-1', missed_fixes: 2,
      }],
      counts: { BLOCKER: 0, MAJOR: 1, MINOR: 0, NIT: 0 },
    });
    const stuck = summary({ status: 'stuck', phase: 'done', reason: 'R2-1 still found after 2 fixes' });
    kato.loop = { ...stuck, rounds: [repeated] };
    render(<ReviewLoopPane session={session(stuck)} onClose={() => {}} />);
    const row = (await screen.findByText('Round 3')).closest('.review-loop-round');
    expect(within(row).getByText('stuck — fixes didn\u2019t land')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Round 3'));
    expect(within(row).getByText('Still here — first reported as R2-1, survived 2 fixes.'))
      .toHaveClass('is-repeat');
    expect(screen.getByText(/R2-1 still found after 2 fixes/)).toBeInTheDocument();
  });

  test('a finished round shows how long it took; the running one its ticking clock', async () => {
    kato.loop = {
      ...summary(),
      rounds: [
        round(1, { started_at: NOW - 900, reviewed_at: NOW - 648, sent_at: NOW - 640, fixed_at: NOW - 520, finished_at: NOW - 519 }),
        round(2, { outcome: '', sent_at: 0, reviewed_at: 0, fixed_at: 0, started_at: NOW - 60 }),
      ],
    };
    const { container } = render(<ReviewLoopPane session={session(summary())} onClose={() => {}} />);
    await screen.findByText('Round 1');
    const first = container.querySelector('[data-round="1"] .review-loop-round-duration');
    expect(first).toHaveTextContent('6m 21s');
    expect(first).toHaveAttribute('data-tooltip', 'Round 1 took 6m 21s — review 4m 12s · fix 2m 0s');
    expect(first).not.toHaveClass('is-live');
    // The round in progress shows how long it has been running, like the tracker.
    const live = container.querySelector('[data-round="2"] .review-loop-round-duration');
    expect(live).toHaveClass('is-live');
    expect(live.textContent).toMatch(/^1m \d+s$/);
    expect(live).toHaveAttribute('data-tooltip', expect.stringMatching(/^Round 2 has been running for 1m \d+s$/));
  });

  test('a last-round blocking finding is sent and fixed too, with no review left to confirm it', async () => {
    const ended = summary({
      status: 'max_rounds', phase: 'done',
      reason: "sent 1 blocking issue(s) found on the last round for a fix — no round is left to confirm it landed",
    });
    kato.loop = {
      ...ended,
      rounds: [round(1, { outcome: 'max_rounds', sent_at: NOW - 300, fixed_at: NOW - 100 })],
    };
    const { container } = render(<ReviewLoopPane session={session(ended)} onClose={() => {}} />);
    await screen.findByText('Round 1');
    // Collapsed, the round already says it.
    expect(container.querySelector('[data-round="1"] .review-loop-round-outcome'))
      .toHaveTextContent('last round');
    fireEvent.click(screen.getByText('Round 1'));
    await screen.findByText('bug in round 1');
    expect(screen.getByText('Blocking — sent to the chat to fix')).toBeInTheDocument();
    const status = container.querySelector('.review-loop-decision');
    expect(status).toHaveTextContent('Not answered');
    expect(status).toHaveTextContent('this was the last round, so nothing reviews it again');
  });

  test('a blocking finding sent to the chat of a running loop shows it is in progress', async () => {
    kato.loop = { ...summary(), rounds: [round(1, { outcome: '', sent_at: NOW - 30, fixed_at: 0 })] };
    const { container } = render(<ReviewLoopPane session={session(summary())} onClose={() => {}} />);
    await screen.findByText('Round 1');
    fireEvent.click(screen.getByText('Round 1'));
    await screen.findByText('bug in round 1');
    const status = container.querySelector('.review-loop-decision');
    expect(status).toHaveClass('is-busy');
    expect(status).toHaveTextContent('In progress');
    expect(status).toHaveTextContent('sent to the chat — waiting for its fix');
  });

  test('a round a stopped loop left unfinished shows no clock', async () => {
    const stopped = summary({ status: 'stopped', phase: 'done' });
    kato.loop = {
      ...stopped,
      rounds: [round(1, { outcome: '', sent_at: 0, reviewed_at: 0, fixed_at: 0, started_at: NOW - 60 })],
    };
    const { container } = render(<ReviewLoopPane session={session(stopped)} onClose={() => {}} />);
    await screen.findByText('Round 1');
    expect(container.querySelector('[data-round="1"] .review-loop-round-duration')).toBeNull();
  });

  test('every round starts collapsed; opened, blocking and reported-only findings are apart', async () => {
    kato.loop = { ...summary(), rounds: [round(1), round(2)] };
    const { container } = render(<ReviewLoopPane session={session(summary())} onClose={() => {}} />);
    await screen.findByText('Round 2');
    // A long loop is a wall of findings otherwise: nothing opens by itself,
    // not even the newest round.
    for (const header of container.querySelectorAll('.review-loop-round-header')) {
      expect(header).toHaveAttribute('aria-expanded', 'false');
    }
    expect(screen.queryByText('bug in round 2')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('Round 2'));
    await screen.findByText('bug in round 2');
    expect(screen.queryByText('bug in round 1')).not.toBeInTheDocument();
    expect(screen.getByText('Blocking — sent to the chat to fix')).toBeInTheDocument();
    expect(screen.getByText('Not blocking — reported only')).toBeInTheDocument();
    expect(screen.getByText('api/app.py:7 (run)')).toBeInTheDocument();
  });

  test('a collapsed round colours each count like the open round colours its badges', async () => {
    kato.loop = {
      ...summary(),
      rounds: [round(1), round(2, { counts: { BLOCKER: 1, MAJOR: 1, MINOR: 7, NIT: 2, SETTLED: 1 } })],
    };
    const { container } = render(<ReviewLoopPane session={session(summary())} onClose={() => {}} />);
    await screen.findByText('Round 2');
    const [first, second] = container.querySelectorAll('.review-loop-round-counts');
    // Only MAJOR blocking: MAJOR's colour. A BLOCKER among them: BLOCKER's.
    expect(first.querySelector('.review-loop-count.is-major')).toHaveTextContent('1 blocking');
    expect(first.querySelector('.review-loop-count.is-nit')).toHaveTextContent('1 nit');
    expect(second.querySelector('.review-loop-count.is-blocker')).toHaveTextContent('2 blocking');
    expect(second.querySelector('.review-loop-count.is-minor')).toHaveTextContent('7 minor');
    expect(second.textContent).toBe('2 blocking · 7 minor · 2 nit · 1 settled');
    // Opened, the finding's badge has the same severity class as its count.
    fireEvent.click(screen.getByText('Round 1'));
    expect(container.querySelector('.review-loop-severity.is-major')).toBeInTheDocument();
  });

  test('each sent finding shows what the chat decided, and settled repeats stand apart', async () => {
    const decided = round(1, {
      fixed_at: NOW - 200,
      findings: [
        { id: 'R1-1', severity: 'MAJOR', title: 'divide multiplies', file: 'calc.py', repository: 'api', line: 5, symbol: 'divide', category: 'correctness', detail: '', invariant: 'divide(a, b) == a / b' },
        { id: 'R1-2', severity: 'MAJOR', title: 'zip extra parsing differs from Go', file: 'zip.go', repository: 'api', line: 9, symbol: 'parse', category: 'correctness', detail: '' },
        { id: 'R1-3', severity: 'BLOCKER', title: 'no limit on entries', file: 'zip.go', repository: 'api', line: 2, symbol: 'open', category: 'security', detail: '' },
      ],
      responses: [
        { finding_id: 'R1-1', decision: 'fixed', test: 'tests/test_calc.py::test_divide', evidence: '', settles: false },
        { finding_id: 'R1-2', decision: 'rejected', test: '', evidence: 'Go reads extra.sub(fieldSize) first', settles: true },
        { finding_id: 'R1-3', decision: 'unanswered', test: '', evidence: '', settles: false },
      ],
    });
    const settledRepeat = round(2, {
      sent_at: 0, outcome: 'clean',
      findings: [{ id: 'R2-1', severity: 'MAJOR', title: 'zip extra parsing differs from Go', file: 'zip.go', repository: 'api', line: 9, symbol: 'parse', category: 'correctness', detail: '', settled_by: 'R1-2' }],
      counts: { BLOCKER: 0, MAJOR: 0, MINOR: 0, NIT: 0, SETTLED: 1 },
    });
    kato.loop = { ...summary({ status: 'clean', phase: 'done' }), rounds: [decided, settledRepeat] };
    kato.artifacts['1/response'] = 'Rejected R1-2: Go reads extra.sub first.';
    render(<ReviewLoopPane session={session(summary({ status: 'clean', phase: 'done' }))} onClose={() => {}} />);

    // Round 2: the repeat is settled, not blocking, and says by what.
    fireEvent.click(await screen.findByText('Round 2'));
    await screen.findByText('Settled earlier — not sent again');
    expect(screen.queryByText(/^Blocking/)).not.toBeInTheDocument();
    expect(screen.getByText('Settled by the decision on R1-2.')).toBeInTheDocument();
    expect(screen.getByText('1 settled')).toBeInTheDocument();

    fireEvent.click(screen.getByText('Round 1'));
    const fixed = screen.getByText('divide multiplies').closest('li');
    expect(within(fixed).getByText('R1-1')).toBeInTheDocument();
    expect(fixed).toHaveTextContent('Invariant: divide(a, b) == a / b');
    expect(fixed.querySelector('.review-loop-decision.is-good')).toHaveTextContent('Fixedtest: tests/test_calc.py::test_divide');
    const roundOne = screen.getByText('Round 1').closest('.review-loop-round');
    const rejected = within(roundOne).getByText('zip extra parsing differs from Go').closest('li');
    expect(rejected.querySelector('.review-loop-decision.is-warn')).toHaveTextContent('RejectedGo reads extra.sub(fieldSize) first');
    const unanswered = screen.getByText('no limit on entries').closest('li');
    expect(unanswered.querySelector('.review-loop-decision.is-bad')).toHaveTextContent('Not answered');

    fireEvent.click(screen.getByText('The chat’s reply to the findings'));
    await screen.findByText(/Rejected R1-2: Go reads extra.sub first./);
    expect(kato.requests).toContain(`GET /api/sessions/UNA-1/review-loop/${LOOP_ID}/rounds/1/response`);
  });

  test('a new round appends below without moving or collapsing what is open', async () => {
    kato.loop = { ...summary(), rounds: [round(1), round(2)] };
    const { rerender, container } = render(
      <ReviewLoopPane session={session(summary())} onClose={() => {}} />,
    );
    fireEvent.click(await screen.findByText('Round 2'));     // the operator opens round 2
    await screen.findByText('bug in round 2');
    fireEvent.click(screen.getByText('Round 1'));            // and round 1
    const roundOne = container.querySelector('[data-round="1"]');

    kato.loop = { ...summary({ round: 3, phase: 'reviewing' }), rounds: [round(1), round(2), round(3)] };
    rerender(<ReviewLoopPane session={session(summary({ round: 3, phase: 'reviewing' }))} onClose={() => {}} />);
    await screen.findByText('Round 3');
    expect(screen.queryByText('bug in round 3')).not.toBeInTheDocument(); // the new one arrives closed

    const order = [...container.querySelectorAll('.review-loop-round')].map((li) => li.dataset.round);
    expect(order).toEqual(['1', '2', '3']);
    expect(container.querySelector('[data-round="1"]')).toBe(roundOne);  // same node, not re-mounted
    expect(screen.getByText('bug in round 1')).toBeInTheDocument();       // still open
    expect(screen.getByText('bug in round 2')).toBeInTheDocument();       // not collapsed by round 3
  });

  test('a round\'s report is fetched only when opened', async () => {
    kato.loop = { ...summary(), rounds: [round(1)] };
    kato.artifacts['1/review'] = '**MAJOR** api/app.py:7 — bug';
    render(<ReviewLoopPane session={session(summary())} onClose={() => {}} />);
    fireEvent.click(await screen.findByText('Round 1'));
    await screen.findByText('bug in round 1');
    const artifactUrl = `GET /api/sessions/UNA-1/review-loop/${LOOP_ID}/rounds/1/review`;
    expect(kato.requests).not.toContain(artifactUrl);
    fireEvent.click(screen.getByText('Reviewer’s full report'));
    // The report's own text, inside the opened report — not the "MAJOR" chip
    // the findings list already shows, which let a report stuck on
    // "Loading…" pass this test.
    const report = await screen.findByText('api/app.py:7 — bug', { exact: false });
    expect(report.closest('.review-loop-artifact-body')).not.toBeNull();
    expect(screen.queryByText('Loading…')).not.toBeInTheDocument();
    expect(kato.requests.filter((request) => request === artifactUrl)).toHaveLength(1);

    // Closed and opened again: shown from what was loaded, not fetched twice.
    fireEvent.click(screen.getByText('Reviewer’s full report'));
    fireEvent.click(screen.getByText('Reviewer’s full report'));
    expect(screen.getByText('api/app.py:7 — bug', { exact: false })).toBeInTheDocument();
    expect(kato.requests.filter((request) => request === artifactUrl)).toHaveLength(1);
  });

  test('a failed verdict still shows the reviewer’s saved report', async () => {
    const failed = summary({ status: 'failed', phase: 'done' });
    kato.loop = {
      ...failed,
      rounds: [round(1, {
        outcome: 'failed', reviewed_at: 0, findings: [], has_review_report: true,
      })],
    };
    kato.artifacts['1/review'] = 'Important — the change can leave a partial write.';
    render(<ReviewLoopPane session={session(failed)} onClose={() => {}} />);
    fireEvent.click(await screen.findByText('Round 1'));
    fireEvent.click(screen.getByRole('button', { name: 'Reviewer’s full report' }));
    expect(await screen.findByText('Important — the change can leave a partial write.')).toBeInTheDocument();
  });

  test('Stop stops a running loop; a finished one offers Run again', async () => {
    kato.loop = { ...summary(), rounds: [round(1)] };
    const { rerender } = render(<ReviewLoopPane session={session(summary())} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: /stop/i }));
    await waitFor(() => expect(kato.requests).toContain('POST /api/sessions/UNA-1/review-loop/stop'));

    const finished = summary({ status: 'clean', phase: 'done', reason: 'round 2 found no blocking issues' });
    kato.loop = { ...finished, rounds: [round(1), round(2, { outcome: 'clean' })] };
    rerender(<ReviewLoopPane session={session(finished)} onClose={() => {}} />);
    expect(screen.getByText(/finished clean after 2 rounds — round 2 found no blocking issues/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /run again/i }));
    await waitFor(() => expect(kato.requests).toContain('POST /api/sessions/UNA-1/review-loop'));
    expect(kato.startBodies).toEqual([{ ...DEFAULT_STAGES, max_rounds: 5 }]);
  });

  test('a loop cut off part-way offers Resume, which continues it — nothing is started', async () => {
    const failed = summary({
      status: 'failed', phase: 'done', round: 7, max_rounds: 10,
      reason: 'the review run failed: Claude CLI did not finish within 7200s',
      resume: 'run round 7’s review again',
    });
    kato.loop = { ...failed, rounds: [round(1)] };
    render(<ReviewLoopPane session={session(failed)} onClose={() => {}} />);
    const resume = screen.getByRole('button', { name: /resume/i });
    expect(resume).toHaveAttribute(
      'data-tooltip',
      'Continue this loop where it stopped: run round 7’s review again. '
        + 'It keeps its rounds, decisions, stages and model.',
    );
    // Run again is still there — a new loop from round 1 — and says so.
    expect(screen.getByRole('button', { name: /run again/i }))
      .toHaveAttribute('data-tooltip', 'Start a new loop from round 1 with the settings picked here.');

    let toasts = [];
    const unsubscribe = toastStore.subscribe((list) => { toasts = list; });
    fireEvent.click(resume);
    await waitFor(() => expect(kato.requests).toContain('POST /api/sessions/UNA-1/review-loop/resume'));
    expect(kato.startBodies).toEqual([]);
    await waitFor(() => expect(toasts.map((entry) => [entry.title, entry.message])).toContainEqual([
      'Review loop resumed', 'It picks up where it stopped: run round 7’s review again.',
    ]));
    unsubscribe();
  });

  test('a refused resume says why', async () => {
    const failed = summary({ status: 'failed', phase: 'done', resume: 'run round 2’s review again' });
    kato.loop = { ...failed, resume: '', rounds: [] };  // resumed elsewhere meanwhile
    render(<ReviewLoopPane session={session(failed)} onClose={() => {}} />);
    let toasts = [];
    const unsubscribe = toastStore.subscribe((list) => { toasts = list; });
    fireEvent.click(screen.getByRole('button', { name: /resume/i }));
    await waitFor(() => expect(toasts.map((entry) => [entry.title, entry.message])).toContainEqual([
      'Couldn’t resume the review loop', 'there is nothing to resume',
    ]));
    unsubscribe();
  });

  test('a loop with nothing left to resume, or still running, offers no Resume', () => {
    const clean = summary({ status: 'clean', phase: 'done', resume: '' });
    const { rerender } = render(<ReviewLoopPane session={session(clean)} onClose={() => {}} />);
    expect(screen.queryByRole('button', { name: /resume/i })).toBeNull();
    expect(screen.getByRole('button', { name: /run again/i })).not.toHaveAttribute('data-tooltip');
    rerender(<ReviewLoopPane session={session(summary({ resume: 'stale' }))} onClose={() => {}} />);
    expect(screen.queryByRole('button', { name: /resume/i })).toBeNull();
  });

  test('a task that never ran a loop explains it and offers Start', () => {
    render(<ReviewLoopPane session={session(null)} onClose={() => {}} />);
    expect(screen.getByText(/independent reviewer reads the whole change/)).toBeInTheDocument();
    expect(screen.getByText(/Pick how many rounds above, then Start/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /start/i })).toBeInTheDocument();
  });
});

// Where a loop is rides the 5-second session list, so a click used to change
// nothing on screen until kato answered AND the list was polled again (~3s).
// Wired as the app wires it — the list from useSessions feeding every surface.
describe('Start and Resume show at once — before kato answers or the list is polled again', () => {
  function LiveTask() {
    const { sessions } = useSessions();
    const live = sessions.find((entry) => entry.task_id === 'UNA-1');
    if (!live) { return null; }
    return (
      <>
        <ReviewLoopChip loop={live.review_loop || null} taskId="UNA-1" />
        <ReviewLoopButton session={live} />
        <ReviewLoopPane session={live} onClose={() => {}} />
      </>
    );
  }

  function holdKatosAnswer() {
    let release;
    kato.hold = new Promise((done) => { release = done; });
    return () => { kato.hold = null; release(); };
  }

  function newToasts() {
    let list = [];
    const unsubscribe = toastStore.subscribe((entries) => { list = entries; });
    const old = new Set(list.map((entry) => entry.id));
    return { titles: () => list.filter((entry) => !old.has(entry.id)).map((entry) => entry.title), unsubscribe };
  }

  test('Run again: starting the moment it is clicked, then kato\'s loop', async () => {
    const clean = summary({ status: 'clean', phase: 'done', round: 2 });
    kato.listed = clean;
    kato.loop = { ...clean, rounds: [round(1), round(2)] };
    const release = holdKatosAnswer();
    render(<LiveTask />);
    fireEvent.click(await screen.findByRole('button', { name: /run again/i }));

    // kato has not answered, the list has not been polled again:
    expect(screen.getByText('Starting the loop').closest('li')).toHaveClass('is-current');
    expect(screen.getByText(/^1\/5 · starting/)).toBeInTheDocument(); // the header chip
    expect(screen.getByRole('button', { name: /stop/i })).toBeDisabled(); // nothing to stop yet
    expect(screen.queryByRole('button', { name: /run again/i })).toBeNull();
    expect(screen.queryByText('Stages')).toBeNull();
    // The last loop's rounds do not sit under the new one.
    await waitFor(() => expect(kato.requests.filter((r) => r === 'GET /api/sessions/UNA-1/review-loop').length).toBe(2));
    expect(screen.queryByText('Round 2')).toBeNull();

    release();
    expect(await screen.findByText('Reviewing the whole change')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /stop/i })).toBeEnabled();
    expect(kato.startBodies).toEqual([{ ...DEFAULT_STAGES, max_rounds: 5 }]);
  });

  test('Resume: picking up the moment it is clicked', async () => {
    const stopped = summary({ status: 'stopped', phase: 'done', resume: 'run round 2’s review again' });
    kato.listed = stopped;
    kato.loop = { ...stopped, rounds: [round(1)] };
    const release = holdKatosAnswer();
    render(<LiveTask />);
    fireEvent.click(await screen.findByRole('button', { name: /resume/i }));
    expect(screen.getByText('Picking up where it stopped').closest('li')).toHaveClass('is-current');
    expect(screen.queryByRole('button', { name: /resume/i })).toBeNull();
    release();
    expect(await screen.findByText('Fixing in the main chat')).toBeInTheDocument();
  });

  test('a refused Resume goes back to the loop as it was, and never says it finished', async () => {
    const failed = summary({ status: 'failed', phase: 'done', resume: 'run round 2’s review again' });
    kato.listed = failed;
    kato.loop = { ...failed, resume: '', rounds: [] }; // resumed elsewhere meanwhile: 409
    const release = holdKatosAnswer();
    const toasts = newToasts();
    render(<LiveTask />);
    fireEvent.click(await screen.findByRole('button', { name: /resume/i }));
    expect(screen.getByText('Picking up where it stopped')).toBeInTheDocument();

    release();
    await waitFor(() => expect(toasts.titles()).toContain('Couldn’t resume the review loop'));
    expect(screen.getByRole('button', { name: /resume/i })).toBeInTheDocument();
    expect(screen.queryByText('Picking up where it stopped')).toBeNull();
    expect(toasts.titles()).not.toContain('Review loop finished');
    toasts.unsubscribe();
  });

  test('a refused Start goes back to the last loop', async () => {
    const clean = summary({ status: 'clean', phase: 'done', round: 2 });
    kato.listed = clean;
    kato.loop = { ...clean, rounds: [] };
    vi.stubGlobal('fetch', ((answer) => async (url, init = {}) => (
      url.endsWith('/review-loop') && (init.method || '').toUpperCase() === 'POST'
        ? { ok: false, status: 409, statusText: '', json: async () => ({ error: 'a review loop is already running' }) }
        : answer(url, init)
    ))(globalThis.fetch));
    const toasts = newToasts();
    render(<LiveTask />);
    fireEvent.click(await screen.findByRole('button', { name: /run again/i }));
    await waitFor(() => expect(toasts.titles()).toContain('Couldn’t start the review loop'));
    expect(screen.getByRole('button', { name: /run again/i })).toBeInTheDocument();
    expect(screen.queryByText('Starting the loop')).toBeNull();
    toasts.unsubscribe();
  });
});

describe('the stages — picked with the round limit, before a loop starts', () => {
  test('the self-check is off by default, the rest on; a tick goes into the start request', async () => {
    render(<ReviewLoopPane session={session(null)} onClose={() => {}} />);
    const boxes = screen.getAllByRole('checkbox');
    expect(boxes.map((box) => box.closest('label').textContent)).toEqual([
      'Self-check in the main chat first',
      'Tests must pass before every review',
      'Clean-room check after the fixes',
      'One more sweep after any clean review',
    ]);
    expect(boxes.map((box) => box.checked)).toEqual([false, true, true, true]);

    fireEvent.click(screen.getByRole('checkbox', { name: 'Self-check in the main chat first' }));
    expect(readReviewLoopStages().self_check).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: /start/i }));
    await waitFor(() => expect(kato.startBodies).toEqual([
      { ...DEFAULT_STAGES, self_check: true, max_rounds: 5 },
    ]));
    expect(window.localStorage.getItem(STAGES_KEY)).toContain('"self_check":true');
  });

  test('a running loop shows no stage boxes — they were fixed when it started', () => {
    kato.loop = { ...summary(), rounds: [] };
    render(<ReviewLoopPane session={session(summary())} onClose={() => {}} />);
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  });

  test('a stage missing from storage (added later) takes its own default', () => {
    window.localStorage.setItem(STAGES_KEY, '{"verify_tests":false,"extra_sweep":"yes"}');
    _resetReviewLoopStages();
    expect(readReviewLoopStages()).toEqual({ ...DEFAULT_STAGES, verify_tests: false });
  });

  test('a v1 record (it stored the self-check as on for everyone) is not read', () => {
    window.localStorage.setItem('kato.reviewLoopStages.v1', '{"self_check":true}');
    _resetReviewLoopStages();
    expect(readReviewLoopStages().self_check).toBe(false);
  });
});

describe('the view shows the stages that ran', () => {
  function showRounds(rounds) {
    const finished = summary({ status: 'clean', phase: 'done' });
    kato.loop = { ...finished, rounds };
    render(<ReviewLoopPane session={session(finished)} onClose={() => {}} />);
  }

  async function openRound(name) {
    const row = (await screen.findByText(name)).closest('.review-loop-round');
    if (!row.querySelector('.review-loop-artifacts')) { fireEvent.click(screen.getByText(name)); }
    return screen.getByText(name).closest('.review-loop-round');
  }

  test('a re-check is tagged, and offers what it read beside the whole change', async () => {
    showRounds([round(1), round(2, {
      outcome: 'clean', sent_at: 0, findings: [], rechecked_files: 3, diff_files: 12, diff_repos: 2,
    })]);
    const row = await openRound('Round 2');
    expect(within(row).getByText('Re-check of 3 changed files')).toBeInTheDocument();
    expect(within(row).getByText('What the reviewer re-checked (3 file(s))')).toBeInTheDocument();
    expect(within(row).getByText('The whole change (12 file(s) in 2 repo(s))')).toBeInTheDocument();
  });

  test('a full review offers only the diff it read', async () => {
    showRounds([round(1, { diff_files: 12, diff_repos: 2 })]);
    const row = await openRound('Round 1');
    expect(within(row).getByText('Diff the reviewer saw (12 file(s) in 2 repo(s))')).toBeInTheDocument();
    expect(within(row).queryByText(/re-checked/)).toBeNull();
  });

  test('what the task has nothing to do with is listed apart, and never as blocking', async () => {
    showRounds([round(1, {
      outcome: 'clean', sent_at: 0,
      findings: [{
        id: 'R1-1', severity: 'MAJOR', title: 'Dates read back a day early', file: 'helpers.js',
        repository: 'admin', line: 129, symbol: 'parse', category: 'correctness', detail: '',
        relevance: 'unrelated',
      }],
      counts: { BLOCKER: 0, MAJOR: 0, MINOR: 0, NIT: 0, SETTLED: 0, OFF_TASK: 1 },
    })]);
    const row = await openRound('Round 1');
    expect(within(row).getByText('1 off-task')).toBeInTheDocument();
    expect(within(row).getByText('Not part of this task — not sent')).toBeInTheDocument();
    expect(within(row).getByText('Dates read back a day early')).toBeInTheDocument();
    expect(within(row).queryByText('Not blocking — reported only')).toBeNull();
  });

  test('a clean-room sweep is tagged, and a round shows its test result', async () => {
    const tested = round(1, {
      outcome: 'tests_failed', findings: [], counts: { BLOCKER: 0, MAJOR: 0, MINOR: 0, NIT: 0 },
      test_runs: [{ passed: false, command: 'pytest', summary: '1 failed', failures: ['test_divide: ZeroDivisionError'] }],
      tests_fixes: 1,
    });
    const sweep = round(2, {
      outcome: 'clean', sweep: true, blind: true, sent_at: 0, findings: [],
      counts: { BLOCKER: 0, MAJOR: 0, MINOR: 0, NIT: 0 },
    });
    const finished = summary({ status: 'clean', phase: 'done' });
    kato.loop = { ...finished, rounds: [tested, sweep] };
    render(<ReviewLoopPane session={session(finished)} onClose={() => {}} />);
    const sweepRow = (await screen.findByText('Round 2')).closest('.review-loop-round');
    expect(within(sweepRow).getByText('Clean-room')).toBeInTheDocument();

    fireEvent.click(screen.getByText('Round 1'));
    const roundOne = screen.getByText('Round 1').closest('.review-loop-round');
    expect(within(roundOne).getByText('Tests failed — 1 failing')).toBeInTheDocument();
    expect(within(roundOne).getByText('test_divide: ZeroDivisionError')).toBeInTheDocument();
    expect(roundOne.querySelector('.review-loop-tests.is-bad')).not.toBeNull();
    expect(within(roundOne).getByText('tests failed — sent back')).toBeInTheDocument();
    // Failing tests sent back carry no per-finding reply, but do have a test report.
    expect(within(roundOne).queryByText('The chat’s reply to the findings')).not.toBeInTheDocument();
    expect(within(roundOne).getByText('The chat’s test report')).toBeInTheDocument();
  });

  test('a round whose failing tests were fixed in it lists every run, in order', async () => {
    const fixed = round(1, {
      outcome: 'tests_fixed', findings: [], counts: { BLOCKER: 0, MAJOR: 0, MINOR: 0, NIT: 0 },
      fixed_at: NOW - 200, tests_fixes: 2,
      test_runs: [
        { passed: false, failures: ['test_divide: ZeroDivisionError'] },
        { passed: false, failures: ['test_divide: still failing'] },
        { passed: true, summary: '41 passed', command: 'pytest' },
      ],
    });
    const finished = summary({ status: 'clean', phase: 'done' });
    kato.loop = { ...finished, rounds: [fixed] };
    render(<ReviewLoopPane session={session(finished)} onClose={() => {}} />);
    fireEvent.click(await screen.findByText('Round 1'));
    const roundOne = screen.getByText('Round 1').closest('.review-loop-round');
    const runs = [...roundOne.querySelectorAll('.review-loop-tests-summary')].map((node) => node.textContent);
    expect(runs).toEqual([
      'Run 1: Tests failed — 1 failing',
      'Run 2: Tests failed — 1 failing',
      'Run 3: Tests passed — 41 passed (pytest)',
    ]);
    expect(within(roundOne).getByText('tests fixed — the fix is reviewed next')).toBeInTheDocument();
    expect(within(roundOne).getByText('The chat’s latest test report')).toBeInTheDocument();
    // A tests fix has no per-finding answers to show, whatever its fixed_at.
    expect(within(roundOne).queryByText('The chat’s reply to the findings')).not.toBeInTheDocument();
  });

  test('the main chat\'s self-check turns are listed above the rounds', async () => {
    const running = summary({ phase: 'self_check', round: 0, self_check_turn: 2 });
    kato.loop = {
      ...running, rounds: [],
      self_checks: [
        { number: 1, started_at: NOW - 100, finished_at: NOW - 60, clean: false, fixed: 2, summary: 'fixed the empty-list case' },
        { number: 2, started_at: NOW - 50, finished_at: 0, clean: null, fixed: 0, summary: '' },
      ],
    };
    const { container } = render(<ReviewLoopPane session={session(running)} onClose={() => {}} />);
    // Each turn is a collapsed row, like a round: what it fixed, how long, outcome.
    const first = (await screen.findByText('Self-check 1')).closest('.review-loop-round');
    expect(first).toHaveClass('is-self-check', 'is-unclean');
    expect(within(first).getByText('fixed 2')).toBeInTheDocument();
    expect(within(first).getByText('40s')).toBeInTheDocument();
    expect(within(first).getByText('not clean yet')).toBeInTheDocument();
    expect(within(first).getByRole('button')).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('fixed the empty-list case')).not.toBeInTheDocument();
    const second = screen.getByText('Self-check 2').closest('.review-loop-round');
    expect(within(second).getByText('checking…')).toBeInTheDocument();
    expect(within(second).getByText('in progress')).toBeInTheDocument();
    // Opened, it shows what the chat said, and — finished turns only — its reply.
    fireEvent.click(screen.getByText('Self-check 1'));
    expect(within(first).getByText('fixed the empty-list case')).toBeInTheDocument();
    expect(within(first).getByText('The chat’s self-check reply')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Self-check 2'));
    expect(screen.getAllByText('The chat’s self-check reply')).toHaveLength(1);
    fireEvent.click(screen.getByText('Self-check 1'));
    expect(screen.queryByText('fixed the empty-list case')).not.toBeInTheDocument();
    expect(container.querySelectorAll('[data-self-check]')).toHaveLength(2);
    // The tracker says where it is.
    expect(screen.getByText('Self-check in the main chat (turn 2)')).toBeInTheDocument();
  });
});

describe('the round limit — picked before a loop starts', () => {
  const picker = () => screen.getByRole('combobox', { name: 'Review loop rounds' });

  test('it offers 1 to 30 rounds and starts at 5', () => {
    render(<ReviewLoopPane session={session(null)} onClose={() => {}} />);
    const options = within(picker()).getAllByRole('option').map((option) => option.textContent);
    const many = Array.from({ length: 29 }, (_unused, index) => `${index + 2} rounds`);
    expect(options).toEqual(['1 round', ...many]);
    expect(picker()).toHaveValue('5');
  });

  test('the picked number is what runs, and the next loop remembers it', async () => {
    const { unmount } = render(<ReviewLoopPane session={session(null)} onClose={() => {}} />);
    fireEvent.change(picker(), { target: { value: '3' } });
    fireEvent.click(screen.getByRole('button', { name: /start/i }));
    await waitFor(() => expect(kato.startBodies).toEqual([{ ...DEFAULT_STAGES, max_rounds: 3 }]));
    expect(window.localStorage.getItem(ROUNDS_KEY)).toBe('{"rounds":3}');
    unmount();

    // A fresh page load reads it back from storage.
    _resetReviewLoopRounds();
    const finished = summary({ status: 'clean', phase: 'done', max_rounds: 3 });
    kato.loop = { ...finished, rounds: [] };
    render(<ReviewLoopPane session={session(finished)} onClose={() => {}} />);
    expect(picker()).toHaveValue('3');
    fireEvent.click(screen.getByRole('button', { name: /run again/i }));
    await waitFor(() => expect(kato.startBodies).toEqual([
      { ...DEFAULT_STAGES, max_rounds: 3 }, { ...DEFAULT_STAGES, max_rounds: 3 },
    ]));
  });

  test('a running loop has no picker — its limit was set when it started', () => {
    kato.loop = { ...summary(), rounds: [] };
    render(<ReviewLoopPane session={session(summary())} onClose={() => {}} />);
    expect(screen.queryByRole('combobox', { name: 'Review loop rounds' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /stop/i })).toBeInTheDocument();
  });

  test('a stored value out of range or not a number never reaches the server', () => {
    for (const [stored, expected] of [['{"rounds":0}', 1], ['{"rounds":99}', 30],
      ['{"rounds":2.5}', 5], ['{"rounds":"7"}', 7], ['not json', 5], ['{"rounds":null}', 5]]) {
      window.localStorage.setItem(ROUNDS_KEY, stored);
      _resetReviewLoopRounds();
      expect(readReviewLoopRounds()).toBe(expected);
    }
  });
});

describe('ReviewLoopButton / chip / tab badge — the indicators', () => {
  test('no loop yet: the button opens the view and starts nothing', () => {
    // The rounds are picked in the view first; nothing runs from the header.
    const requests = openRequests();
    render(<ReviewLoopButton session={session(null)} />);
    const button = screen.getByRole('button', { name: 'Review loop' });
    expect(button).toHaveAttribute('data-tooltip', expect.stringMatching(/pick how many rounds and start/));
    fireEvent.click(button);
    expect(requests.seen().map((r) => r.taskId)).toEqual(['UNA-1']);
    expect(kato.requests).toEqual([]);
    requests.unsubscribe();
  });

  test('every mark of the loop is the loop glyph', () => {
    const { container } = render(
      <>
        <ReviewLoopButton session={session(summary())} />
        <ReviewLoopChip loop={summary()} taskId="UNA-1" />
        <ReviewLoopTabBadge loop={summary()} />
      </>,
    );
    for (const selector of ['.review-loop-button', '.review-loop-chip', '.tab-review-loop-badge']) {
      expect(container.querySelector(`${selector} [data-icon="loop"]`)).not.toBeNull();
    }
  });

  test('a loop exists: the button opens the view and starts nothing', () => {
    const requests = openRequests();
    const { container } = render(<ReviewLoopButton session={session(summary())} />);
    expect(container.querySelector('.review-loop-dot.is-running')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Review loop' }));
    expect(requests.seen().map((r) => r.taskId)).toEqual(['UNA-1']);
    expect(kato.requests).toEqual([]);
    requests.unsubscribe();
  });

  test('the button remembers how the last loop ended, once it has been seen too', () => {
    const clean = summary({ status: 'clean', phase: 'done' });
    const { container, rerender } = render(<ReviewLoopButton session={session(clean)} />);
    const button = () => screen.getByRole('button', { name: 'Review loop' });
    expect(button()).toHaveAttribute('data-review-loop', 'good');
    expect(container.querySelector('.review-loop-dot.is-good')).toBeInTheDocument();   // not seen yet
    markReviewLoopSeen(LOOP_ID);
    rerender(<ReviewLoopButton session={session({ ...clean })} />);
    expect(container.querySelector('.review-loop-dot')).toBeNull();                    // the dot goes…
    expect(button()).toHaveAttribute('data-review-loop', 'good');                      // …the outcome stays
    expect(button()).toHaveAttribute('data-tooltip', expect.stringMatching(/finished clean/));
  });

  test('the placeholder button is inert', () => {
    render(<ReviewLoopButton disabled />);
    expect(screen.getByRole('button', { name: 'Review loop' })).toBeDisabled();
  });

  test('the chip shows where a running loop is', () => {
    render(<ReviewLoopChip loop={summary()} taskId="UNA-1" />);
    expect(screen.getByText(/^2\/5 · fixing · \d+s$/)).toBeInTheDocument();
  });

  test('a finished loop\'s outcome stays on the chip, seen or not', () => {
    // It used to go once the view was opened: one task showed "clean", the
    // next nothing. Not-looked-at-yet is the button's dot, not the chip.
    const finished = summary({ status: 'clean', phase: 'done', finished_at: NOW - 120 });
    const { rerender, container } = render(<ReviewLoopChip loop={finished} taskId="UNA-1" />);
    expect(screen.getByText('clean')).toBeInTheDocument();
    markReviewLoopSeen(LOOP_ID);
    rerender(<ReviewLoopChip loop={{ ...finished }} taskId="UNA-1" />);
    expect(container.querySelector('.review-loop-chip.is-good')).toBeInTheDocument();
    expect(screen.getByText('clean')).toBeInTheDocument();
  });

  test('hovering the chip shows the last run in the hover card, and opening it closes the card', async () => {
    const requests = openRequests();
    const finished = summary({
      status: 'clean', phase: 'done', round: 2, max_rounds: 5, started_at: NOW - 900, finished_at: NOW - 300,
      counts: { BLOCKER: 0, MAJOR: 0, MINOR: 1, NIT: 2 }, model: '', verify_tests: true, extra_sweep: true,
    });
    render(<ReviewLoopChip loop={finished} taskId="UNA-1" />);
    const chip = screen.getByRole('button', { name: /^Review loop: clean/ });
    expect(chip).not.toHaveAttribute('data-tooltip');   // the card, not a second tooltip over it
    render(<TooltipLayer />);
    fireEvent.mouseEnter(chip);
    const card = await waitFor(() => {
      const found = document.querySelector('.tab-tooltip');
      expect(found).not.toBeNull();
      return found;
    });
    const row = (label) => [...card.querySelectorAll('.tab-tooltip-row')]
      .find((item) => item.querySelector('dt').textContent === label)?.querySelector('dd').textContent;
    expect(card.querySelector('.tab-tooltip-id').textContent).toBe('Review loop — clean');
    expect(card.querySelector('.tab-tooltip-dot')).toHaveClass('status-done');
    expect(card.textContent).toContain('The review loop finished clean after 2 rounds');
    expect(row('Rounds')).toBe('2 of 5');
    expect(row('Last review')).toBe('1 minor · 2 nit');
    expect(row('Ended')).toBe('5m ago');
    expect(row('Took')).toBe('10m 0s');
    expect(row('Checks')).toBe('tests before each review · extra sweep');
    // '' = the reviewer's default, named as itself once the models are read.
    await waitFor(() => expect(row('Reviewed by')).toBe('Opus 5.5 (1M context)'));
    fireEvent.click(chip);
    expect(document.querySelector('.tab-tooltip')).toBeNull();
    expect(requests.seen().map((r) => r.taskId)).toEqual(['UNA-1']);
    fireEvent.mouseLeave(chip);
    requests.unsubscribe();
  });

  test('the tab badge says done or not: running, then the outcome, even once seen', () => {
    const { container, rerender } = render(<ReviewLoopTabBadge loop={summary()} />);
    expect(container.querySelector('.tab-review-loop-badge.is-running')).toBeInTheDocument();
    const finished = summary({ status: 'clean', phase: 'done' });
    markReviewLoopSeen(LOOP_ID);
    rerender(<ReviewLoopTabBadge loop={finished} />);
    expect(screen.getByRole('img', { name: 'Review loop: clean' })).toHaveClass('is-good');
    expect(screen.getByRole('img', { name: 'Review loop: clean' }))
      .toHaveAttribute('data-tooltip', expect.stringMatching(/^Review loop — The review loop finished clean/));
    rerender(<ReviewLoopTabBadge loop={null} />);
    expect(container.querySelector('.tab-review-loop-badge')).not.toBeInTheDocument();
  });
});

describe('the transcript — kato\'s message is labelled as kato\'s', () => {
  test('the plan queue\'s split request is kato\'s too, in its own colour, and opens the split', async () => {
    const { planQueueView } = await import('../planQueue/planQueueViewStore.js');
    const seen = [];
    const unsubscribe = planQueueView.subscribe((request) => seen.push([request.taskId, request.label]));
    const { container } = render(
      <EventLog entries={[{ source: 'history', raw: { type: 'user', uuid: 'u9', message: {
        content: 'WORKSPACE SCOPE …\n\nKato plan queue · split the plan\n\nRead tasks/00.md …',
      } } }]} />,
    );
    expect(screen.getByText('Kato · plan split')).toBeInTheDocument();
    expect(screen.queryByText('You asked')).not.toBeInTheDocument();
    expect(container.querySelector('.chat-sticky-prompt')).toHaveClass('is-plan-split');
    act(() => { fireEvent.click(screen.getByRole('button', { name: 'Open the split plan' })); });
    unsubscribe();
    expect(seen.at(-1)).toEqual(['', 'Split plan']);
  });

  test('a plan sub-task\'s question put to this chat is kato\'s, naming the sub-task', () => {
    const { container } = render(
      <EventLog entries={[{ source: 'history', raw: { type: 'user', uuid: 'u8', message: {
        content: 'Kato plan queue · question from UNA-3274\n\nUNA-3274, one of the tasks …',
      } } }]} />,
    );
    expect(screen.getByText('Kato · question from UNA-3274')).toBeInTheDocument();
    expect(screen.queryByText('You asked')).not.toBeInTheDocument();
    expect(container.querySelector('.chat-sticky-prompt')).toHaveClass('is-plan-split');
    // Not the split request: nothing to open.
    expect(screen.queryByRole('button', { name: 'Open the split plan' })).toBeNull();
  });

  function renderChat(text) {
    return render(
      <EventLog entries={[{ source: 'history', raw: { type: 'user', uuid: 'u1', message: { content: text } } }]} />,
    );
  }

  test('the findings message is not "You asked", and opens the loop', () => {
    const requests = openRequests();
    renderChat('WORKSPACE SCOPE …\n\nKato review loop — round 2 of 5\n\n1. [MAJOR] api/app.py:7 — bug');
    expect(screen.getByText('Kato · review loop round 2/5')).toBeInTheDocument();
    expect(screen.queryByText('You asked')).not.toBeInTheDocument();
    const open = screen.getByRole('button', { name: 'Open the review loop' });
    expect(open.querySelector('[data-icon="loop"]')).not.toBeNull();
    act(() => { fireEvent.click(open); });
    expect(requests.seen().map((r) => r.taskId)).toEqual(['']);
    requests.unsubscribe();
  });

  test('an operator\'s own prompt is still "You asked"', () => {
    renderChat('please fix the login');
    expect(screen.getByText('You asked')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Open the review loop' })).not.toBeInTheDocument();
  });
});

describe('open review-loop tabs survive a reload', () => {
  test('the set and the active tab round-trip through storage', () => {
    window.localStorage.removeItem('kato.reviewLoopTabs.v1');
    expect(readReviewLoopTabs()).toEqual({ tabs: [], active: '' });

    writeReviewLoopTabs(['UNA-1', 'UNA-2', 'UNA-1'], 'UNA-2');
    expect(readReviewLoopTabs()).toEqual({ tabs: ['UNA-1', 'UNA-2'], active: 'UNA-2' });

    // An active id no longer in the set falls back to the first tab.
    writeReviewLoopTabs(['UNA-3'], 'GONE');
    expect(readReviewLoopTabs()).toEqual({ tabs: ['UNA-3'], active: 'UNA-3' });

    window.localStorage.setItem('kato.reviewLoopTabs.v1', 'not json');
    expect(readReviewLoopTabs()).toEqual({ tabs: [], active: '' });
  });
});

describe('the reviewer\'s model — picked before a loop starts', () => {
  const picker = () => screen.getByRole('combobox', { name: 'Review loop model' });
  const optionNames = () => within(picker()).getAllByRole('option').map((option) => option.textContent);

  test('it names kato\'s default model and starts on it without sending one', async () => {
    render(<ReviewLoopPane session={session(null)} onClose={() => {}} />);
    await waitFor(() => expect(optionNames()).toEqual([
      'Opus 5.5 (1M context) — kato\'s default', 'Opus 5.5', 'Sonnet 5.5',
    ]));
    expect(picker()).toHaveValue('claude-opus-5-5[1m]');
    fireEvent.click(screen.getByRole('button', { name: /start/i }));
    await waitFor(() => expect(kato.startBodies).toEqual([{ ...DEFAULT_STAGES, max_rounds: 5 }]));
  });

  test('a picked model is what runs, and the next loop remembers it', async () => {
    const { unmount } = render(<ReviewLoopPane session={session(null)} onClose={() => {}} />);
    await waitFor(() => expect(optionNames()).toHaveLength(3));
    fireEvent.change(picker(), { target: { value: 'sonnet' } });
    expect(readReviewLoopModel()).toBe('sonnet');
    fireEvent.click(screen.getByRole('button', { name: /start/i }));
    await waitFor(() => expect(kato.startBodies).toEqual([
      { ...DEFAULT_STAGES, max_rounds: 5, model: 'sonnet' },
    ]));
    unmount();
    render(<ReviewLoopPane session={session(null)} onClose={() => {}} />);
    await waitFor(() => expect(picker()).toHaveValue('sonnet'));
  });

  test('picking the default entry stores no pick, so it follows kato\'s setting', async () => {
    writeReviewLoopModel('sonnet');
    render(<ReviewLoopPane session={session(null)} onClose={() => {}} />);
    await waitFor(() => expect(optionNames()).toHaveLength(3));
    fireEvent.change(picker(), { target: { value: 'claude-opus-5-5[1m]' } });
    expect(readReviewLoopModel()).toBe('');
  });

  test('a remembered model no longer offered is dropped, never sent unseen', async () => {
    writeReviewLoopModel('retired-model');
    render(<ReviewLoopPane session={session(null)} onClose={() => {}} />);
    await waitFor(() => expect(readReviewLoopModel()).toBe(''));
    expect(picker()).toHaveValue('claude-opus-5-5[1m]');
  });

  test('a running loop names the model reviewing it', async () => {
    const running = summary({ model: 'sonnet' });
    kato.loop = { ...running, rounds: [] };
    const { rerender } = render(<ReviewLoopPane session={session(running)} onClose={() => {}} />);
    expect(await screen.findByText('Reviewed by Sonnet 5.5')).toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: 'Review loop model' })).not.toBeInTheDocument();
    const onDefault = summary({ model: '' });
    rerender(<ReviewLoopPane session={session(onDefault)} onClose={() => {}} />);
    expect(await screen.findByText('Reviewed by Opus 5.5 (1M context)')).toBeInTheDocument();
  });
});

describe('open and closed rounds are remembered — for the latest loop only', () => {
  const header = (container, number) => container.querySelector(`[data-round="${number}"] .review-loop-round-header`);
  const turnHeader = (container, number) => container.querySelector(`[data-self-check="${number}"] .review-loop-round-header`);

  test('what the operator opened and closed survives closing the view', async () => {
    const finished = summary({ status: 'clean', phase: 'done' });
    kato.loop = { ...finished, rounds: [round(1), round(2, { outcome: 'clean' })] };
    const first = render(<ReviewLoopPane session={session(finished)} onClose={() => {}} />);
    await screen.findByText('Round 2');
    // Nothing opened itself; the operator opens round 2, closes it again,
    // and opens round 1.
    expect(header(first.container, 2)).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(header(first.container, 2));
    fireEvent.click(header(first.container, 2));
    fireEvent.click(header(first.container, 1));
    first.unmount();

    const again = render(<ReviewLoopPane session={session(finished)} onClose={() => {}} />);
    await screen.findByText('Round 2');
    expect(header(again.container, 2)).toHaveAttribute('aria-expanded', 'false');
    expect(header(again.container, 1)).toHaveAttribute('aria-expanded', 'true');
  });

  test('an opened self-check turn is remembered too', async () => {
    const finished = summary({ status: 'clean', phase: 'done' });
    kato.loop = {
      ...finished, rounds: [],
      self_checks: [{ number: 1, started_at: NOW - 60, finished_at: NOW - 30, clean: true, fixed: 0, summary: 'all good' }],
    };
    const first = render(<ReviewLoopPane session={session(finished)} onClose={() => {}} />);
    await screen.findByText('Self-check 1');
    fireEvent.click(turnHeader(first.container, 1));
    first.unmount();
    const again = render(<ReviewLoopPane session={session(finished)} onClose={() => {}} />);
    await screen.findByText('Self-check 1');
    expect(turnHeader(again.container, 1)).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('all good')).toBeInTheDocument();
  });

  test('another loop never inherits them, and Run again forgets the last loop', async () => {
    const finished = summary({ status: 'clean', phase: 'done' });
    kato.loop = { ...finished, rounds: [round(1), round(2, { outcome: 'clean' })] };
    const first = render(<ReviewLoopPane session={session(finished)} onClose={() => {}} />);
    await screen.findByText('Round 2');
    fireEvent.click(header(first.container, 1));  // open round 1 of this loop
    expect(window.localStorage.getItem('kato.reviewLoopExpanded.v1')).toContain(LOOP_ID);

    fireEvent.click(screen.getByRole('button', { name: /run again/i }));
    await waitFor(() => expect(kato.requests).toContain('POST /api/sessions/UNA-1/review-loop'));
    await waitFor(() => expect(window.localStorage.getItem('kato.reviewLoopExpanded.v1')).not.toContain(LOOP_ID));
    first.unmount();

    // The next loop has rounds with the same numbers: round 1 starts closed.
    const next = { ...summary({ status: 'clean', phase: 'done' }), loop_id: 'c'.repeat(32) };
    kato.loop = { ...next, rounds: [round(1), round(2, { outcome: 'clean' })] };
    const again = render(<ReviewLoopPane session={session(next)} onClose={() => {}} />);
    await screen.findByText('Round 2');
    expect(header(again.container, 1)).toHaveAttribute('aria-expanded', 'false');
  });
});

