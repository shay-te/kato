import { useState } from 'react';
import { saveTaskDependencies } from '../api.js';
import { useBusyAction } from '../hooks/useBusyAction.js';
import { toast } from '../stores/toastStore.js';
import { dependenciesFor, dependencyChoices } from '../utils/taskDependencies.js';
import { toggleRepository } from './newTask/newTaskHelpers.js';

export function DependencyPicker({ sessions, taskId, selected, onChange }) {
  const [query, setQuery] = useState('');
  const choices = dependencyChoices(sessions, taskId, selected, query);
  const rows = choices.map(([id, label]) => {
    const checked = selected.includes(id);
    function toggle() { onChange(toggleRepository(selected, id)); }
    return (
      <label key={id} data-tooltip={label}>
        <input type="checkbox" checked={checked} onChange={toggle} />
        <span>{label}</span>
      </label>
    );
  });
  const list = rows.length ? rows : <small>No matching tasks</small>;
  const count = selected.length ? ` (${selected.length})` : '';
  const expanded = Boolean(taskId || selected.length);
  return (
    <details className="task-dependencies" open={expanded}>
      <summary>Depends on{count}</summary>
      <p>Wait until all selected tasks are done and merged. Work already running will continue.</p>
      <input type="search" aria-label="Search dependencies" placeholder="Search by ID or title"
        value={query} onChange={(event) => setQuery(event.target.value)} />
      <div className="dependency-list">{list}</div>
    </details>
  );
}

export function DependencyEditor({ sessions, taskId, close, refresh }) {
  const [selected, setSelected] = useState(() => { return dependenciesFor(sessions, taskId); });
  const [busy, save] = useBusyAction(async () => {
    const result = await saveTaskDependencies(taskId, selected);
    if (!result.ok) {
      toast.errorFromResult(result, { title: 'Could not save dependencies' });
      return;
    }
    close();
    refresh?.();
  });
  const hint = busy ? 'Saving dependencies for this task…' : 'Apply these dependencies to future starts';
  return (
    <div className="task-group-form">
      <strong>{taskId}</strong>
      <DependencyPicker sessions={sessions} taskId={taskId} selected={selected} onChange={setSelected} />
      <button type="button" disabled={busy} data-tooltip={hint} onClick={save}>Save dependencies</button>
    </div>
  );
}
