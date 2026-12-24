import assert from 'node:assert/strict';
import test from 'node:test';

import { consultationProgressView } from './consultationProgress.js';

const model = (state, extra = {}) => ({
  backend: 'claude', model: state, state, started_at: null, finished_at: null, error: '', ...extra,
});

test('nothing to show before the server reports a step', () => {
  assert.equal(consultationProgressView(undefined, 0), null);
  assert.equal(consultationProgressView({ step: 0, steps: [] }, 0), null);
});

test('each model of the current step says where it is and for how long', () => {
  const view = consultationProgressView({
    step: 0,
    steps: [
      { key: 'answers', models: [
        model('waiting'),
        model('working', { started_at: 100 }),
        model('done', { started_at: 100, finished_at: 148 }),
        model('failed', { started_at: 100, finished_at: 700, error: 'The agent timed out.' }),
        model('working'),
      ] },
      { key: 'combined', models: [] },
    ],
  }, 172);
  assert.equal(view.title, 'Step 1 of 2 · Each model answers');
  assert.deepEqual(view.steps.map((step) => [step.title, step.status]),
    [['Each model answers', 'current'], ['Writing the combined answer', 'later']]);
  assert.deepEqual(view.models.map((entry) => entry.status),
    ['Waiting', 'Working · 1m 12s', 'Done in 48s', 'Timed out after 10m 0s', 'Working']);
  assert.equal(view.count, '2 of 5 finished');
});

test('a review names its steps, marks the earlier ones done, and keeps the step in range', () => {
  const view = consultationProgressView({
    step: 9,
    steps: [{ key: 'agenda', models: [] }, { key: 'votes', models: [] }, { key: 'mystery', models: [] }],
  }, 0);
  assert.equal(view.title, 'Step 3 of 3 · mystery');
  assert.deepEqual(view.steps.map((step) => step.status), ['done', 'done', 'current']);
  assert.equal(view.count, '');
  assert.equal(consultationProgressView({ step: 1, steps: [{ key: 'revision' }, { key: 'votes' }] }, 0)
    .steps[0].title, 'Revising the answer');
});

test('a failed model says why in a few words, and when a usage limit resets', () => {
  const failed = (error) => model('failed', { started_at: 100, finished_at: 106, error });
  const view = consultationProgressView({ step: 0, steps: [{ key: 'answers', models: [
    failed('The provider reported a usage or rate limit. The agent said: You’ve hit your usage limit. '
      + 'Upgrade to Pro, visit the usage page or try again at Dec 27th, 2026 12:27 AM.'),
    failed('The provider reported a usage or rate limit. The agent said: 429 Too Many Requests'),
    failed('Not signed in. The agent said: run grok login'),
    failed('That model is not available. The agent said: unknown model id'),
    failed('Stopped.'),
    failed('The agent failed to respond. See the server log for details.'),
  ] }] }, 200);
  assert.deepEqual(view.models.map((entry) => entry.status), [
    'Usage limit · until Dec 27th, 12:27 AM',
    'Usage limit',
    'Not signed in',
    'Model not available',
    'Stopped',
    'Failed after 6s',
  ]);
});
