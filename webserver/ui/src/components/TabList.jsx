import {
  useCallback, useEffect, useMemo, useRef, useState,
} from 'react';
import { canDropOn, moveTab } from '../utils/tabOrder.js';
import { cx } from '../utils/cx.js';
import { groupSubtaskTabs, subtaskListId } from '../utils/subtaskTabs.js';
import Icon, { BusyIcon } from './Icon.jsx';
import Tab from './Tab.jsx';
import TaskGroupHeader from './TaskGroupHeader.jsx';
import TaskGroupMenu from './TaskGroupMenu.jsx';
import { useTaskGroups } from '../hooks/useTaskGroups.js';
import { useDelayedFlag } from '../hooks/useDelayedFlag.js';
import { useRevealActive } from '../hooks/useRevealActive.js';
import { useHoverExpandPanel } from '../hooks/useHoverExpandPanel.js';
import { useTicketStateFilter } from '../hooks/useTicketStateFilter.js';
import { ticketStateLabel } from '../utils/ticketStateFilter.js';
import TicketStateFilter from './TicketStateFilter.jsx';
import { revealInView } from '../utils/scrollUtils.js';
import TaskMenuResizer from './TaskMenuResizer.jsx';
import {
  taskMenuHover, useTaskMenuOpen,
  useTaskMenuPinned, useTaskMenuWidth,
} from '../stores/taskMenuStore.js';
import {
  orderByPinned,
  readCollapsedGroups,
  readPinnedIds,
  readTabOrder,
  writeCollapsedGroups,
  writeTabOrder,
  togglePinned,
  writePinnedIds,
} from '../utils/pinnedTabs.js';
import {
  readTabNames,
  setTabName,
  tabNameFor,
  writeTabNames,
} from '../utils/taskTabNames.js';

/**
 * The tasks menu: every task as a row in a rail on the left edge, like
 * Chrome's vertical tabs. The rail is always there, collapsed to each task's
 * status dot and code; hovering it expands it OVER the page (it pushes
 * nothing), and leaving collapses it (``taskMenuStore``). Tab / Ctrl+Tab
 * still walk the tasks — the order is reported up to App.
 *
 * It is the app's chrome as well (there is no app bar): ``handle`` (the kato
 * logo) heads it and ``footer`` (status, settings, …) is pinned to its foot.
 *
 * Each task is a row (``<li class="tab">``); a split plan's sub-tasks are rows
 * grouped under their main task, and a group folds away from its main task's
 * row (remembered per browser). The actions (go to task, new task, add task,
 * delete tasks, scan now) head the menu. With no task at all the menu stays
 * open: the first-run "Create your first task" must not hide behind a hover.
 */
