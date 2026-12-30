// Component-level tests for MessageForm. The helpers it calls
// (composerDraft.js) already have their own test suite; this file
// proves the React wiring is correct end-to-end:
//
//   - Mount with taskId → reads existing draft into the textarea.
//   - Typing → mirrors to localStorage on every keystroke.
//   - Unmount + remount with the same taskId → draft is back.
//   - Tab switch (different taskId) → tabs don't see each other's drafts.
//   - Submit clears both the visible textarea AND the persisted draft.
//
// These were previously covered ONLY at the helper level. The
// operator-reported bug ("I type then switch tabs then come back
// and my input is gone") is wiring, not helpers, so it lives here.

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, act, waitFor } from '@testing-library/react';
import { createRef } from 'react';

// In-memory stand-in for IndexedDB (jsdom has none). composerImageDraft.js
// reads/writes through idbStore, so mocking idbStore lets us drive the durable
// image-attachment path without a real IndexedDB. idbGet captures the value at
// CALL time (matching a real readonly transaction, which reads the value as it
// was when the tx was created — before a later delete commits); when
// _idbGate.promise is set, resolution is delayed so a test can interleave a
// send between the read being issued and it resolving.
const { _idbMem, _idbGate } = vi.hoisted(() => ({
  _idbMem: new Map(),
  _idbGate: { promise: null },
}));
vi.mock('../utils/idbStore.js', () => ({
  idbGet: (key) => {
    const snapshot = _idbMem.get(key);
    return _idbGate.promise
      ? _idbGate.promise.then(() => snapshot)
      : Promise.resolve(snapshot);
  },
  idbSet: async (key, value) => { _idbMem.set(key, value); },
  idbDelete: async (key) => { _idbMem.delete(key); },
  _resetIdbConnection: () => {},
}));

// In-memory stand-in for the server-side draft store (/api/sessions/<id>/draft).
const { _serverDrafts } = vi.hoisted(() => ({ _serverDrafts: new Map() }));
vi.mock('../api.js', () => ({
  fetchDraft: async (taskId) => _serverDrafts.get(taskId) || { text: '', images: [] },
  saveDraft: async (taskId, draft) => {
    const hasImages = Array.isArray(draft.images) && draft.images.length > 0;
    if (!draft.text && !hasImages) { _serverDrafts.delete(taskId); }
    else { _serverDrafts.set(taskId, draft); }
  },
}));

// Mutable so a test can flip whether the installed CLI supports workflows
// (gates the ultracode toggle). Default: supported, so the toggle renders.
const { _agentVer } = vi.hoisted(() => ({ _agentVer: { value: { supports_workflows: true } } }));
vi.mock('../hooks/useAgentVersion.js', () => ({
  useAgentVersion: () => _agentVer.value,
  resetAgentVersionCacheForTests: () => {},
}));

// Seedable workspace file tree for the @-mention picker. MessageForm reads the
// tree via useTaskTree; here we stub it so a test can hand it real repos.
const { _trees } = vi.hoisted(() => ({ _trees: { value: [] } }));
vi.mock('../stores/taskCache/index.js', () => ({
  useTaskTree: () => ({ trees: _trees.value, status: 'ready', error: null }),
}));

import MessageForm from './MessageForm.jsx';
import { DRAFT_STORAGE_PREFIX, ULTRACODE_STORAGE_PREFIX } from '../utils/composerDraft.js';
import { IMAGE_DRAFT_PREFIX, clearImageDraft } from '../utils/composerImageDraft.js';


function renderForm({ taskId = 'T1', onSubmit = vi.fn(), ...rest } = {}) {
  return {
    onSubmit,
    ...render(
      <MessageForm
        taskId={taskId}
        turnInFlight={false}
        onSubmit={onSubmit}
        {...rest}
      />,
    ),
  };
}



// ultracode moved into the Modes popover (the toolbar was overflowing on a
// narrow window). Open the menu, then reach the toggle.
function openModes() {
  fireEvent.click(screen.getByRole('button', { name: /agent mode:/i }));
}

// Model + effort moved into the actions palette (the toolbar overflowed on a
// narrow pane). Open it, then reach the pickers.
function modelSelect() {
  if (!screen.queryByRole('menu')) { openActions(); }
  return screen.getByRole('combobox', { name: /select model/i });
}

function effortSelect() {
  if (!screen.queryByRole('menu')) { openActions(); }
  return screen.getByRole('combobox', { name: /select reasoning effort/i });
}

// Open a picker of the menu and choose the row with this label.
function choose(picker, label) {
  fireEvent.pointerDown(picker);
  fireEvent.click(picker);
  fireEvent.click(screen.getByRole('option', { name: label }));
}

function openActions() {
  fireEvent.click(screen.getByRole('button', { name: /actions/i }));
}

function ultracodeToggle() {
  openModes();
  return screen.getByRole('menuitemcheckbox', { name: /ultracode/i });
}

