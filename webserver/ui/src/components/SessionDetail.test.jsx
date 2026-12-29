// Tests for the pure helpers inside SessionDetail.jsx.
// Component-level rendering is hard to test cleanly without
// stubbing every child (EventLog, MessageForm, etc), so we focus
// on what's actually pure and load-bearing for operator UX:
//
//   - lifecycleBanner: maps lifecycle + visibility-of-bubbles into
//     the always-visible status line at the top of the log.
//   - hasVisibleBubbles: decides whether at least one event should
//     render in EventLog (used to suppress the "waiting" banner).

import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest';
import { activeBackendStore } from '../stores/activeBackendStore.js';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';

// Stub the heavy children so the layout test renders fast and
// deterministically. WorkingIndicator is kept REAL — it's the
// element under test. The EventLog stub renders its ``footer`` prop
// inside a ``#event-log`` so we can assert the indicator is the
// trailing entry INSIDE the scrollable log (not a floating overlay).
// MessageForm is a bare ``#message-form`` so the ordering check uses
// the same selector as the real composer.
// Expose onResume via a button so the resume path (deliverMessage,
// bypassing the queue) can be exercised. Layout tests ignore it.
vi.mock('./SessionHeader.jsx', () => ({
  default: ({ onResume, onChatChanged, onChatSwitchPending, onRemoveTask }) => (
    <div data-testid="session-header">
      <button type="button" onClick={onResume}>mock-resume</button>
      {onRemoveTask && (
        <button type="button" onClick={() => onRemoveTask('HO-1')}>mock-remove-task</button>
      )}
      <button type="button" onClick={() => onChatSwitchPending(true)}>
        mock-chat-pending
      </button>
      <button type="button" onClick={() => onChatChanged({})}>
        mock-chat-changed
      </button>
    </div>
  ),
  SessionHeaderPlaceholder: () => (
    <div data-testid="session-header-placeholder">Select a task</div>
  ),
}));
vi.mock('./EventLog.jsx', async (importOriginal) => ({
  ...await importOriginal(),
  default: ({ footer }) => <div id="event-log" data-testid="event-log">{footer}</div>,
}));
// The mock exposes a button that invokes the real ``onSubmit`` prop
// (SessionDetail.onSendMessage) so the queue tests can drive a send
// without the real composer. Layout tests only look for #message-form
// / its absence, so the extra button is harmless.
vi.mock('./MessageForm.jsx', () => ({
  default: ({
    onSubmit, remoteControl, onRemoteControlChange,
    agentMode, agentModeHeldBy, onAgentModeChange,
    onStartChatFromSummary, chatHandoffBusy, onStop, stopping,
  }) => (
    <form id="message-form">
      <button type="button" onClick={() => onSubmit('hello', [])}>
        mock-send
      </button>
      <button type="button" onClick={onStop} disabled={stopping}>mock-stop</button>
      <button
        type="button"
        onClick={() => onRemoteControlChange
          && onRemoteControlChange(!(remoteControl && remoteControl.enabled))}
      >
        mock-remote-control-toggle
      </button>
      <output data-testid="remote-control">{JSON.stringify(remoteControl)}</output>
      <button type="button" onClick={() => onAgentModeChange && onAgentModeChange('')}>
        mock-pick-edit-automatically
      </button>
      <output data-testid="agent-mode">
        {JSON.stringify({ agentMode, agentModeHeldBy })}
      </output>
      <button type="button" onClick={() => onStartChatFromSummary && onStartChatFromSummary()}>
        mock-start-chat-from-summary
      </button>
      <output data-testid="chat-handoff-busy">{String(!!chatHandoffBusy)}</output>
    </form>
  ),
}));
vi.mock('./PermissionDecisionContainer.jsx', () => ({ default: () => null }));
vi.mock('./ChatSearch.jsx', () => ({ default: () => null }));
vi.mock('../stores/toastStore.js', () => ({
  toast: { show: vi.fn(), errorFromResult: vi.fn() },
  toastResult: vi.fn(),
}));
vi.mock('../api.js', () => ({
  consultationRequest: vi.fn().mockResolvedValue({ ok: true, body: {} }),
  fetchClaudeModels: vi.fn().mockResolvedValue([{ id: 'claude-version-a', label: 'Claude version A' }]),
  // The header's Hand over asks once per task; hidden here.
  fetchHandoverAvailability: vi.fn().mockResolvedValue({ available: false, reason: '' }),
  // Each agent tab shows its own status, polled from here.
  fetchTaskAgentStatus: vi.fn().mockResolvedValue({ backends: [] }),
  // The chat pane's agent tabs read these on mount.
  fetchAgentBackends: vi.fn().mockResolvedValue({ backends: ['claude'] }),
  switchTaskBackend: vi.fn().mockResolvedValue({ ok: true, body: {} }),
  fetchTaskChats: vi.fn().mockResolvedValue({ chats: [] }),
  startTaskChat: vi.fn().mockResolvedValue({ ok: true, body: {} }),
  fetchModels: vi.fn().mockResolvedValue({ models: [] }),
  fetchSessionModel: vi.fn().mockResolvedValue({ model: '' }),
  postChatMessage: vi.fn().mockResolvedValue({ ok: true, body: {} }),
  postSession: vi.fn().mockResolvedValue({ ok: true }),
  setSessionModel: vi.fn().mockResolvedValue({}),
  fetchEffortLevels: vi.fn().mockResolvedValue({ levels: [], default: '' }),
  fetchSessionEffort: vi.fn().mockResolvedValue({ effort: '' }),
  setSessionEffort: vi.fn().mockResolvedValue({}),
  // The composer's Modes picker and context meter both read on mount.
  fetchSessionAgentMode: vi.fn().mockResolvedValue({ mode: '' }),
  setSessionAgentMode: vi.fn().mockResolvedValue({ ok: true }),
  // The context meter's "New chat from a summary", second step.
  startChatFromHandoff: vi.fn().mockResolvedValue({ ok: true, body: {} }),
  fetchSessionContextUsage: vi.fn().mockResolvedValue(
    { used_tokens: 0, limit_tokens: 0, model: '' },
  ),
  // The composer's Remote Control toggle reads this on mount.
  fetchSessionRemoteControl: vi.fn().mockResolvedValue(
    { supported: true, enabled: false, live: false, session_url: '' },
  ),
  setSessionRemoteControl: vi.fn().mockResolvedValue({ ok: true, body: {} }),
  // The safeguard-flag banner above the composer reads this on mount.
  fetchSafeguardFallback: vi.fn().mockResolvedValue({ model: '', label: '' }),
  retryOnFallbackModel: vi.fn().mockResolvedValue({ ok: true, body: {} }),
}));
vi.mock('../hooks/useSessionStream.js', async (importActual) => {
  const actual = await importActual();
  return { ...actual, useSessionStream: vi.fn() };
});
// In-memory stand-in for IndexedDB (jsdom has none) so the durable
// queued-message path (queuedMessagesStore → idbStore) can be exercised.
const { _idbMem } = vi.hoisted(() => ({ _idbMem: new Map() }));
vi.mock('../utils/idbStore.js', () => ({
  idbGet: async (key) => _idbMem.get(key),
  idbSet: async (key, value) => { _idbMem.set(key, value); },
  idbDelete: async (key) => { _idbMem.delete(key); },
  _resetIdbConnection: () => {},
}));

import SessionDetail, {
  hasVisibleBubbles,
  lifecycleBanner,
} from './SessionDetail.jsx';
import { SESSION_LIFECYCLE, useSessionStream } from '../hooks/useSessionStream.js';
import {
  postChatMessage, startTaskChat, postSession, fetchSessionRemoteControl, setSessionRemoteControl,
  fetchSessionAgentMode, setSessionAgentMode, startChatFromHandoff,
  consultationRequest, fetchClaudeModels,
} from '../api.js';
import { ENTRY_SOURCE } from '../constants/entrySource.js';
import { CLAUDE_EVENT, CLAUDE_SYSTEM_SUBTYPE } from '../constants/claudeEvent.js';
import { BUBBLE_KIND } from '../constants/bubbleKind.js';
import { _resetQueuedMessagesStore, forgetQueuedMessages, readQueuedMessages, writeQueuedMessages } from '../utils/queuedMessagesStore.js';
import { writeSteerWhileWorking, _resetSteerWhileWorkingPref } from '../utils/composerSteerPref.js';
import { toast, toastResult } from '../stores/toastStore.js';
import { chatPermissionSlot } from '../stores/chatPermissionSlotStore.js';


describe('lifecycleBanner', () => {

  test('CONNECTING → "Connecting to session for {taskId}…"', () => {
    const banner = lifecycleBanner(SESSION_LIFECYCLE.CONNECTING, 'T1', false);
    expect(banner).toMatch(/connecting/i);
    expect(banner).toContain('T1');
  });

  test('STREAMING with no visible bubbles → "Connected — waiting…"', () => {
    const banner = lifecycleBanner(SESSION_LIFECYCLE.STREAMING, 'T1', false);
    expect(banner).toMatch(/waiting/i);
  });

  test('STREAMING WITH visible bubbles → null (banner suppressed)', () => {
    // Once chat content has arrived, the banner suppresses so the
    // operator reads the chat cleanly. This is the most important
    // banner behavior in normal use.
    const banner = lifecycleBanner(SESSION_LIFECYCLE.STREAMING, 'T1', true);
    expect(banner).toBeNull();
  });

  test('IDLE → explains kato will respawn when work arrives', () => {
    const banner = lifecycleBanner(SESSION_LIFECYCLE.IDLE, 'T1', false);
    expect(banner.toLowerCase()).toMatch(/kato.*re-spawns|kato.*resume/);
  });

  test('MISSING → tells operator there is no record', () => {
    // Specifically NOT the same as IDLE — operator must be able to
    // tell "no live subprocess but record exists" vs "no record at all".
    const banner = lifecycleBanner(SESSION_LIFECYCLE.MISSING, 'T1', false);
    expect(banner.toLowerCase()).toMatch(/no record/);
  });

  test('CLOSED → "(session ended)"', () => {
    const banner = lifecycleBanner(SESSION_LIFECYCLE.CLOSED, 'T1', false);
    expect(banner).toMatch(/ended/i);
  });

  test('unknown lifecycle → null (no rogue banner)', () => {
    expect(lifecycleBanner('weird-state', 'T1', false)).toBeNull();
    expect(lifecycleBanner(undefined, 'T1', false)).toBeNull();
  });
});


