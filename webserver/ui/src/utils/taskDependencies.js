export function dependencyChoices(sessions, current, selected, query) {
  const names = new Map(selected.map((id) => [id, id]));
  for (const { task_id: id, task_summary: summary } of sessions) {
    if (id && id !== current) { names.set(id, [id, summary].filter(Boolean).join(' · ')); }
  }
  const needle = query.trim().toLowerCase();
  return [...names].filter(([, name]) => name.toLowerCase().includes(needle));
}

export function waitingLabel(session) {
  return session?.waiting_for?.length ? `Waiting for ${session.waiting_for.join(', ')}` : '';
}

export function dependenciesFor(sessions, id) {
  return sessions.find((session) => session.task_id === id)?.depends_on || [];
}
