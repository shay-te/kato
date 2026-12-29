import { subtaskParent } from '../components/planQueue/subtaskLabel.js';
import { filterByTicketState } from './ticketStateFilter.js';

// A split plan can open a dozen sub-task tabs at once. In the tasks menu (a
// vertical list, utils + TabList) each sub-task is drawn UNDER its main task,
// indented, so a plan reads as one group instead of a dozen loose rows. A
// pinned sub-task sorts first among its siblings. A sub-task whose main
// task has no tab here (another kato's plan, or a main task deleted) is a row
// of its own.

const key = (taskId) => String(taskId || '').trim().toLowerCase();

// The main task a tab's task belongs to: what kato's plan queue says
// (``plan_parent`` — local steps too), else its ticket's "Subtask of X:" title
// (a teammate's kato made the plan). '' = no plan's sub-task.
export function parentOfTab(session) {
  return String(session?.plan_parent || subtaskParent(session?.task_summary) || '').trim();
}

// ``{ top, childrenOf, order }`` for the tasks menu.
//   top         the rows at the outer level, in ``sessions``' order: every
//               task that is not a grouped sub-task.
//   childrenOf  main task id -> its grouped sub-tasks, in order (drawn under
//               it). A main task with none has no entry.
//   order       what Tab / Ctrl+Tab walks: each outer row, then its sub-tasks
//               — the order the eye reads down the menu.
export function groupSubtaskTabs(sessions, { stateFilter = '', activeTaskId = '' } = {}) {
  const list = sessions || [];
  const byKey = new Map(list.map((session) => [key(session.task_id), session]));
  const childrenOf = new Map();
  const grouped = new Set();
  for (const session of list) {
    const parent = mainTaskOf(session, byKey);
    if (!parent) { continue; }
    if (!childrenOf.has(parent.task_id)) { childrenOf.set(parent.task_id, []); }
    childrenOf.get(parent.task_id).push(session);
    grouped.add(session.task_id);
  }
  // A status selects whole families in the menu. Bulk actions still use exact matches.
  const matches = stateFilter && new Set(filterByTicketState(list, stateFilter, { keep: activeTaskId }));
  const top = list.filter((session) => {
    if (grouped.has(session.task_id)) { return false; }
    if (!matches || matches.has(session)) { return true; }
    const children = childrenOf.get(session.task_id);
    if (children?.some((child) => matches.has(child))) { return true; }
    childrenOf.delete(session.task_id);
    return false;
  });
  const order = familyOrder(top, childrenOf);
  return { top, childrenOf, order };
}

export function familyOrder(top, childrenOf) {
  return top.flatMap((session) => [session, ...(childrenOf.get(session.task_id) || [])]);
}

// The top-most main task with a tab here: a sub-task of a sub-task folds into
// the task the whole tree started from. Parents that loop fold nothing — two
// tasks naming each other must never both vanish from the strip.
function mainTaskOf(session, byKey) {
  let found = null;
  const seen = new Set([key(session.task_id)]);
  let parentKey = key(parentOfTab(session));
  while (parentKey && byKey.has(parentKey)) {
    if (seen.has(parentKey)) { return null; }
    found = byKey.get(parentKey);
    seen.add(parentKey);
    parentKey = key(parentOfTab(found));
  }
  return found;
}

// The id of a main task's sub-task list in the tasks menu, which the fold
// toggle on its row controls (``aria-controls``).
export function subtaskListId(taskId) {
  return `tab-subtasks-${String(taskId).replace(/[^A-Za-z0-9_-]/g, '_')}`;
}