describe('hasVisibleBubbles', () => {

  test('empty entries → false', () => {
    expect(hasVisibleBubbles([])).toBe(false);
  });

  test('LOCAL-source entries always count as visible', () => {
    // User-typed bubbles + system audit bubbles.
    expect(hasVisibleBubbles([
      { source: ENTRY_SOURCE.LOCAL, kind: BUBBLE_KIND.USER, text: 'hi' },
    ])).toBe(true);
  });

  test('HISTORY-source entries always count as visible', () => {
    // Restart replay — drives the banner away on tab open.
    expect(hasVisibleBubbles([
      { source: ENTRY_SOURCE.HISTORY, raw: { type: CLAUDE_EVENT.USER } },
    ])).toBe(true);
  });

  test('SERVER ASSISTANT with text block counts as visible', () => {
    expect(hasVisibleBubbles([
      {
        source: ENTRY_SOURCE.SERVER,
        raw: {
          type: CLAUDE_EVENT.ASSISTANT,
          message: { content: [{ type: 'text', text: 'reply' }] },
        },
      },
    ])).toBe(true);
  });

  test('SERVER ASSISTANT with tool_use block counts as visible', () => {
    // tool_use bubbles render distinctly in EventLog so they
    // count for banner-suppression purposes.
    expect(hasVisibleBubbles([
      {
        source: ENTRY_SOURCE.SERVER,
        raw: {
          type: CLAUDE_EVENT.ASSISTANT,
          message: {
            content: [{ type: 'tool_use', id: 't1', name: 'Bash', input: {} }],
          },
        },
      },
    ])).toBe(true);
  });

  test('SERVER ASSISTANT with empty content does NOT count', () => {
    // Edge case: a malformed assistant event with no content blocks.
    expect(hasVisibleBubbles([
      {
        source: ENTRY_SOURCE.SERVER,
        raw: { type: CLAUDE_EVENT.ASSISTANT, message: { content: [] } },
      },
    ])).toBe(false);
  });

  test('SERVER USER events do NOT count (those are echo, banner stays)', () => {
    // The server echoes user messages back; until Claude replies,
    // banner stays "waiting…". Pinning this prevents a regression
    // where the banner vanishes the moment the operator sends.
    expect(hasVisibleBubbles([
      {
        source: ENTRY_SOURCE.SERVER,
        raw: { type: CLAUDE_EVENT.USER },
      },
    ])).toBe(false);
  });

  test('SERVER STREAM_EVENT does NOT count (mid-stream chunks)', () => {
    // Stream events are partial deltas; the corresponding ASSISTANT
    // event is what counts as a visible bubble.
    expect(hasVisibleBubbles([
      {
        source: ENTRY_SOURCE.SERVER,
        raw: { type: CLAUDE_EVENT.STREAM_EVENT },
      },
    ])).toBe(false);
  });

  test('SERVER permission_request / control_request / response do NOT count', () => {
    // Permission flow events render in the modal, not the chat
    // log proper. Banner stays "waiting…" until real content.
    for (const type of [
      CLAUDE_EVENT.PERMISSION_REQUEST,
      CLAUDE_EVENT.CONTROL_REQUEST,
      CLAUDE_EVENT.PERMISSION_RESPONSE,
    ]) {
      expect(hasVisibleBubbles([
        { source: ENTRY_SOURCE.SERVER, raw: { type } },
      ])).toBe(false);
    }
  });

  test('SERVER system non-init events do NOT count', () => {
    // The boot-time INIT system event paints a "session connected"
    // bubble that the operator should see; other system subtypes
    // are noise.
    expect(hasVisibleBubbles([
      {
        source: ENTRY_SOURCE.SERVER,
        raw: { type: CLAUDE_EVENT.SYSTEM, subtype: 'compact_summary' },
      },
    ])).toBe(false);
  });

  test('SERVER system INIT counts as visible', () => {
    expect(hasVisibleBubbles([
      {
        source: ENTRY_SOURCE.SERVER,
        raw: {
          type: CLAUDE_EVENT.SYSTEM,
          subtype: CLAUDE_SYSTEM_SUBTYPE.INIT,
        },
      },
    ])).toBe(true);
  });

  test('mixed list — any visible entry flips the result', () => {
    expect(hasVisibleBubbles([
      { source: ENTRY_SOURCE.SERVER, raw: { type: CLAUDE_EVENT.USER } },
      { source: ENTRY_SOURCE.SERVER, raw: { type: CLAUDE_EVENT.STREAM_EVENT } },
      {
        source: ENTRY_SOURCE.SERVER,
        raw: {
          type: CLAUDE_EVENT.ASSISTANT,
          message: { content: [{ type: 'text', text: 'reply' }] },
        },
      },
    ])).toBe(true);
  });
});


describe('SessionDetail — Hand over can delete the task here', () => {
  function _stream() {
    return {
      events: [], lifecycle: SESSION_LIFECYCLE.STREAMING, turnInFlight: false, turnsCompleted: 0,
      pendingPermission: null, lastEventAt: 0, appendLocalEvent: vi.fn(), markTurnBusy: vi.fn(),
      reconnect: vi.fn(), resetChat: vi.fn(), dismissPermission: vi.fn(),
    };
  }

  test('the delete handed in is the header\'s', () => {
    useSessionStream.mockReturnValue(_stream());
    const onForgetTask = vi.fn();
    render(<SessionDetail session={{ task_id: 'HO-1', agent_backend: 'claude' }} onForgetTask={onForgetTask} />);
    fireEvent.click(screen.getByRole('button', { name: 'mock-remove-task' }));
    expect(onForgetTask).toHaveBeenCalledWith('HO-1');
  });

  test('no delete handed in: the header gets none', () => {
    useSessionStream.mockReturnValue(_stream());
    render(<SessionDetail session={{ task_id: 'HO-1', agent_backend: 'claude' }} />);
    expect(screen.queryByRole('button', { name: 'mock-remove-task' })).toBeNull();
  });
});


