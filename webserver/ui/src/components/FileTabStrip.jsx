import { useEffect, useRef, useState } from 'react';
import { cx } from '../utils/cx.js';
import { basenameOf } from '../utils/basenameOf.js';
import { copyFileName, copyRepoRelativePath } from '../utils/clipboard.js';
import { useHorizontalWheelScroll } from '../hooks/useHorizontalWheelScroll.js';
import { useRevealActive } from '../hooks/useRevealActive.js';
import { useMaximizedPane } from '../hooks/useMaximizedPane.js';
import { MAXIMIZED_PANE } from '../utils/maximizedPanePref.js';
import MaximizePaneButton from './MaximizePaneButton.jsx';
import Icon from './Icon.jsx';
import TabTooltip from './TabTooltip.jsx';
import { useHoverCard } from '../hooks/useHoverCard.js';
import DiffKindIcon from './DiffKindIcon.jsx';
import {
  canToggleView,
  markdownViewFor,
} from '../utils/markdownView.js';
import { buildReviewLoopTabModels } from './reviewLoop/reviewLoopHelpers.js';
import { STRIP_TAB_KIND, TAB_VIEW, isViewTab, stripOrder } from '../utils/fileTabs.js';

// VS Code-style row of open-file tabs above the centre editor/diff
// pane. Every open file gets its own tab — opening a file never
// replaces another tab's content (see utils/fileTabs.js for the
// open/focus/close logic this renders). Deliberately simpler than the
// top task-tab strip (TabList.jsx): no pinning, no hover tooltip card,
// no chevron buttons / click-and-hold scroll — just the shared
// wheel-scroll remap (a mouse wheel would otherwise scroll the page,
// not this strip) plus native drag-the-thumb scrolling for overflow.
const NO_DRAG = { key: '', over: '' };

