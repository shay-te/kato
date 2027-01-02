// Tests for SessionHeader. Mocks the api module + the two hooks
// (usePushApproval, useTaskPublish) so we test only the header's
// own logic: status-dot rendering, button enablement, action
// dispatch, modal opening.

import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act, within } from '@testing-library/react';

vi.mock('../api.js', () => ({
  fetchTicketStateChoices: vi.fn().mockResolvedValue({
    choices: ['Open', 'In Progress', 'To Verify', 'Done'],
    targets: { Open: 'open', 'In Progress': 'in progress', 'To Verify': 'in review', Done: 'done' },
  }),
  changeTicketState: vi.fn(),
  // The header's Hand over asks once per task; hidden here.
  fetchHandoverAvailability: vi.fn().mockResolvedValue({ available: false, reason: '' }),
  fetchHandoverUsers: vi.fn().mockResolvedValue({ ok: true, body: { users: [] } }),
  // The header now shows a status chip per agent, polled from here.
  fetchTaskAgentStatus: vi.fn().mockResolvedValue({ backends: [] }),
  finishTask: vi.fn().mockResolvedValue({ ok: true, body: { finished: true } }),
  postSession: vi.fn().mockResolvedValue({ ok: true }),
  triggerScan: vi.fn().mockResolvedValue({ ok: true, body: {} }),
  stopTaskSourceUpdate: vi.fn().mockResolvedValue({ ok: true, body: { stopping: true } }),
  updateTaskSource: vi.fn().mockResolvedValue({
    ok: true,
    body: { updated_repositories: [], failed_repositories: [], warnings: [] },
  }),
}));

vi.mock('../hooks/usePushApproval.js', () => ({
  usePushApproval: vi.fn(),
}));
vi.mock('../hooks/useTaskPublish.js', () => ({
  useTaskPublish: vi.fn(),
}));
vi.mock('../stores/toastStore.js', () => {
  const show = vi.fn();
  return {
    toast: {
      show,
      errorFromResult: (result, { title, fallback = '', durationMs = 8000 } = {}) =>
        show({
          kind: 'error',
          title,
          message: String(
            (result && result.body && result.body.error)
            || (result && result.error) || fallback,
          ),
          durationMs,
        }),
    },
    // Mirror the real toastResult dispatch so the Pull / Finish /
    // Update-source toasts still land on the mocked show().
    toastResult: (
      { kind = 'info', title, message } = {},
      { errorMs = 12000, defaultMs = 7000 } = {},
    ) => show({
      kind, title, message, durationMs: kind === 'error' ? errorMs : defaultMs,
    }),
  };
});

import {
  changeTicketState, fetchTicketStateChoices,
  postSession, triggerScan, fetchTaskAgentStatus, fetchHandoverAvailability,
  updateTaskSource, stopTaskSourceUpdate,
} from '../api.js';
import { usePushApproval } from '../hooks/usePushApproval.js';
import { useTaskPublish } from '../hooks/useTaskPublish.js';
import { toast } from '../stores/toastStore.js';
import { formatGitActionTime, recordGitActionNow } from '../utils/lastGitAction.js';
import { promptStore } from '../stores/promptStore.js';
import SessionHeader, { SessionHeaderPlaceholder } from './SessionHeader.jsx';
import TooltipLayer from './TooltipLayer.jsx';
import { SESSION_LIFECYCLE } from '../hooks/useSessionStream.js';
import { AGENT_SESSION_ID } from '../constants/sessionFields.js';
import { TAB_STATUS } from '../constants/tabStatus.js';


function _session(overrides = {}) {
  return {
    task_id: 'PROJ-1',
    task_summary: 'Fix the login bug',
    status: TAB_STATUS.ACTIVE,
    live: true,
    working: false,
    // The status pill is named from this — a session always has one.
    agent_backend: 'claude',
    [AGENT_SESSION_ID]: 'sess-1',
    ...overrides,
  };
}

function _defaultPushApproval(overrides = {}) {
  return {
    awaiting: false,
    busy: false,
    approve: vi.fn().mockResolvedValue({ ok: true }),
    ...overrides,
  };
}

function _defaultTaskPublish(overrides = {}) {
  return {
    hasWorkspace: true,
    hasChangesToPush: false,
    hasPullRequest: false,
    pullRequestUrls: [],
    pullRequestRepositories: [],
    publishStateReady: true,
    publishStateError: false,
    pushBusy: false,
    pullBusy: false,
    prBusy: false,
    push: vi.fn(),
    pull: vi.fn().mockResolvedValue({ ok: true }),
    createPullRequest: vi.fn(),
    refresh: vi.fn(),
    ...overrides,
  };
}


beforeEach(() => {
  usePushApproval.mockReturnValue(_defaultPushApproval());
  useTaskPublish.mockReturnValue(_defaultTaskPublish());
  // The action tooltips read the last-run time from localStorage — start each
  // test with a clean slate so "not …ed from here yet" is deterministic.
  try { localStorage.clear(); } catch (_) { /* jsdom always has it */ }
});


describe('SessionHeader — null guard', () => {

  test('returns null when no session is passed', () => {
    const { container } = render(<SessionHeader session={null} />);
    expect(container.firstChild).toBeNull();
  });
});


