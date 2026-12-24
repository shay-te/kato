// "Sign in later": kato's main screen says the agent in front is signed out —
// Claude Code's sign-in runs from it; Grok's own command is named. The API is the one stand-in, answering the way
// quick_start_routes.py does.
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';

vi.mock('../api.js', () => ({
  fetchQuickStartChecks: vi.fn(),
  startClaudeSignIn: vi.fn(),
  fetchClaudeSignIn: vi.fn(),
  sendClaudeSignInCode: vi.fn(),
  cancelClaudeSignIn: vi.fn(),
}));

import * as api from '../api.js';
import AgentSignInBanner from './AgentSignInBanner.jsx';

const claude = (agent) => ({ agent: { agent: 'claude', installed: true, version: '2.1.325', ...agent }, git: { installed: true } });
const SIGNED_OUT = claude({ logged_in: false });
const SIGNED_IN = claude({ logged_in: true });
const NOTE = /Claude Code is not signed in/;

beforeEach(() => { vi.clearAllMocks(); });

describe('AgentSignInBanner', () => {
  test('signed out: says so and offers the sign-in', async () => {
    api.fetchQuickStartChecks.mockResolvedValue(SIGNED_OUT);
    api.startClaudeSignIn.mockResolvedValue({ ok: true, body: { state: 'waiting', link: 'https://claude.example/x', asks_for_code: false } });
    render(<AgentSignInBanner agent="claude" />);
    expect(await screen.findByText(NOTE)).toBeInTheDocument();
    expect(api.fetchQuickStartChecks).toHaveBeenCalledWith('claude');
    fireEvent.click(screen.getByRole('button', { name: 'Sign in to Claude' }));
    expect(await screen.findByText(/A browser window opened to sign in/)).toBeInTheDocument();
  });

  test('nothing to say: signed in, not installed, cannot tell, or the question failed', async () => {
    for (const answer of [SIGNED_IN, claude({ installed: false, logged_in: null }), claude({ logged_in: null })]) {
      api.fetchQuickStartChecks.mockResolvedValueOnce(answer);
      const { container, unmount } = render(<AgentSignInBanner agent="claude" />);
      await waitFor(() => expect(api.fetchQuickStartChecks).toHaveBeenCalled());
      expect(container).toBeEmptyDOMElement();
      unmount();
      vi.clearAllMocks();
    }
    api.fetchQuickStartChecks.mockRejectedValueOnce(new Error('offline'));
    const { container } = render(<AgentSignInBanner agent="claude" />);
    await waitFor(() => expect(api.fetchQuickStartChecks).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  test('not asked at all with no agent in front (setup mode)', () => {
    const { container } = render(<AgentSignInBanner agent="" />);
    expect(container).toBeEmptyDOMElement();
    expect(api.fetchQuickStartChecks).not.toHaveBeenCalled();
  });

  test('a sign-in done elsewhere clears it when the window comes back', async () => {
    api.fetchQuickStartChecks.mockResolvedValueOnce(SIGNED_OUT);
    render(<AgentSignInBanner agent="claude" />);
    await screen.findByText(NOTE);
    api.fetchQuickStartChecks.mockResolvedValueOnce(SIGNED_IN);
    await act(async () => { window.dispatchEvent(new Event('focus')); });
    await waitFor(() => expect(screen.queryByText(NOTE)).toBeNull());
    expect(api.fetchQuickStartChecks).toHaveBeenCalledTimes(2);
    // Signed in: the window coming back asks nothing more.
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(api.fetchQuickStartChecks).toHaveBeenCalledTimes(2);
  });

  // Grok's sign-in is its own command, run in a terminal: the banner names it
  // and asks again on request (or when the window comes back).
  test('Grok signed out: names grok login, and clears once signed in', async () => {
    const grok = (agent) => ({ agent: { agent: 'grok', installed: true, version: '1.0.116', login_command: 'grok login', ...agent } });
    api.fetchQuickStartChecks.mockResolvedValueOnce(grok({ logged_in: false }));
    render(<AgentSignInBanner agent="grok" />);
    expect(await screen.findByText(/Grok is not signed in .* Run grok login in a terminal/)).toBeInTheDocument();
    expect(api.fetchQuickStartChecks).toHaveBeenCalledWith('grok');
    expect(screen.queryByRole('button', { name: 'Sign in to Claude' })).toBeNull();
    api.fetchQuickStartChecks.mockResolvedValueOnce(grok({ logged_in: true }));
    fireEvent.click(screen.getByRole('button', { name: 'I signed in — check again' }));
    await waitFor(() => expect(screen.queryByText(/Grok is not signed in/)).toBeNull());
  });

  test('an agent that cannot say (Codex) shows nothing', async () => {
    api.fetchQuickStartChecks.mockResolvedValue({ agent: { agent: 'codex', installed: true, logged_in: null, login_command: 'codex login' } });
    const { container } = render(<AgentSignInBanner agent="codex" />);
    await waitFor(() => expect(api.fetchQuickStartChecks).toHaveBeenCalledWith('codex'));
    expect(container).toBeEmptyDOMElement();
  });
});