export default function FileTabStrip({
  tabs, activeKey, onSelect, onClose, onToggleView, onToggleMarkdownView,
  onCloseAll, onCloseEveryTab = () => {}, onCloseOthers, onTogglePin, onReorder,
  // Review-loop tabs share this strip so they and file tabs live together —
  // opening a file no longer hides the loops. They are APP-level (one per
  // task, spanning task switches), after the per-task file tabs — and a file
  // opened from one sits right after it (``stripOrder``) — visually set apart
  // (loop glyph + indigo accent). ``{ taskId, tone }`` each.
  reviewLoopTabs = [],
  activeReviewLoopTab = '',
  onSelectReviewLoop = () => {},
  onCloseReviewLoop = () => {},
  // taskId → the task's hover card (utils/taskTooltipModel.js), or null when
  // the task is not in the list: a loop tab names its task the way the tasks
  // menu row does.
  taskCardFor = null,
  // The orchestrator activity's tab (``{ active }``), app-wide like the loops;
  // null while it is closed.
  activityTab = null,
  onSelectActivity = () => {},
  onCloseActivity = () => {},
  // The "New task" draft's tab (``buildNewTaskTabModel``), last in the strip;
  // null while no draft is open.
  newTaskTab = null,
  onSelectNewTask = () => {},
  onCloseNewTask = () => {},
  // Bumped when the operator opened a file from the tree: the tab on show is
  // brought into view again even when it already was the active one.
  revealRequestId = 0,
}) {
  // Drag-to-reorder state. ``key`` is the tab being dragged, ``over`` the
  // one it is currently hovering — kept together so a single setState can
  // never leave a stale highlight behind after a drop.
  const [drag, setDrag] = useState(NO_DRAG);
  // Callback ref, not useRef + useEffect — this component returns
  // null (no DOM node at all) whenever tabs is empty, which a plain
  // useEffect-on-a-stable-ref-object would miss the very first time
  // a tab actually opens (see the hook for the full explanation).
  // Whichever tab is on show — a file, a review loop, the activity, the new
  // task — is kept in view when it changes (``useRevealActive``).
  const wheelRef = useHorizontalWheelScroll(useRevealActive('.file-tab.active', revealRequestId));
  const [menu, setMenu] = useState(null);
  // While the centre has the whole window the bar stays, tabs or not: its
  // maximize toggle is the way back, and closing the last tab must not hide it.
  const centreMaximized = useMaximizedPane() === MAXIMIZED_PANE.CENTER;

  useEffect(() => {
    if (!menu) { return undefined; }
    const dismiss = () => setMenu(null);
    window.addEventListener('click', dismiss);
    window.addEventListener('keydown', dismiss);
    window.addEventListener('resize', dismiss);
    return () => {
      window.removeEventListener('click', dismiss);
      window.removeEventListener('keydown', dismiss);
      window.removeEventListener('resize', dismiss);
    };
  }, [menu]);

  const fileTabs = tabs || [];
  const loopTabs = reviewLoopTabs || [];
  const noTabs = fileTabs.length === 0 && loopTabs.length === 0 && !activityTab && !newTaskTab;
  if (noTabs && !centreMaximized) { return null; }
  const draggedTab = drag.key ? fileTabs.find((tab) => tab.key === drag.key) : null;
  // ONE row of tabs, each where ``stripOrder`` puts it: a file opened while
  // another tab showed sits right after that tab.
  const order = stripOrder(fileTabs, {
    loopTaskIds: loopTabs.map((loop) => loop.taskId),
    activityOpen: !!activityTab,
    newTaskOpen: !!newTaskTab,
  });
  const fileByKey = new Map(fileTabs.map((tab) => [tab.key, tab]));
  // A divider opens each run of loop tabs that comes after a file.
  const groupStarts = new Set(order
    .filter((entry, index) => (
      entry.kind === STRIP_TAB_KIND.REVIEW_LOOP && order[index - 1]?.kind === STRIP_TAB_KIND.FILE
    ))
    .map((entry) => entry.taskId));
  const loopTabModels = buildReviewLoopTabModels(loopTabs, {
    activeTaskId: activeReviewLoopTab,
    groupStarts,
  });
  const loopByTask = new Map(loopTabModels.map((loop) => [loop.taskId, loop]));
  const fileTabEl = (tab) => (
    <FileTab
      key={tab.key}
      tab={tab}
      active={tab.key === activeKey}
      onSelect={onSelect}
      onClose={onClose}
      onToggleView={onToggleView}
      onToggleMarkdownView={onToggleMarkdownView}
      dragging={drag.key === tab.key}
      dropTarget={drag.over === tab.key && drag.key !== tab.key}
      // Pins are a block at the front of the strip, so a tab can only
      // be dropped among its own group. Refusing the drop (rather than
      // silently snapping it elsewhere) keeps the pinned block honest.
      canDrop={
        !!draggedTab
        && draggedTab.key !== tab.key
        && !!draggedTab.pinned === !!tab.pinned
      }
      onDragStart={(key) => setDrag({ key, over: '' })}
      onDragEnd={() => setDrag(NO_DRAG)}
      onDragOver={(key) => setDrag((prev) => (
        prev.over === key ? prev : { ...prev, over: key }
      ))}
      onDragLeave={() => setDrag((prev) => (
        prev.over ? { ...prev, over: '' } : prev
      ))}
      onDrop={(key) => {
        if (drag.key && drag.key !== key && onReorder) {
          onReorder(drag.key, key);
        }
        setDrag(NO_DRAG);
      }}
      onContextMenu={(event) => {
        event.preventDefault();
        setMenu({ key: tab.key, tab, x: event.clientX, y: event.clientY });
      }}
    />
  );
  const loopTabEl = (loop) => (
    <ReviewLoopFileTab
      key={`loop:${loop.taskId}`}
      taskId={loop.taskId}
      tone={loop.tone}
      active={loop.active}
      groupStart={loop.groupStart}
      onSelect={onSelectReviewLoop}
      onClose={onCloseReviewLoop}
      card={taskCardFor ? taskCardFor(loop.taskId) : null}
    />
  );
  const items = order.map((entry, index) => {
    if (entry.kind === STRIP_TAB_KIND.FILE) { return fileTabEl(fileByKey.get(entry.id)); }
    if (entry.kind === STRIP_TAB_KIND.REVIEW_LOOP) { return loopTabEl(loopByTask.get(entry.taskId)); }
    if (entry.kind === STRIP_TAB_KIND.ACTIVITY) {
      return (
        <ActivityFileTab
          key="activity"
          active={activityTab.active}
          groupStart={index > 0}
          onSelect={onSelectActivity}
          onClose={onCloseActivity}
        />
      );
    }
    return (
      <NewTaskFileTab key="new-task" tab={newTaskTab} onSelect={onSelectNewTask} onClose={onCloseNewTask} />
    );
  });
  // The toggle sits beside the strip, not in it: the strip scrolls sideways
  // under a long row of tabs, and the button must stay put at its right end.
  return (
    <div className="file-tab-bar">
    <nav className="file-tab-strip" aria-label="Open files" ref={wheelRef}>
      <ul className="file-tab-list">
        {items}
      </ul>
      {menu && (
        <FileTabMenu
          menu={menu}
          tabCount={tabs.length}
          onClose={onClose}
          onCloseAll={onCloseAll}
          onCloseOthers={onCloseOthers}
          onTogglePin={onTogglePin}
          dismiss={() => setMenu(null)}
        />
      )}
    </nav>
    {!noTabs && (
      <button type="button" className="session-action" aria-label="Close all tabs"
        data-tooltip="Close all tabs" onClick={onCloseEveryTab}>
        <Icon name="xmark" />
      </button>
    )}
    <MaximizePaneButton pane={MAXIMIZED_PANE.CENTER} />
    </div>
  );
}


