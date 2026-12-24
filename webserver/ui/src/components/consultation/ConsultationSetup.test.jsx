// A model on an agent that is not signed in cannot answer: the row says so
// (a warning beside the agent) before the consultation is asked anything.
import { beforeEach, expect, test, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';

vi.mock('../../api.js', () => ({
  fetchQuickStartChecks: vi.fn(),
  fetchClaudeModels: vi.fn().mockResolvedValue([]),
  fetchModels: vi.fn().mockResolvedValue({ models: [] }),
}));

import * as api from '../../api.js';
import ConsultationSetup from './ConsultationSetup.jsx';

const status = (agent, loggedIn) => ({
  agent: { agent, installed: true, logged_in: loggedIn, login_command: agent === 'grok' ? 'grok login' : '' },
});

beforeEach(() => {
  vi.clearAllMocks();
  api.fetchQuickStartChecks.mockImplementation(async (agent) => status(agent, agent === 'grok' ? false : true));
});

function open(participants) {
  render(<ConsultationSetup state={{ participants }} backends={['claude', 'grok', 'codex']}
    busy={false} error="" onClose={() => {}} onSave={() => {}} />);
}

test('a signed-out Grok row shows a warning naming its sign-in', async () => {
  open([{ backend: 'claude', model: '' }, { backend: 'grok', model: 'grok-4.6' }]);
  const warning = await screen.findByRole('img', { name: /Grok is not signed in/ });
  expect(warning.dataset.tooltip).toMatch(/Run grok login in a terminal/);
  expect(screen.getAllByRole('img', { name: /not signed in/ })).toHaveLength(1);  // Claude is signed in
  expect(api.fetchQuickStartChecks).toHaveBeenCalledWith('grok');
});

test('no warning when signed in, when it cannot tell, or before an agent is picked', async () => {
  api.fetchQuickStartChecks.mockImplementation(async (agent) => status(agent, agent === 'grok' ? true : null));
  open([{ backend: 'grok', model: '' }, { backend: 'codex', model: '' }, { backend: '', model: '' }]);
  await waitFor(() => expect(api.fetchQuickStartChecks).toHaveBeenCalledTimes(2));
  expect(screen.queryByRole('img', { name: /not signed in/ })).toBeNull();
  expect(api.fetchQuickStartChecks).not.toHaveBeenCalledWith('');
});