describe('MessageForm — draft persistence (operator scenario)', () => {

  test('hydrates from localStorage on mount when a draft exists for taskId', () => {
    window.localStorage.setItem(`${DRAFT_STORAGE_PREFIX}T1`, 'preserved draft');

    renderForm({ taskId: 'T1' });

    const textarea = screen.getByRole('textbox');
    expect(textarea).toHaveValue('preserved draft');
  });

  test('mirrors every keystroke into localStorage keyed by taskId', () => {
    renderForm({ taskId: 'T1' });

    const textarea = screen.getByRole('textbox');
    fireEvent.change(textarea, { target: { value: 'in progress' } });

    expect(window.localStorage.getItem(`${DRAFT_STORAGE_PREFIX}T1`))
      .toBe('in progress');
  });

  test('full A → B → A scenario: switching tabs preserves both drafts', () => {
    // Mount tab A and type.
    const { unmount } = renderForm({ taskId: 'A' });
    fireEvent.change(screen.getByRole('textbox'), {
      target: { value: 'message-for-A' },
    });
    unmount();  // SessionDetail unmount on tab switch

    // Mount tab B and type.
    const { unmount: unmountB } = renderForm({ taskId: 'B' });
    expect(screen.getByRole('textbox')).toHaveValue('');  // B starts empty
    fireEvent.change(screen.getByRole('textbox'), {
      target: { value: 'message-for-B' },
    });
    unmountB();

    // Back to A — its draft must be intact.
    renderForm({ taskId: 'A' });
    expect(screen.getByRole('textbox')).toHaveValue('message-for-A');
  });

  test('submit clears both the textarea AND the persisted draft on success', async () => {
    const onSubmit = vi.fn().mockResolvedValue(true);
    const { container } = renderForm({ taskId: 'T1', onSubmit });

    const textarea = screen.getByRole('textbox');
    fireEvent.change(textarea, { target: { value: 'send this' } });
    expect(window.localStorage.getItem(`${DRAFT_STORAGE_PREFIX}T1`))
      .toBe('send this');

    // Form submit (Enter key) — Shift not held.
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });

    expect(onSubmit).toHaveBeenCalledWith('send this', []);
    // Submit is now async; wait for the post-await state clear.
    await new Promise((r) => setTimeout(r, 0));
    expect(textarea).toHaveValue('');
    expect(window.localStorage.getItem(`${DRAFT_STORAGE_PREFIX}T1`)).toBeNull();
  });

  test('ultracode toggle prepends the keyword to the sent message', async () => {
    const onSubmit = vi.fn().mockResolvedValue(true);
    renderForm({ taskId: 'T1', onSubmit });
    const textarea = screen.getByRole('textbox');
    fireEvent.change(textarea, { target: { value: 'audit the cascade' } });
    // Off by default → plain text.
    const toggle = ultracodeToggle();
    expect(toggle).toHaveAttribute('aria-checked', 'false');
    // Arm it, then send.
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-checked', 'true');
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });
    expect(onSubmit).toHaveBeenCalledWith('ultracode\n\naudit the cascade', []);
  });

  test.each([
    ['claude', '/code-review'], ['codex', '/review'],
  ])('%s runs a native review from Actions and keeps the draft', (agentBackend, command) => {
    const { onSubmit } = renderForm({ agentBackend });
    const textarea = screen.getByRole('textbox');
    fireEvent.change(textarea, { target: { value: 'unfinished draft' } });
    openActions();
    fireEvent.click(screen.getByText(command));
    expect(onSubmit).toHaveBeenCalledWith(command, []);
    expect(textarea).toHaveValue('unfinished draft');
  });

  test.each([
    ['claude', '/code-review high main'], ['codex', '/review --base main'],
    ['codex', '/code-review'], ['claude', '/review'], ['claude', 'ultracode\n\nreview'],
  ])('%s keeps a typed %s intact with ultracode on', (agentBackend, message) => {
    const { onSubmit } = renderForm({ agentBackend });
    const textarea = screen.getByRole('textbox');
    fireEvent.change(textarea, { target: { value: message } });
    fireEvent.click(ultracodeToggle());
    fireEvent.keyDown(textarea, { key: 'Enter' });
    expect(onSubmit).toHaveBeenCalledWith(message, []);
  });

  test('armed ultracode is tagged on the composer, and the tag disarms it', async () => {
    const onSubmit = vi.fn().mockResolvedValue(true);
    renderForm({ taskId: 'T1', onSubmit });
    expect(screen.queryByRole('button', { name: /ultracode is on/i })).toBeNull();
    fireEvent.click(ultracodeToggle());
    const tag = screen.getByRole('button', { name: /ultracode is on/i });
    fireEvent.click(tag);
    expect(screen.queryByRole('button', { name: /ultracode is on/i })).toBeNull();
    const textarea = screen.getByRole('textbox');
    fireEvent.change(textarea, { target: { value: 'plain please' } });
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });
    expect(onSubmit).toHaveBeenCalledWith('plain please', []);
  });

  test('ultracode toggle is hidden when the CLI does not support workflows', () => {
    _agentVer.value = { supports_workflows: false };
    try {
      renderForm({ taskId: 'T1' });
      openModes();
      expect(screen.queryByRole('menuitemcheckbox', { name: /ultracode/i })).toBeNull();
    } finally {
      _agentVer.value = { supports_workflows: true };
    }
  });

  test('a stale ultracode toggle does not inject the keyword on an unsupported CLI', async () => {
    // localStorage says ultracode was armed, but the CLI now lacks support →
    // the keyword must NOT be prepended.
    window.localStorage.setItem(`${ULTRACODE_STORAGE_PREFIX}T1`, 'on');
    _agentVer.value = { supports_workflows: false };
    try {
      const onSubmit = vi.fn().mockResolvedValue(true);
      renderForm({ taskId: 'T1', onSubmit });
      const textarea = screen.getByRole('textbox');
      fireEvent.change(textarea, { target: { value: 'audit the cascade' } });
      fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });
      expect(onSubmit).toHaveBeenCalledWith('audit the cascade', []);
    } finally {
      _agentVer.value = { supports_workflows: true };
      window.localStorage.removeItem(`${ULTRACODE_STORAGE_PREFIX}T1`);
    }
  });

  test('the mode trigger names the active mode, not a generic label', () => {
    // The picker answers "what happens when I hit send" — a trigger reading
    // just "Mode" is how someone approves an edit they thought needed a
    // confirmation. Not version-gated: --permission-mode works on any CLI.
    _agentVer.value = { supports_workflows: false };
    try {
      renderForm({ taskId: 'T1', agentMode: 'plan' });
      expect(
        screen.getByRole('button', { name: /agent mode: plan/i }),
      ).toBeInTheDocument();
    } finally {
      _agentVer.value = { supports_workflows: true };
    }
  });

  test('picking a mode asks the parent to change it (no local state)', () => {
    const onAgentModeChange = vi.fn();
    renderForm({ taskId: 'T1', agentMode: '', onAgentModeChange });
    fireEvent.click(screen.getByRole('button', { name: /agent mode:/i }));
    fireEvent.click(screen.getByRole('menuitemradio', {
      // Plan's own description — Explain's says "no plan", so a bare
      // /plan/i matches two items.
      name: /never edits or runs mutating tools/i,
    }));
    expect(onAgentModeChange).toHaveBeenCalledWith('plan');
  });

  test('re-picking the active mode does not churn a respawn', () => {
    // Every mode change re-spawns the subprocess to re-bake the flag; doing
    // that for a no-op click would interrupt the agent for nothing.
    const onAgentModeChange = vi.fn();
    renderForm({ taskId: 'T1', agentMode: 'plan', onAgentModeChange });
    fireEvent.click(screen.getByRole('button', { name: /agent mode: plan/i }));
    fireEvent.click(screen.getByRole('menuitemradio', {
      // Plan's own description — Explain's says "no plan", so a bare
      // /plan/i matches two items.
      name: /never edits or runs mutating tools/i,
    }));
    expect(onAgentModeChange).not.toHaveBeenCalled();
  });

  test('ultracode OFF sends the message unchanged', async () => {
    const onSubmit = vi.fn().mockResolvedValue(true);
    renderForm({ taskId: 'T1', onSubmit });
    const textarea = screen.getByRole('textbox');
    fireEvent.change(textarea, { target: { value: 'just a normal message' } });
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });
    expect(onSubmit).toHaveBeenCalledWith('just a normal message', []);
  });

  test('ultracode chip survives tab switch and is isolated per task', () => {
    // Arm ultracode on tab A.
    const { unmount } = renderForm({ taskId: 'A' });
    const toggleA = ultracodeToggle();
    expect(toggleA).toHaveAttribute('aria-checked', 'false');
    fireEvent.click(toggleA);
    expect(toggleA).toHaveAttribute('aria-checked', 'true');
    unmount();

    // Switch to tab B — must start off (per-task isolation).
    const { unmount: unmountB } = renderForm({ taskId: 'B' });
    const toggleB = ultracodeToggle();
    expect(toggleB).toHaveAttribute('aria-checked', 'false');
    unmountB();

    // Back to tab A — must still be armed.
    renderForm({ taskId: 'A' });
    const toggleAAgain = ultracodeToggle();
    expect(toggleAAgain).toHaveAttribute('aria-checked', 'true');
  });

  test('the Settings default seeds a task that was never toggled', async () => {
    const { writeUltracodeByDefault, _resetUltracodeDefaultPref } =
      await import('../utils/ultracodeDefaultPref.js');
    _resetUltracodeDefaultPref();
    writeUltracodeByDefault(true);
    renderForm({ taskId: 'never-touched' });
    expect(ultracodeToggle()).toHaveAttribute('aria-checked', 'true');
    _resetUltracodeDefaultPref();
  });

  test('the Settings default does NOT override a task turned off by hand', async () => {
    const { writeUltracodeByDefault, _resetUltracodeDefaultPref } =
      await import('../utils/ultracodeDefaultPref.js');
    _resetUltracodeDefaultPref();

    // Operator arms then disarms this task explicitly.
    const { unmount } = renderForm({ taskId: 'decided' });
    const toggle = ultracodeToggle();
    fireEvent.click(toggle);
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-checked', 'false');
    unmount();

    // Later they turn the global default on. The task they deliberately
    // disarmed must stay disarmed — silently re-arming a fan-out that costs
    // real tokens is the failure mode this whole 'off'-vs-unset split exists
    // to prevent.
    writeUltracodeByDefault(true);
    renderForm({ taskId: 'decided' });
    expect(ultracodeToggle()).toHaveAttribute('aria-checked', 'false');
    _resetUltracodeDefaultPref();
  });

  test('Bug: draft + textarea survive when onSubmit returns false (send failed)', async () => {
    // Operator clicks Send → backend returns an error envelope →
    // SessionDetail's onSendMessage returns false. The draft must
    // stay intact so the operator can retry without retyping.
    const onSubmit = vi.fn().mockResolvedValue(false);
    renderForm({ taskId: 'T1', onSubmit });

    const textarea = screen.getByRole('textbox');
    fireEvent.change(textarea, { target: { value: 'might fail' } });
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });

    await new Promise((r) => setTimeout(r, 0));
    expect(textarea).toHaveValue('might fail');
    expect(window.localStorage.getItem(`${DRAFT_STORAGE_PREFIX}T1`))
      .toBe('might fail');
  });

  test('Bug: draft + textarea survive when onSubmit throws (network error)', async () => {
    const onSubmit = vi.fn().mockRejectedValue(new Error('network down'));
    renderForm({ taskId: 'T1', onSubmit });

    const textarea = screen.getByRole('textbox');
    fireEvent.change(textarea, { target: { value: 'mid-flight' } });
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });

    await new Promise((r) => setTimeout(r, 0));
    expect(textarea).toHaveValue('mid-flight');
    expect(window.localStorage.getItem(`${DRAFT_STORAGE_PREFIX}T1`))
      .toBe('mid-flight');
  });

  test('Shift+Enter inserts a newline and does NOT submit', () => {
    const onSubmit = vi.fn();
    renderForm({ taskId: 'T1', onSubmit });

    const textarea = screen.getByRole('textbox');
    fireEvent.change(textarea, { target: { value: 'line 1' } });
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: true });

    expect(onSubmit).not.toHaveBeenCalled();
  });

  test('imperative clear() wipes textarea AND localStorage', () => {
    const ref = createRef();
    render(
      <MessageForm
        ref={ref}
        taskId="T1"
        turnInFlight={false}
        onSubmit={vi.fn()}
      />,
    );
    fireEvent.change(screen.getByRole('textbox'), {
      target: { value: 'about to clear' },
    });

    act(() => { ref.current.clear(); });

    expect(screen.getByRole('textbox')).toHaveValue('');
    expect(window.localStorage.getItem(`${DRAFT_STORAGE_PREFIX}T1`)).toBeNull();
  });

  test('editing a queued message restores text, focus and images without overwriting a draft', () => {
    const ref = createRef();
    const onSubmit = vi.fn();
    const { container } = render(<MessageForm ref={ref} taskId="queue-edit" onSubmit={onSubmit} />);
    const images = [{ media_type: 'image/png', data: 'AAAA' }];
    act(() => { expect(ref.current.editQueued({ text: 'review this', images })).toBe(true); });
    const input = screen.getByRole('textbox');
    expect(input).toHaveFocus();
    expect(input.selectionStart).toBe('review this'.length);
    expect(container.querySelector('.message-attachment img')).toHaveAttribute('src', 'data:image/png;base64,AAAA');
    act(() => { expect(ref.current.editQueued({ text: 'other' })).toBe(false); });
    expect(input).toHaveValue('review this');
    fireEvent.change(input, { target: { value: 'review this file' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit).toHaveBeenCalledWith('review this file', images);
  });

  test('an image-only queued message focuses the composer and protects its draft', () => {
    const ref = createRef();
    render(<MessageForm ref={ref} taskId="queue-image" onSubmit={vi.fn()} />);
    const images = [{ media_type: 'image/png', data: 'AAAA' }];
    act(() => { ref.current.editQueued({ text: '', images }); });
    expect(screen.getByRole('textbox')).toHaveFocus();
    act(() => { expect(ref.current.editQueued({ text: 'other' })).toBe(false); });
  });

  test('imperative appendFragment merges into the existing draft', () => {
    const ref = createRef();
    render(
      <MessageForm
        ref={ref}
        taskId="T1"
        turnInFlight={false}
        onSubmit={vi.fn()}
      />,
    );

    fireEvent.change(screen.getByRole('textbox'), {
      target: { value: 'please review' },
    });
    act(() => { ref.current.appendFragment('src/auth.py'); });

    expect(screen.getByRole('textbox')).toHaveValue('please review src/auth.py');
    // And the merged value is persisted too.
    expect(window.localStorage.getItem(`${DRAFT_STORAGE_PREFIX}T1`))
      .toBe('please review src/auth.py');
  });

  test('imperative appendFragment keeps the appended caret visible', () => {
    const ref = createRef();
    render(
      <MessageForm
        ref={ref}
        taskId="T1"
        turnInFlight={false}
        onSubmit={vi.fn()}
      />,
    );
    const textarea = screen.getByRole('textbox');
    Object.defineProperty(textarea, 'scrollHeight', {
      value: 1234,
      configurable: true,
    });
    textarea.focus = vi.fn();
    textarea.setSelectionRange = vi.fn();

    act(() => { ref.current.appendFragment('client:src/auth.py'); });

    const caret = 'client:src/auth.py'.length;
    expect(textarea.focus).toHaveBeenCalled();
    expect(textarea.setSelectionRange).toHaveBeenCalledWith(caret, caret);
    expect(textarea.scrollTop).toBe(1234);
  });

  test('empty composer starts as a single-line field', () => {
    renderForm({ taskId: 'T1' });

    const textarea = screen.getByRole('textbox');
    expect(textarea).toHaveAttribute('rows', '1');
    // No backend passed → the neutral name. The per-backend wording has its
    // own tests below; this case is about the field starting single-line.
    expect(textarea).toHaveAttribute('placeholder', 'Reply to the agent');
  });
});