// A review loop's tab in the shared strip. Set apart from a file tab by a
// loop glyph tinted with the loop's state (running = indigo, clean = green,
// …) and an indigo active underline — so the two kinds never read alike.
// Hovered, it shows the task's own card (the tasks menu row's, captioned
// "Review loop of"): its id alone did not say which task it was.
function ReviewLoopFileTab({ taskId, tone, active, groupStart, onSelect, onClose, card = null }) {
  const hover = useHoverCard();
  const cardRef = card ? hover.ref : undefined;
  const tooltip = card && hover.anchor && <TabTooltip anchor={hover.anchor} model={card} placement="below" />;
  return (
    <li
      ref={cardRef}
      className={cx('file-tab', 'is-review-loop', active && 'active', groupStart && 'is-group-start')}
      data-review-loop-task={taskId}
      data-tooltip={card ? undefined : `Review loop — ${taskId}`}
      aria-label={`Review loop — ${taskId}`}
      onClick={() => { onSelect(taskId); }}
    >
      <span className={cx('file-tab-loop-icon', `is-${tone || 'idle'}`)} aria-hidden="true">
        <Icon name="loop" />
      </span>
      <span className="file-tab-label">{taskId}</span>
      <button
        type="button"
        className="file-tab-close-btn"
        aria-label={`Close the ${taskId} review loop tab`}
        data-tooltip="Close this view and keep the review loop running."
        onClick={(event) => { event.stopPropagation(); onClose(taskId); }}
      >
        <Icon name="xmark" />
      </button>
      {tooltip}
    </li>
  );
}


// The orchestrator activity's tab: what kato itself is doing (scans, task
// moves, warnings), app-wide. It was a view that covered the whole centre
// column, strip and all; as a tab it sits among the others ("like the rest").
function ActivityFileTab({ active, groupStart, onSelect, onClose }) {
  return (
    <li
      className={cx('file-tab', 'is-activity', active && 'active', groupStart && 'is-group-start')}
      data-activity-tab=""
      data-tooltip="Orchestrator activity — what kato is doing: scans, task moves, warnings"
      onClick={onSelect}
    >
      <Icon name="history" />
      <span className="file-tab-label">Orchestrator activity</span>
      <button
        type="button"
        className="file-tab-close-btn"
        aria-label="Close the orchestrator activity tab"
        data-tooltip="Activity keeps recording after you close the tab."
        onClick={(event) => { event.stopPropagation(); onClose(); }}
      >
        <Icon name="xmark" />
      </button>
    </li>
  );
}


// The "New task" draft's tab. A pencil and a green accent set it apart from
// file tabs (cyan) and review loops (indigo); a dot marks unsaved text, and
// closing it asks first, because closing discards the draft.
function NewTaskFileTab({ tab, onSelect, onClose }) {
  const dirtyDot = tab.dirty ? <span className="file-tab-new-task-dot" aria-label="unsaved draft" /> : null;
  const close = (event) => {
    event.stopPropagation();
    if (tab.dirty && !window.confirm('Discard this new task? What you wrote will be lost.')) { return; }
    onClose();
  };
  return (
    <li
      className={cx('file-tab', 'is-new-task', tab.active && 'active', tab.groupStart && 'is-group-start')}
      data-new-task-tab=""
      data-tooltip="New task — not created yet"
      onClick={onSelect}
    >
      <span className="file-tab-new-task-icon" aria-hidden="true"><Icon name="edit" /></span>
      <span className="file-tab-label">{tab.label}</span>
      {dirtyDot}
      <button type="button" className="file-tab-close-btn" aria-label="Close the new task" data-tooltip="Close the new task" onClick={close}>
        <Icon name="xmark" />
      </button>
    </li>
  );
}