describe('SessionHeader — task summary + status dot', () => {

  test('a task on a branch of its own shows the branch beside its id', () => {
    const { container } = render(
      <SessionHeader
        session={_session({ task_id: 'LOCAL-3', branch_name: 'feature/retry' })}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    const chip = container.querySelector('#session-task-branch');
    expect(chip).not.toBeNull();
    expect(chip.textContent).toBe('feature/retry');
  });

  test('a branch named after the task is not repeated', () => {
    const { container } = render(
      <SessionHeader
        session={_session({ task_id: 'LOCAL-3', branch_name: 'LOCAL-3' })}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    expect(container.querySelector('#session-task-branch')).toBeNull();
  });

  test('renders the task summary', () => {
    render(<SessionHeader session={_session()} streamLifecycle={SESSION_LIFECYCLE.STREAMING} />);
    expect(screen.getByText('Fix the login bug')).toBeInTheDocument();
  });

  test('renders a status dot with the active class', () => {
    const { container } = render(
      <SessionHeader session={_session()} streamLifecycle={SESSION_LIFECYCLE.STREAMING} />,
    );
    expect(container.querySelector('.status-dot.status-active')).toBeInTheDocument();
  });

  test('turnInFlight paints the dot and Claude chip as working', () => {
    const { container } = render(
      <SessionHeader
        session={_session({ status: TAB_STATUS.REVIEW, working: false })}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
        turnInFlight={true}
      />,
    );

    // The chip moved onto the agent tabs; the DOT is this test's subject.
    expect(container.querySelector('.status-dot.status-working')).toBeInTheDocument();
  });

  test('awaitingBackground paints the background dot, not the working one', () => {
    // Turn closed but the agent is blocked on a Monitor / run_in_background
    // wait. Still busy — the dot must not go idle — but NOT the working dot:
    // the in-chat working animation reads ``turnInFlight``, which is false
    // here, so a working dot would sit beside nothing working. Same colour
    // family as a background workflow, which is what this is.
    const { container } = render(
      <SessionHeader
        session={_session({ status: TAB_STATUS.REVIEW, working: false })}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
        turnInFlight={false}
        awaitingBackground={true}
      />,
    );
    expect(
      container.querySelector('.status-dot.status-workflow'),
    ).toBeInTheDocument();
    expect(
      container.querySelector('.status-dot.status-working'),
    ).not.toBeInTheDocument();
  });

  test('a stale polled working flag cannot paint the dot', () => {
    // The reported bug: a finished, merged task still showing "working".
    // ``session.working`` is the 5s poll; the live stream is the authority
    // and says the turn is over. One derivation, one answer.
    const { container } = render(
      <SessionHeader
        session={_session({ status: TAB_STATUS.REVIEW, working: true })}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
        turnInFlight={false}
        awaitingBackground={false}
      />,
    );
    expect(
      container.querySelector('.status-dot.status-working'),
    ).not.toBeInTheDocument();
  });

  test('needsAttention=true paints the dot with status-attention', () => {
    const { container } = render(
      <SessionHeader
        session={_session()}
        needsAttention={true}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    expect(container.querySelector('.status-dot.status-attention')).toBeInTheDocument();
  });

  test('PROVISIONING status paints is-loading on the dot', () => {
    const { container } = render(
      <SessionHeader
        session={_session({ status: TAB_STATUS.PROVISIONING })}
        streamLifecycle={SESSION_LIFECYCLE.CONNECTING}
      />,
    );
    expect(container.querySelector('.status-dot.is-loading')).toBeInTheDocument();
  });
});


describe('SessionHeader — always prints the Claude session id', () => {

  test('is NOT shown next to the task code (left side)', () => {
    // The session id chip used to sit beside the task id, crowding the
    // task code/title; it was removed there and now lives only by the
    // ``Claude: <status>`` chip on the right.
    const { container } = render(
      <SessionHeader
        session={_session({ [AGENT_SESSION_ID]: 'abcdef12-3456-7890-abcd-ef1234567890' })}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    expect(container.querySelector('#session-claude-id')).not.toBeInTheDocument();
    const info = container.querySelector('.session-header-info');
    expect(info.querySelector('.claude-session-id')).toBeNull();
  });

  test('the session id is NOT in the global header at all', () => {
    // It moved to the chat bar, beside the chats control. It is a
    // PER-BACKEND fact, and one chip in a header shared by every agent tab
    // could only ever name one backend's session — on a task with both a
    // Claude and a Codex chat it showed a single id and silently implied it
    // belonged to whichever tab was in front. See AgentBackendTabs.
    const { container } = render(
      <SessionHeader
        session={_session({ [AGENT_SESSION_ID]: 'abcdef12-3456-7890-abcd-ef1234567890' })}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    expect(container.querySelector('.claude-session-id')).toBeNull();
    expect(container.textContent).not.toContain('sid:');
  });

  test('right-side badge omitted when there is no session id yet', () => {
    const { container } = render(
      <SessionHeader
        session={_session({ [AGENT_SESSION_ID]: '' })}
        streamLifecycle={SESSION_LIFECYCLE.CONNECTING}
      />,
    );
    expect(
      container.querySelector('.is-aside-status'),
    ).not.toBeInTheDocument();
  });
});


describe('SessionHeader — Stop vs Resume button', () => {

  test('STREAMING lifecycle shows the Stop button', () => {
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    expect(screen.getByRole('button', { name: /^stop/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^resume/i }))
      .not.toBeInTheDocument();
  });

  test('CLOSED lifecycle shows the Resume button', () => {
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.CLOSED}
        onResume={vi.fn()}
      />,
    );
    expect(screen.getByRole('button', { name: /^resume/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^stop/i }))
      .not.toBeInTheDocument();
  });

  test('IDLE lifecycle also shows Resume', () => {
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.IDLE}
        onResume={vi.fn()}
      />,
    );
    expect(screen.getByRole('button', { name: /^resume/i })).toBeInTheDocument();
  });

  test('MISSING lifecycle shows Resume', () => {
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.MISSING}
        onResume={vi.fn()}
      />,
    );
    expect(screen.getByRole('button', { name: /^resume/i })).toBeInTheDocument();
  });

  test('clicking Stop calls postSession(task_id, "stop")', async () => {
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
        onStopped={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /^stop/i }));
    await waitFor(() => {
      expect(postSession).toHaveBeenCalledWith('PROJ-1', 'stop');
    });
  });

  test('Stop is enabled WHILE Claude is working (the bug fix)', async () => {
    // Regression: ``deriveTabStatus`` flips to ``WORKING`` when
    // ``session.working === true``. The previous Stop-disabled guard
    // (``baseStatus !== ACTIVE``) silently disabled the button mid-
    // turn — the exact moment operators want to bail. Stop must
    // remain clickable while the subprocess is alive, regardless of
    // turn state.
    render(
      <SessionHeader
        session={_session({ working: true })}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
        onStopped={vi.fn()}
      />,
    );
    const stopBtn = screen.getByRole('button', { name: /^stop/i });
    expect(stopBtn).not.toBeDisabled();
    fireEvent.click(stopBtn);
    await waitFor(() => {
      expect(postSession).toHaveBeenCalledWith('PROJ-1', 'stop');
    });
  });

  test('Stop is enabled when Claude is paused on a permission request', async () => {
    // ATTENTION state also blocked the previous Stop guard. Operator
    // must be able to terminate a session that's parked waiting for
    // a permission decision they don't want to grant.
    render(
      <SessionHeader
        session={_session({ has_pending_permission: true })}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
        needsAttention={true}
        onStopped={vi.fn()}
      />,
    );
    const stopBtn = screen.getByRole('button', { name: /^stop/i });
    expect(stopBtn).not.toBeDisabled();
  });

  test('clicking Resume calls the onResume callback', async () => {
    const onResume = vi.fn().mockResolvedValue();
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.CLOSED}
        onResume={onResume}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /^resume/i }));
    await waitFor(() => { expect(onResume).toHaveBeenCalled(); });
  });

  test('Resume is disabled when onResume is not a function', () => {
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.CLOSED}
        onResume={null}
      />,
    );
    expect(screen.getByRole('button', { name: /^resume/i })).toBeDisabled();
  });
});


