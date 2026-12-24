// Tests for ToastContainer. Subscribes to toastStore, renders each
// toast, and lets users dismiss them by clicking the card or the
// close button. Renders nothing when there are no toasts.

import { describe, test, expect, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';

import ToastContainer from './ToastContainer.jsx';
import { toastResult, toastStore } from '../stores/toastStore.js';
import {
  formatApprovePushResult, formatCreatePullRequestResult, formatMergeResult,
  formatPullResult, formatPushResult,
} from './sessionHeaderFormatters.js';


describe('ToastContainer', () => {

  beforeEach(() => {
    toastStore.clear();
  });
  afterEach(() => {
    toastStore.clear();
  });

  test('renders nothing when there are no toasts', () => {
    const { container } = render(<ToastContainer />);
    expect(container.firstChild).toBeNull();
  });

  test('a clean push names each repo in bold and explains the result once', () => {
    render(<ToastContainer />);
    const skipped_repositories = [
      { repository_id: 'admin-client', reason: 'nothing to push — origin already has every commit' },
      { repository_id: 'team/core_lib', reason: 'nothing to push — no commits on the task branch and a clean tree' },
      { repository_id: 'ui' },
    ];
    act(() => { toastResult(formatPushResult({ ok: true, body: { skipped_repositories } }, 'UNA-3701')); });
    expect(screen.getByText('Nothing to push (UNA-3701)')).toBeInTheDocument();
    const rows = screen.getAllByRole('listitem');
    expect(rows.map((row) => row.querySelector('strong').textContent)).toEqual(['admin-client', 'team/core_lib', 'ui']);
    expect(screen.getByText('origin already has every commit')).toBeInTheDocument();
    expect(screen.getByText('no commits on the task branch and a clean tree')).toBeInTheDocument();
    expect(rows[2]).toHaveTextContent('nothing to push');
    fireEvent.click(rows[0]);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  test('mixed push keeps its summary, multiline failure and full skip reason', () => {
    render(<ToastContainer />);
    const body = {
      pushed_repositories: ['client'],
      skipped_repositories: [{ repository_id: 'ui', reason: 'nothing to push — clean tree' }],
      failed_repositories: [{ repository_id: 'api', error: 'denied: <bad>\nretry' }],
    };
    act(() => { toastResult(formatPushResult({ ok: true, body })); });
    expect(screen.getByText(/pushed 1 repo\(s\): client/)).toBeInTheDocument();
    expect(screen.getByText('nothing to push — clean tree')).toBeInTheDocument();
    const failure = screen.getByText('api').closest('li');
    expect(failure).toHaveTextContent('✗');
    expect(failure.textContent).toContain('denied: <bad>\nretry');
    fireEvent.click(failure);
    expect(screen.getByRole('alert')).toBeInTheDocument();
  });

  test.each([
    [formatPullResult, { pulled_repositories: [{ repository_id: 'api', commits_pulled: 2 }] }, '✓'],
    [formatMergeResult, { skipped_repositories: [{ repository_id: 'api', reason: 'blocked' }] }, '⚠'],
    [formatCreatePullRequestResult, { created_pull_requests: [{ repository_id: 'api', url: 'https://example.org' }] }, '✓'],
    [formatApprovePushResult, { result: { failed_repositories: [{ repository_id: 'api' }] } }, '✗'],
  ])('repository results share one layout for %s', (format, body, marker) => {
    render(<ToastContainer />);
    act(() => { toastResult(format({ ok: true, body })); });
    expect(screen.getByRole('listitem')).toHaveTextContent(marker);
    expect(screen.getByText('api').tagName).toBe('STRONG');
  });

  test('unstructured messages stay literal even when they resemble a repository result', () => {
    render(<ToastContainer />);
    const message = '• info: user input';
    act(() => { toastResult({ message }); });
    expect(screen.getByText(message)).toBeInTheDocument();
    expect(screen.queryByRole('list')).toBeNull();
  });

  test('renders each toast pushed onto the store', () => {
    render(<ToastContainer />);
    act(() => {
      toastStore.push({ kind: 'success', title: 'Saved', message: 'all good' });
      toastStore.push({ kind: 'error', title: 'Boom', message: 'broke' });
    });
    expect(screen.getByText('Saved')).toBeInTheDocument();
    expect(screen.getByText('all good')).toBeInTheDocument();
    expect(screen.getByText('Boom')).toBeInTheDocument();
    expect(screen.getByText('broke')).toBeInTheDocument();
  });

  test('toast card has kind-driven class (toast-success)', () => {
    const { container } = render(<ToastContainer />);
    act(() => {
      toastStore.push({ kind: 'success', message: 'yay' });
    });
    expect(container.querySelector('.toast.toast-success')).toBeInTheDocument();
  });

  test('clicking the close button dismisses the toast', () => {
    render(<ToastContainer />);
    act(() => {
      toastStore.push({ kind: 'info', message: 'hello' });
    });
    expect(screen.getByText('hello')).toBeInTheDocument();

    act(() => {
      fireEvent.click(screen.getByLabelText('Dismiss notification'));
    });
    expect(screen.queryByText('hello')).not.toBeInTheDocument();
  });

  test('clicking the toast card body also dismisses', () => {
    render(<ToastContainer />);
    act(() => {
      toastStore.push({ kind: 'info', message: 'click me' });
    });
    const card = screen.getByText('click me').closest('.toast');
    expect(card).toBeInTheDocument();
    act(() => {
      fireEvent.click(card);
    });
    expect(screen.queryByText('click me')).not.toBeInTheDocument();
  });

  test('pressing Escape on a focused card dismisses it', () => {
    render(<ToastContainer />);
    act(() => {
      toastStore.push({ kind: 'info', message: 'escape me' });
    });
    const card = screen.getByText('escape me').closest('.toast');
    act(() => {
      fireEvent.keyDown(card, { key: 'Escape' });
    });
    expect(screen.queryByText('escape me')).not.toBeInTheDocument();
  });

  test('renders the kind glyph (success → ✓)', () => {
    render(<ToastContainer />);
    act(() => {
      toastStore.push({ kind: 'success', message: 'ok' });
    });
    expect(screen.getByText('✓')).toBeInTheDocument();
  });

  test('falls back to "info" glyph when kind is unspecified', () => {
    render(<ToastContainer />);
    act(() => {
      toastStore.push({ message: 'plain' });
    });
    // _glyph default branch returns the info character.
    expect(screen.getByText('ℹ')).toBeInTheDocument();
  });
});


// A STICKY toast (no auto-dismiss) is a report the operator is meant to
// read — the per-repo Update-source result runs to a dozen lines. Clicking
// anywhere to dismiss made that impossible to read carefully: selecting a
// repo name or a file path out of it destroyed the only copy of it.
describe('ToastContainer — sticky toasts close on the × only', () => {
  beforeEach(() => { toastStore.clear(); });
  afterEach(() => { toastStore.clear(); });

  function showSticky() {
    act(() => {
      toastStore.push({
        kind: 'warning',
        title: 'Source partially updated — 1 problem',
        message: '⚠ 1 repo(s) need your attention',
        durationMs: 0,
      });
    });
  }

  test('clicking the body does NOT dismiss a sticky toast', () => {
    const { container } = render(<ToastContainer />);
    showSticky();
    act(() => {
      fireEvent.click(container.querySelector('.toast-message'));
      fireEvent.click(container.querySelector('.toast'));
    });
    expect(container.querySelectorAll('.toast')).toHaveLength(1);
  });

  test('the × still dismisses it', () => {
    const { container } = render(<ToastContainer />);
    showSticky();
    act(() => {
      fireEvent.click(container.querySelector('.toast-close'));
    });
    expect(container.querySelectorAll('.toast')).toHaveLength(0);
  });

  test('Escape still dismisses it — a keypress is deliberate', () => {
    const { container } = render(<ToastContainer />);
    showSticky();
    act(() => {
      fireEvent.keyDown(container.querySelector('.toast'), { key: 'Escape' });
    });
    expect(container.querySelectorAll('.toast')).toHaveLength(0);
  });

  test('a TIMED toast still closes on a body click', () => {
    // The right affordance for something about to vanish by itself.
    const { container } = render(<ToastContainer />);
    act(() => {
      toastStore.push({ kind: 'info', title: 'timed', durationMs: 7000 });
    });
    act(() => { fireEvent.click(container.querySelector('.toast')); });
    expect(container.querySelectorAll('.toast')).toHaveLength(0);
  });

  test('a toast with no duration given behaves as timed', () => {
    // The store defaults it; click-anywhere is the long-standing behaviour
    // and stays the default.
    const { container } = render(<ToastContainer />);
    act(() => { toastStore.push({ kind: 'info', title: 'default' }); });
    act(() => { fireEvent.click(container.querySelector('.toast')); });
    expect(container.querySelectorAll('.toast')).toHaveLength(0);
  });
});


// ── A scrollable report must survive the drag that scrolls it ──────────────
// A long message scrolls inside the card. On a TIMED toast the whole card is
// click-to-dismiss, so releasing the scrollbar thumb lands a click that would
// throw the report away mid-read.

describe('ToastContainer — scrollable message', () => {
  beforeEach(() => { toastStore.clear(); });
  afterEach(() => { toastStore.clear(); });

  function setScrollable(el, scrollable) {
    // jsdom has no layout: scrollHeight/clientHeight are always 0, so the
    // overflow state has to be stated explicitly.
    Object.defineProperty(el, 'scrollHeight', { value: scrollable ? 500 : 20, configurable: true });
    Object.defineProperty(el, 'clientHeight', { value: 20, configurable: true });
  }

  test('clicking a SCROLLABLE message does not dismiss a timed toast', () => {
    const { container } = render(<ToastContainer />);
    act(() => {
      toastStore.push({ kind: 'info', title: 'Pushed', message: 'many\nlines', durationMs: 7000 });
    });
    const message = container.querySelector('.toast-message');
    setScrollable(message, true);

    act(() => { fireEvent.click(message); });

    expect(container.querySelectorAll('.toast')).toHaveLength(1);
  });

  test('clicking a SHORT message still dismisses a timed toast', () => {
    // The affordance is unchanged for a card about to vanish by itself.
    const { container } = render(<ToastContainer />);
    act(() => {
      toastStore.push({ kind: 'info', title: 'Saved', message: 'ok', durationMs: 7000 });
    });
    const message = container.querySelector('.toast-message');
    setScrollable(message, false);

    act(() => { fireEvent.click(message); });

    expect(container.querySelectorAll('.toast')).toHaveLength(0);
  });

  test('the × closes a toast whose message is scrollable', () => {
    // The close button is outside .toast-message precisely so it stays
    // reachable no matter how long the report is.
    const { container } = render(<ToastContainer />);
    act(() => {
      toastStore.push({ kind: 'warning', title: 'Pushed', message: 'many\nlines' });
    });
    setScrollable(container.querySelector('.toast-message'), true);

    act(() => { fireEvent.click(container.querySelector('.toast-close')); });

    expect(container.querySelectorAll('.toast')).toHaveLength(0);
  });
});
