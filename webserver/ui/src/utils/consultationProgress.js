import { formatElapsed } from '../components/reviewLoop/reviewLoopHelpers.js';

// Where a running consultation round is, as the server saves it in
// ``turn.progress``: its steps, and each model's state in the current one.
const STEP_TITLES = {
  answers: 'Each model answers',
  combined: 'Writing the combined answer',
  agenda: 'Listing the decisions',
  votes: 'Each model votes',
  revision: 'Revising the answer',
};

function stepTitle(key) {
  return STEP_TITLES[key] || key;
}

// A failed model says WHY in a few words; its full message is the tooltip.
// The prefixes are the server's own (multi_chat_core_lib consultation._ask).
const FAILURE_REASONS = [
  ['The provider reported a usage or rate limit', 'Usage limit'],
  ['Not signed in', 'Not signed in'],
  ['That model is not available', 'Model not available'],
  ['The agent timed out', 'Timed out'],
  ['Stopped', 'Stopped'],
];

// "… try again at Dec 27th, 2026 12:27 AM." → "Dec 27th, 12:27 AM"
function retryTime(error) {
  const match = /try again (?:at|after|in) ([^.]+?)\.?\s*$/i.exec(String(error || ''));
  return match ? match[1].replace(/,?\s*\d{4}\b/, ',').replace(/,\s*,?/g, ', ').replace(/,\s*$/, '').trim() : '';
}

function failedState(model, took) {
  const error = String(model.error || '');
  const found = FAILURE_REASONS.find(([prefix]) => error.startsWith(prefix));
  if (!found) { return took ? `Failed after ${took}` : 'Failed'; }
  const [, reason] = found;
  if (reason === 'Usage limit') {
    const when = retryTime(error);
    return when ? `${reason} · until ${when}` : reason;
  }
  if (reason === 'Timed out') { return took ? `${reason} after ${took}` : reason; }
  return reason;
}

function modelState(model, nowSeconds) {
  const started = Number(model.started_at) || 0;
  const finished = Number(model.finished_at) || 0;
  const took = started ? formatElapsed((finished || nowSeconds) - started) : '';
  if (model.state === 'working') { return took ? `Working · ${took}` : 'Working'; }
  if (model.state === 'done') { return took ? `Done in ${took}` : 'Done'; }
  if (model.state === 'failed') { return failedState(model, took); }
  return 'Waiting';
}

// null when there is nothing to show yet (an older server, or before the
// first model starts): the page shows its plain "working" line instead.
export function consultationProgressView(progress, nowSeconds) {
  const steps = Array.isArray(progress?.steps) ? progress.steps : [];
  if (!steps.length) { return null; }
  const current = Math.min(Math.max(Number(progress.step) || 0, 0), steps.length - 1);
  const models = (steps[current].models || []).map((model) => ({
    ...model,
    status: modelState(model, nowSeconds),
  }));
  const finished = models.filter((model) => model.state === 'done' || model.state === 'failed').length;
  return {
    title: `Step ${current + 1} of ${steps.length} · ${stepTitle(steps[current].key)}`,
    steps: steps.map((step, index) => ({
      key: step.key,
      title: stepTitle(step.key),
      status: index < current ? 'done' : index === current ? 'current' : 'later',
    })),
    models,
    count: models.length ? `${finished} of ${models.length} finished` : '',
  };
}