describe('SessionHeader — Approve push banner', () => {

  test('approve-push button is hidden when not awaiting', () => {
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    expect(screen.queryByRole('button', { name: /approve push/i }))
      .not.toBeInTheDocument();
  });

  test('approve-push button visible + clickable when awaiting=true', async () => {
    const approve = vi.fn().mockResolvedValue({ ok: true });
    usePushApproval.mockReturnValue(_defaultPushApproval({
      awaiting: true, approve,
    }));

    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    const btn = screen.getByRole('button', { name: /approve push/i });
    fireEvent.click(btn);
    await waitFor(() => { expect(approve).toHaveBeenCalled(); });
  });

  test('approve-push button disabled while busy', () => {
    usePushApproval.mockReturnValue(_defaultPushApproval({
      awaiting: true, busy: true,
    }));
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    expect(screen.getByRole('button', { name: /pushing…/i })).toBeDisabled();
  });
});


describe('SessionHeader — Push / Pull / PR buttons', () => {

  test('Push / Merge / Pull are ENABLED when kato + repos are ready and idle', () => {
    // Unified gate: enabled whenever the state is loaded, a clone exists, and
    // no git op is running — NO "is there anything to do?" pre-check, so even
    // with nothing to push the button stays clickable (a no-op is fine).
    useTaskPublish.mockReturnValue(_defaultTaskPublish({
      hasWorkspace: true, hasChangesToPush: false,
    }));
    render(
      <SessionHeader session={_session()} streamLifecycle={SESSION_LIFECYCLE.STREAMING} />,
    );
    expect(screen.getByRole('button', { name: /^push$/i })).not.toBeDisabled();
    expect(screen.getByRole('button', { name: /merge default branch/i })).not.toBeDisabled();
    expect(screen.getByRole('button', { name: /^pull$/i })).not.toBeDisabled();
  });

  test('a plan sub-task\'s merge button merges its main task\'s branch', () => {
    useTaskPublish.mockReturnValue(_defaultTaskPublish({ mergeBranch: 'UNA-1' }));
    render(
      <SessionHeader session={_session({ task_id: 'UNA-2' })} streamLifecycle={SESSION_LIFECYCLE.STREAMING} />,
    );
    const merge = screen.getByRole('button', { name: /^merge una-1$/i });
    expect(merge).not.toBeDisabled();
    expect(merge.getAttribute('data-tooltip')).toMatch(/^Merge UNA-1 — the branch of the task this one was split from/);
    expect(merge.getAttribute('data-tooltip')).not.toMatch(/Merge the default branch/);
  });

  test('git buttons DISABLED when there is no workspace clone', () => {
    useTaskPublish.mockReturnValue(_defaultTaskPublish({ hasWorkspace: false }));
    render(
      <SessionHeader session={_session()} streamLifecycle={SESSION_LIFECYCLE.STREAMING} />,
    );
    expect(screen.getByRole('button', { name: /^push$/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /merge default branch/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /^pull$/i })).toBeDisabled();
  });

  test('ONE git op at a time: a running pull disables push + merge', () => {
    // ``pullBusy`` is in the shared ``anyGitOpBusy`` set, so no other git
    // button can fire while it runs (can't pull-while-merging, etc.).
    useTaskPublish.mockReturnValue(_defaultTaskPublish({
      hasWorkspace: true, pullBusy: true,
    }));
    render(
      <SessionHeader session={_session()} streamLifecycle={SESSION_LIFECYCLE.STREAMING} />,
    );
    expect(screen.getByRole('button', { name: /^push$/i })).toBeDisabled();
    const merge = screen.getByRole('button', { name: /merge default branch/i });
    expect(merge).toBeDisabled();
    expect(merge).toHaveAttribute('data-tooltip', expect.stringMatching(/one at a time/i));
  });

  test('ONE git op at a time: a running push disables pull', () => {
    useTaskPublish.mockReturnValue(_defaultTaskPublish({
      hasWorkspace: true, pushBusy: true,
    }));
    render(
      <SessionHeader session={_session()} streamLifecycle={SESSION_LIFECYCLE.STREAMING} />,
    );
    expect(screen.getByRole('button', { name: /^pull$/i })).toBeDisabled();
  });

  test('git buttons say "checking" while the publish state is still loading', () => {
    useTaskPublish.mockReturnValue(_defaultTaskPublish({
      hasWorkspace: false, publishStateReady: false, publishStateError: false,
    }));
    render(
      <SessionHeader session={_session()} streamLifecycle={SESSION_LIFECYCLE.STREAMING} />,
    );
    const merge = screen.getByRole('button', { name: /merge default branch/i });
    expect(merge).toBeDisabled();
    expect(merge).toHaveAttribute('data-tooltip', expect.stringMatching(/loading this task's git status/i));
    expect(merge).not.toHaveAttribute('data-tooltip', expect.stringMatching(/no git workspace/i));
  });

  test('Update source reports the LOAD failure, not "no workspace"', () => {
    // A failed publish fetch keeps the empty default (hasWorkspace: false), so
    // reading that field first made an unreachable server look like a task
    // with no clone on disk — the operator went hunting for a provisioning
    // problem that did not exist. Every other button leads with the shared
    // blocked-reason; this one was the outlier.
    useTaskPublish.mockReturnValue(_defaultTaskPublish({
      hasWorkspace: false, publishStateReady: false, publishStateError: true,
    }));
    render(
      <SessionHeader session={_session()} streamLifecycle={SESSION_LIFECYCLE.STREAMING} />,
    );
    const update = screen.getByRole('button', { name: /update source/i });
    expect(update).toBeDisabled();
    expect(update).toHaveAttribute(
      'data-tooltip', expect.stringMatching(/isn't responding/i),
    );
    expect(update).not.toHaveAttribute(
      'data-tooltip', expect.stringMatching(/no workspace for this task/i),
    );
  });

  test('Update source still says so when there really is no workspace', () => {
    useTaskPublish.mockReturnValue(_defaultTaskPublish({
      hasWorkspace: false, publishStateReady: true, publishStateError: false,
    }));
    render(
      <SessionHeader session={_session()} streamLifecycle={SESSION_LIFECYCLE.STREAMING} />,
    );
    expect(screen.getByRole('button', { name: /update source/i })).toHaveAttribute(
      'data-tooltip', expect.stringMatching(/no git workspace clone/i),
    );
  });

  test('git buttons say the server "isn\'t responding" on a failed/timed-out fetch', () => {
    useTaskPublish.mockReturnValue(_defaultTaskPublish({
      hasWorkspace: false, publishStateReady: false, publishStateError: true,
    }));
    render(
      <SessionHeader session={_session()} streamLifecycle={SESSION_LIFECYCLE.STREAMING} />,
    );
    expect(screen.getByRole('button', { name: /^push$/i }))
      .toHaveAttribute('data-tooltip', expect.stringMatching(/server isn't responding/i));
  });

  test('git buttons say "no git workspace clone" once loaded and confirmed empty', () => {
    useTaskPublish.mockReturnValue(_defaultTaskPublish({
      hasWorkspace: false, publishStateReady: true, publishStateError: false,
    }));
    render(
      <SessionHeader session={_session()} streamLifecycle={SESSION_LIFECYCLE.STREAMING} />,
    );
    expect(screen.getByRole('button', { name: /merge default branch/i }))
      .toHaveAttribute('data-tooltip', expect.stringMatching(/no git workspace clone/i));
  });

  test('a ready action tooltip shows the last-run-time hint', () => {
    useTaskPublish.mockReturnValue(_defaultTaskPublish({ hasWorkspace: true }));
    render(
      <SessionHeader session={_session()} streamLifecycle={SESSION_LIFECYCLE.STREAMING} />,
    );
    expect(screen.getByRole('button', { name: /merge default branch/i }))
      .toHaveAttribute('data-tip-label', 'Last merged');
    expect(screen.getByRole('button', { name: /^push$/i }))
      .toHaveAttribute('data-tip-value', 'Never from this browser');
  });

  test('push, pull and merge times are separate highlighted facts below the instructions', async () => {
    const at = new Date(2026, 11, 23, 6, 8).getTime();
    const actions = [['push', 'Push', 'Last pushed'], ['pull', 'Pull', 'Last pulled'], ['merge', /merge default branch/i, 'Last merged']];
    for (const [action] of actions) { recordGitActionNow('PROJ-1', action, at); }
    render(<><TooltipLayer /><SessionHeader session={_session()} streamLifecycle={SESSION_LIFECYCLE.STREAMING} /></>);
    for (const [, name, label] of actions) {
      const button = screen.getByRole('button', { name });
      fireEvent.mouseEnter(button);
      const card = await screen.findByRole('tooltip');
      expect(card.querySelector('dt')).toHaveTextContent(label);
      expect(card.querySelector('dd.tone-highlight')).toHaveTextContent(formatGitActionTime(at));
      expect(card.querySelector('.tab-tooltip-description')).not.toHaveTextContent(label);
      fireEvent.mouseLeave(button);
    }
  });

  test('Pull button disabled when no workspace', () => {
    useTaskPublish.mockReturnValue(_defaultTaskPublish({
      hasWorkspace: false,
    }));
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    expect(screen.getByRole('button', { name: /^pull$/i })).toBeDisabled();
  });

  test('Pull request button disabled when PR already exists', () => {
    useTaskPublish.mockReturnValue(_defaultTaskPublish({
      hasWorkspace: true,
      hasPullRequest: true,
    }));
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    // Exact match: the open-PR button's label also contains
    // "pull request", so anchor to the create-PR button only.
    expect(screen.getByRole('button', { name: /^pull request$/i }))
      .toBeDisabled();
  });

  test('Update source button disabled when no workspace', () => {
    useTaskPublish.mockReturnValue(_defaultTaskPublish({
      hasWorkspace: false,
    }));
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    expect(screen.getByRole('button', { name: /^update source$/i })).toBeDisabled();
  });

  test('Update source button enabled when workspace exists', () => {
    useTaskPublish.mockReturnValue(_defaultTaskPublish({
      hasWorkspace: true,
    }));
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    expect(screen.getByRole('button', { name: /^update source$/i })).not.toBeDisabled();
  });

  test('Update source becomes an enabled stop action while Git is busy', async () => {
    let finish;
    updateTaskSource.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    render(<SessionHeader session={_session()} streamLifecycle={SESSION_LIFECYCLE.STREAMING} />);
    fireEvent.click(screen.getByRole('button', { name: 'Update source' }));
    const stop = screen.getByRole('button', { name: 'Stop source update' });
    expect(stop).toBeEnabled();
    fireEvent.click(stop);
    expect(stopTaskSourceUpdate).toHaveBeenCalledWith('PROJ-1');
    expect(await screen.findByRole('button', { name: 'Stopping source update…' })).toBeDisabled();
    finish({ ok: true, body: { cancelled: true } });
    await screen.findByRole('button', { name: 'Update source' });
  });

  test('Push action calls taskPublish.push and refreshes', async () => {
    const push = vi.fn().mockResolvedValue({ ok: true });
    const refresh = vi.fn();
    useTaskPublish.mockReturnValue(_defaultTaskPublish({
      hasChangesToPush: true, push, refresh,
    }));
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /^push$/i }));
    await waitFor(() => { expect(push).toHaveBeenCalled(); });
  });
});


describe('SessionHeader — Code review button', () => {

  test('routes the review prompt through onSendPrompt (the composer path)', async () => {
    // Regression: the button used to call postChatMessage directly, which
    // on a sleeping session delivered nothing visible. It must go through
    // onSendPrompt (SessionDetail.onSendMessage) so it shows in chat +
    // wakes the session.
    const onSendPrompt = vi.fn().mockResolvedValue(true);
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.IDLE}
        onSendPrompt={onSendPrompt}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /code review/i }));
    await waitFor(() => expect(onSendPrompt).toHaveBeenCalledTimes(1));
    expect(onSendPrompt.mock.calls[0][0]).toMatch(/CODE REVIEW/);
  });
});


