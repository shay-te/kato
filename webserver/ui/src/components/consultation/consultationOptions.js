import { backendLabel } from '../AgentBackendChip.jsx';

export function consultationModelLabel({ backend, model }) {
  const label = backendLabel(backend);
  return model ? `${label} · ${model}` : label;
}

export function consultationSetupReason(rows, master, backends) {
  if (rows.length < 2) { return 'Add at least two models.'; }
  if (rows.some((row) => !backends.includes(row.backend))) { return 'Choose an agent for each model.'; }
  if (!rows.some((row) => row.id === master)) { return 'Choose one model as the master.'; }
  const participants = rows.map(({ backend, model }) => JSON.stringify([backend, model.trim()]));
  if (new Set(participants).size !== rows.length) { return 'Choose a different agent or model version for each row.'; }
  return '';
}