describe('SessionDetail — working indicator placement', () => {

  function _stream(overrides = {}) {
    return {
      events: [],
      lifecycle: SESSION_LIFECYCLE.STREAMING,
      turnInFlight: true,
      // Turns that have actually ENDED. The queue drains on THIS advancing,
      // not on ``turnInFlight`` falling — a lifecycle reset (waking a
      // sleeping session) also clears the flag, and reading that as "a turn
      // ended" emptied a whole queue in one go.
      turnsCompleted: 0,
      pendingPermission: null,
      lastEventAt: 0,
      appendLocalEvent: vi.fn(),
      markTurnBusy: vi.fn(),
      reconnect: vi.fn(),
      resetChat: vi.fn(),
      dismissPermission: vi.fn(),
      ...overrides,
    };
  }

  test('the plus button configures a consultant thread and saves its answer without sending a regular chat turn', async () => {
    useSessionStream.mockReturnValue(_stream({ turnInFlight: false }));
    const state = { participants: [], master: null, running: false, turns: [] };
    const body = { consultation: state, backends: ['claude', 'codex'], workspace_ready: true };
    const onOpenPlan = vi.fn();
    consultationRequest.mockImplementation(async (task, options) => {
      if (options?.method === 'PUT') { Object.assign(state, options.body, { master: 0 }); }
      if (options?.method === 'PATCH') { state.name = options.body.name; }
      if (options?.body?.review_of) {
        state.turns.push({
          id: 'reviewed-turn', question: 'Plan this change', answer: 'The revised plan', changes: 'Added verification.',
          review_of: options.body.review_of, master: state.participants[state.master], pending: false,
          replies: [{ backend: 'claude', model: 'claude-version-a', text: 'Check verification', error: '' }],
          decisions: [{ id: 1, proposal: 'Verify the migration', status: 'unresolved',
            support: 1, oppose: 1, insufficient: 0, missing: 0,
            reasons: [{ position: 'oppose', reason: 'Rollback needs a test.' }] }],
        });
      } else if (options?.method === 'POST' && !options.plan) {
        state.turns.push({
          id: 'turn-one', question: options.body.question, answer: 'The combined plan',
          master: state.participants[state.master], pending: false, error: '',
          replies: [{ backend: 'claude', model: 'claude-version-a', text: 'First opinion', error: '' }],
        });
      }
      return { ok: true, body: { ...body, consultation: { ...state } } };
    });
    try {
      render(<SessionDetail session={{ task_id: 'CONSULT-1', agent_backend: 'claude' }} onOpenPlan={onOpenPlan} />);
      fireEvent.click(screen.getByRole('button', { name: 'Set up Multi Chat Consultant' }));
      expect(screen.getByRole('dialog', { name: 'Multi Chat Consultant' })).toBeInTheDocument();
      const save = screen.getByRole('button', { name: 'Save and open chat' });
      expect(save).toBeDisabled();

      for (const [row, model] of [[1, 'claude-version-a'], [2, 'claude-version-b']]) {
        fireEvent.click(screen.getByRole('button', { name: `Agent ${row}` }));
        fireEvent.click(await screen.findByRole('menuitemradio', { name: 'Claude' }));
        fireEvent.change(screen.getByRole('combobox', { name: `Model version ${row}` }), { target: { value: model } });
      }
      expect(fetchClaudeModels).toHaveBeenCalledTimes(1);
      expect(save).toBeEnabled();
      expect(screen.queryByRole('radio', { name: /lead/ })).not.toBeInTheDocument();
      fireEvent.click(save);
      const tab = await screen.findByRole('tab', { name: 'Consultant' });
      expect(tab).toHaveAttribute('aria-selected', 'true');
      expect(consultationRequest).toHaveBeenCalledWith('CONSULT-1', {
        method: 'PUT', body: { participants: [
          { backend: 'claude', model: 'claude-version-a' }, { backend: 'claude', model: 'claude-version-b' },
        ] },
      });
      fireEvent.click(screen.getByRole('button', { name: 'Rename consultation' }));
      fireEvent.change(screen.getByRole('textbox', { name: 'Consultation name' }), { target: { value: 'Migration review' } });
      fireEvent.click(screen.getByRole('button', { name: 'Save consultation name' }));
      expect(await screen.findByRole('tab', { name: 'Migration review' })).toHaveAttribute('aria-selected', 'true');
      const regularPosts = postChatMessage.mock.calls.length;
      fireEvent.change(screen.getByRole('textbox', { name: 'Question for consultants' }), { target: { value: 'Plan this change' } });
      fireEvent.click(screen.getByRole('button', { name: 'Ask models' }));
      expect(await screen.findByText('The combined plan')).toBeInTheDocument();
      expect(screen.getByText('Plan this change').closest('.chat-sticky-prompt')).toHaveTextContent(/you asked/i);
      expect(screen.getByText('Individual replies (1)')).toBeInTheDocument();
      const writeText = vi.fn().mockResolvedValue(undefined);
      const clipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
      Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
      try {
        fireEvent.click(screen.getByRole('button', { name: 'Copy response' }));
        await waitFor(() => expect(writeText).toHaveBeenCalledWith('The combined plan'));
        screen.getByText('Individual replies (1)').closest('details').open = true;
        screen.getByText('Claude · claude-version-a').closest('details').open = true;
        fireEvent.click(screen.getByRole('button', { name: 'Copy reply from Claude · claude-version-a' }));
        await waitFor(() => expect(writeText).toHaveBeenCalledWith('First opinion'));
      } finally {
        if (clipboard) { Object.defineProperty(navigator, 'clipboard', clipboard); }
        else { delete navigator.clipboard; }
      }
      expect(postChatMessage).toHaveBeenCalledTimes(regularPosts);
      fireEvent.click(screen.getByRole('button', { name: 'Save as plan' }));
      await waitFor(() => expect(onOpenPlan).toHaveBeenCalledWith('CONSULT-1'));
      expect(consultationRequest).toHaveBeenCalledWith('CONSULT-1', {
        method: 'POST', plan: true, body: { turn_id: 'turn-one', replace: false },
      });
      fireEvent.click(screen.getByRole('button', { name: 'Review again' }));
      expect(await screen.findByText('The revised plan')).toBeInTheDocument();
      expect(screen.getByText('The combined plan')).toBeInTheDocument();
      expect(screen.getByText('Added verification.')).toBeInTheDocument();
      expect(screen.getByRole('heading', { name: 'Unresolved' })).toBeInTheDocument();
      expect(screen.getByText('Verify the migration')).toBeInTheDocument();
      expect(screen.getByText('1 support · 1 oppose · 0 insufficient · 0 missing')).toBeInTheDocument();
      expect(consultationRequest).toHaveBeenCalledWith('CONSULT-1', {
        method: 'POST', body: { review_of: 'turn-one' },
      });

      // Change models from the Consultant's own header: the saved models
      // come prefilled, a third is added, and the conversation stays.
      fireEvent.click(screen.getByRole('button', { name: 'Change models' }));
      expect(screen.getByRole('combobox', { name: 'Model version 2' })).toHaveValue('claude-version-b');
      expect(screen.getByText(/Your questions and answers stay/)).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Add model' }));
      fireEvent.click(screen.getByRole('button', { name: 'Agent 3' }));
      fireEvent.click(await screen.findByRole('menuitemradio', { name: 'Codex' }));
      fireEvent.click(screen.getByRole('button', { name: 'Save models' }));
      await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Multi Chat Consultant' })).toBeNull());
      expect(consultationRequest).toHaveBeenCalledWith('CONSULT-1', {
        method: 'PUT', body: { participants: [
          { backend: 'claude', model: 'claude-version-a' }, { backend: 'claude', model: 'claude-version-b' },
          { backend: 'codex', model: '' },
        ] },
      });
      expect(await screen.findByText(/3 models: .*Codex/)).toBeInTheDocument();
      expect(screen.getByText('The revised plan')).toBeInTheDocument();
      fireEvent.click(screen.getByRole('tab', { name: 'Claude' }));
      expect(screen.queryByRole('region', { name: 'Consultation chat' })).not.toBeInTheDocument();
    } finally {
      consultationRequest.mockReset().mockResolvedValue({ ok: true, body: {} });
    }
  });

  test('indicator is the trailing entry INSIDE the scrollable log', async () => {
    // The reported bug: the indicator floated as an overlay and the
    // chat scrolled through it, colliding with the transcript. It is
    // now passed as EventLog's ``footer`` so it renders as the last
    // entry inside #event-log — part of the messages, scrollable —
    // never a floating overlay (no .composer-dock anymore).
    useSessionStream.mockReturnValue(_stream({ turnInFlight: true }));

    const { container } = render(
      <SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />,
    );

    const log = await waitFor(() => {
      const el = container.querySelector('#event-log');
      expect(el).toBeInTheDocument();
      return el;
    });
    const indicator = container.querySelector('.working-indicator');
    expect(indicator).toBeInTheDocument();
    // Lives inside the scroll container, NOT in a floating dock.
    expect(log.contains(indicator)).toBe(true);
    expect(container.querySelector('.composer-dock')).toBeNull();
    // Composer is a separate sibling AFTER the log, not its child.
    const composer = container.querySelector('#message-form');
    expect(composer).toBeInTheDocument();
    expect(log.contains(composer)).toBe(false);
  });

  test('the approval ask is part of the transcript, before the indicator', async () => {
    // Reported: the in-chat approval card floated over the chat above the
    // composer, hiding what the agent had said, and the operator could not
    // scroll up to read it. Its slot is now an entry INSIDE the scrolling
    // log — right after the transcript, before the working indicator — and
    // it announces itself so the ask is portaled into it.
    useSessionStream.mockReturnValue(_stream({ turnInFlight: true }));

    const { container, unmount } = render(
      <SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />,
    );

    const log = await waitFor(() => {
      const el = container.querySelector('#event-log');
      expect(el).toBeInTheDocument();
      return el;
    });
    const slot = container.querySelector('#chat-permission-slot');
    expect(log.contains(slot)).toBe(true);
    const indicator = container.querySelector('.working-indicator');
    expect(slot.compareDocumentPosition(indicator) & Node.DOCUMENT_POSITION_FOLLOWING)
      .toBeTruthy();
    // Exactly one slot, and it is the one the ask is drawn into.
    expect(container.querySelectorAll('#chat-permission-slot')).toHaveLength(1);
    expect(chatPermissionSlot.current()).toBe(slot);

    unmount();
    expect(chatPermissionSlot.current()).toBeNull();
  });

  test('no indicator in the log when no turn is in flight', async () => {
    // WorkingIndicator returns null when inactive — the log then has
    // no trailing indicator entry. Exercises the footer=null path.
    useSessionStream.mockReturnValue(_stream({ turnInFlight: false }));

    const { container } = render(
      <SessionDetail session={{ task_id: 'T2' }} />,
    );

    await waitFor(() => {
      expect(container.querySelector('#event-log')).toBeInTheDocument();
    });
    expect(container.querySelector('.working-indicator')).toBeNull();
    expect(container.querySelector('#message-form')).toBeInTheDocument();
  });

  test('stalled indicator "continue" nudge sends a continue message', async () => {
    // Covers the footer indicator's onContinue closure: it goes
    // stalled after >180s of silence and shows a "send continue"
    // button; clicking it must drive SessionDetail.onSendMessage
    // ('continue') — optimistic local echo, turn marked busy, POST.
    const stream = _stream({
      turnInFlight: true,
      lastEventAt: Date.now() - 200_000,
    });
    useSessionStream.mockReturnValue(stream);

    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    const nudge = await screen.findByRole('button', { name: /continue/i });
    fireEvent.click(nudge);

    expect(stream.markTurnBusy).toHaveBeenCalledWith(true);
    await waitFor(() => {
      expect(postChatMessage).toHaveBeenCalledWith('T1', 'continue', [], 'claude');
    });
  });

  test('renders the placeholder (no log) when no session is bound', () => {
    useSessionStream.mockReturnValue(_stream());
    const { container } = render(<SessionDetail session={null} />);
    expect(container.querySelector('#session-placeholder')).toBeInTheDocument();
    expect(container.querySelector('#event-log')).toBeNull();
    expect(container.querySelector('.working-indicator')).toBeNull();
  });
});