// Fast prompts: every prompt in Settings → Prompts is a toolbar button, and a
// separator keeps them apart from the task and git actions.
describe('SessionHeader — fast prompts', () => {

  beforeEach(() => {
    promptStore.reset('codeReview');
    for (const prompt of promptStore.list()) {
      if (!prompt.builtin) { promptStore.remove(prompt.id); }
    }
    toast.show.mockClear();
  });

  function renderHeader(onSendPrompt = vi.fn().mockResolvedValue(true)) {
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.IDLE}
        onSendPrompt={onSendPrompt}
      />,
    );
    return onSendPrompt;
  }

  test('an added prompt gets its own button, icon and text', async () => {
    promptStore.add({ label: 'Explain the diff', icon: 'eye', text: 'Explain what changed.' });
    const onSendPrompt = renderHeader();
    const button = screen.getByRole('button', { name: 'Explain the diff' });
    expect(button.querySelector('[data-icon="eye"]')).not.toBeNull();
    fireEvent.click(button);
    await waitFor(() => expect(onSendPrompt).toHaveBeenCalledWith('Explain what changed.'));
  });

  test('a change saved in Settings reaches the toolbar without a reload', async () => {
    const onSendPrompt = renderHeader();
    act(() => {
      promptStore.save('codeReview', { label: 'Review', icon: 'eye', text: 'Review it.' });
    });
    const button = await screen.findByRole('button', { name: 'Review' });
    expect(button.querySelector('[data-icon="eye"]')).not.toBeNull();
    fireEvent.click(button);
    await waitFor(() => expect(onSendPrompt).toHaveBeenCalledWith('Review it.'));
  });

  test('a separator sits between the prompts and the other actions', () => {
    promptStore.add({ label: 'Go', icon: 'send', text: 'Go.' });
    renderHeader();
    const actions = [...document.querySelector('.session-header-actions').children];
    const [afterLoop, separator] = actions
      .map((el, index) => (el.getAttribute('role') === 'separator' ? index : -1))
      .filter((index) => index > -1);
    const labels = actions.map((el) => el.getAttribute('aria-label') || '');
    expect(separator).toBeGreaterThan(afterLoop);
    expect(labels.indexOf('Code review')).toBeGreaterThan(afterLoop);
    expect(labels.indexOf('Code review')).toBeLessThan(separator);
    expect(labels.indexOf('Go')).toBeLessThan(separator);
    expect(labels.slice(separator + 1).some((label) => /^push$/i.test(label))).toBe(true);
  });

  test('the review loop is its own group: a loop glyph, then a separator', () => {
    // "add seperator for the review loop button. and choose icon that looks
    // like a loop" — it must not read as one of the fast prompts beside it.
    // The plan board shares its group: both run work over the whole task,
    // neither is a prompt.
    renderHeader();
    const actions = [...document.querySelector('.session-header-actions').children];
    expect(actions[0].getAttribute('aria-label')).toBe('Review loop');
    expect(actions[0].querySelector('[data-icon="loop"]')).not.toBeNull();
    expect(actions[1].getAttribute('aria-label')).toBe('Split plan');
    expect(actions[1].querySelector('[data-icon="board"]')).not.toBeNull();
    expect(actions[2].getAttribute('role')).toBe('separator');
    expect(actions[3].getAttribute('aria-label')).toBe('Code review');
  });

  test('the toolbar is fenced into prompts, search, git, and task actions', () => {
    // Asked for across three messages: search moved next to the separator,
    // then a separator between search and the prompts, then "add seperator
    // to [sur]rounding git operations". Three groups, two fences around git.
    promptStore.add({ label: 'Go', icon: 'send', text: 'Go.' });
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.IDLE}
        onSendPrompt={vi.fn()}
        searchSlot={<button type="button" aria-label="Search chat">s</button>}
      />,
    );
    const actions = [...document.querySelector('.session-header-actions').children];
    const labels = actions.map((el) => el.getAttribute('aria-label') || '');
    const fences = actions
      .map((el, index) => (el.getAttribute('role') === 'separator' ? index : -1))
      .filter((index) => index > -1);
    expect(fences).toHaveLength(5);
    const [afterLoop, afterPrompts, beforeGit, afterGit, beforePane] = fences;

    // The review loop, the prompts, then search, then the git block, then the
    // task actions.
    expect(labels.indexOf('Review loop')).toBeLessThan(afterLoop);
    expect(labels.indexOf('Code review')).toBeGreaterThan(afterLoop);
    expect(labels.indexOf('Code review')).toBeLessThan(afterPrompts);
    expect(labels.indexOf('Go')).toBeLessThan(afterPrompts);
    expect(labels[afterPrompts + 1]).toBe('Search chat');
    expect(labels.indexOf('Search chat')).toBeLessThan(beforeGit);
    for (const gitAction of ['Push', 'Pull', 'Merge default branch']) {
      const at = labels.findIndex((label) => label === gitAction);
      expect(at).toBeGreaterThan(beforeGit);
      expect(at).toBeLessThan(afterGit);
    }
    expect(labels.findIndex((label) => /^(Done|Finishing…)$/.test(label)))
      .toBeGreaterThan(afterGit);
    expect(labels.findIndex((label) => /^(Sync now|Syncing…)$/.test(label)))
      .toBeGreaterThan(afterGit);
    // The right pane's own group.
    expect(labels[beforePane + 1]).toBe('Open a new chat tab');
  });

  test('the empty header carries the same fences, so the bar never jumps', () => {
    promptStore.add({ label: 'Go', icon: 'send', text: 'Go.' });
    render(<SessionHeaderPlaceholder />);
    const actions = [...document.querySelector('.session-header-actions').children];
    const labels = actions.map((el) => el.getAttribute('aria-label') || '');
    const fences = actions
      .map((el, index) => (el.getAttribute('role') === 'separator' ? index : -1))
      .filter((index) => index > -1);
    expect(fences).toHaveLength(5);
    expect(labels.indexOf('Review loop')).toBeLessThan(fences[0]);
    expect(labels[fences[1] + 1]).toBe('Search');
    expect(labels.indexOf('Push')).toBeGreaterThan(fences[2]);
    expect(labels.indexOf('Finish')).toBeGreaterThan(fences[3]);
    expect(labels[fences[4] + 1]).toBe('Open a new chat tab');
  });

  test('a prompt the chat did not accept is reported', async () => {
    renderHeader(vi.fn().mockResolvedValue(false));
    fireEvent.click(screen.getByRole('button', { name: 'Code review' }));
    await waitFor(() => expect(toast.show).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'error', title: 'Couldn’t send Code review',
    })));
  });

  test('the empty header shows the same prompts, inert, so the bar does not jump', () => {
    promptStore.add({ label: 'Go', icon: 'send', text: 'Go.' });
    render(<SessionHeaderPlaceholder />);
    expect(screen.getByRole('button', { name: 'Go', hidden: true })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Code review', hidden: true })).toBeDisabled();
    expect(document.querySelector('#session-header [role="separator"]')).not.toBeNull();
  });
});