describe('MessageForm — image attachment persistence (IndexedDB)', () => {
  beforeEach(() => { _idbMem.clear(); _idbGate.promise = null; });

  test('restores a persisted image attachment on mount (survives a reload)', async () => {
    // A prior session stored an image for T1 (as the composer does on paste).
    _idbMem.set(`${IMAGE_DRAFT_PREFIX}T1`, [{ media_type: 'image/png', data: 'AAAA' }]);

    const { container } = renderForm({ taskId: 'T1' });

    // Hydration is async (IndexedDB) — wait for the preview to render, rebuilt
    // as a data: URL from the stored part.
    await waitFor(() => {
      expect(container.querySelector('.message-attachment img')).toBeTruthy();
    });
    expect(container.querySelector('.message-attachment img'))
      .toHaveAttribute('src', 'data:image/png;base64,AAAA');
  });

  test('a different task does not see another task\'s stored images', async () => {
    _idbMem.set(`${IMAGE_DRAFT_PREFIX}T1`, [{ media_type: 'image/png', data: 'AAAA' }]);

    const { container } = renderForm({ taskId: 'T2' });

    // Let the async hydrate settle, then assert T2 has no image.
    await act(async () => { await Promise.resolve(); });
    expect(container.querySelector('.message-attachment img')).toBeNull();
  });

  test('a corrupt persisted entry is ignored, not crashed on', async () => {
    _idbMem.set(`${IMAGE_DRAFT_PREFIX}T1`, [{ media_type: '', data: '' }, null, 'bad']);

    const { container } = renderForm({ taskId: 'T1' });

    await act(async () => { await Promise.resolve(); });
    expect(container.querySelector('.message-attachment img')).toBeNull();
    // Composer still usable.
    expect(screen.getByRole('textbox')).toBeInTheDocument();
  });

  test('a send during the in-flight image read does NOT resurrect the sent image', async () => {
    // Race regression: the IDB read is issued at mount (capturing the stored
    // image) but is slow to resolve. If the operator sends in that window, the
    // stale read must NOT re-apply the just-sent image (it would risk a
    // duplicate re-send). The `length === 0` guard alone can't catch this —
    // hence imagesSettledRef is flipped synchronously on send.
    window.localStorage.setItem(`${DRAFT_STORAGE_PREFIX}T1`, 'fix the bug'); // text so the send proceeds
    _idbMem.set(`${IMAGE_DRAFT_PREFIX}T1`, [{ media_type: 'image/png', data: 'AAAA' }]);
    let releaseRead;
    _idbGate.promise = new Promise((r) => { releaseRead = r; }); // hold the read open

    const onSubmit = vi.fn().mockResolvedValue(true);
    const { container } = renderForm({ taskId: 'T1', onSubmit });

    // Operator sends (text is present, hydrated synchronously) before the image
    // read resolves.
    await act(async () => {
      fireEvent.submit(container.querySelector('form'));
    });
    expect(onSubmit).toHaveBeenCalledWith('fix the bug', []);

    // Now let the stale read resolve — it must be ignored.
    await act(async () => { releaseRead(); await Promise.resolve(); });

    expect(container.querySelector('.message-attachment img')).toBeNull();
  });

  test('clearing a task\'s image draft purges its durable entry (forget cleanup)', async () => {
    _idbMem.set(`${IMAGE_DRAFT_PREFIX}T1`, [{ media_type: 'image/png', data: 'AAAA' }]);
    await clearImageDraft('T1');
    expect(_idbMem.has(`${IMAGE_DRAFT_PREFIX}T1`)).toBe(false);
  });
});


