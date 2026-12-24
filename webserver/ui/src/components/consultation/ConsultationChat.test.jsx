import { createEvent, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import ConsultationChat from './ConsultationChat.jsx';
import { fetchAgentPlanLimits } from '../../api.js';

vi.mock('../../api.js', async (original) => ({ ...(await original()), fetchAgentPlanLimits: vi.fn() }));

function openChat({ question = 'Check the cache', running = false, busy = false, workspaceReady = true } = {}) {
  const act = vi.fn().mockResolvedValue({ ok: true });
  const state = { participants: [], turns: [], running };
  const consultation = { state, workspaceReady, busy, act };
  render(<ConsultationChat consultation={consultation} />);
  const input = screen.getByRole('textbox', { name: 'Question for consultants' });
  fireEvent.change(input, { target: { value: question } });
  return { input, act };
}

test.each(['metaKey', 'ctrlKey'])('%s + Enter asks the models once and clears the accepted question', async (modifier) => {
  const question = 'Check the cache\nInclude invalidation';
  const { input, act } = openChat({ question });
  expect(fireEvent.keyDown(input, { key: 'Enter', [modifier]: true })).toBe(false);
  expect(act).toHaveBeenCalledExactlyOnceWith({ method: 'POST', body: { question } });
  await waitFor(() => expect(input).toHaveValue(''));
});

test.each([
  { question: '   ' }, { workspaceReady: false }, { busy: true }, { running: true },
])('the shortcut respects the Ask models button and never triggers Stop for %o', (options) => {
  const { input, act } = openChat(options);
  fireEvent.keyDown(input, { key: 'Enter', metaKey: true });
  expect(act).not.toHaveBeenCalled();
});

test('line breaks, composition and key repeat cannot submit a question', () => {
  const { input, act } = openChat();
  expect(fireEvent.keyDown(input, { key: 'a', metaKey: true })).toBe(true);
  const handled = createEvent.keyDown(input, { key: 'Enter', metaKey: true });
  handled.preventDefault();
  fireEvent(input, handled);
  for (const keys of [{}, { shiftKey: true }, { metaKey: true, isComposing: true },
    { ctrlKey: true, altKey: true }, { metaKey: true, shiftKey: true }]) {
    expect(fireEvent.keyDown(input, { key: 'Enter', ...keys })).toBe(true);
  }
  expect(fireEvent.keyDown(input, { key: 'Enter', metaKey: true, repeat: true })).toBe(false);
  expect(act).not.toHaveBeenCalled();
});

test('a rejected shortcut submission leaves the question available for retry', async () => {
  const { input, act } = openChat();
  act.mockResolvedValueOnce({ ok: false });
  const button = screen.getByRole('button', { name: 'Ask models' });
  expect(button.dataset.tooltip).toMatch(/Cmd\+Enter or Ctrl\+Enter/);
  fireEvent.keyDown(input, { key: 'Enter', metaKey: true });
  await act.mock.results[0].value;
  expect(input).toHaveValue('Check the cache');
  fireEvent.click(button);
  await waitFor(() => expect(input).toHaveValue(''));
  expect(act).toHaveBeenCalledTimes(2);
});

test('Change models opens the setup and stays visible, disabled, while the consultation runs', () => {
  const onEditModels = vi.fn();
  const state = { participants: [{ backend: 'claude', model: 'opus' }, { backend: 'codex', model: '' }], turns: [], running: false };
  const consultation = { state, workspaceReady: true, busy: false, act: vi.fn() };
  const { rerender } = render(<ConsultationChat consultation={consultation} onEditModels={onEditModels} />);
  expect(screen.getByText('2 models: Claude · opus, Codex')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Change models' }));
  expect(onEditModels).toHaveBeenCalledOnce();
  rerender(<ConsultationChat consultation={{ ...consultation, state: { ...state, running: true } }} onEditModels={onEditModels} />);
  const button = screen.getByRole('button', { name: 'Change models' });
  expect(button).toBeDisabled();
  expect(button.dataset.tooltip).toMatch(/Stop the consultation/);
});

test('a model stopped by a usage limit shows what its plan has left and when to try again', async () => {
  const resets = Date.now() / 1000 + 3 * 86400;
  fetchAgentPlanLimits.mockImplementation(async (backend) => (backend === 'codex'
    ? { backend, note: '', limits: { plan: 'plus', windows: [{ minutes: 10080, used_percent: 100, resets_at: resets }],
      credits: { balance: '0', unlimited: false } } }
    : { backend, limits: null, note: 'Run grok in a terminal and type /usage to see it.' }));
  const limit = 'The provider reported a usage or rate limit.';
  const turn = {
    id: 't', question: 'Q', answer: 'A', asked_at: 1, pending: false, error: '', review_of: 'x', decisions: [],
    master: { backend: 'claude', model: 'opus' },
    replies: [
      { backend: 'codex', model: 'gpt-6.2-sol', text: '', error: limit },
      { backend: 'grok', model: 'grok-4.7', text: '', error: limit },
      { backend: 'claude', model: 'sonnet', text: '', error: 'The agent timed out.' },
    ],
  };
  const consultation = { state: { participants: [], turns: [turn], running: false }, workspaceReady: true, busy: false, act: vi.fn() };
  render(<ConsultationChat consultation={consultation} />);
  expect(await screen.findByText(/^Try again after /)).toBeInTheDocument();
  expect(screen.getByText('Weekly limit')).toBeInTheDocument();
  expect(screen.getByText(/^100% used · resets /)).toBeInTheDocument();
  expect(screen.getByText('0 left')).toBeInTheDocument();
  expect(document.querySelector('.usage-bar.is-used-up .usage-bar-fill')).toHaveStyle({ width: '100%' });
  // Each model's reply or failure sits in its own indented body under the model's name.
  expect(document.querySelectorAll('.consultation-replies .consultation-reply-body')).toHaveLength(3);
  expect(await screen.findByText('Run grok in a terminal and type /usage to see it.')).toBeInTheDocument();
  // Only usage-limit failures ask.
  expect(fetchAgentPlanLimits.mock.calls.map(([backend]) => backend)).toEqual(['codex', 'grok']);
});

function runningTurn(progress) {
  const turn = { id: 't1', question: 'Plan it', asked_at: 1, replies: [], pending: true, progress };
  const consultation = { state: { participants: [], turns: [turn], running: true }, workspaceReady: true, busy: false, act: vi.fn() };
  render(<ConsultationChat consultation={consultation} />);
}

test('a running round lists each model with where it is, so finished ones are seen', () => {
  const now = Date.now() / 1000;
  runningTurn({
    step: 0,
    steps: [
      { key: 'answers', models: [
        { backend: 'claude', model: 'opus', state: 'done', started_at: now - 60, finished_at: now - 12, error: '' },
        { backend: 'codex', model: 'gpt-6.3', state: 'working', started_at: now - 5, finished_at: null, error: '' },
        { backend: 'bedrock', model: 'grok', state: 'failed', started_at: now - 60, finished_at: now, error: 'The agent timed out.' },
      ] },
      { key: 'combined', models: [] },
    ],
  });
  const status = screen.getByRole('status', { name: 'Consulting the selected models' });
  expect(status).toHaveTextContent('Step 1 of 2 · Each model answers');
  expect(status).toHaveTextContent('2 of 3 finished');
  expect(status).toHaveTextContent('Done in 48s');
  expect(status).toHaveTextContent(/Working · \ds/);
  expect(screen.getByText('Timed out after 1m 0s').dataset.tooltip).toBe('The agent timed out.');
  const rows = status.querySelectorAll('.consultation-progress-models li');
  expect([...rows].map((row) => row.className)).toEqual(['is-done', 'is-working', 'is-failed']);
  expect([...status.querySelectorAll('.consultation-progress-steps li')].map((step) => step.className))
    .toEqual(['is-current', 'is-later']);
});

test('before the server reports progress the round shows its plain working line', () => {
  runningTurn(undefined);
  expect(screen.getByRole('status')).toHaveTextContent('Consulting the selected models');
  expect(document.querySelector('.consultation-progress')).toBeNull();
});
