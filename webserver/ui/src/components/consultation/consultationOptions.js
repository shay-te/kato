import { backendLabel } from '../AgentBackendChip.jsx';

const DECISION_GROUPS = [
  ['consensus', 'Consensus'],
  ['majority', 'Majority support'],
  ['unresolved', 'Unresolved'],
];

export function delphiDecisionGroups(decisions) {
  return DECISION_GROUPS.map(([status, title]) => ({
    status, title, decisions: decisions.filter((decision) => decision.status === status),
  })).filter((group) => group.decisions.length > 0);
}

export function consultationModelLabel({ backend, model }) {
  const label = backendLabel(backend);
  return model ? `${label} · ${model}` : label;
}

export function consultationQuestionBlock({ workspaceReady, busy, state }, question) {
  if (!workspaceReady) { return 'Prepare the task workspace before asking a question.'; }
  if (busy || state.running) { return 'Wait for the current request to finish before asking another question.'; }
  if (!question.trim()) { return 'Enter a question to consult the models.'; }
  return '';
}

export function consultationSetupReason(rows, backends) {
  if (rows.length < 2) { return 'Add at least two models.'; }
  if (rows.some((row) => !backends.includes(row.backend))) { return 'Choose an agent for each model.'; }
  const participants = rows.map(({ backend, model }) => JSON.stringify([backend, model.trim()]));
  if (new Set(participants).size !== rows.length) { return 'Choose a different agent or model version for each row.'; }
  return '';
}