describe('MessageForm — disabled + working states', () => {

  test('disabled prop blocks submission even on Enter', () => {
    const onSubmit = vi.fn();
    renderForm({
      taskId: 'T1', onSubmit,
      disabled: true,
      disabledReason: 'No record for this task on the server.',
    });

    const textarea = screen.getByRole('textbox');
    expect(textarea).toBeDisabled();
    // Even if somehow Enter fires, submit must be a no-op.
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });
    expect(onSubmit).not.toHaveBeenCalled();
  });

  test('disabled placeholder shows the disabledReason', () => {
    renderForm({
      taskId: 'T1',
      disabled: true,
      disabledReason: 'No record for this task on the server.',
    });

    const textarea = screen.getByRole('textbox');
    expect(textarea).toHaveAttribute(
      'placeholder',
      expect.stringContaining('No record for this task'),
    );
  });

  test('Submit button label flips to "Queue" while turnInFlight is true', () => {
    renderForm({ taskId: 'T1', turnInFlight: true });
    fireEvent.change(screen.getByRole('textbox'), {
      target: { value: 'follow-up' },
    });
    // Mid-turn the composer queues instead of steering — the button
    // says "Queue" and carries the is-queued accent.
    const submitButton = screen.getByRole('button', { name: /queue/i });
    expect(submitButton).toBeInTheDocument();
    expect(submitButton).toHaveClass('is-queued');
  });

  test('Submit button is "Send" when not in flight', () => {
    renderForm({ taskId: 'T1', turnInFlight: false });
    fireEvent.change(screen.getByRole('textbox'), {
      target: { value: 'something' },
    });
    expect(screen.getByRole('button', { name: /^send$/i })).toBeInTheDocument();
  });

  test('Send button is disabled when textarea is empty and no attachments', () => {
    renderForm({ taskId: 'T1' });
    // No text typed, nothing attached. Submit must be disabled to
    // prevent accidental empty-message submission.
    const submitButton = screen.getByRole('button', { name: /^send$/i });
    expect(submitButton).toBeDisabled();
  });

  test('Send button becomes enabled once text is typed', () => {
    renderForm({ taskId: 'T1' });
    const submit = screen.getByRole('button', { name: /^send$/i });
    expect(submit).toBeDisabled();
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'hi' } });
    expect(submit).not.toBeDisabled();
  });
});


describe('MessageForm — model selector', () => {

  test('renders a model selector when availableModels is non-empty', () => {
    renderForm({
      taskId: 'T1',
      availableModels: [
        { id: 'opus', label: 'Opus' },
        { id: 'sonnet', label: 'Sonnet' },
      ],
      selectedModel: 'opus',
    });

    const select = modelSelect();
    expect(select).toBeInTheDocument();
    expect(select).toHaveTextContent('Opus');
  });

  test('does NOT render a model selector when availableModels is empty', () => {
    renderForm({ taskId: 'T1', availableModels: [] });
    expect(screen.queryByRole('combobox', { name: /select model/i }))
      .not.toBeInTheDocument();
  });

  test('with no override, selects the default-flagged model and shows no "Default" option', () => {
    renderForm({
      taskId: 'T1',
      availableModels: [
        { id: 'opus', label: 'Opus 4.8' },
        { id: 'sonnet', label: 'Sonnet 4.6', default: true },
        { id: 'haiku', label: 'Haiku' },
      ],
      selectedModel: '',
    });
    const select = modelSelect();
    // The actual default model is shown selected — not an ambiguous "Default".
    expect(select).toHaveTextContent('Sonnet 4.6');
    fireEvent.click(select);
    expect(screen.queryByRole('option', { name: 'Default' })).not.toBeInTheDocument();
    const labels = screen.getAllByRole('option').map((o) => o.textContent);
    expect(labels).toEqual(['Opus 4.8', 'Sonnet 4.6', 'Haiku']);
  });

  test('an explicit per-task override wins over the default flag', () => {
    renderForm({
      taskId: 'T1',
      availableModels: [
        { id: 'opus', label: 'Opus 4.8' },
        { id: 'sonnet', label: 'Sonnet 4.6', default: true },
      ],
      selectedModel: 'opus',
    });
    expect(modelSelect()).toHaveTextContent('Opus 4.8');
  });

  test('changing the selected model fires onModelChange', () => {
    const onModelChange = vi.fn();
    renderForm({
      taskId: 'T1',
      availableModels: [
        { id: 'opus', label: 'Opus' },
        { id: 'sonnet', label: 'Sonnet' },
      ],
      selectedModel: 'opus',
      onModelChange,
    });

    choose(modelSelect(), 'Sonnet');
    expect(onModelChange).toHaveBeenCalledWith('sonnet');
  });
});


describe('MessageForm — effort selector', () => {

  test('renders an effort selector when effortLevels is non-empty', () => {
    renderForm({
      taskId: 'T1',
      effortLevels: ['low', 'medium', 'high', 'xhigh', 'max'],
      selectedEffort: 'high',
    });
    const select = effortSelect();
    expect(select).toBeInTheDocument();
    expect(select).toHaveTextContent('high');
  });

  test('does NOT render an effort selector when effortLevels is empty', () => {
    renderForm({ taskId: 'T1', effortLevels: [] });
    expect(screen.queryByRole('combobox', { name: /select reasoning effort/i }))
      .not.toBeInTheDocument();
  });

  test('changing the effort fires onEffortChange', () => {
    const onEffortChange = vi.fn();
    renderForm({
      taskId: 'T1',
      effortLevels: ['low', 'high', 'max'],
      selectedEffort: 'low',
      onEffortChange,
    });
    choose(effortSelect(), 'max');
    expect(onEffortChange).toHaveBeenCalledWith('max');
  });

  test('has NO "Auto" option — every choice is a concrete level', () => {
    renderForm({
      taskId: 'T1',
      effortLevels: ['low', 'medium', 'high', 'xhigh', 'max'],
      selectedEffort: '',
      effortDefault: 'high',
    });
    const select = effortSelect();
    fireEvent.click(select);
    const optionValues = screen.getAllByRole('option').map((o) => o.textContent);
    // No empty-value "Auto" option, and the label is gone too.
    expect(optionValues).toEqual(['low', 'medium', 'high', 'xhigh', 'max']);
    expect(screen.queryByText(/Effort: Auto/i)).not.toBeInTheDocument();
  });

  test('with no override, shows the backend default (the level that will run)', () => {
    renderForm({
      taskId: 'T1',
      effortLevels: ['low', 'medium', 'high', 'xhigh', 'max'],
      selectedEffort: '',
      effortDefault: 'high',
    });
    expect(effortSelect())
      .toHaveTextContent('high');
  });

  test('an explicit override wins over the default', () => {
    renderForm({
      taskId: 'T1',
      effortLevels: ['low', 'medium', 'high', 'xhigh', 'max'],
      selectedEffort: 'max',
      effortDefault: 'high',
    });
    expect(effortSelect())
      .toHaveTextContent('max');
  });

  test('falls back to the first level when neither override nor default is set', () => {
    renderForm({
      taskId: 'T1',
      effortLevels: ['low', 'medium', 'high'],
      selectedEffort: '',
      effortDefault: '',
    });
    expect(effortSelect())
      .toHaveTextContent('low');
  });
});