function FileTabMenu({
  menu, tabCount, onClose, onCloseAll, onCloseOthers, onTogglePin, dismiss,
}) {
  const { tab, x, y } = menu;

  function run(action) {
    return (event) => {
      event.stopPropagation();
      dismiss();
      action();
    };
  }

  const items = [
    { label: 'Close', action: () => onClose(tab.key), enabled: true },
    {
      label: 'Close others',
      action: () => onCloseOthers && onCloseOthers(tab.key),
      enabled: typeof onCloseOthers === 'function' && tabCount > 1,
    },
    {
      label: 'Close all',
      action: () => onCloseAll && onCloseAll(),
      enabled: typeof onCloseAll === 'function',
    },
    {
      label: tab.pinned ? 'Unpin tab' : 'Pin tab',
      action: () => onTogglePin && onTogglePin(tab.key),
      enabled: typeof onTogglePin === 'function',
    },
    // The same two copies as the Files tab and the editor (``utils/clipboard.js``:
    // a toast says what was copied). Not for a view (plan board, task): it has
    // no file name or path.
    ...(isViewTab(tab) ? [] : [
      { label: 'Copy file name', action: () => copyFileName(tab.relativePath || tab.absolutePath), enabled: true },
      { label: 'Copy relative path', action: () => copyRepoRelativePath(tab.repoId, tab.relativePath), enabled: true },
    ]),
  ];

  return (
    <ul
      className="files-tab-context-menu file-tab-menu"
      role="menu"
      style={{ left: x, top: y }}
      onClick={(event) => event.stopPropagation()}
    >
      {items.map((item) => (
        <li key={item.label} role="none">
          <button
            type="button"
            role="menuitem"
            className="files-tab-context-menu-item"
            disabled={!item.enabled}
            onClick={run(item.action)}
          >
            {item.label}
          </button>
        </li>
      ))}
    </ul>
  );
}

const VIEW_TAB_ICON = Object.freeze({
  [TAB_VIEW.PLAN_QUEUE]: 'board', [TAB_VIEW.TASK]: 'notes', [TAB_VIEW.PLAN]: 'plan',
});