describe('SessionDetail — outgoing message queue', () => {

  // The per-task queue store is module-level (survives remounts by design), so
  // reset it (and the durable IDB stand-in) between cases to keep them isolated.
  beforeEach(() => {
    _resetQueuedMessagesStore();
    _idbMem.clear();
    // Default the composer "steer while working" pref back on so every case
    // starts from the queue-on-mid-turn behavior unless it opts out.
    try { localStorage.clear(); } catch (_) { /* jsdom */ }
    _resetSteerWhileWorkingPref();
  });

  function _stream(overrides = {}) {
    return {
      events: [],
      lifecycle: SESSION_LIFECYCLE.STREAMING,
      turnInFlight: false,
      pendingPermission: null,
      lastEventAt: 0,
      appendLocalEvent: vi.fn(),
      markTurnBusy: vi.fn(),
      reconnect: vi.fn(),
      resetChat: vi.fn(),
      dismissPermission: vi.fn(),
      ...overrides,
    };
  }

  test('the Code review prompt goes to the FOCUSED tab', async () => {
    // It routes through the composer send path (onSendPrompt →
    // onSendMessage) on purpose — so it wakes a sleeping session and queues
    // mid-turn. That also means it must carry the same tab the composer
    // does: asking Codex for a review must not send the prompt to Claude.
    postChatMessage.mockClear();
    useSessionStream.mockReturnValue(_stream({ turnInFlight: false }));
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    await waitFor(() => expect(activeBackendStore.get('T1')).toBe('claude'));
    act(() => { activeBackendStore.set('T1', 'codex'); });

    // The header's Code review button calls onSendPrompt with the stored
    // prompt; drive the same entry point.
    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));

    await waitFor(() => {
      const call = postChatMessage.mock.calls.at(-1);
      expect(call[3]).toBe('codex');
    });
  });

  test('idle: a sent message is delivered immediately', async () => {
    postChatMessage.mockClear();
    useSessionStream.mockReturnValue(_stream({ turnInFlight: false }));
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));

    await waitFor(() => {
      expect(postChatMessage).toHaveBeenCalledWith('T1', 'hello', [], 'claude');
    });
  });

  test('mid-turn: a sent message is QUEUED, not delivered', async () => {
    postChatMessage.mockClear();
    const stream = _stream({ turnInFlight: true });
    useSessionStream.mockReturnValue(stream);
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));

    // Held — no POST while Claude is working.
    expect(postChatMessage).not.toHaveBeenCalled();
    // The queued item shows up in the persistent floating list
    // above the composer (replaces the earlier transient "⏳
    // queued" system bubble). Operator can see what's stacked up
    // and click Steer / Remove on each.
    expect(screen.getByText('hello')).toBeInTheDocument();
    expect(screen.getByRole('list', { name: /queued messages/i }))
      .toBeInTheDocument();
  });

  test('mid-turn with steer OFF: a sent message is delivered IMMEDIATELY, not queued', async () => {
    // "Send immediately" mode (Settings → Chat) — like Claude Code in VS Code:
    // a message sent while Claude is working goes straight to the live session
    // mid-turn instead of waiting in the queue.
    postChatMessage.mockClear();
    writeSteerWhileWorking(false);
    const stream = _stream({ turnInFlight: true });
    useSessionStream.mockReturnValue(stream);
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));

    // Delivered right away despite the turn being in flight...
    await waitFor(() => {
      expect(postChatMessage).toHaveBeenCalledWith('T1', 'hello', [], 'claude');
    });
    // ...and NOT parked in the queue list.
    expect(screen.queryByRole('list', { name: /queued messages/i }))
      .not.toBeInTheDocument();
  });

  test('clicking Remove drops a queued message without sending it', async () => {
    postChatMessage.mockClear();
    const stream = _stream({ turnInFlight: true });
    useSessionStream.mockReturnValue(stream);
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));
    expect(screen.getByText('hello')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /remove queued/i }));
    // Row gone; no POST happened.
    expect(screen.queryByText('hello')).not.toBeInTheDocument();
    expect(postChatMessage).not.toHaveBeenCalled();
  });

  test('clicking Steer delivers the queued message IMMEDIATELY mid-turn', async () => {
    // The "steer" affordance: even though Claude is in-flight, the
    // operator can promote a queued item to fire right now (instead
    // of waiting for the current turn to end). Useful for
    // course-correction without manual stop+restart.
    postChatMessage.mockClear();
    const stream = _stream({ turnInFlight: true });
    useSessionStream.mockReturnValue(stream);
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));
    expect(postChatMessage).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: /steer/i }));

    await waitFor(() => {
      expect(postChatMessage).toHaveBeenCalledWith('T1', 'hello', [], 'claude');
    });
    // Steered item is removed from the queue (one-shot).
    expect(screen.queryByText('hello')).not.toBeInTheDocument();
  });

  test('a rejected queued screenshot stays available for retry', async () => {
    const images = [{ media_type: 'image/png', data: 'AAAA' }];
    const item = { id: 'p1', text: 'Match it', images, queuedAt: 1 };
    writeQueuedMessages('T1', [item]);
    postChatMessage.mockResolvedValueOnce({ ok: false, error: 'offline' });
    useSessionStream.mockReturnValue(_stream({ turnInFlight: true, turnsCompleted: 0 }));
    const session = { task_id: 'T1', agent_backend: 'claude' };
    const { rerender } = render(<SessionDetail session={session} />);
    useSessionStream.mockReturnValue(_stream({ turnInFlight: false, turnsCompleted: 1 }));
    rerender(<SessionDetail session={session} />);
    await waitFor(() => expect(postChatMessage).toHaveBeenCalledWith('T1', 'Match it', images, 'claude'));
    await waitFor(() => expect(readQueuedMessages('T1')).toEqual([item]));
  });

  test('the queued message flushes when the turn finishes', async () => {
    postChatMessage.mockClear();
    const busy = _stream({ turnInFlight: true, turnsCompleted: 0 });
    // A turn ENDING is the counter advancing — not merely the flag dropping.
    const idle = _stream({ turnInFlight: false, turnsCompleted: 1 });

    useSessionStream.mockReturnValue(busy);
    const { rerender } = render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));
    expect(postChatMessage).not.toHaveBeenCalled();

    // Turn ends → flush effect delivers the held message exactly once.
    useSessionStream.mockReturnValue(idle);
    rerender(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    await waitFor(() => {
      expect(postChatMessage).toHaveBeenCalledWith('T1', 'hello', [], 'claude');
    });
    expect(postChatMessage).toHaveBeenCalledTimes(1);
    expect(idle.markTurnBusy).toHaveBeenCalledWith(true);
  });

  test('one Stop holds queued messages through a late result until explicit Resume', async () => {
    postChatMessage.mockClear();
    postSession.mockClear();
    let finishStop;
    postSession.mockImplementationOnce(() => new Promise((resolve) => { finishStop = resolve; }));
    const busy = _stream({ turnInFlight: true, turnsCompleted: 0 });
    const idle = _stream({ turnInFlight: false, turnsCompleted: 1, markStopped: vi.fn() });
    useSessionStream.mockReturnValue(busy);
    const session = { task_id: 'T1', agent_backend: 'claude' };
    const { rerender } = render(<SessionDetail session={session} />);
    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));
    const stop = screen.getByRole('button', { name: 'mock-stop' });
    fireEvent.click(stop);
    expect(stop).toBeDisabled();
    fireEvent.click(stop);
    expect(postSession).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button', { name: /steer/i })).toBeDisabled();

    useSessionStream.mockReturnValue(idle);
    rerender(<SessionDetail session={session} />);
    expect(postChatMessage).not.toHaveBeenCalled();
    await act(async () => { finishStop({ ok: true }); });
    expect(idle.markStopped).toHaveBeenCalledTimes(1);
    expect(readQueuedMessages('T1')).toHaveLength(1);

    fireEvent.click(screen.getByRole('button', { name: 'mock-resume' }));
    await waitFor(() => expect(postChatMessage).toHaveBeenCalledTimes(1));
    useSessionStream.mockReturnValue(_stream({ turnsCompleted: 2 }));
    rerender(<SessionDetail session={session} />);
    await waitFor(() => expect(postChatMessage).toHaveBeenCalledTimes(2));
    expect(postChatMessage).toHaveBeenLastCalledWith('T1', 'hello', [], 'claude');
  });
  test('waking a sleeping session does NOT empty the queue', async () => {
    // The reported bug: six queued prompts consumed in one go — "i gave him
    // review a couple of time and he consumes all of the prompts… we have
    // queue, i didnt steer them, so do them one by one".
    //
    // The drain used to watch ``turnInFlight`` fall from true to false. That
    // flag is ALSO cleared by a lifecycle reset, which is exactly what
    // delivering a message to a sleeping session causes — so every delivery
    // manufactured another "turn ended" and released the next message.
    //
    // ``turnsCompleted`` does not move, so nothing is released.
    postChatMessage.mockClear();
    const busy = _stream({ turnInFlight: true, turnsCompleted: 3 });
    useSessionStream.mockReturnValue(busy);
    const { rerender } = render(
      <SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));
    expect(screen.getByText('hello')).toBeInTheDocument();

    // The flag drops WITHOUT a turn completing (lifecycle reset).
    useSessionStream.mockReturnValue(
      _stream({ turnInFlight: false, turnsCompleted: 3 }),
    );
    rerender(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    await Promise.resolve();
    expect(postChatMessage).not.toHaveBeenCalled();
    expect(screen.getByText('hello')).toBeInTheDocument();
  });

  test('each completed turn releases exactly ONE queued message', async () => {
    // "so do them one by one" — two queued, two turn completions, two sends,
    // in order, never both at once.
    postChatMessage.mockClear();
    useSessionStream.mockReturnValue(
      _stream({ turnInFlight: true, turnsCompleted: 0 }),
    );
    const { rerender } = render(
      <SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));
    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));

    useSessionStream.mockReturnValue(
      _stream({ turnInFlight: false, turnsCompleted: 1 }),
    );
    rerender(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    await waitFor(() => {
      expect(postChatMessage).toHaveBeenCalledTimes(1);
    });

    useSessionStream.mockReturnValue(
      _stream({ turnInFlight: false, turnsCompleted: 2 }),
    );
    rerender(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    await waitFor(() => {
      expect(postChatMessage).toHaveBeenCalledTimes(2);
    });
  });

  test('a chat switch DISCARDS queued messages instead of flushing them into the new chat', async () => {
    // BLOCKER regression: switching chats kills the live subprocess, which
    // flips turnInFlight true→false — the same falling edge a normal turn
    // end produces. Without the pending guard, the flush effect delivered
    // a message written for the OLD conversation as the opener of the
    // fresh/resumed chat.
    postChatMessage.mockClear();
    const busy = _stream({ turnInFlight: true });
    useSessionStream.mockReturnValue(busy);
    const { rerender } = render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));  // queues 'hello'
    expect(screen.getByText('hello')).toBeInTheDocument();

    // ChatsMenu arms the pending flag BEFORE its POST fires…
    fireEvent.click(screen.getByRole('button', { name: 'mock-chat-pending' }));
    // …then the backend kill produces the falling edge. NO flush.
    const killed = _stream({ turnInFlight: false });
    useSessionStream.mockReturnValue(killed);
    rerender(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    await Promise.resolve();
    expect(postChatMessage).not.toHaveBeenCalled();

    // POST resolves → onChatChanged wipes the transcript AND the queue,
    // echoing the discarded text in the notice bubble.
    fireEvent.click(screen.getByRole('button', { name: 'mock-chat-changed' }));
    expect(killed.resetChat).toHaveBeenCalled();
    expect(screen.queryByRole('list', { name: /queued messages/i }))
      .not.toBeInTheDocument();
    // The dropped texts surface in a TOAST (always visible), not buried
    // at the top of a replayed transcript.
    expect(toast.show).toHaveBeenCalledWith(expect.objectContaining({
      title: expect.stringContaining('Discarded 1 queued message'),
      message: expect.stringContaining('hello'),
    }));
    // The DURABLE copy is wiped imperatively too — a discard that only
    // touched React state would resurrect the queue if the component had
    // unmounted mid-POST (tab switch during the chat switch).
    expect(readQueuedMessages('T1')).toEqual([]);
    // Later turn ends still flush nothing — the queue is gone.
    useSessionStream.mockReturnValue(_stream({ turnInFlight: true }));
    rerender(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    useSessionStream.mockReturnValue(_stream({ turnInFlight: false }));
    rerender(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    await Promise.resolve();
    expect(postChatMessage).not.toHaveBeenCalled();
  });

  test('switching tasks drops the pending queue (no cross-task send)', async () => {
    postChatMessage.mockClear();
    const busy = _stream({ turnInFlight: true });
    useSessionStream.mockReturnValue(busy);
    const { rerender } = render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));

    // Switch to a different task, then that task's turn goes idle.
    const idleOther = _stream({ turnInFlight: false });
    useSessionStream.mockReturnValue(idleOther);
    rerender(<SessionDetail session={{ task_id: 'T2' }} />);

    // T1's queued message must NOT be delivered into T2.
    await Promise.resolve();
    expect(postChatMessage).not.toHaveBeenCalled();
  });

  test('Edit removes a queued message only once the composer accepts it', () => {
    useSessionStream.mockReturnValue(_stream({ turnInFlight: true }));
    const editQueued = vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true);
    const composerRef = { current: { editQueued } };
    render(<SessionDetail session={{ task_id: 'T1' }} composerRef={composerRef} />);
    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));
    const edit = screen.getByRole('button', { name: 'Edit queued message' });
    fireEvent.click(edit);
    expect(editQueued).toHaveBeenCalledWith(expect.objectContaining({ text: 'hello', images: [] }));
    expect(readQueuedMessages('T1')).toHaveLength(1);
    fireEvent.click(edit);
    expect(readQueuedMessages('T1')).toEqual([]);
    expect(screen.queryByRole('list', { name: 'Queued messages' })).toBeNull();
  });

  test('queued/steer messages SURVIVE leaving and returning to a task (reported bug)', async () => {
    // Regression for "steer messages disappear when moving between tasks".
    // SessionDetail is keyed per task in the real app, so switching tabs fully
    // UNMOUNTS it and drops all local React state — the queue must be restored
    // from the module-level store on return, not start empty.
    postChatMessage.mockClear();
    useSessionStream.mockReturnValue(_stream({ turnInFlight: true }));

    // Queue a steer message on T1 mid-turn.
    const { unmount } = render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));
    expect(screen.getByText('hello')).toBeInTheDocument();

    // Leave T1 entirely (true unmount, as a real tab switch does).
    unmount();
    expect(screen.queryByText('hello')).not.toBeInTheDocument();

    // Return to T1: a brand-new SessionDetail instance must restore the queue.
    useSessionStream.mockReturnValue(_stream({ turnInFlight: true }));
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    expect(screen.getByText('hello')).toBeInTheDocument();
    expect(screen.getByRole('list', { name: /queued messages/i }))
      .toBeInTheDocument();
    // And it was never sent during the round trip.
    expect(postChatMessage).not.toHaveBeenCalled();
  });

  test('queue (incl. images) is restored from IndexedDB after a full page reload', async () => {
    // A page reload wipes the in-memory Map (cold store), so the queue — and
    // any pasted images its items carry — must come back from the durable IDB
    // backup. Simulate: IDB holds T1's queue, the Map is cold.
    _resetQueuedMessagesStore();
    _idbMem.set('kato.queued-messages.T1', [
      {
        id: 'q1',
        text: 'steer with a screenshot',
        images: [{ media_type: 'image/png', data: 'AAAA' }],
        queuedAt: 1,
      },
    ]);
    useSessionStream.mockReturnValue(_stream({ turnInFlight: true }));

    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    // Hydration is async (IndexedDB) — the queued item appears once it lands.
    expect(await screen.findByText(/steer with a screenshot/)).toBeInTheDocument();
    expect(screen.getByRole('list', { name: /queued messages/i }))
      .toBeInTheDocument();
  });

  test('forgetting a task purges its durable queue entry (no orphaned IDB image blob)', async () => {
    _resetQueuedMessagesStore();
    _idbMem.set('kato.queued-messages.T1', [
      { id: 'q1', text: 'x', images: [{ media_type: 'image/png', data: 'AAAA' }], queuedAt: 1 },
    ]);
    await forgetQueuedMessages('T1');
    expect(_idbMem.has('kato.queued-messages.T1')).toBe(false);
  });

  test('spawned response: posts a "resumed" note and reconnects', async () => {
    postChatMessage.mockClear();
    postChatMessage.mockResolvedValueOnce({ ok: true, body: { status: 'spawned' } });
    const stream = _stream({ turnInFlight: false });
    useSessionStream.mockReturnValue(stream);
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));

    await waitFor(() => {
      expect(stream.reconnect).toHaveBeenCalled();
    });
    expect(stream.appendLocalEvent).toHaveBeenCalledWith(
      expect.objectContaining({ text: expect.stringContaining('resumed') }),
    );
  });

  test('a deleted chat offers a new one, started only by the button', async () => {
    postChatMessage.mockResolvedValueOnce({ ok: false, error: 'gone', chatHistoryGone: true });
    startTaskChat.mockClear();
    const stream = _stream({ turnInFlight: false });
    useSessionStream.mockReturnValue(stream);
    const session = { task_id: 'T1', agent_backend: 'claude' };
    const { unmount } = render(<SessionDetail session={session} />);
    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));
    const gone = expect.objectContaining({ historyGoneFor: 'claude' });
    await waitFor(() => { expect(stream.appendLocalEvent).toHaveBeenCalledWith(gone); });

    // Leaving the task and coming back: only the chat's entries are kept.
    unmount();
    const back = _stream({ turnInFlight: false, events: stream.appendLocalEvent.mock.calls.map(([entry]) => entry) });
    useSessionStream.mockReturnValue(back);
    render(<SessionDetail session={session} />);
    const start = screen.getByRole('button', { name: 'Start new chat' });
    expect(startTaskChat).not.toHaveBeenCalled();

    fireEvent.click(start);
    await waitFor(() => { expect(back.resetChat).toHaveBeenCalled(); });
    expect(startTaskChat).toHaveBeenCalledWith('T1', '', 'claude');
  });

  test('failed send: error bubble + turn un-marked busy', async () => {
    postChatMessage.mockClear();
    postChatMessage.mockResolvedValueOnce({ ok: false, error: 'boom' });
    const stream = _stream({ turnInFlight: false });
    useSessionStream.mockReturnValue(stream);
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));

    await waitFor(() => {
      expect(stream.appendLocalEvent).toHaveBeenCalledWith(
        expect.objectContaining({ text: expect.stringContaining('send failed: boom') }),
      );
    });
    // Failure releases the busy flag so the operator can retry.
    expect(stream.markTurnBusy).toHaveBeenCalledWith(false);
  });

  test('resume delivers directly (bypasses the queue, even mid-turn)', async () => {
    postChatMessage.mockClear();
    // Mid-turn: a normal composer send would QUEUE — resume must not.
    const stream = _stream({ turnInFlight: true });
    useSessionStream.mockReturnValue(stream);
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    fireEvent.click(screen.getByRole('button', { name: 'mock-resume' }));

    await waitFor(() => {
      expect(postChatMessage).toHaveBeenCalledWith(
        'T1', 'Please continue from where you left off.', [], 'claude',
      );
    });
  });
});