describe('MessageForm — composer-height CSS variable (--composer-h)', () => {
  // Operator-reported bug: typing a multi-paragraph message grew
  // the composer past the chat's fixed 120px bottom padding so the
  // last bubbles slipped behind the floating capsule. The fix
  // publishes the composer's current rendered height onto its
  // parent so EventLog's padding-bottom can track it via CSS calc.
  //
  // jsdom's ResizeObserver shim: jsdom doesn't ship ResizeObserver
  // natively. The MessageForm guards on ``typeof ResizeObserver``
  // and falls through to no-op when absent — so we polyfill it here
  // with a minimal stub that lets us observe whether the variable
  // gets published.

  function withResizeObserverStub(run) {
    const original = globalThis.ResizeObserver;
    class Stub {
      constructor(cb) { this._cb = cb; }
      observe() {}
      disconnect() {}
    }
    globalThis.ResizeObserver = Stub;
    try {
      return run();
    } finally {
      if (original === undefined) { delete globalThis.ResizeObserver; }
      else { globalThis.ResizeObserver = original; }
    }
  }

  test('writes --composer-h on the parent element on mount', () => {
    withResizeObserverStub(() => {
      // Render inside a real parent <div> so we can observe the
      // CSS variable being set on it (the component writes to
      // form.parentElement).
      const parent = document.createElement('div');
      document.body.appendChild(parent);
      try {
        render(
          <MessageForm
            taskId="T1" turnInFlight={false} onSubmit={vi.fn()}
          />,
          { container: parent },
        );
        // jsdom returns 0 for offsetHeight on unstyled elements,
        // but the contract is "the property exists" — so the
        // initial publish writes ``0px`` (still a valid value).
        const v = parent.style.getPropertyValue('--composer-h');
        expect(v).toMatch(/^\d+px$/);
      } finally {
        document.body.removeChild(parent);
      }
    });
  });

  test('removes --composer-h on unmount', () => {
    withResizeObserverStub(() => {
      const parent = document.createElement('div');
      document.body.appendChild(parent);
      try {
        const { unmount } = render(
          <MessageForm
            taskId="T1" turnInFlight={false} onSubmit={vi.fn()}
          />,
          { container: parent },
        );
        expect(parent.style.getPropertyValue('--composer-h')).toMatch(/^\d+px$/);
        unmount();
        // Cleanup must remove the var so the next mount starts
        // from a known state (and the CSS fallback re-engages).
        expect(parent.style.getPropertyValue('--composer-h')).toBe('');
      } finally {
        document.body.removeChild(parent);
      }
    });
  });

  test('no-op gracefully when ResizeObserver is unavailable', () => {
    // Environments without ResizeObserver (very old browsers, some
    // jsdom configs) must not crash on mount — the CSS fallback
    // (padding-bottom: calc(var(--composer-h, 94px) + 28px))
    // still keeps the last bubble visible at the default sizing.
    const original = globalThis.ResizeObserver;
    delete globalThis.ResizeObserver;
    try {
      const parent = document.createElement('div');
      document.body.appendChild(parent);
      try {
        // Must not throw.
        render(
          <MessageForm
            taskId="T1" turnInFlight={false} onSubmit={vi.fn()}
          />,
          { container: parent },
        );
        expect(parent.style.getPropertyValue('--composer-h')).toBe('');
      } finally {
        document.body.removeChild(parent);
      }
    } finally {
      if (original !== undefined) { globalThis.ResizeObserver = original; }
    }
  });
});


describe('MessageForm — server draft persistence (.kato-prompts.json)', () => {
  beforeEach(() => {
    _serverDrafts.clear();
    _idbMem.clear();
    window.localStorage.clear();
  });

  test('restores text from the server when the browser cache is empty', async () => {
    _serverDrafts.set('T1', { text: 'recovered from server', images: [] });
    renderForm({ taskId: 'T1' });
    // Async server read fills the empty composer.
    expect(await screen.findByDisplayValue('recovered from server')).toBeInTheDocument();
  });

  test('restores images from the server when the browser cache is empty', async () => {
    _serverDrafts.set('T1', { text: '', images: [{ media_type: 'image/png', data: 'AAAA' }] });
    const { container } = renderForm({ taskId: 'T1' });
    await waitFor(() => {
      expect(container.querySelector('.message-attachment img')).toBeTruthy();
    });
    expect(container.querySelector('.message-attachment img'))
      .toHaveAttribute('src', 'data:image/png;base64,AAAA');
  });

  test('a browser-cache draft wins — server only fills what is empty', async () => {
    window.localStorage.setItem(`${DRAFT_STORAGE_PREFIX}T1`, 'local draft');
    _serverDrafts.set('T1', { text: 'server draft', images: [] });
    renderForm({ taskId: 'T1' });
    // localStorage seeds instantly; the later server read must NOT overwrite it.
    expect(screen.getByRole('textbox')).toHaveValue('local draft');
    await act(async () => { await Promise.resolve(); });
    expect(screen.getByRole('textbox')).toHaveValue('local draft');
  });

  test('sending clears the server draft', async () => {
    _serverDrafts.set('T1', { text: 'queued thought', images: [] });
    const onSubmit = vi.fn().mockResolvedValue(true);
    const { container } = renderForm({ taskId: 'T1', onSubmit });
    expect(await screen.findByDisplayValue('queued thought')).toBeInTheDocument();
    await act(async () => { fireEvent.submit(container.querySelector('form')); });
    expect(onSubmit).toHaveBeenCalled();
    expect(_serverDrafts.has('T1')).toBe(false);  // server draft cleared on send
  });

  test('typing is mirrored to the server (debounced)', async () => {
    vi.useFakeTimers();
    try {
      renderForm({ taskId: 'T1' });
      // let the mount server-read resolve (arms the save), then type.
      await vi.runOnlyPendingTimersAsync();
      fireEvent.change(screen.getByRole('textbox'), { target: { value: 'persist me' } });
      expect(_serverDrafts.has('T1')).toBe(false);  // not yet — debounced
      await vi.advanceTimersByTimeAsync(600);
      expect(_serverDrafts.get('T1')).toEqual({ text: 'persist me', images: [] });
    } finally {
      vi.useRealTimers();
    }
  });
});


