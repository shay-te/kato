import { parseJsonOr } from './json.js';
import { readStorageString, writeStorageItem } from './storage.js';
import { familyOrder } from './subtaskTabs.js';
import { moveTab } from './tabOrder.js';

const STORAGE_KEY = 'kato.taskGroups';
export const UNGROUPED = 'Ungrouped';

export function groupNameError(groups, name, current) {
  const label = name.trim().toLowerCase();
  if (!label) { return 'Enter a group name.'; }
  if (label === UNGROUPED.toLowerCase() || groups.some((g) => g.name !== current && g.name.toLowerCase() === label)) {
    return 'Choose a different name. This one is already in use.';
  }
  return '';
}

function ungrouped(collapsed = false) {
  return { name: UNGROUPED, ids: [], collapsed };
}

export function readTaskGroups() {
  const stored = parseJsonOr(readStorageString(STORAGE_KEY), null);
  if (!Array.isArray(stored)) { return []; }
  const groups = [];
  const seen = new Set();
  for (const group of stored) {
    if (typeof group?.name !== 'string' || !Array.isArray(group.ids)) { continue; }
    const name = group.name.trim();
    if (name === UNGROUPED || groupNameError(groups, name)) { continue; }
    const ids = group.ids.filter((id) => {
      if (typeof id !== 'string' || !id || seen.has(id)) { return false; }
      seen.add(id);
      return true;
    });
    groups.push({ name, ids, collapsed: group.collapsed === true });
  }
  const loose = stored.find((group) => group?.name === UNGROUPED);
  return groups.length ? [ungrouped(loose?.collapsed === true), ...groups] : [];
}

export function saveTaskGroups(groups) {
  writeStorageItem(STORAGE_KEY, groups.length ? JSON.stringify(groups) : '');
}

function moveTo(groups, id, name) {
  return groups.map((group) => {
    const ids = group.ids.filter((key) => key !== id);
    if (group.name !== name) { return { ...group, ids }; }
    if (name !== UNGROUPED) { ids.push(id); }
    return { ...group, ids, collapsed: false };
  });
}

export function changeGroups(groups, { type, name, label, id, direction, collapsed }) {
  if (type === 'create' || type === 'rename') {
    if (groupNameError(groups, label, type === 'rename' ? name : '')) { return groups; }
  }
  switch (type) {
    case 'create': {
      const [loose = ungrouped(), ...custom] = groups;
      const next = [loose, { name: label.trim(), ids: [], collapsed: false }, ...custom];
      return id ? moveTo(next, id, label.trim()) : next;
    }
    case 'rename':
      return groups.map((g) => g.name === name ? { ...g, name: label.trim() } : g);
    case 'delete':
      return groups.length === 2 ? [] : groups.filter((g) => g.name !== name);
    case 'move':
      return moveTo(groups, id, name);
    case 'reorder': {
      const index = groups.findIndex((g) => g.name === name);
      return moveTab(groups, name, groups[index + direction]?.name, {
        keyOf: (g) => g.name, pinnedOf: (g) => g.name === UNGROUPED,
      });
    }
    case 'fold':
      return groups.map((g) => !name || g.name === name ? { ...g, collapsed } : g);
    default:
      return groups;
  }
}

// Custom groups partition the top level only. A plan stays together wherever it moves.
export function taskSections(groups, top, childrenOf, attention, activeId, filter) {
  const parent = new Map();
  const owner = new Map();
  const buckets = new Map();
  for (const group of groups) {
    buckets.set(group.name, []);
    for (const id of group.ids) { owner.set(id, group.name); }
  }
  for (const task of top) {
    const id = task.task_id;
    buckets.get(owner.get(id) || UNGROUPED)?.push(task);
    for (const child of childrenOf.get(id) || []) { parent.set(child.task_id, id); }
  }
  const family = (id) => { return parent.get(id) || id; };
  const groupOf = (id) => { return owner.get(family(id)) || UNGROUPED; };
  const order = [];
  const sections = [];
  for (const group of groups.length ? groups : [{ name: '' }]) {
    const tasks = group.name ? buckets.get(group.name) : top;
    if (filter && !tasks.length && group.name !== UNGROUPED) { continue; }
    const members = familyOrder(tasks, childrenOf);
    const waiting = members.filter((task) => attention?.has(task.task_id)).length;
    order.push(...members);
    sections.push({
      ...group, tasks, count: members.length, waiting,
      active: members.some((task) => task.task_id === activeId),
    });
  }
  return { sections, order, family, groupOf, parent };
}