describe('SessionDetail — permission dialog auto-reconnect', () => {

  function _stream(overrides = {}) {
    return {
      events: [],
      lifecycle: SESSION_LIFECYCLE.IDLE,
      turnInFlight: false,
      pendingPermission: null,
      lastEventAt: 0,
      appendLocalEvent: vi.fn(),
      markTurnBusy: vi.fn(),
      reconnect: vi.fn(),
      resetChat: vi.fn(),
      dismissPermission: vi.fn(),
      ...overrides,
    };
  }

  function _render(stream, props = {}) {
    useSessionStream.mockReturnValue(stream);
    return render(
      <SessionDetail
        session={{ task_id: 'T1', agent_backend: 'claude' }}
        needsAttention={false}
        onPendingPermissionChange={vi.fn()}
        {...props}
      />,
    );
  }

  test('reconnects when attention rises while the SSE is closed (idle)', () => {
    // The bug: a permission request lands while the operator is
    // already on this tab; the per-task SSE was closed on idle so
    // pendingPermission never updates and the dialog never shows
    // until a manual tab re-click. Attention rising must auto-reopen.
    const stream = _stream({ lifecycle: SESSION_LIFECYCLE.IDLE });
    const { rerender } = _render(stream, { needsAttention: false });
    expect(stream.reconnect).not.toHaveBeenCalled();

    rerender(
      <SessionDetail
        session={{ task_id: 'T1', agent_backend: 'claude' }}
        needsAttention
        onPendingPermissionChange={vi.fn()}
      />,
    );
    expect(stream.reconnect).toHaveBeenCalledTimes(1);
  });

  test('waits for idle when attention arrives before the stream sleeps', () => {
    const stream = _stream({ lifecycle: SESSION_LIFECYCLE.STREAMING });
    const { rerender } = _render(stream, { needsAttention: false });
    rerender(
      <SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} needsAttention />,
    );
    expect(stream.reconnect).not.toHaveBeenCalled();

    const idleStream = { ...stream, lifecycle: SESSION_LIFECYCLE.IDLE };
    useSessionStream.mockReturnValue(idleStream);
    rerender(
      <SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} needsAttention />,
    );
    expect(stream.reconnect).toHaveBeenCalledTimes(1);
  });

  test('does not reconnect IMMEDIATELY when STREAMING (lets the live event arrive)', () => {
    // A live SSE should deliver the request; reconnecting at once would be
    // a needless reset on the common poll-wins-the-race case.
    const stream = _stream({ lifecycle: SESSION_LIFECYCLE.STREAMING });
    const { rerender } = _render(stream, { needsAttention: false });
    rerender(
      <SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} needsAttention />,
    );
    rerender(
      <SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} needsAttention />,
    );
    expect(stream.reconnect).not.toHaveBeenCalled();
  });

  test('reconnects after a grace when STREAMING but the pending ask never arrives', () => {
    // The "dialog feels stuck" bug: the EventSource dropped silently (still
    // marked STREAMING), the server says a permission is pending, but we never
    // got it. After a grace we reconnect to replay it — no manual refresh.
    vi.useFakeTimers();
    try {
      const stream = _stream({ lifecycle: SESSION_LIFECYCLE.STREAMING });
      const { rerender } = _render(stream, { needsAttention: false });
      rerender(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} needsAttention />);
      expect(stream.reconnect).not.toHaveBeenCalled();
      vi.advanceTimersByTime(2000);
      expect(stream.reconnect).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  test('does NOT reconnect when a permission is already pending', () => {
    const stream = _stream({
      lifecycle: SESSION_LIFECYCLE.IDLE,
      pendingPermission: { type: 'permission_request', request_id: 'r1' },
    });
    const { rerender } = _render(stream, { needsAttention: false });
    rerender(
      <SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} needsAttention />,
    );
    expect(stream.reconnect).not.toHaveBeenCalled();
  });

  test('reconnects once per rising edge, not on every re-render', () => {
    const stream = _stream({ lifecycle: SESSION_LIFECYCLE.IDLE });
    const { rerender } = _render(stream, { needsAttention: false });
    const withAttention = (
      <SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} needsAttention />
    );
    rerender(withAttention);          // false → true: rising edge
    rerender(withAttention);          // still true: no new edge
    rerender(withAttention);
    expect(stream.reconnect).toHaveBeenCalledTimes(1);
  });
});


