import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import SettingsDrawer from './SettingsDrawer.jsx';
import { _resetAllSettingsStore } from '../stores/allSettingsStore.js';
import { _resetReviewLoopModel, readReviewLoopModel } from './reviewLoop/reviewLoopModelPref.js';
import { _resetReviewLoopRounds, readReviewLoopRounds } from './reviewLoop/reviewLoopRoundsPref.js';
import { _resetReviewLoopStages, readReviewLoopStages } from './reviewLoop/reviewLoopStagesPref.js';

const reviewer = 'KATO_REVIEW_LOOP_REVIEWER_INSTRUCTIONS';
const timeout = 'KATO_REVIEW_LOOP_TIMEOUT_SECONDS';
const fields = [
  { key: timeout, label: 'Per-review timeout (seconds)', type: 'number', panel: 'review-loop' },
  { key: reviewer, label: 'Reviewer instructions', type: 'textarea', panel: 'review-loop',
    group: 'Prompt instructions', max_length: 4000, prompt_preview: 'Review [diff] carefully.' },
  { key: 'OTHER', label: 'A general setting', type: 'text' },
];
let saves;

beforeEach(() => {
  _resetAllSettingsStore();
  saves = [];
  const saved = {};
  vi.stubGlobal('fetch', async (url, init = {}) => {
    if (url === '/api/models') {
      return Response.json({ models: [{ id: 'opus' }, { id: 'sonnet' }] });
    }
    if (url === '/api/review-loop/default-model') { return Response.json({ model: 'opus' }); }
    if (url !== '/api/all-settings') { throw new Error(url); }
    if (init.method === 'POST') {
      const { updates } = JSON.parse(init.body);
      saves.push(updates);
      Object.assign(saved, updates);
      return Response.json({ restart_required: false, message: 'Saved.' });
    }
    const loaded = fields.map((field) => ({ ...field, value: saved[field.key] || '' }));
    return Response.json({ sections: [{ id: 'general', label: 'General', fields: loaded }] });
  });
  render(<SettingsDrawer open initialTab="review-loop" onClose={() => {}} />);
});

afterEach(() => {
  vi.unstubAllGlobals();
  _resetReviewLoopModel();
  _resetReviewLoopRounds();
  _resetReviewLoopStages();
});

test('the drawer shares all manual choices with the task pane', async () => {
  await screen.findByRole('option', { name: 'sonnet' });
  fireEvent.change(screen.getByLabelText('Review loop model'), { target: { value: 'sonnet' } });
  fireEvent.change(screen.getByLabelText('Review loop rounds'), { target: { value: '7' } });
  expect(screen.getAllByRole('checkbox')).toHaveLength(4);
  fireEvent.click(screen.getByLabelText(/Self-check in the main chat/));
  expect(readReviewLoopModel()).toBe('sonnet');
  expect(readReviewLoopRounds()).toBe(7);
  expect(readReviewLoopStages().self_check).toBe(true);
  expect(saves).toEqual([]);
});

test('the preview stays read-only while additions and timeout save, revert and clear', async () => {
  const summary = await screen.findByText('Reviewer instructions');
  expect(summary.parentElement.open).toBe(false);
  expect(screen.queryByText('A general setting')).toBeNull();
  fireEvent.click(screen.getByRole('tab', { name: 'Advanced' }));
  fireEvent.click(summary);
  fireEvent.click(screen.getByText('View built-in prompt'));
  expect(screen.getByText('Review [diff] carefully.').tagName).toBe('PRE');
  const box = screen.getByRole('textbox', { name: /Additional instructions/ });
  expect(box.maxLength).toBe(4000);
  fireEvent.change(box, { target: { value: 'Discard this.' } });
  expect(screen.getByText('Unsaved')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Revert' }));
  expect(box).toHaveValue('');
  expect(screen.queryByText('Unsaved')).toBeNull();
  fireEvent.change(box, { target: { value: 'Check cache keys.' } });
  fireEvent.change(screen.getByRole('spinbutton'), { target: { value: '3600' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save 2 changes' }));
  await waitFor(() => expect(saves).toEqual([{ [reviewer]: 'Check cache keys.', [timeout]: '3600' }]));
  await waitFor(() => expect(screen.queryByText('Revert')).toBeNull());
  const saved = await screen.findByDisplayValue('Check cache keys.');
  fireEvent.change(saved, { target: { value: '' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save 1 change' }));
  await waitFor(() => expect(saves[1]).toEqual({ [reviewer]: '' }));
});

test('search opens the matching editor from another tab', async () => {
  fireEvent.click(await screen.findByRole('tab', { name: 'General' }));
  expect(screen.queryByRole('spinbutton')).toBeNull();
  fireEvent.change(screen.getByLabelText('Search settings'), { target: { value: 'Reviewer instructions' } });
  fireEvent.click(screen.getByRole('option', { name: /Reviewer instructions/ }));
  expect(screen.getByRole('tab', { name: 'Review loop' })).toHaveAttribute('aria-selected', 'true');
  const editor = await screen.findByText('Reviewer instructions');
  await waitFor(() => expect(editor.parentElement.open).toBe(true));
});
