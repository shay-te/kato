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

export function consultationSetupReason(rows, backends) {
  if (rows.length < 2) { return 'Add at least two models.'; }
  if (rows.some((row) => !backends.includes(row.backend))) { return 'Choose an agent for each model.'; }
  const participants = rows.map(({ backend, model }) => JSON.stringify([backend, model.trim()]));
  if (new Set(participants).size !== rows.length) { return 'Choose a different agent or model version for each row.'; }
  return '';
}