describe('MessageForm — @ file mention picker', () => {
  beforeEach(() => {
    _trees.value = [{
      repo_id: 'client',
      cwd: '/ws/client',
      tree: [{
        path: '/ws/client/src',
        name: 'src',
        children: [
          { path: '/ws/client/src/app.js', name: 'app.js' },
          { path: '/ws/client/src/util.js', name: 'util.js' },
        ],
      }],
    }];
  });

  // caret defaults to end-of-value (jsdom resets it there on a value set anyway).
  function typeAt(textarea, value) {
    fireEvent.change(textarea, { target: { value, selectionStart: value.length } });
  }

  test('typing @ opens the picker; picking inserts the repo-scoped reference', async () => {
    renderForm({ taskId: 'T-at' });
    const textarea = screen.getByRole('textbox');
    typeAt(textarea, '@app');

    const option = await screen.findByText('app.js');
    expect(option).toBeInTheDocument();
    // The menu uses onMouseDown so the textarea never blurs first.
    fireEvent.mouseDown(option);

    await waitFor(() => expect(textarea.value).toContain('`client/src/app.js`'));
  });

  test('the picker filters by the query after @', async () => {
    renderForm({ taskId: 'T-at2' });
    const textarea = screen.getByRole('textbox');
    typeAt(textarea, '@util');

    expect(await screen.findByText('util.js')).toBeInTheDocument();
    expect(screen.queryByText('app.js')).not.toBeInTheDocument();
  });

  test('Escape dismisses the picker without sending', async () => {
    const onSubmit = vi.fn();
    renderForm({ taskId: 'T-at3', onSubmit });
    const textarea = screen.getByRole('textbox');
    typeAt(textarea, '@app');
    expect(await screen.findByText('app.js')).toBeInTheDocument();

    fireEvent.keyDown(textarea, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByText('app.js')).not.toBeInTheDocument());
    expect(onSubmit).not.toHaveBeenCalled();
  });

  test('Enter picks the highlighted file instead of sending', async () => {
    const onSubmit = vi.fn();
    renderForm({ taskId: 'T-at4', onSubmit });
    const textarea = screen.getByRole('textbox');
    typeAt(textarea, '@app');
    expect(await screen.findByText('app.js')).toBeInTheDocument();

    fireEvent.keyDown(textarea, { key: 'Enter' });
    await waitFor(() => expect(textarea.value).toContain('`client/src/app.js`'));
    expect(onSubmit).not.toHaveBeenCalled();
  });

  describe('Stop while Claude is working', () => {
    test('an empty composer mid-turn offers Stop instead of a dead button', () => {
      // That button had no job while a turn was running with nothing typed —
      // it just sat disabled. It is exactly when you want to interrupt.
      const onStop = vi.fn();
      renderForm({ taskId: 'T1', turnInFlight: true, onStop });
      const stop = screen.getByRole('button', { name: /^stop /i });
      expect(stop).toBeEnabled();
      fireEvent.click(stop);
      expect(onStop).toHaveBeenCalledTimes(1);
    });

    test('typing turns Stop back into Queue — never kills the turn by accident', () => {
      const onStop = vi.fn();
      renderForm({ taskId: 'T1', turnInFlight: true, onStop });
      fireEvent.change(screen.getByRole('textbox'), { target: { value: 'follow-up' } });
      expect(screen.queryByRole('button', { name: /^stop /i })).toBeNull();
      expect(screen.getByRole('button', { name: /queue/i })).toBeInTheDocument();
      expect(onStop).not.toHaveBeenCalled();
    });

    test('no Stop when Claude is idle', () => {
      renderForm({ taskId: 'T1', turnInFlight: false, onStop: vi.fn() });
      expect(screen.queryByRole('button', { name: /^stop /i })).toBeNull();
    });

    test('no Stop when the composer is disabled (no live session)', () => {
      renderForm({ taskId: 'T1', turnInFlight: true, disabled: true, onStop: vi.fn() });
      expect(screen.queryByRole('button', { name: /^stop /i })).toBeNull();
    });

    test('no Stop when the parent wired no handler', () => {
      renderForm({ taskId: 'T1', turnInFlight: true });
      expect(screen.queryByRole('button', { name: /^stop /i })).toBeNull();
    });
  });
});

// --------------------------------------------------------------------------
// Up-arrow prompt recall
// --------------------------------------------------------------------------

describe('MessageForm — prompt recall with the up arrow', () => {
  beforeEach(() => { window.localStorage.clear(); });

  function composer(props = {}) {
    return render(
      <MessageForm taskId="T-1" onSubmit={vi.fn().mockResolvedValue({})} {...props} />,
    );
  }

  test('up arrow on an EMPTY composer recalls the previous prompt', async () => {
    const onSubmit = vi.fn().mockResolvedValue({});
    composer({ onSubmit });
    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'first prompt' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(onSubmit).toHaveBeenCalled());
    await waitFor(() => expect(box.value).toBe(''));

    fireEvent.keyDown(box, { key: 'ArrowUp' });
    await waitFor(() => expect(box.value).toBe('first prompt'));
  });

  test('up arrow in a NON-empty composer still moves the caret', () => {
    // Recall must not hijack the arrow while composing, or editing a
    // multi-line message becomes impossible.
    composer();
    const box = screen.getByRole('textbox');
    window.localStorage.setItem(
      'kato.promptHistory.v1.T-1', JSON.stringify(['older']),
    );
    fireEvent.change(box, { target: { value: 'half typed' } });
    fireEvent.keyDown(box, { key: 'ArrowUp' });
    expect(box.value).toBe('half typed');
  });

  test('repeated up walks further back, down comes forward and empties', async () => {
    composer();
    const box = screen.getByRole('textbox');
    window.localStorage.setItem(
      'kato.promptHistory.v1.T-1', JSON.stringify(['newest', 'older']),
    );
    fireEvent.keyDown(box, { key: 'ArrowUp' });
    await waitFor(() => expect(box.value).toBe('newest'));
    fireEvent.keyDown(box, { key: 'ArrowUp' });
    await waitFor(() => expect(box.value).toBe('older'));
    fireEvent.keyDown(box, { key: 'ArrowDown' });
    await waitFor(() => expect(box.value).toBe('newest'));
    fireEvent.keyDown(box, { key: 'ArrowDown' });
    await waitFor(() => expect(box.value).toBe(''));
  });

  test('no history means the arrow does nothing', () => {
    composer();
    const box = screen.getByRole('textbox');
    fireEvent.keyDown(box, { key: 'ArrowUp' });
    expect(box.value).toBe('');
  });
});

describe('MessageForm — the ultracode default does not stamp itself onto tasks', () => {
  test('mounting a task does NOT record a choice it never made', async () => {
    const { ultracodeStorageKey } = await import('../utils/composerDraft.js');
    localStorage.clear();
    renderForm({ taskId: 'untouched' });
    // Nothing written: the task stays "never chose", so a later change to
    // the Settings default still reaches it.
    expect(localStorage.getItem(ultracodeStorageKey('untouched'))).toBeNull();
  });

  test('a later change to the default still reaches an untouched task', async () => {
    const { writeUltracodeByDefault, _resetUltracodeDefaultPref } =
      await import('../utils/ultracodeDefaultPref.js');
    localStorage.clear();
    _resetUltracodeDefaultPref();

    // Operator opens the task, does not touch the chip, leaves.
    const { unmount } = renderForm({ taskId: 'untouched' });
    expect(ultracodeToggle()).toHaveAttribute('aria-checked', 'false');
    unmount();

    // Then turns the default on. The untouched task must pick it up.
    writeUltracodeByDefault(true);
    renderForm({ taskId: 'untouched' });
    expect(ultracodeToggle()).toHaveAttribute('aria-checked', 'true');
    _resetUltracodeDefaultPref();
  });

  test('an explicit toggle IS still persisted', async () => {
    const { ultracodeStorageKey } = await import('../utils/composerDraft.js');
    localStorage.clear();
    renderForm({ taskId: 'decided' });
    // Open the Modes popover once — it stays open across clicks, and
    // re-opening it would toggle it shut instead.
    const toggle = ultracodeToggle();
    fireEvent.click(toggle);
    expect(localStorage.getItem(ultracodeStorageKey('decided'))).toBe('on');
    fireEvent.click(toggle);
    // 'off', not null: an explicit off must stay distinguishable from
    // "never chose", or the Settings default would re-arm this task.
    expect(localStorage.getItem(ultracodeStorageKey('decided'))).toBe('off');
  });
});


