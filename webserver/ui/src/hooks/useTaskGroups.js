import { useEffect, useMemo, useRef, useState } from 'react';
import { changeGroups, readTaskGroups, saveTaskGroups, taskSections } from '../utils/taskGroups.js';

export function useTaskGroups(top, children, attention, active, filter, reveal) {
  const [groups, setGroups] = useState(readTaskGroups);
  const [menu, setMenu] = useState(null);
  const selection = useRef({ active, reveal });
  const layout = useMemo(() => {
    return taskSections(groups, top, children, attention, active, filter);
  }, [groups, top, children, attention, active, filter]);

  function update(action) {
    setGroups((prev) => changeGroups(prev, action));
    setMenu(null);
  }
  useEffect(() => { saveTaskGroups(groups); }, [groups]);
  useEffect(() => {
    const changed = selection.current.active !== active || selection.current.reveal !== reveal;
    selection.current = { active, reveal };
    if (active && changed) {
      const name = layout.groupOf(active);
      setGroups((prev) => prev.some((g) => g.name === name && g.collapsed)
        ? changeGroups(prev, { type: 'fold', name, collapsed: false }) : prev);
    }
  }, [active, reveal, layout]);

  function context(event) {
    const row = event.target.closest('[data-task-id]');
    if (!row || event.target.closest('input')) { return; }
    event.preventDefault();
    const id = layout.family(row.dataset.taskId);
    const rect = row.getBoundingClientRect();
    setMenu({
      view: 'task', taskId: row.dataset.taskId, id, name: layout.groupOf(id), x: event.clientX || rect.left, y: event.clientY || rect.bottom,
    });
  }
  function open(event, view, name) {
    const rect = event.currentTarget.getBoundingClientRect();
    setMenu({ view, name, x: rect.left, y: rect.bottom });
  }
  function move(id, name) {
    update({ type: 'move', id: layout.family(id), name });
  }
  return { ...layout, groups, menu, setMenu, open, context, update, move };
}