describe('SessionDetail — task header is hoisted to the global slot', () => {

  function _stream(overrides = {}) {
    return {
      events: [], lifecycle: SESSION_LIFECYCLE.STREAMING, turnInFlight: false,
      pendingPermission: null, lastEventAt: 0,
      appendLocalEvent: vi.fn(), markTurnBusy: vi.fn(),
      reconnect: vi.fn(), dismissPermission: vi.fn(), ...overrides,
    };
  }

  test('portals SessionHeader into #task-header-slot when present', async () => {
    useSessionStream.mockReturnValue(_stream());
    const slot = document.createElement('div');
    slot.id = 'task-header-slot';
    document.body.appendChild(slot);
    try {
      const { container } = render(
        <SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />,
      );
      const header = await screen.findByTestId('session-header');
      // Rendered into the global slot, NOT inside the chat pane.
      expect(slot.contains(header)).toBe(true);
      expect(container.querySelector('#session-detail').contains(header))
        .toBe(false);
    } finally {
      document.body.removeChild(slot);
    }
  });

  test('falls back to inline header when the slot is absent', async () => {
    useSessionStream.mockReturnValue(_stream());
    const { container } = render(
      <SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />,
    );
    const header = await screen.findByTestId('session-header');
    // No slot → header stays inside the chat pane (legacy position).
    expect(container.querySelector('#session-detail').contains(header))
      .toBe(true);
  });

  test('no task → placeholder header is portaled into the slot, not hidden', async () => {
    useSessionStream.mockReturnValue(_stream());
    const slot = document.createElement('div');
    slot.id = 'task-header-slot';
    document.body.appendChild(slot);
    try {
      render(<SessionDetail session={null} />);
      // The bar must NOT disappear: a "Select a task" placeholder
      // header lives in the global slot even with no task bound.
      const ph = await screen.findByTestId('session-header-placeholder');
      expect(slot.contains(ph)).toBe(true);
      // The real session header is NOT rendered with no session.
      expect(screen.queryByTestId('session-header')).not.toBeInTheDocument();
    } finally {
      document.body.removeChild(slot);
    }
  });

  test('no task + no slot → placeholder still renders (inline fallback)', () => {
    useSessionStream.mockReturnValue(_stream());
    render(<SessionDetail session={null} />);
    expect(screen.getByTestId('session-header-placeholder'))
      .toBeInTheDocument();
  });
});


// A message must be tagged with the TAB it was typed into. It was tagged from
// the polled session record, which right after a switch is still the previous
// backend — and the server's "the tab is authoritative" rule then re-pointed
// the record, so the chat visibly moved on the next refresh. Reported as
// "i put a task on codex chat, refresh the page, it moved to claude chat".
describe('SessionDetail — the send carries the selected tab', () => {
  beforeEach(() => { activeBackendStore.clearAll(); });
  afterEach(() => { activeBackendStore.clearAll(); });

  test('a Codex-tab message is not tagged claude', async () => {
    // The record still says claude — the poll has not caught up.
    postChatMessage.mockClear();
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    // The tab strip is the store's only writer, so wait for it to settle on
    // the record's value first — then switch, exactly as the operator does.
    await waitFor(() => expect(activeBackendStore.get('T1')).toBe('claude'));
    act(() => { activeBackendStore.set('T1', 'codex'); });

    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));

    await waitFor(() => {
      expect(postChatMessage).toHaveBeenCalledWith('T1', 'hello', [], 'codex');
    });
  });

  test('with no selection yet, the record is used', async () => {
    // First paint, before the tab strip has reported in: the record IS the
    // right answer, so the fallback must not be empty.
    postChatMessage.mockClear();
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));

    await waitFor(() => {
      expect(postChatMessage).toHaveBeenCalledWith('T1', 'hello', [], 'claude');
    });
  });
});