// The composer must name the agent it is actually talking to. It said
// "Reply to Claude" in every tab, including Codex — the exact ambiguity
// separate agent tabs exist to remove.
describe('MessageForm — names the active backend', () => {
  test('the Codex tab says Reply to Codex', () => {
    render(<MessageForm taskId="T1" agentBackend="codex" onSubmit={() => {}} />);
    expect(screen.getByRole('textbox'))
      .toHaveAttribute('placeholder', 'Reply to Codex');
  });

  test('the Claude tab says Reply to Claude', () => {
    render(<MessageForm taskId="T1" agentBackend="claude" onSubmit={() => {}} />);
    expect(screen.getByRole('textbox'))
      .toHaveAttribute('placeholder', 'Reply to Claude');
  });

  test('the queue hint names the backend too', () => {
    render(
      <MessageForm taskId="T1" agentBackend="codex" turnInFlight onSubmit={() => {}} />,
    );
    expect(screen.getByRole('textbox'))
      .toHaveAttribute('placeholder', 'Queue another message… (sends when Codex is free)');
  });

  test('an unrecognised backend is echoed, not hidden', () => {
    // backendLabel deliberately returns the raw id for a backend it has no
    // label for, so a future transport reads correctly with no code change.
    render(<MessageForm taskId="T1" agentBackend="zzz" onSubmit={() => {}} />);
    expect(screen.getByRole('textbox'))
      .toHaveAttribute('placeholder', 'Reply to zzz');
  });

  test('no backend at all falls back to a neutral name', () => {
    // The real unknown state: before the session record has loaded.
    render(<MessageForm taskId="T1" onSubmit={() => {}} />);
    expect(screen.getByRole('textbox'))
      .toHaveAttribute('placeholder', 'Reply to the agent');
  });
});


// The Stop button names the agent it will stop — "Stop Claude" on a Codex
// tab named the wrong CLI in the one control that ends a running turn.
describe('MessageForm — Stop names the active agent', () => {
  test('the Codex tab offers "Stop Codex"', () => {
    render(
      <MessageForm
        taskId="T1" agentBackend="codex" turnInFlight onSubmit={() => {}}
        onStop={() => {}}
      />,
    );
    expect(screen.getByRole('button', { name: 'Stop Codex' })).toBeTruthy();
  });

  test('the Claude tab offers "Stop Claude"', () => {
    render(
      <MessageForm
        taskId="T1" agentBackend="claude" turnInFlight onSubmit={() => {}}
        onStop={() => {}}
      />,
    );
    expect(screen.getByRole('button', { name: 'Stop Claude' })).toBeTruthy();
  });
});


// Remote Control hands a task's live session to claude.ai / the Claude app.
// It is a Claude Code feature, so the row must not appear on a Codex tab —
// the operator asked for it "on the Claude input only".
describe('MessageForm — Remote Control is Claude-only', () => {
  const SUPPORTED = { supported: true, enabled: false, live: false, session_url: '' };

  function remoteControlSelect() {
    if (!screen.queryByRole('menu')) { openActions(); }
    return screen.queryByRole('combobox', { name: /remote control/i });
  }

  test('the Claude tab offers the toggle', () => {
    renderForm({ agentBackend: 'claude', remoteControl: SUPPORTED });
    expect(remoteControlSelect()).toBeTruthy();
  });

  test('the Codex tab does not', () => {
    // Even if the server answered ``supported`` — the tab is what the
    // operator is looking at, and Codex has no equivalent feature.
    renderForm({ agentBackend: 'codex', remoteControl: SUPPORTED });
    expect(remoteControlSelect()).toBeNull();
  });

  test('an unknown backend is treated as Claude', () => {
    // A single-backend host leaves the tab id empty; gating on an exact
    // 'claude' match would hide the toggle on exactly the hosts that can
    // use it.
    renderForm({ agentBackend: '', remoteControl: SUPPORTED });
    expect(remoteControlSelect()).toBeTruthy();
  });

  test('a CLI too old for the feature gets no toggle', () => {
    renderForm({
      agentBackend: 'claude',
      remoteControl: { ...SUPPORTED, supported: false },
    });
    expect(remoteControlSelect()).toBeNull();
  });

  test('no server answer yet means no toggle', () => {
    renderForm({ agentBackend: 'claude', remoteControl: null });
    expect(remoteControlSelect()).toBeNull();
  });

  test('the toggle reports the operator choice upward', () => {
    const onRemoteControlChange = vi.fn();
    renderForm({
      agentBackend: 'claude', remoteControl: SUPPORTED, onRemoteControlChange,
    });
    choose(remoteControlSelect(), 'On');
    expect(onRemoteControlChange).toHaveBeenCalledWith(true);
  });
});


// Which model ACTUALLY runs vs which one the operator explicitly pinned.
//
// The composer resolves an empty override to the backend's `default: true`
// model so the picker never reads "Default" (see effectiveModelId). That
// resolution also erased the distinction the operator needed: a task pinned
// to a gated tier and a task on the configured default rendered identically.
// One task sat ~18h on a gated model and the spend only showed up days later
// on the usage page.
describe('MessageForm — non-default model flag', () => {
  const MODELS = [
    { id: 'opus', label: 'Opus 5.5', default: true },
    { id: 'fable', label: 'Fable 5.1' },
  ];

  function triggerDot(container) {
    return container.querySelector('.composer-actions-trigger-dot');
  }

  test('an override away from the default is flagged', () => {
    const { container } = renderForm({
      availableModels: MODELS, selectedModel: 'fable',
    });
    expect(triggerDot(container)).not.toBeNull();
  });

  test('no override means no flag', () => {
    const { container } = renderForm({ availableModels: MODELS });
    expect(triggerDot(container)).toBeNull();
  });

  test('an override that MATCHES the default is not flagged', () => {
    // Pinning the same model you would have got anyway is not a surprise,
    // and flagging it would train the operator to ignore the marker.
    const { container } = renderForm({
      availableModels: MODELS, selectedModel: 'opus',
    });
    expect(triggerDot(container)).toBeNull();
  });

  test('nothing is flagged when the backend advertises no default', () => {
    // Without a `default: true` row there is no baseline to differ FROM, so
    // claiming "not your default" would be an invention.
    const { container } = renderForm({
      availableModels: [{ id: 'opus', label: 'Opus 5.5' }],
      selectedModel: 'opus',
    });
    expect(triggerDot(container)).toBeNull();
  });

  test('an empty catalog never flags', () => {
    const { container } = renderForm({ availableModels: [] });
    expect(triggerDot(container)).toBeNull();
  });
});