function FileTab({
  tab, active, onSelect, onClose, onToggleView, onToggleMarkdownView,
  onContextMenu, dragging, dropTarget, canDrop,
  onDragStart, onDragEnd, onDragOver, onDragLeave, onDrop,
}) {
  const name = basenameOf(tab.relativePath || tab.absolutePath) || tab.relativePath;
  // A view of the task (plan board, definition, plan) is not a file: its own
  // glyph, and no diff / preview switch (there is nothing to switch to).
  const viewTab = isViewTab(tab);
  let title = tab.repoId ? `${tab.repoId}/${tab.relativePath}` : tab.relativePath;
  if (viewTab) { title = tab.relativePath; }
  const isDiff = tab.view === 'diff';
  // A diff tab shows the file's change kind (the green + / red − / edit
  // glyph the tree uses); a plain-file tab just shows a file.
  let tabIcon = <Icon name="file" />;
  if (isDiff) { tabIcon = <DiffKindIcon kind={tab.kind} />; }
  if (viewTab) { tabIcon = <Icon name={VIEW_TAB_ICON[tab.view] || 'notes'} />; }

  function handleSelect() {
    onSelect(tab.key);
  }
  // '' for anything that isn't markdown, so the switch only appears where
  // there is a rendered view to switch to. A diff is already a source view —
  // rendering markdown would hide the +/- lines, so no switch there either.
  const mdView = isDiff ? '' : markdownViewFor(tab);
  const isPreview = mdView === 'preview';
  function handleToggleMarkdownView(event) {
    event.stopPropagation();
    onToggleMarkdownView(tab.key);
  }
  function handleToggleView(event) {
    // Not a tab selection — the click stops here or the strip would
    // also focus the tab underneath it.
    event.stopPropagation();
    onToggleView(tab.key);
  }
  function handleClose(event) {
    event.stopPropagation();
    onClose(tab.key);
  }
  function handleAuxClick(event) {
    // Middle-click closes, matching every browser's own tab strip.
    if (event.button !== 1) { return; }
    event.preventDefault();
    onClose(tab.key);
  }
  // Where the press that could become a drag started. Same guard as the task
  // strip: every control here (close, the view toggles) is a plain child of a
  // draggable <li>, and the drag model picks the nearest ancestor with
  // ``draggable=true`` — a button is not a barrier, and ``draggable={false}``
  // on the child is not one either. Unguarded, pressing × and drifting a few
  // pixels reorders the tab instead of closing it, and the drag suppresses
  // the click so the × does nothing.
  const pressedControlRef = useRef(false);

  function handleMouseDownCapture(event) {
    pressedControlRef.current = !!event?.target?.closest?.('button, input');
  }

  function handleDragStart(event) {
    if (pressedControlRef.current) {
      // ``preventDefault`` on ``dragstart`` is the spec's own "no drag".
      event.preventDefault();
      return;
    }
    // The key travels in the dataTransfer payload so a drop knows what
    // moved even though React state updates are async.
    event.dataTransfer.effectAllowed = 'move';
    try {
      event.dataTransfer.setData('text/plain', tab.key);
    } catch (_err) { /* older browsers restrict setData; state still carries it */ }
    onDragStart(tab.key);
  }
  function handleDragOver(event) {
    // Only a same-group drop is legal (pins stay a block at the front), so
    // the cursor has to say "no" over an illegal target rather than letting
    // the operator complete a drag that will be refused.
    if (!canDrop) { return; }
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
    onDragOver(tab.key);
  }
  function handleDrop(event) {
    if (!canDrop) { return; }
    event.preventDefault();
    onDrop(tab.key);
  }
  function handleKeyDown(event) {
    // Ctrl/Cmd+W closes the focused tab — the standard "close this
    // tab" shortcut, scoped to when a file tab actually has focus so
    // it doesn't fight the browser's own tab-close binding globally.
    const isW = event.key === 'w' || event.key === 'W';
    if (isW && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      onClose(tab.key);
    }
  }

  return (
    <li
      className={cx(
        'file-tab',
        active && 'active',
        tab.pinned && 'pinned',
        dragging && 'dragging',
        dropTarget && 'drop-target',
      )}
      aria-label={title}
      data-tip-title={name}
      data-tooltip={title}
      draggable
      onMouseDownCapture={handleMouseDownCapture}
      onClick={handleSelect}
      onContextMenu={onContextMenu}
      onAuxClick={handleAuxClick}
      onKeyDown={handleKeyDown}
      onDragStart={handleDragStart}
      onDragEnd={onDragEnd}
      onDragOver={handleDragOver}
      onDragLeave={onDragLeave}
      onDrop={handleDrop}
      tabIndex={0}
    >
      {/* Leading icon is STATUS ONLY — how the file changed (+ / − / edit)
          while the diff is up, a plain file glyph otherwise. It used to
          double as the diff ⇄ file switch, but a file-type glyph in the
          leading slot reads as decoration: nothing marked it as clickable,
          so the toggle was effectively undiscoverable. It now has its own
          control next to the close X, where a tab's actions live. */}
      {tabIcon}
      <span className="file-tab-label">{name}</span>
      {/* ``mdView`` also carries the diff-view rule (a diff IS a source view,
          so there is nothing to switch to); ``canToggleView`` adds the file's
          own: markdown and SVG have both a rendered form and a source worth
          reading, a PNG has only the picture. */}
      {mdView && canToggleView(tab) && typeof onToggleMarkdownView === 'function' && (
        <button
          type="button"
          className="file-tab-view-toggle tooltip-start"
          onClick={handleToggleMarkdownView}
          data-tooltip={isPreview ? 'View the markdown source' : 'View the rendered preview'}
          aria-label={
            isPreview
              ? `View the ${name} markdown source`
              : `View the rendered preview of ${name}`
          }
        >
          {/* Shows the TARGET view, like the diff toggle beside it. */}
          <Icon name={isPreview ? 'code' : 'eye'} />
        </button>
      )}
      {typeof onToggleView === 'function' && !viewTab && (
        <button
          type="button"
          className="file-tab-view-toggle tooltip-start"
          onClick={handleToggleView}
          data-tooltip={isDiff ? 'View the whole file (no diff)' : 'View the diff'}
          aria-label={isDiff ? `View the whole ${name} file` : `View the diff for ${name}`}
        >
          {/* Shows the TARGET view, matching the tooltip: the diff glyph
              means "take me to the diff". */}
          <Icon name={isDiff ? 'file' : 'diff'} />
        </button>
      )}
      <button
        type="button"
        className="file-tab-close-btn"
        aria-label={`Close ${name}`}
        data-tooltip="Close file tab"
        onClick={handleClose}
      >
        <Icon name="xmark" />
      </button>
    </li>
  );
}