// "New chat from a summary": the agent writes the summary in the CURRENT chat,
// and only when that turn ends does kato open the new chat and send it there.
describe('SessionDetail — new chat from a summary', () => {
  const idleStream = (overrides = {}) => ({
    events: [],
    lifecycle: SESSION_LIFECYCLE.STREAMING,
    turnInFlight: false,
    turnsCompleted: 3,
    pendingPermission: null,
    lastEventAt: 0,
    appendLocalEvent: vi.fn(),
    markTurnBusy: vi.fn(),
    reconnect: vi.fn(),
    resetChat: vi.fn(),
    dismissPermission: vi.fn(),
    ...overrides,
  });
  const SESSION = { task_id: 'T1', agent_backend: 'claude' };
  const busy = () => screen.getByTestId('chat-handoff-busy').textContent;
  const ask = () => fireEvent.click(
    screen.getByRole('button', { name: 'mock-start-chat-from-summary' }),
  );

  beforeEach(() => {
    postChatMessage.mockClear();
    startChatFromHandoff.mockClear();
    toastResult.mockClear();
    // The queue store is module-level; start every case with it empty and the
    // "steer while working" pref back on (a mid-turn send queues).
    _resetQueuedMessagesStore();
    _idbMem.clear();
    try { localStorage.clear(); } catch (_) { /* jsdom */ }
    _resetSteerWhileWorkingPref();
  });

  afterEach(() => {
    startChatFromHandoff.mockResolvedValue({ ok: true, body: {} });
  });

  // Renders, asks for the summary, then ends that turn.
  async function askAndFinishTheSummaryTurn(stream) {
    useSessionStream.mockReturnValue(stream);
    const view = render(<SessionDetail session={SESSION} />);
    ask();
    await waitFor(() => expect(postChatMessage).toHaveBeenCalledTimes(1));
    useSessionStream.mockReturnValue({ ...stream, turnsCompleted: stream.turnsCompleted + 1 });
    view.rerender(<SessionDetail session={SESSION} />);
    return view;
  }

  test('the agent is asked for the summary first — no chat switch yet', async () => {
    useSessionStream.mockReturnValue(idleStream());
    render(<SessionDetail session={SESSION} />);
    ask();
    await waitFor(() => expect(postChatMessage).toHaveBeenCalledTimes(1));
    expect(postChatMessage.mock.calls[0][1]).toContain('<kato-handoff>');
    expect(postChatMessage.mock.calls[0][1]).toContain('</kato-handoff>');
    expect(startChatFromHandoff).not.toHaveBeenCalled();
    await waitFor(() => expect(busy()).toBe('true'));
  });

  test('when the summary turn ends, the new chat opens with the summary', async () => {
    startChatFromHandoff.mockResolvedValue({
      ok: true,
      body: { agent_session_id: '', opening_message: 'This chat continues… SUMMARY' },
    });
    const stream = idleStream();
    const view = await askAndFinishTheSummaryTurn(stream);
    await waitFor(() => expect(startChatFromHandoff).toHaveBeenCalledWith('T1'));
    await waitFor(() => expect(postChatMessage).toHaveBeenCalledTimes(2));
    expect(postChatMessage.mock.calls[1][1]).toBe('This chat continues… SUMMARY');
    expect(stream.resetChat).toHaveBeenCalled();
    await waitFor(() => expect(busy()).toBe('false'));

    // One ask, one switch: the new chat's own turns ending must not start yet
    // another chat.
    useSessionStream.mockReturnValue({ ...stream, turnsCompleted: stream.turnsCompleted + 2 });
    view.rerender(<SessionDetail session={SESSION} />);
    await new Promise((resolve) => { setTimeout(resolve, 20); });
    expect(startChatFromHandoff).toHaveBeenCalledTimes(1);
  });

  test('a refused handoff leaves the chat as it was, and says why', async () => {
    startChatFromHandoff.mockResolvedValue({
      ok: false,
      status: 409,
      body: { error: 'the agent has not written a handoff summary in this chat' },
    });
    const stream = idleStream();
    await askAndFinishTheSummaryTurn(stream);
    await waitFor(() => expect(toastResult).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'error', message: expect.stringMatching(/handoff summary/),
    })));
    expect(stream.resetChat).not.toHaveBeenCalled();
    expect(postChatMessage).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(busy()).toBe('false'));
  });

  test('a message queued during the summary turn is not sent into the chat being left', async () => {
    // The summary turn's end is ALSO the edge the queue flushes on. Whichever
    // runs first decides where the queued message lands; it must not be the
    // old chat, and it must not become the new chat's opener either.
    startChatFromHandoff.mockResolvedValue({
      ok: true, body: { agent_session_id: '', opening_message: 'OPENING' },
    });
    const stream = idleStream();
    useSessionStream.mockReturnValue(stream);
    const view = render(<SessionDetail session={SESSION} />);
    ask();
    await waitFor(() => expect(postChatMessage).toHaveBeenCalledTimes(1));

    useSessionStream.mockReturnValue({ ...stream, turnInFlight: true });
    view.rerender(<SessionDetail session={SESSION} />);
    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));

    useSessionStream.mockReturnValue({
      ...stream, turnInFlight: false, turnsCompleted: stream.turnsCompleted + 1,
    });
    view.rerender(<SessionDetail session={SESSION} />);

    await waitFor(() => expect(postChatMessage).toHaveBeenCalledTimes(2));
    await new Promise((resolve) => { setTimeout(resolve, 30); });
    const sent = postChatMessage.mock.calls.map((call) => call[1]);
    expect(sent).not.toContain('hello');
    expect(sent[1]).toBe('OPENING');
    expect(toast.show).toHaveBeenCalledWith(expect.objectContaining({
      title: 'Discarded 1 queued message(s)',
    }));
  });

  test('it is not offered into a turn that is still running', async () => {
    useSessionStream.mockReturnValue(idleStream({ turnInFlight: true }));
    render(<SessionDetail session={SESSION} />);
    ask();
    await new Promise((resolve) => { setTimeout(resolve, 20); });
    expect(postChatMessage).not.toHaveBeenCalled();
    expect(busy()).toBe('false');
  });

  test('an unrelated turn ending before the ask does not start a new chat', async () => {
    const stream = idleStream();
    useSessionStream.mockReturnValue(stream);
    const view = render(<SessionDetail session={SESSION} />);
    useSessionStream.mockReturnValue({ ...stream, turnsCompleted: 4 });
    view.rerender(<SessionDetail session={SESSION} />);
    await new Promise((resolve) => { setTimeout(resolve, 20); });
    expect(startChatFromHandoff).not.toHaveBeenCalled();
  });
});

// kato:wait-planning holds the task in Plan. The composer shows the server's
// answer — the mode AND the tag holding it — and a refused pick is put back and
// reported, instead of leaving the picker on a mode that will not run.
describe('SessionDetail — agent mode held by a ticket tag', () => {
  const HELD = { mode: 'plan', held_by_tag: 'kato:wait-planning' };
  const idleStream = () => ({
    events: [],
    lifecycle: SESSION_LIFECYCLE.STREAMING,
    turnInFlight: false,
    pendingPermission: null,
    lastEventAt: 0,
    appendLocalEvent: vi.fn(),
    markTurnBusy: vi.fn(),
    reconnect: vi.fn(),
    resetChat: vi.fn(),
    dismissPermission: vi.fn(),
  });

  function composerMode() {
    return JSON.parse(screen.getByTestId('agent-mode').textContent || 'null');
  }

  function renderTask() {
    return render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
  }

  beforeEach(() => {
    useSessionStream.mockReturnValue(idleStream());
    fetchSessionAgentMode.mockClear();
    setSessionAgentMode.mockClear();
    toastResult.mockClear();
  });

  afterEach(() => {
    // The module-level defaults every other describe renders against.
    fetchSessionAgentMode.mockResolvedValue({ mode: '' });
    setSessionAgentMode.mockResolvedValue({ ok: true });
  });

  test('listens again after a mode change ended the process, and only then', async () => {
    // Kato restarts an agent that was working; a page left on the ended
    // process never showed what it went on to do.
    for (const [stopped, times] of [[false, 0], [true, 1]]) {
      const stream = idleStream();
      useSessionStream.mockReturnValue(stream);
      setSessionAgentMode.mockResolvedValue({ ok: true, body: { mode: '', session_stopped: stopped } });
      const { unmount } = renderTask();
      await act(async () => { fireEvent.click(screen.getByText('mock-pick-edit-automatically')); });
      expect(stream.reconnect).toHaveBeenCalledTimes(times);
      unmount();
    }
  });

  test('the composer gets the held mode and the tag holding it', async () => {
    fetchSessionAgentMode.mockResolvedValue({ ...HELD });
    renderTask();
    await waitFor(() => expect(composerMode()).toEqual({
      agentMode: 'plan', agentModeHeldBy: 'kato:wait-planning',
    }));
  });

  test('a refused pick goes back to what the server says, and says why', async () => {
    fetchSessionAgentMode.mockResolvedValue({ ...HELD });
    setSessionAgentMode.mockResolvedValue({
      ok: false,
      status: 409,
      body: { error: 'kato:wait-planning is on this ticket, so the task stays in Plan.' },
    });
    renderTask();
    await waitFor(() => expect(composerMode().agentModeHeldBy).toBe('kato:wait-planning'));

    fireEvent.click(screen.getByRole('button', { name: 'mock-pick-edit-automatically' }));

    await waitFor(() => expect(toastResult).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'error', message: expect.stringMatching(/kato:wait-planning/),
    })));
    await waitFor(() => expect(composerMode()).toEqual({
      agentMode: 'plan', agentModeHeldBy: 'kato:wait-planning',
    }));
    expect(setSessionAgentMode).toHaveBeenCalledWith('T1', '');
  });

  test('an accepted pick sticks and raises nothing', async () => {
    fetchSessionAgentMode.mockResolvedValue({ mode: 'plan', held_by_tag: '' });
    setSessionAgentMode.mockResolvedValue({ ok: true, status: 200, body: { mode: '' } });
    renderTask();
    await waitFor(() => expect(composerMode().agentMode).toBe('plan'));

    fireEvent.click(screen.getByRole('button', { name: 'mock-pick-edit-automatically' }));

    await waitFor(() => expect(composerMode().agentMode).toBe(''));
    expect(toastResult).not.toHaveBeenCalled();
  });

  test('the hold is re-read when a turn ends, not only on a task switch', async () => {
    // The tag can be added while the tab is open; the scan engages the hold
    // and the next turn boundary has to show it.
    fetchSessionAgentMode.mockResolvedValue({ mode: '', held_by_tag: '' });
    useSessionStream.mockReturnValue({ ...idleStream(), turnInFlight: true });
    const { rerender } = renderTask();
    await waitFor(() => expect(fetchSessionAgentMode).toHaveBeenCalled());
    await waitFor(() => expect(composerMode().agentMode).toBe(''));

    fetchSessionAgentMode.mockResolvedValue({ ...HELD });
    useSessionStream.mockReturnValue(idleStream());
    rerender(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    await waitFor(() => expect(composerMode()).toEqual({
      agentMode: 'plan', agentModeHeldBy: 'kato:wait-planning',
    }));
  });
});