// Clicking an attachment opens it full size.
//
// The tile is 72px. That is enough to see THAT something is attached and not
// enough to see WHAT — the operator reported a screenshot reading as "just a
// white square". Two separate causes, fixed together: the tile used
// ``object-fit: cover``, which crops a wide screenshot to a centre sliver
// (often a blank region), and there was no way to open the image at all.
describe('MessageForm — attachment preview', () => {
  beforeEach(() => { _idbMem.clear(); _idbGate.promise = null; });

  const SRC = 'data:image/png;base64,AAAA';

  async function withAttachment(taskId = 'T1') {
    _idbMem.set(`${IMAGE_DRAFT_PREFIX}${taskId}`, [
      { media_type: 'image/png', data: 'AAAA' },
    ]);
    const view = renderForm({ taskId });
    await waitFor(() => {
      expect(view.container.querySelector('.message-attachment img')).toBeTruthy();
    });
    return view;
  }

  test('clicking the thumbnail opens the full image', async () => {
    await withAttachment();
    fireEvent.click(screen.getByRole('button', { name: /preview image 1/i }));
    const dialog = screen.getByRole('dialog', { name: /image preview/i });
    expect(dialog).toBeInTheDocument();
    expect(dialog.querySelector('.image-preview-full'))
      .toHaveAttribute('src', SRC);
  });

  test('no preview is open until the thumbnail is clicked', async () => {
    await withAttachment();
    expect(screen.queryByRole('dialog', { name: /image preview/i })).toBeNull();
  });

  test('Escape closes the preview', async () => {
    await withAttachment();
    fireEvent.click(screen.getByRole('button', { name: /preview image 1/i }));
    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: /image preview/i })).toBeNull();
    });
  });

  test('the remove button removes and never opens the preview', async () => {
    // The × sits on top of the tile. If the click fell through to the tile
    // the operator would get a lightbox for the image they just deleted.
    const { container } = await withAttachment();
    fireEvent.click(screen.getByRole('button', { name: /remove attachment/i }));
    expect(screen.queryByRole('dialog', { name: /image preview/i })).toBeNull();
    await waitFor(() => {
      expect(container.querySelector('.message-attachment img')).toBeNull();
    });
  });

  test('removing the previewed image closes it instead of showing another', async () => {
    // Needs TWO attachments to be meaningful. With one, removing it empties
    // the list and the defensive lookup closes the preview on its own — the
    // guard only earns its keep when a DIFFERENT image slides into the index
    // being previewed, which is the silent-swap this prevents.
    _idbMem.set(`${IMAGE_DRAFT_PREFIX}T1`, [
      { media_type: 'image/png', data: 'AAAA' },
      { media_type: 'image/png', data: 'BBBB' },
    ]);
    const { container } = renderForm({ taskId: 'T1' });
    await waitFor(() => {
      expect(container.querySelectorAll('.message-attachment img')).toHaveLength(2);
    });

    fireEvent.click(screen.getByRole('button', { name: /preview image 1/i }));
    expect(screen.getByRole('dialog', { name: /image preview/i })
      .querySelector('.image-preview-full')).toHaveAttribute('src', SRC);

    // Remove the FIRST image: index 0 now holds the second one.
    fireEvent.click(screen.getAllByRole('button', { name: /remove attachment/i })[0]);

    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: /image preview/i })).toBeNull();
    });
    // Belt and braces: it must not have silently swapped to image two.
    expect(document.querySelector('.image-preview-full')).toBeNull();
  });

  test('the thumbnail is a button, not a bare image', async () => {
    // It has to be reachable by keyboard; a click handler on <img> is not.
    await withAttachment();
    const opener = screen.getByRole('button', { name: /preview image 1/i });
    expect(opener.tagName).toBe('BUTTON');
    expect(opener.getAttribute('type')).toBe('button');
  });
});

test('the agent map opens from the composer without submitting the draft', () => {
  const { onSubmit } = renderForm({
    taskSummary: 'UI rebuild', agentBackend: 'claude', contextUsage: { used_tokens: 1234 },
    availableModels: [{ id: 'sonnet', label: 'Sonnet' }],
  });
  fireEvent.click(screen.getByRole('button', { name: /Agent map/ }));
  expect(screen.getByText('UI rebuild')).toBeTruthy();
  expect(screen.getByText('Sonnet · 1k tokens in context')).toBeTruthy();
  expect(screen.getByText('No background tasks running')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(onSubmit).not.toHaveBeenCalled();
});

describe('MessageForm skills from the actions menu', () => {
  test('"Find a skill" opens the / popup and keeps the typed words', () => {
    const onSubmit = vi.fn();
    render(<MessageForm taskId="T1" onSubmit={onSubmit} agentSkills={['simplify']} />);
    const box = document.querySelector('#message-input');
    fireEvent.change(box, { target: { value: 'the api folder' } });
    fireEvent.click(screen.getByRole('button', { name: 'Actions' }));
    fireEvent.click(screen.getByText('Find a skill (1)'));
    expect(screen.getByRole('listbox', { name: 'Commands and skills' })).toBeInTheDocument();
    fireEvent.mouseDown(screen.getByText('/simplify'));
    expect(box).toHaveValue('/simplify the api folder');

    // A name already started is searched on, the caret right after it.
    fireEvent.change(box, { target: { value: '/sim' } });
    box.setSelectionRange(0, 0);
    fireEvent.click(screen.getByRole('button', { name: 'Actions' }));
    fireEvent.click(screen.getByText('Find a skill (1)'));
    expect(box.selectionStart).toBe(4);
    expect(screen.getAllByRole('option')).toHaveLength(1);
    expect(onSubmit).not.toHaveBeenCalled();
  });
});

// Asked for: "when i type / on vs code automatically a skills menu pops up".
describe('MessageForm — typing / pops up commands and skills', () => {
  const type = (value) => {
    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value, selectionStart: value.length } });
    return box;
  };
  const popup = () => screen.queryByRole('listbox', { name: 'Commands and skills' });
  const rows = () => screen.getAllByRole('option').map((row) => row.firstChild.textContent);
  const renderForm = (props = {}) => {
    const onSubmit = vi.fn();
    render(<MessageForm taskId="SLASH-1" agentBackend="claude" onSubmit={onSubmit}
      agentSkills={['simplify', 'figma:figma-use']} {...props} />);
    return onSubmit;
  };

  test('it opens on the slash, narrows as you type, and a pick is not sent', () => {
    const onSubmit = renderForm();
    expect(popup()).toBeNull();
    type('/');
    expect(rows()).toEqual(expect.arrayContaining(['/compact', '/simplify', '/figma:figma-use']));
    const box = type('/sim');
    expect(rows()).toEqual(['/simplify']);
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(box).toHaveValue('/simplify ');
    expect(popup()).toBeNull();
    expect(onSubmit).not.toHaveBeenCalled();
    type('/simplify the parser');
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onSubmit).toHaveBeenCalledWith('/simplify the parser', []);
  });

  test('a command typed in full is sent by Enter', () => {
    const onSubmit = renderForm();
    fireEvent.keyDown(type('/compact'), { key: 'Enter' });
    expect(onSubmit).toHaveBeenCalledWith('/compact', []);
  });

  test('arrows, the mouse, Tab and Escape work as in the file picker', () => {
    renderForm();
    const box = type('/figma');
    fireEvent.keyDown(box, { key: 'Escape' });
    expect(popup()).toBeNull();
    type('/fig');
    fireEvent.keyDown(box, { key: 'Tab' });
    expect(box).toHaveValue('/figma:figma-use ');
    type('/s');
    fireEvent.mouseDown(screen.getByText('/simplify'));
    expect(box).toHaveValue('/simplify ');
  });

  test('a path and a slash inside a sentence open nothing', () => {
    renderForm();
    for (const text of ['/Users/me', 'and/or']) {
      type(text);
      expect(popup()).toBeNull();
    }
  });

  test('a skill that is not installed says where to add it, instead of nothing', () => {
    renderForm();
    type('/zzzz');
    expect(popup()).toHaveTextContent('Add skills in Settings → Skills');
  });
});