describe('SessionHeader — the task\'s pull requests, per repository', () => {

  const listButton = () => screen.getByRole('button', { name: /^Pull requests:/ });
  const repositories = [
    { repositoryId: 'api', pullRequest: { id: '3', title: 'T1 api', url: 'https://github.com/o/api/pull/3' }, lookupFailed: false },
    { repositoryId: 'web', pullRequest: null, lookupFailed: false },
  ];
  function renderHeader(overrides = {}) {
    const publish = _defaultTaskPublish({ pullRequestRepositories: repositories, ...overrides });
    useTaskPublish.mockReturnValue(publish);
    render(<SessionHeader session={_session()} streamLifecycle={SESSION_LIFECYCLE.STREAMING} />);
    return publish;
  }

  test('the task\'s title opens its description as a tab', async () => {
    const { taskDefinitionView } = await import('./taskDefinition/taskDefinitionView.js');
    const seen = [];
    const unsubscribe = taskDefinitionView.subscribe((request) => seen.push(request.taskId));
    renderHeader();
    const title = document.getElementById('session-task-summary');
    expect(title.tagName).toBe('BUTTON');
    // No one-line tip: hovered, it shows the task row's hover card.
    expect(title).not.toHaveAttribute('data-tooltip');
    expect(title.getAttribute('aria-label')).toMatch(/read the task's description/);
    fireEvent.click(title);
    unsubscribe();
    expect(seen.at(-1)).toBe(_session().task_id);
  });

  test('hovering the title shows the task row\'s card', () => {
    vi.useFakeTimers();
    try {
      renderHeader();
      render(<TooltipLayer />);
      const title = document.getElementById('session-task-summary');
      fireEvent.mouseEnter(title);
      act(() => { vi.advanceTimersByTime(400); });
      const card = document.querySelector('.tab-tooltip');
      expect(card).toHaveTextContent(_session().task_id);
      expect(card).toHaveTextContent('Status');
      fireEvent.mouseLeave(title);
      expect(document.querySelector('.tab-tooltip')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  test('the header shows how many of the task\'s repositories have one open', () => {
    renderHeader();
    expect(listButton()).toHaveAccessibleName('Pull requests: 1 of 2 open');
    expect(listButton()).toHaveAttribute('data-tooltip', expect.stringContaining('Pull requests open in 1 of 2 repositories'));
    expect(document.querySelector('.pull-request-list-badge').textContent).toBe('1/2');
  });

  test('a click lists every repository — and looks the pull requests up again', () => {
    const publish = renderHeader();
    fireEvent.click(listButton());
    expect(publish.refresh).toHaveBeenCalledTimes(1);
    expect(listButton()).not.toHaveAttribute('data-tooltip');
    const list = screen.getByRole('dialog', { name: 'Pull requests' });
    expect(within(list).getByText('#3 T1 api')).toBeInTheDocument();
    expect(within(list).getByText('No pull request yet')).toBeInTheDocument();
  });

  test('a credential the provider rejects is said in the list', () => {
    renderHeader({ pullRequestLookupError: 'Cannot read pull requests for web: rejected' });
    fireEvent.click(listButton());
    expect(screen.getByText('Cannot read pull requests for web: rejected')).toBeInTheDocument();
  });

  test('nothing to list yet: the button is disabled', () => {
    renderHeader({ pullRequestRepositories: [] });
    expect(listButton()).toBeDisabled();
  });
});


describe('SessionHeader — Hand over can delete the task here', () => {
  async function openHandover(props) {
    fetchHandoverAvailability.mockResolvedValue({ available: true, reason: '', remove_here_reason: '' });
    const { container } = render(
      <SessionHeader session={_session({ task_id: 'HO-2' })} streamLifecycle={SESSION_LIFECYCLE.STREAMING} {...props} />,
    );
    const button = await waitFor(() => {
      const found = container.querySelector('#session-handover');
      expect(found && !found.disabled).toBe(true);
      return found;
    });
    fireEvent.click(button);
    const dialog = await screen.findByRole('dialog', { name: 'Hand over this task' });
    await within(dialog).findByText('The tracker lists no one this ticket can go to.');
    return dialog;
  }

  afterEach(() => {
    fetchHandoverAvailability.mockResolvedValue({ available: false, reason: '' });
  });

  test('the delete handed in reaches Hand over: its picker offers it', async () => {
    const dialog = await openHandover({ onRemoveTask: vi.fn() });
    expect(within(dialog).getByRole('checkbox', { name: /Also delete it from my tasks/ })).toBeTruthy();
  });

  test('no delete handed in: not offered', async () => {
    const dialog = await openHandover({});
    expect(within(dialog).queryByRole('checkbox', { name: /Also delete it from my tasks/ })).toBeNull();
  });
});


describe('SessionHeader — task status', () => {
  function header(state, refresh, taskId = 'UNA-3596') {
    return (
      <SessionHeader
        session={_session({ task_id: taskId, ticket_state: state })}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
        onTicketStateChanged={refresh}
      />
    );
  }

  function picker() {
    return screen.getByRole('button', { name: 'Task status' });
  }

  function statusItem(name) {
    return screen.getByRole('menuitemradio', { name });
  }

  test('explains the current status and uses the configured workflow roles for the icons', async () => {
    fetchTicketStateChoices.mockResolvedValueOnce({
      choices: ['Pull Request', 'Queued', 'Working', 'Shipped'],
      targets: { 'Pull Request': 'in review', Queued: 'open', Working: 'in progress', Shipped: 'done' },
    });
    render(header('Working'));
    const control = picker();
    await waitFor(() => expect(control).toBeEnabled());
    expect(control.querySelector('img')).toHaveAttribute('data-icon', 'status-in-progress');
    const help = control.dataset.tooltip;
    expect(control).toHaveAccessibleDescription('Working ' + help);
    expect(help).toMatch(/work is underway/i);
    expect(help).toMatch(/linked ticket/i);
    expect(help).toMatch(/never pushes or merges/i);
    expect(help).toMatch(/green Done button.*push.*pull request/i);
    fireEvent.keyDown(control, { key: 'ArrowDown' });
    expect(statusItem('Working')).toHaveFocus();
    expect(statusItem('Working')).toHaveAttribute('aria-checked', 'true');
    expect(control).not.toHaveAttribute('data-tooltip');
    for (const [name, icon] of [['Queued', 'backlog'], ['Working', 'in-progress'],
      ['Pull Request', 'in-review'], ['Shipped', 'done']]) {
      expect(statusItem(name).querySelector('img')).toHaveAttribute('data-icon', 'status-' + icon);
      expect(statusItem(name).dataset.tooltip).toBeTruthy();
    }
    fireEvent.keyDown(statusItem('Working'), { key: 'Escape' });
    expect(control).toHaveFocus();
    expect(screen.queryByRole('menu', { name: 'Task status' })).toBeNull();
  });

  test('a tracker state that waits gets a clock; any other extra state no icon', async () => {
    // "Waiting Deploy" is no step of the workflow, so ``targets`` names it no
    // icon; its name says what it is. "Blocked" says nothing a picture could.
    fetchTicketStateChoices.mockResolvedValueOnce({
      choices: ['Open', 'In Progress', 'Pull Request', 'Done', 'Blocked', 'Waiting Deploy'],
      targets: { Open: 'open', 'In Progress': 'in progress', 'Pull Request': 'in review', Done: 'done' },
    });
    render(header('Waiting Deploy'));
    const control = picker();
    await waitFor(() => expect(control).toBeEnabled());
    expect(control.querySelector('img')).toHaveAttribute('data-icon', 'status-waiting');
    expect(control.dataset.tooltip).toMatch(/waiting, for example for a deploy/i);
    fireEvent.click(control);
    expect(statusItem('Waiting Deploy').querySelector('img')).toHaveAttribute('data-icon', 'status-waiting');
    expect(statusItem('Blocked').querySelector('img')).toBeNull();
  });

  test('changes To Verify to Done or Open and follows the refreshed session', async () => {
    const refresh = vi.fn();
    const { rerender } = render(header('To Verify', refresh));
    const select = picker();
    expect(select.closest('#session-header')).toBeInTheDocument();
    expect(select).toBeDisabled();
    expect(select.dataset.tooltip).toMatch(/loading/i);
    await waitFor(() => expect(select).toBeEnabled());
    expect(select).toHaveTextContent('To Verify');
    expect(select.dataset.tooltip).toMatch(/ready for review/i);
    expect(select.querySelector('img')).toHaveAttribute('data-icon', 'status-in-review');
    expect(fetchTicketStateChoices).toHaveBeenCalledWith('UNA-3596');
    for (const state of ['Done', 'Open']) {
      changeTicketState.mockResolvedValueOnce({ ok: true, body: { ticket_state: state } });
      fireEvent.click(select);
      expect(screen.getAllByRole('menuitemradio').map((item) => item.textContent))
        .toEqual(['Open', 'In Progress', 'To Verify', 'Done']);
      fireEvent.click(statusItem(state));
      expect(select).toBeDisabled();
      expect(select.dataset.tooltip).toMatch(/updating/i);
      await waitFor(() => expect(select).toBeEnabled());
      expect(changeTicketState).toHaveBeenLastCalledWith('UNA-3596', state);
      rerender(header(state, refresh));
      expect(select).toHaveTextContent(state);
      expect(select.querySelector('img')).toHaveAttribute('data-icon', state === 'Done' ? 'status-done' : 'status-backlog');
    }
    expect(refresh).toHaveBeenCalledTimes(2);
  });

  test('an unlisted status stays visible after a refused change', async () => {
    const refresh = vi.fn();
    changeTicketState.mockResolvedValueOnce({ ok: false, error: 'Transition denied' });
    render(header('Waiting Deploy', refresh));
    const select = picker();
    await waitFor(() => expect(select).toBeEnabled());
    expect(select.querySelector('img')).toHaveAttribute('data-icon', 'status-waiting');
    fireEvent.click(select);
    expect(statusItem('Waiting Deploy')).toBeDisabled();
    expect(statusItem('Open')).toHaveFocus();
    fireEvent.click(statusItem('Open'));
    await waitFor(() => expect(select).toBeEnabled());
    expect(select).toHaveTextContent('Waiting Deploy');
    expect(refresh).not.toHaveBeenCalled();
    expect(toast.show).toHaveBeenCalledWith(expect.objectContaining({ kind: 'error', message: 'Transition denied' }));
  });

  test('missing and unavailable statuses never suggest the task is Open', async () => {
    const { rerender } = render(header(''));
    await waitFor(() => expect(picker()).toBeEnabled());
    expect(picker()).toHaveTextContent('Status');
    expect(picker().querySelector('img')).toBeNull();
    fetchTicketStateChoices.mockResolvedValueOnce({ choices: [], reason: 'Tracker disconnected.' });
    rerender(header('Done', null, 'OLD-1'));
    await waitFor(() => expect(picker().dataset.tooltip).toContain('Tracker disconnected.'));
    expect(picker()).toBeDisabled();
    expect(picker()).toHaveTextContent('Done');
    fetchTicketStateChoices.mockRejectedValueOnce(new Error('Server unreachable'));
    rerender(header('', null, 'OLD-2'));
    await waitFor(() => expect(picker().dataset.tooltip).toContain('Server unreachable'));
    expect(picker()).toBeDisabled();
    rerender(<SessionHeaderPlaceholder />);
    expect(picker()).toBeDisabled();
    expect(picker().dataset.tooltip).toMatch(/select a task/i);
  });
});

test('the right-pane button toggles the task browser and explains why it needs a task', () => {
  let opened = false;
  const toggle = () => { opened = !opened; };
  const { rerender } = render(<SessionHeader session={_session()} onToggleBrowser={toggle} />);
  expect(screen.getByLabelText('Open browser pane').dataset.tooltip).toMatch(/terminal/i);
  fireEvent.click(screen.getByLabelText('Open browser pane'));
  expect(opened).toBe(true);
  rerender(<SessionHeader session={_session()} onToggleBrowser={toggle} browserOpen={opened} />);
  expect(screen.getByLabelText('Hide browser pane')).toHaveAttribute('aria-pressed', 'true');
  rerender(<SessionHeaderPlaceholder />);
  const unavailable = screen.getByLabelText('Open browser pane');
  expect(unavailable).toBeDisabled();
  expect(unavailable.dataset.tooltip).toMatch(/select a task/i);
});

describe('SessionHeaderPlaceholder — persistent no-task bar', () => {

  test('shows a "Select a task" title and the same header shell', () => {
    const { container } = render(<SessionHeaderPlaceholder />);
    expect(container.querySelector('#session-header.is-empty'))
      .toBeInTheDocument();
    expect(container.querySelector('#session-task-summary')).toHaveTextContent(/^Select a task$/);
  });

  test('renders the action buttons but every one is disabled', () => {
    const { container } = render(<SessionHeaderPlaceholder />);
    const buttons = container.querySelectorAll('.session-action');
    expect(buttons.length).toBeGreaterThan(0);
    buttons.forEach((b) => {
      expect(b).toBeDisabled();
      expect(b).toHaveAttribute('tabindex', '-1');
    });
  });
});


describe('SessionHeader — manual Sync button', () => {
  // The autonomous scan loop now ticks every 3 min (was 30s) so
  // provider APIs don't get hammered. The Sync button lets the
  // operator pull review-comment / status updates immediately
  // without waiting for the next auto-tick.

  test('renders the Sync button alongside the other actions', () => {
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    expect(screen.getByRole('button', { name: /sync now/i })).toBeInTheDocument();
  });

  test('clicking Sync calls triggerScan and shows a success toast', async () => {
    triggerScan.mockClear();
    triggerScan.mockResolvedValueOnce({ ok: true, body: {} });
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /sync now/i }));
    await waitFor(() => {
      expect(triggerScan).toHaveBeenCalled();
    });
    expect(toast.show).toHaveBeenCalledWith(
      expect.objectContaining({ kind: 'success' }),
    );
  });

  test('Sync failure surfaces an error toast', async () => {
    triggerScan.mockClear();
    triggerScan.mockResolvedValueOnce({ ok: false, error: 'auth' });
    render(
      <SessionHeader
        session={_session()}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /sync now/i }));
    await waitFor(() => {
      expect(triggerScan).toHaveBeenCalled();
    });
    expect(toast.show).toHaveBeenCalledWith(
      expect.objectContaining({ kind: 'error', message: 'auth' }),
    );
  });
});



// The status chip is GONE from the header — it lives on each agent tab now.
// One chip up here could only ever describe the focused agent, and once the
// tabs carried it the header was restating what the tab already said.
describe('SessionHeader — no status chip', () => {
  test('the header renders no agent status chip', () => {
    const { container } = render(
      <SessionHeader
        session={_session({ agent_backend: 'claude', working: true })}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
        turnInFlight
      />,
    );
    expect(container.querySelector('#session-claude-status')).toBeNull();
    expect(container.querySelector('.claude-status')).toBeNull();
  });

  test('the status DOT stays — it is a different surface', () => {
    const { container } = render(
      <SessionHeader
        session={_session({ agent_backend: 'claude', working: true })}
        streamLifecycle={SESSION_LIFECYCLE.STREAMING}
        turnInFlight
      />,
    );
    expect(container.querySelector('#session-status-dot')).toBeInTheDocument();
  });
});