// Remote Control hands the task's live Claude session to claude.ai / the
// Claude app. The state is the SERVER's — whether the CLI supports it, and
// whether a subprocess is bridged right now — so this pane holds the last
// answer rather than a local boolean, and never invents one.
describe('SessionDetail — Remote Control toggle', () => {
  const RC = { supported: true, enabled: false, live: false, session_url: '' };

  function _stream(overrides = {}) {
    return {
      events: [],
      lifecycle: SESSION_LIFECYCLE.STREAMING,
      turnInFlight: false,
      pendingPermission: null,
      lastEventAt: 0,
      appendLocalEvent: vi.fn(),
      markTurnBusy: vi.fn(),
      reconnect: vi.fn(),
      resetChat: vi.fn(),
      dismissPermission: vi.fn(),
      ...overrides,
    };
  }

  function state() {
    return JSON.parse(screen.getByTestId('remote-control').textContent || 'null');
  }

  function toggle() {
    fireEvent.click(screen.getByRole('button', { name: 'mock-remote-control-toggle' }));
  }

  beforeEach(() => {
    fetchSessionRemoteControl.mockResolvedValue({ ...RC });
    setSessionRemoteControl.mockReset();
  });

  test('reads the server state on mount', async () => {
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    await waitFor(() => expect(state()).toMatchObject({ supported: true, enabled: false }));
    expect(fetchSessionRemoteControl).toHaveBeenCalledWith('T1');
  });

  test('turning it on adopts the URL the server hands back', async () => {
    setSessionRemoteControl.mockResolvedValue({
      ok: true,
      body: {
        ...RC, enabled: true, live: true,
        session_url: 'https://claude.ai/code/session/abc',
      },
    });
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    await waitFor(() => expect(state()).toBeTruthy());

    toggle();

    await waitFor(() => expect(state()).toMatchObject({
      enabled: true, live: true, session_url: 'https://claude.ai/code/session/abc',
    }));
    expect(setSessionRemoteControl).toHaveBeenCalledWith('T1', true);
  });

  test('a refused enable puts the switch back and shows why', async () => {
    setSessionRemoteControl.mockResolvedValue({
      ok: false,
      body: { ...RC, enabled: false, error: 'not signed in' },
    });
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    await waitFor(() => expect(state()).toBeTruthy());

    toggle();

    await waitFor(() => expect(state()).toMatchObject({
      enabled: false, error: 'not signed in',
    }));
  });

  test('a network failure keeps the row (and reverts the switch)', async () => {
    // The failure answers with an empty body; taking that literally would
    // report ``supported: false`` and make the toggle vanish mid-click.
    setSessionRemoteControl.mockResolvedValue({ ok: false, error: 'TypeError: fetch' });
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    await waitFor(() => expect(state()).toBeTruthy());

    toggle();

    await waitFor(() => expect(state()).toMatchObject({
      supported: true, enabled: false,
    }));
    expect(state().error).toBeTruthy();
  });

  test('turning it off asks for off', async () => {
    fetchSessionRemoteControl.mockResolvedValue({ ...RC, enabled: true, live: true });
    setSessionRemoteControl.mockResolvedValue({ ok: true, body: { ...RC } });
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    await waitFor(() => expect(state()).toMatchObject({ enabled: true }));

    toggle();

    await waitFor(() => expect(setSessionRemoteControl).toHaveBeenCalledWith('T1', false));
    await waitFor(() => expect(state()).toMatchObject({ enabled: false, live: false }));
  });

  test('no bound task means no state at all', () => {
    render(<SessionDetail session={null} />);
    expect(screen.queryByTestId('remote-control')).toBeNull();
  });

  test('re-reads when the session lifecycle changes', async () => {
    // ``live`` is a fact about a subprocess this pane does not own. Toggling
    // on an idle tab bridges nothing; the bridge is built by the spawn the
    // next message triggers. Keyed on taskId alone, the row went on saying
    // "connects when you send your next message" forever and the link to the
    // other device never appeared.
    fetchSessionRemoteControl.mockClear();
    useSessionStream.mockReturnValue(_stream({ lifecycle: SESSION_LIFECYCLE.IDLE }));
    const { rerender } = render(
      <SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />,
    );
    await waitFor(() => expect(fetchSessionRemoteControl).toHaveBeenCalledTimes(1));

    fetchSessionRemoteControl.mockResolvedValue({
      supported: true, enabled: true, live: true,
      session_url: 'https://claude.ai/code/session/abc',
    });
    useSessionStream.mockReturnValue(
      _stream({ lifecycle: SESSION_LIFECYCLE.STREAMING }),
    );
    rerender(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    await waitFor(() => expect(state()).toMatchObject({ live: true }));
  });

  test('a lifecycle re-read does not clobber a toggle in flight', async () => {
    // The re-read is driven by the session, so it can land mid-click.
    let release;
    setSessionRemoteControl.mockReturnValue(
      new Promise((resolve) => { release = resolve; }),
    );
    useSessionStream.mockReturnValue(_stream({ lifecycle: SESSION_LIFECYCLE.IDLE }));
    const { rerender } = render(
      <SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />,
    );
    await waitFor(() => expect(state()).toBeTruthy());

    toggle();
    await waitFor(() => expect(state()).toMatchObject({ busy: true, enabled: true }));

    fetchSessionRemoteControl.mockResolvedValue({ ...RC, enabled: false });
    useSessionStream.mockReturnValue(
      _stream({ lifecycle: SESSION_LIFECYCLE.STREAMING }),
    );
    rerender(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    await new Promise((r) => setTimeout(r, 10));
    // Still the operator's pending choice, not the stale server answer.
    expect(state()).toMatchObject({ busy: true, enabled: true });

    await act(async () => {
      release({ ok: true, body: { ...RC, enabled: true, live: true } });
    });
    await waitFor(() => expect(state()).toMatchObject({ busy: false, live: true }));
  });

  test('a failed re-read keeps the last good answer', async () => {
    // Losing it would make the whole row vanish from the menu.
    useSessionStream.mockReturnValue(_stream({ lifecycle: SESSION_LIFECYCLE.IDLE }));
    const { rerender } = render(
      <SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />,
    );
    await waitFor(() => expect(state()).toMatchObject({ supported: true }));

    fetchSessionRemoteControl.mockRejectedValue(new Error('offline'));
    useSessionStream.mockReturnValue(
      _stream({ lifecycle: SESSION_LIFECYCLE.STREAMING }),
    );
    rerender(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);
    await new Promise((r) => setTimeout(r, 10));

    expect(state()).toMatchObject({ supported: true });
  });
});

// kato's own prompts must not be attributed to the operator.
//
// Resume sends "Please continue from where you left off." so the agent has a
// turn to react to, and the working indicator's nudge sends "continue". Both
// were echoed as USER bubbles, so the chat read "YOU ASKED — Please continue
// from where you left off" directly under a question the operator had
// actually asked. Reported as "i never requested continue where we left off.
// i asked is all done".
//
// Beyond looking wrong, it makes the transcript a bad record of what they
// said — and the transcript is what both they and the agent read back.
describe('SessionDetail — prompts kato composes itself', () => {
  function _stream(overrides = {}) {
    return {
      events: [],
      lifecycle: SESSION_LIFECYCLE.IDLE,
      turnInFlight: false,
      pendingPermission: null,
      lastEventAt: 0,
      appendLocalEvent: vi.fn(),
      markTurnBusy: vi.fn(),
      reconnect: vi.fn(),
      resetChat: vi.fn(),
      dismissPermission: vi.fn(),
      ...overrides,
    };
  }

  function appended(stream, matcher) {
    return stream.appendLocalEvent.mock.calls
      .map(([event]) => event)
      .find((event) => matcher.test(String(event.text || '')));
  }

  test('the resume nudge is a system notice, not the operator speaking', async () => {
    postChatMessage.mockClear();
    const stream = _stream();
    useSessionStream.mockReturnValue(stream);
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    fireEvent.click(screen.getByRole('button', { name: 'mock-resume' }));

    await waitFor(() => expect(postChatMessage).toHaveBeenCalled());
    const nudge = appended(stream, /continue from where you left off/i);
    expect(nudge).toBeTruthy();
    expect(nudge.kind).toBe(BUBBLE_KIND.SYSTEM);
    expect(nudge.kind).not.toBe(BUBBLE_KIND.USER);
  });

  test('it still carries what was SENT, so the replay is suppressed', async () => {
    // Drawn as a system notice, but the server will replay it as a user
    // event. Without ``echoText`` the replay renders as the operator's own
    // message — reintroducing the bug from the other direction.
    postChatMessage.mockClear();
    const stream = _stream();
    useSessionStream.mockReturnValue(stream);
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    fireEvent.click(screen.getByRole('button', { name: 'mock-resume' }));

    await waitFor(() => expect(postChatMessage).toHaveBeenCalled());
    const nudge = appended(stream, /continue from where you left off/i);
    expect(nudge.echoText).toBe('Please continue from where you left off.');
  });

  test('it is still SENT unchanged — the agent needs a turn', async () => {
    postChatMessage.mockClear();
    useSessionStream.mockReturnValue(_stream());
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    fireEvent.click(screen.getByRole('button', { name: 'mock-resume' }));

    await waitFor(() => {
      expect(postChatMessage).toHaveBeenCalledWith(
        'T1', 'Please continue from where you left off.', [], 'claude',
      );
    });
  });

  test('the operator\u2019s own message is still theirs', async () => {
    // The guard must not swallow real messages.
    postChatMessage.mockClear();
    const stream = _stream();
    useSessionStream.mockReturnValue(stream);
    render(<SessionDetail session={{ task_id: 'T1', agent_backend: 'claude' }} />);

    fireEvent.click(screen.getByRole('button', { name: 'mock-send' }));

    await waitFor(() => expect(postChatMessage).toHaveBeenCalled());
    const mine = stream.appendLocalEvent.mock.calls
      .map(([event]) => event)
      .find((event) => event.kind === BUBBLE_KIND.USER);
    expect(mine).toBeTruthy();
  });
});

describe('SessionDetail — a mid-turn send does not over-claim', () => {
  test('idle says "delivered"; mid-turn says it can be superseded', async () => {
    // "delivered" means written to the agent's stdin — not read, not acted
    // on. Idle those coincide; mid-turn they do not: the CLI reads on its
    // next pump, and a second message sent before that pump supersedes the
    // first. Two bubbles both saying "delivered" while only the last one
    // changed anything is kato over-claiming — which is exactly what the
    // operator asked about ("how come the previous prompt didn't land?").
    const { deliveredTextFor } = await import('../utils/deliverChatMessage.js');
    expect(typeof deliveredTextFor).toBe('function');
    expect(deliveredTextFor(false, 'Claude')).toBe('✓ delivered');
    const midTurn = deliveredTextFor(true, 'Claude');
    expect(midTurn).toMatch(/mid-turn/i);
    expect(midTurn).toMatch(/supersede/i);
    expect(midTurn).toMatch(/Claude/);
  });
});