export default function TabList({
  sessions,
  onDependenciesSaved,
  // Has a session list ever arrived, and did the last poll reach kato? An
  // empty ``sessions`` alone cannot tell "you have no tasks" from "kato has
  // not answered yet" — and rendering the onboarding copy for the second
  // case reads as data loss. See hooks/useSessions.js.
  sessionsLoaded = true,
  katoReachable = true,
  activeTaskId,
  attentionTaskIds,
  agentStatuses = {},
  // Bumped ONLY when the operator picked a task from somewhere other than
  // the strip itself (the go-to-task palette). Scrolling the strip is a
  // response to THAT, and nothing else — see the effect below.
  revealRequestId = 0,
  onSelect,
  onForget,
  onOpenAddTask,
  onNewTask,
  onOpenBulkForget,
  onOpenTaskPalette,
  onScanNow,
  scanPending,
  onVisibleOrderChange,
  // The connected ticket system's name ('' = none: tasks are made in kato).
  trackerName = '',
  // The rail's top (the kato logo) and foot (status, settings, …) — see
  // MenuHandle / MenuFooter.
  handle = null,
  footer = null,
}) {
  const menuOpen = useTaskMenuOpen();
  // Pinned (the kato logo's click): docked beside the page, its width dragged
  // by its right edge. The width is also how wide the hover menu opens.
  const menuPinned = useTaskMenuPinned();
  const menuWidth = useTaskMenuWidth();
  const [menuResizing, setMenuResizing] = useState(false);
  // Pinned tab ids (in pin order). localStorage-backed so the
  // operator's preference survives reloads. Read lazily on mount;
  // every toggle re-persists. See utils/pinnedTabs.js for the rules.
  const [pinnedIds, setPinnedIds] = useState(() => readPinnedIds());
  // Operator's local tab renames — same shape and lifecycle as pins.
  const [tabNames, setTabNames] = useState(() => readTabNames());
  // The operator's own left-to-right arrangement of the UNPINNED tabs.
  // Pinned order needs no separate store — it IS ``pinnedIds``.
  const [tabOrder, setTabOrder] = useState(() => readTabOrder());
  // Drag-to-reorder state, exactly as the file-tab strip keeps it: the tab
  // being dragged and the one it is over, together in one object so a single
  // setState can never leave a stale highlight behind after a drop.
  const [drag, setDrag] = useState({ id: '', over: '' });
  // Start a filter expanded without losing the operator's folds in All.
  const [stateFilter, setStateFilter] = useTicketStateFilter();
  const [collapsedIds, setCollapsedIds] = useState(() => stateFilter ? [] : readCollapsedGroups());
  useEffect(() => {
    setCollapsedIds(stateFilter ? [] : readCollapsedGroups());
  }, [stateFilter]);
  const collapsedSet = useMemo(() => new Set(collapsedIds), [collapsedIds]);
  const sessionsRef = useRef(sessions);
  sessionsRef.current = sessions;
  const handleToggleSubtasks = useCallback((taskId) => {
    setCollapsedIds((prev) => {
      const next = prev.includes(taskId)
        ? prev.filter((id) => id !== taskId)
        : [...prev, taskId];
      // Forget tasks that are gone, or the list only ever grows. (There is a
      // toggle to press only once the tasks have loaded.)
      const known = new Set((sessionsRef.current || []).map((s) => s.task_id));
      const kept = next.filter((id) => known.has(id));
      if (!stateFilter) { writeCollapsedGroups(kept); }
      return kept;
    });
  }, [stateFilter]);

  const handleRename = useCallback((taskId, label) => {
    setTabNames((prev) => {
      const next = setTabName(prev, taskId, label);
      writeTabNames(next);
      return next;
    });
  }, []);
  const handleTogglePin = useCallback((taskId) => {
    const pinning = !pinnedIds.includes(taskId);
    setPinnedIds((prev) => {
      const next = togglePinned(taskId, prev);
      writePinnedIds(next);
      return next;
    });
    // Pinning MOVES the row to the pinned block at the top; follow it, or on
    // a scrolled menu the row just clicked disappears upward. Unpinning stays
    // put: the operator usually clears several pins in a row.
    if (!pinning || typeof document === 'undefined') { return; }
    const follow = () => {
      const node = document.querySelector(
        `#tabs-pane [data-task-id="${CSS.escape(taskId)}"]`,
      );
      revealInView(node);
    };
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(follow);
    } else {
      follow();
    }
  }, [pinnedIds]);
  // ``orderByPinned`` is a pure sort; memoise on the inputs so we
  // don't reshuffle the list on unrelated re-renders.
  const orderedSessions = useMemo(
    () => orderByPinned(sessions, pinnedIds, tabOrder),
    [sessions, pinnedIds, tabOrder],
  );
  const { top: topSessions, childrenOf } = useMemo(
    () => groupSubtaskTabs(orderedSessions, { stateFilter, activeTaskId }),
    [orderedSessions, stateFilter, activeTaskId],
  );
  const grouping = useTaskGroups(topSessions, childrenOf, attentionTaskIds, activeTaskId, stateFilter, revealRequestId);
  const { order: tabCycleOrder, parent, groupOf } = grouping;
  const groupMenu = grouping.menu && <TaskGroupMenu model={grouping} sessions={sessions} refresh={onDependenciesSaved} />;

  // The menu's VISIBLE order, reported upward — each task with its
  // sub-tasks right after it (``tabCycleOrder``).
  //
  // Tab / Shift+Tab cycles tasks from App, which only had the raw
  // ``sessions`` array — so after a drag the keyboard still walked the
  // ORIGINAL order while the eye followed the new one: "I dragged a task
  // from last to be second, but when clicking Tab he is moving to the tab
  // in the old order".
  //
  // Reported rather than recomputed in App: the pinned ids and the drag
  // order are THIS component's state, and a second copy of the sort would
  // be a second thing to keep in step. Keyed on the joined ids so the
  // effect fires only when the order genuinely changes.
  const visibleOrderKey = tabCycleOrder.map((s) => s.task_id).join('\n');
  useEffect(() => {
    if (typeof onVisibleOrderChange === 'function') {
      onVisibleOrderChange(visibleOrderKey ? visibleOrderKey.split('\n') : []);
    }
  }, [visibleOrderKey, onVisibleOrderChange]);
  const pinnedSet = useMemo(() => new Set(pinnedIds), [pinnedIds]);

  // Drop ``fromId`` at ``toId``'s position.
  //
  // ``moveTab`` — the same primitive the file-tab strip uses — decides what
  // is legal, so both strips obey one rule: a tab may only be dropped among
  // its own group, and a cross-group drop is REFUSED rather than silently
  // relocated. A pinned tab dragged among the pins therefore stays pinned,
  // and an unpinned one can never take a pinned tab's place.
  //
  // Which list gets written depends on which group moved: pin order IS
  // ``pinnedIds``, while the unpinned arrangement needs its own record or
  // the next sessions poll would undo it.
  const handleReorder = useCallback((fromId, toId) => {
    if (groupOf(fromId) !== groupOf(toId)) {
      grouping.move(fromId, groupOf(toId));
      return;
    }
    const ordered = orderByPinned(sessions, pinnedIds, tabOrder);
    const next = moveTab(ordered, fromId, toId, {
      keyOf: (session) => session.task_id,
      pinnedOf: (session) => pinnedSet.has(session.task_id),
    });
    if (next === ordered) { return; }   // refused — leave everything alone
    const ids = next.map((session) => session.task_id);
    if (pinnedSet.has(fromId)) {
      const nextPinned = ids.filter((id) => pinnedSet.has(id));
      setPinnedIds(nextPinned);
      writePinnedIds(nextPinned);
      return;
    }
    const nextOrder = ids.filter((id) => !pinnedSet.has(id));
    setTabOrder(nextOrder);
    writeTabOrder(nextOrder);
  }, [sessions, pinnedIds, pinnedSet, tabOrder, grouping, groupOf]);

  // Every handler a tab receives keeps its identity, or ``memo(Tab)`` is
  // defeated: a new function each render is a changed prop on every tab. What
  // they need that does change is read through refs at the moment of use.
  const dragRef = useRef(drag);
  dragRef.current = drag;
  const reorderRef = useRef(handleReorder);
  reorderRef.current = handleReorder;
  const handleDragStart = useCallback((id) => setDrag({ id, over: '' }), []);
  const handleDragEnd = useCallback(() => setDrag({ id: '', over: '' }), []);
  const handleDragOver = useCallback((id) => {
    setDrag((prev) => (prev.over === id ? prev : { ...prev, over: id }));
  }, []);
  const handleDragLeave = useCallback(() => {
    setDrag((prev) => (prev.over ? { ...prev, over: '' } : prev));
  }, []);
  const handleDrop = useCallback((id) => {
    const from = dragRef.current.id;
    if (from && from !== id) { reorderRef.current(from, id); }
    setDrag({ id: '', over: '' });
  }, []);

  // Hovering it open and closed, and closing it on Escape or a press outside
  // it (the kato logo is inside): the shared hover-panel behaviour, the same
  // the files rail beside a maximized pane uses.
  const hoverPanel = useHoverExpandPanel(taskMenuHover);

  const draggedSession = drag.id
    ? orderedSessions.find((s) => s.task_id === drag.id) || null
    : null;

  // One row. A sub-task's row is a full row too (rename, pin, forget, drag
  // among its siblings): pinning one moves it up within its family. ``group`` is a
  // main task's sub-task fold: how many, shown or not, how many hidden ones
  // wait for you.
  const renderTab = (session, nested = false, group = null) => {
    const isActive = session.task_id === activeTaskId;
    const needsAttention = !!attentionTaskIds && attentionTaskIds.has(session.task_id);
    const liveStatus = agentStatuses[session.task_id] || null;
    return (
      <Tab
        key={session.task_id}
        session={session}
        active={isActive}
        needsAttention={needsAttention}
        liveStatus={liveStatus}
        pinned={pinnedSet.has(session.task_id)}
        onSelect={onSelect}
        onForget={onForget}
        onTogglePin={handleTogglePin}
        displayName={tabNameFor(tabNames, session.task_id, session.task_summary)}
        onRename={handleRename}
        nested={nested}
        subtaskCount={group ? group.count : 0}
        subtasksShown={group ? group.shown : true}
        subtasksWaiting={group ? group.waiting : 0}
        onToggleSubtasks={group ? handleToggleSubtasks : undefined}
        dragging={drag.id === session.task_id}
        dropTarget={drag.over === session.task_id && drag.id !== session.task_id}
        // Among its own level only: a sub-task dropped among the main tasks
        // (or into another task's group) would move somewhere the eye cannot
        // follow.
        canDrop={parent.get(drag.id) === parent.get(session.task_id) && canDropOn(
          draggedSession, session,
          (s) => pinnedSet.has(s.task_id),
        )}
        onDragStart={handleDragStart}
        onDragEnd={handleDragEnd}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
      />
    );
  };
  // A folded group still shows the sub-task on screen, so the menu always
  // says where you are (Tab / Ctrl+Tab still walk into a folded group). A
  // hidden one waiting for you is counted on the fold's toggle.
  const renderFamily = (session) => {
    const children = childrenOf.get(session.task_id) || [];
    if (!children.length) { return [renderTab(session)]; }
    const shown = !collapsedSet.has(session.task_id);
    const visible = shown
      ? children
      : children.filter((child) => child.task_id === activeTaskId);
    const waiting = shown || !attentionTaskIds ? 0 : children.filter(
      (child) => child.task_id !== activeTaskId && attentionTaskIds.has(child.task_id),
    ).length;
    const row = renderTab(session, false, { count: children.length, shown, waiting });
    if (!visible.length) { return [row]; }
    return [
      row,
      <li key={`${session.task_id}::children`} className="tab-children" role="none">
        <ul id={subtaskListId(session.task_id)} aria-label={`Sub-tasks of ${session.task_id}`}>
          {visible.map((child) => renderTab(child, true))}
        </ul>
      </li>,
    ];
  };
  const rows = grouping.sections.flatMap((section) => {
    const tasks = section.collapsed ? [] : section.tasks.flatMap(renderFamily);
    if (!section.name) { return tasks; }
    const header = (
      <TaskGroupHeader key={`group:${section.name}`} section={section} model={grouping}
        dragged={drag.id} endDrag={handleDragEnd} />
    );
    return [header, ...tasks];
  });

  // The active task's row is kept in view when the active task changes, or
  // when asked again (``revealRequestId``: a pick in the palette).
  const tabListRef = useRevealActive('.tab.active', revealRequestId);

  // What an EMPTY strip actually means. Three different situations used to
  // share the onboarding sentence, and the two that are not "you have no
  // tasks" are the ones that scare people: a reload during kato's ~24s
  // startup, or a kato that went away, both said "No tabs yet. Click
  // + Add task" as if the workspaces had been wiped.
  //
  // The waiting copy is gated behind ``useDelayedFlag`` so the usual
  // millisecond load never flashes it — the strip just stays quiet until
  // either the tabs or a real answer arrive.
  const awaitingFirstLoad = !sessionsLoaded && katoReachable;
  const showWaiting = useDelayedFlag(awaitingFirstLoad, 600);
  let emptyStateMessage;
  if (!katoReachable) {
    emptyStateMessage = (
      <>
        Can’t reach kato right now — it may be starting up or stopped.
        Your tasks and workspaces are untouched; this list fills in as
        soon as kato answers.
      </>
    );
  } else if (awaitingFirstLoad) {
    emptyStateMessage = showWaiting ? <>Loading your tasks…</> : null;
  } else {
    // A new user's first screen: say how to get a first task, the way this
    // kato can — a ticket system is named only when one is connected.
    emptyStateMessage = (
      <>
        No tasks yet.{' '}
        <button type="button" className="tabs-empty-action" onClick={onNewTask}
          disabled={typeof onNewTask !== 'function'}>
          Create your first task
        </button>
        {' '}— describe the work and pick its repositories; kato plans it with you first.
        {trackerName ? (
          <> Or click <strong>+ Add task</strong> to pick one of your assigned {trackerName} tickets.</>
        ) : null}
      </>
    );
  }

  // The actions head the menu, above the task rows. Collapsed, the rail shows
  // the first three (go to, new, add); the rest appear with the expanded
  // menu — in place, so nothing moves. Their labels open from the left edge.
  const trailingActions = (
    <div className="tabs-actions">
      {/* Go to task. The Ctrl/Cmd+Shift+P shortcut is the fast path, but a
          shortcut nobody is told about does not exist — with a strip full
          of tasks (most scrolled out of sight) the only discoverable way
          to reach one was to scroll and read every pill. The tooltip
          names the shortcut so the button teaches it. */}
      <button
        type="button"
        id="tabs-go-to-task"
        className="tabs-action tooltip-anchor-left"
        data-tooltip="Go to task (Ctrl+Shift+P) — search your open tasks by id or name and jump straight to one."
        aria-label="Go to task"
        onClick={onOpenTaskPalette}
        disabled={typeof onOpenTaskPalette !== 'function'}
      >
        <Icon name="search" />
      </button>
      <button
        type="button"
        id="tabs-new-task"
        className="tabs-action tooltip-anchor-left"
        data-tooltip="New task — write one here in kato, no tracker: title, description, repositories. Starts in Plan."
        aria-label="New task"
        onClick={onNewTask}
        disabled={typeof onNewTask !== 'function'}
      >
        <Icon name="edit" />
      </button>
      <button
        type="button"
        id="tabs-add-task"
        className="tabs-action tooltip-anchor-left"
        data-tooltip="Add a task — pick from every task assigned to kato (open, in progress, in review, done) and provision its workspace."
        aria-label="Add a task"
        onClick={onOpenAddTask}
      >
        <Icon name="plus" />
      </button>
      {typeof onOpenBulkForget === 'function' && (
        <button
          type="button"
          className="tabs-action tooltip-anchor-left"
          data-tooltip="Delete tasks — pick several and remove their workspaces in one go."
          aria-label="Delete tasks"
          onClick={onOpenBulkForget}
        >
          <Icon name="trash" />
        </button>
      )}
      <button
        type="button"
        id="tabs-scan-now"
        className="tabs-action tooltip-anchor-left"
        data-tooltip={scanPending ? 'Scanning…' : 'Scan now — check for new tasks and review comments right away (no waiting for the next scan), and re-check the agent CLI and model lists.'}
        aria-label="Scan now"
        onClick={onScanNow}
        disabled={scanPending || !onScanNow}
      >
        <BusyIcon busy={scanPending} idle="refresh" />
      </button>
      <button type="button" className="tabs-action tooltip-anchor-left" aria-label="New group"
        data-tooltip="Create a task group. Right-click a task and choose Move to, or drag it onto a group heading."
        onClick={(event) => grouping.open(event, 'create')}>
        <Icon name="folder-plus" />
      </button>
      <TicketStateFilter sessions={sessions} value={stateFilter} onChange={setStateFilter} showFamilies />
    </div>
  );
  // While a status is picked the menu says so above its rows (collapsed too,
  // where the dropdown is out of sight), with the way back to all of them.
  const filterNote = stateFilter ? (
    <p className="tabs-filter-note">
      <span className="tabs-filter-note-label" data-tooltip="A matching task shows its main task and all subtasks. The active task stays visible.">
        {ticketStateLabel(stateFilter)}
      </span>
      <button type="button" className="tabs-filter-note-clear" aria-label="Show all tasks" data-tooltip="Show all tasks"
        onClick={() => setStateFilter('')}>
        <Icon name="xmark" />
      </button>
    </p>
  ) : null;

  // No task at all — not "none in the status picked", which still shows the
  // menu (and the note saying what it filters by).
  const empty = (sessions || []).length === 0;
  // Held open only once there is something to say: the first split second of
  // a load says nothing yet (``useDelayedFlag``), and an empty panel must not
  // flash open over the screen.
  const heldOpen = empty && emptyStateMessage !== null;
  // Held open (no task yet) it takes its own column too, like a pinned menu:
  // lying over the page it hid the left of every banner above it ("Kato
  // can't reach Jira" was under it on a first run).
  useDockedRailWidth(menuPinned || heldOpen, menuWidth);
  return (
    <nav
      id="tabs-pane"
      aria-label="Tasks"
      className={cx(
        'tabs-pane-side', (menuOpen || heldOpen || grouping.menu) && 'is-open', empty && 'is-empty',
        menuPinned && 'is-docked', menuResizing && 'is-resizing',
      )}
      style={{ '--task-rail-open-width': `${menuWidth}px` }}
      ref={hoverPanel.ref}
      onMouseEnter={hoverPanel.onMouseEnter}
      onMouseLeave={hoverPanel.onMouseLeave}
    >
      {menuPinned ? <TaskMenuResizer onResizingChange={setMenuResizing} /> : null}
      {handle}
      {trailingActions}
      {groupMenu}
      {empty ? null : filterNote}
      {empty ? (
        <p id="empty-state" className="empty">
          {emptyStateMessage}
        </p>
      ) : (
        <ul id="tab-list" ref={tabListRef} onContextMenu={grouping.context}>
          {rows}
        </ul>
      )}
      {footer}
    </nav>
  );
}

// A pinned (or held-open) menu is docked: the page gives up its whole width
// (``#root``'s left padding reads ``--task-rail-docked-width``), so nothing
// lies under it. Unpinned, the page gives up only the collapsed rail.
function useDockedRailWidth(pinned, width) {
  useEffect(() => {
    const root = document.documentElement;
    if (!pinned) {
      root.style.removeProperty('--task-rail-docked-width');
      return undefined;
    }
    root.style.setProperty('--task-rail-docked-width', `${width}px`);
    return () => root.style.removeProperty('--task-rail-docked-width');
  }, [pinned, width]);
}
