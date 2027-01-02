import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import AdoptTaskModal from './components/AdoptTaskModal.jsx';
import DiffPane from './components/DiffPane.jsx';
import EditorPane from './components/EditorPane.jsx';
import ForgetTaskModal from './components/ForgetTaskModal.jsx';
import UnpushedWorkWarning from './components/UnpushedWorkWarning.jsx';
import BulkForgetModal from './components/BulkForgetModal.jsx';
import { moveTab } from './utils/tabOrder.js';
import GlobalPermissionContainer from './components/GlobalPermissionContainer.jsx';
import { usePendingPermissions } from './hooks/usePendingPermissions.js';
import { unpackPermissionEnvelope } from './utils/permissionEnvelope.js';
import MenuHandle from './components/MenuHandle.jsx';
import MenuFooter from './components/MenuFooter.jsx';
import Layout from './components/Layout.jsx';
import BrowserPane from './components/BrowserPane.jsx';
import { useTaskBrowser } from './hooks/useTaskBrowser.js';
import OrchestratorActivityFeed from './components/OrchestratorActivityFeed.jsx';
import PanelCard from './components/PanelCard.jsx';
import PlanPane from './components/PlanPane.jsx';
import ReviewLoopPane from './components/reviewLoop/ReviewLoopPane.jsx';
import { closeReviewLoopTabs, reviewLoopTabEntries } from './components/reviewLoop/reviewLoopHelpers.js';
import NewTaskPane from './components/newTask/NewTaskPane.jsx';
import { buildNewTaskTabModel, isDraftDirty } from './components/newTask/newTaskHelpers.js';
import {
  discardNewTaskDraft,
  openNewTaskDraft,
  readNewTaskDraft,
  useNewTaskDraft,
} from './components/newTask/newTaskDraftStore.js';
import {
  readReviewLoopTabs,
  reviewLoopView,
  writeReviewLoopTabs,
} from './components/reviewLoop/reviewLoopViewStore.js';
import RightPane from './components/RightPane.jsx';
import FileTabStrip from './components/FileTabStrip.jsx';
import SafetyBanner from './components/SafetyBanner.jsx';
import SetupModeGate from './components/SetupModeGate.jsx';
import AgentVersionBanner from './components/AgentVersionBanner.jsx';
import AgentSignInBanner from './components/AgentSignInBanner.jsx';
import ConnectionProblemsBanner from './components/ConnectionProblemsBanner.jsx';
import { agentInFront } from './utils/quickStart.js';
import UiBuildBanner from './components/UiBuildBanner.jsx';
import SessionDetail from './components/SessionDetail.jsx';
import SettingsDrawer from './components/SettingsDrawer.jsx';
import UsageDialog from './components/UsageDialog.jsx';
import ReleaseNotesDialog from './components/ReleaseNotesDialog.jsx';
import PlanQueueView from './components/planQueue/PlanQueueView.jsx';
import TaskDefinitionPane from './components/taskDefinition/TaskDefinitionPane.jsx';
import { taskDefinitionView } from './components/taskDefinition/taskDefinitionView.js';
import { useOpenRequests } from './hooks/useOpenRequests.js';
import { planQueueView } from './components/planQueue/planQueueViewStore.js';
import TabList from './components/TabList.jsx';
import TaskPalette from './components/TaskPalette.jsx';
import TaskSwitcher from './components/TaskSwitcher.jsx';
import ToastContainer from './components/ToastContainer.jsx';
import { fetchScanStatus, forgetTaskWorkspace, recheckConnections, triggerScan } from './api.js';
import { waitForScanToFinish } from './utils/scanProgress.js';
import { toast, toastResult } from './stores/toastStore.js';
import { forgottenSubTasksToast } from './components/planQueue/planStepDeleteText.js';
import { forgottenContainersToast } from './components/taskContainersText.js';
import { deleteQueue } from './stores/deleteQueueStore.js';
import { forgottenByDelete, forgottenTasks } from './stores/forgottenTaskStore.js';
import { vanishedTaskIds } from './utils/vanishedTasks.js';
import { apiErrorMessage } from './utils/apiError.js';
import { ChatComposerContext } from './contexts/ChatComposerContext.jsx';
import { useNotifications } from './hooks/useNotifications.js';
import { useNotificationRouting } from './hooks/useNotificationRouting.js';
import { useResizable } from './hooks/useResizable.js';
import { useSafetyState } from './hooks/useSafetyState.js';
import { useConfigStatus } from './hooks/useConfigStatus.js';
import { useSetupFinishedNote } from './hooks/useSetupFinishedNote.js';
import { ticketSystemLabel } from './constants/ticketSystems.js';
import { useLidAwake } from './hooks/useLidAwake.js';
import { refreshAgentVersion } from './hooks/useAgentVersion.js';
import { refreshCatalogs } from './hooks/useCatalogRefresh.js';
import { useSessions } from './hooks/useSessions.js';
import { useBackgroundQueueDrain } from './hooks/useBackgroundQueueDrain.js';
import { clearTaskStreamCache } from './hooks/useSessionStream.js';
import {
  setActiveTask as activateTaskCache,
  forgetTask as forgetTaskCache,
  refreshWorkspace,
  registerOnEvict,
} from './stores/taskCache/index.js';
import { forgetQueuedMessages } from './utils/queuedMessagesStore.js';
import { clearImageDraft } from './utils/composerImageDraft.js';
import { clearFileContentCacheForTask } from './utils/fileContentCache.js';
import { useStatusFeed } from './hooks/useStatusFeed.js';
import { useTaskAttention } from './hooks/useTaskAttention.js';
import { useTaskTabShortcuts } from './hooks/useTaskTabShortcuts.js';
import { useTaskPaletteShortcut } from './hooks/useTaskPaletteShortcut.js';
import {
  clearLastActiveTask,
  readLastActiveTask,
  writeLastActiveTask,
} from './utils/lastActiveTask.js';
import {
  forgetFileTabs, rememberFileTabs, rememberedFileTabTaskIds, rememberedFileTabs,
} from './utils/rememberedFileTabs.js';
import { readTabNames, tabNameFor } from './utils/taskTabNames.js';
import { usePlanWatch } from './hooks/usePlanWatch.js';
import { CLAUDE_EVENT } from './constants/claudeEvent.js';
import { agentStatusStore } from './stores/agentStatusStore.js';
import { taskTooltipModelFor } from './utils/taskTooltipModel.js';
import { useActiveBackend } from './stores/activeBackendStore.js';
import { mergePendingPermissionTaskIds } from './utils/sessionAttention.js';
import {
  ACTIVITY_STRIP_ID, NEW_TASK_STRIP_ID, STRIP_TAB_KIND, TAB_VIEW, closeTab, findTab, isViewTab, loopStripId, patchTab,
  placeOpenedTab, planQueueTab, planTab, sortPinnedFirst, stripNeighbour, stripOrder, taskDefinitionTab, togglePin,
  upsertTab,
} from './utils/fileTabs.js';
import { markdownViewFor } from './utils/markdownView.js';

const RIGHT_PANE_DEFAULT_WIDTH = 380;
const RIGHT_PANE_MIN_WIDTH = 220;
const RIGHT_PANE_MAX_WIDTH = 1400;
const RIGHT_PANE_STORAGE_KEY = 'kato.rightPaneWidth';
// The centre file/diff preview must stay usable no matter how wide the chat
// is dragged: the chat's max width is capped at (viewport − this), so the
// centre always keeps at least this many px and the LEFT tree collapses to
// fill the gap instead. MUST match the centre column's min-width in app.scss
// (#layout.has-top-tabs grid-template-columns).
const CENTER_PANE_MIN_WIDTH = 360;
const LEFT_PANE_DEFAULT_WIDTH = 320;
// Narrow enough to keep only the tree's shape and change counts on screen
// ("allow me to shrink the width of the file trees even more", 2026-11-18: it
// stopped at 220). Everything in the tree ellipsises (min-width: 0).
const LEFT_PANE_MIN_WIDTH = 140;
const LEFT_PANE_SNAP_DISTANCE = 24;
// Generous upper bound — operators routinely widen the Files /
// Changes pane to read long diffs side-by-side with the chat, and
// 700px capped that too early. The grid uses minmax(0, …) so the
// centre/right columns still collapse gracefully at large values.
const LEFT_PANE_MAX_WIDTH = 1200;
const LEFT_PANE_STORAGE_KEY = 'kato.leftPaneWidth';

// Govern the satellite per-task caches by the task cache's LRU: when a task is
// evicted (fell out of the last-N viewed) OR forgotten, purge its chat-stream
// and file-content caches too — so ONE eviction authority bounds every
// per-task cache to the same retained set. Registered once at module load.
registerOnEvict(clearTaskStreamCache);
registerOnEvict(clearFileContentCacheForTask);

export default function App() {
  const [activeTaskId, setActiveTaskIdState] = useState('');
  const browser = useTaskBrowser(activeTaskId);
  const { forget: forgetBrowsers, hide: hideBrowser, tasks: browserTasks } = browser;
  // The chat-composer textarea owns its own value (see
  // ``MessageForm`` for why — it's the per-keystroke perf fix).
  // App talks to it via ``composerRef.current.appendFragment(...)``
  // so file-tree clicks / Cmd+P picks / diff right-click can push
  // text into the composer without re-rendering the whole tree
  // on every keystroke.
  const composerRef = useRef(null);
  const {
    sessions,
    refresh,
    loaded: sessionsLoaded,
    reachable: katoReachable,
  } = useSessions();
  const attention = useTaskAttention();
  // Live agent status published by the active task's SessionDetail. Subscribed
  // once here and passed down (via TabList) so the tab dot/badge derive from the
  // same value as the header chip (UNA-2492).
  const [agentStatuses, setAgentStatuses] = useState({});
  useEffect(() => agentStatusStore.subscribe(setAgentStatuses), []);
  // Queued prompts for every task that is NOT on screen. The focused task's
  // chat drains its own; without this one, a background task's next prompt
  // waited until the operator opened its tab — "feels like i need to move
  // to the tab to make the agent start".
  useBackgroundQueueDrain({ sessions, activeTaskId, agentStatuses });
  // "+ Add task" picker open/closed state — owned by App so the
  // modal sits above the layout (not inside TabList) and can fire
  // a ``refresh()`` of the session list once an adoption succeeds.
  const [addTaskModalOpen, setAddTaskModalOpen] = useState(false);
  // Tracks whether the operator has manually picked a tab. We auto-focus
  // the live task on the *first* event arrival, but only when the operator
  // hasn't expressed a preference — never steal focus mid-investigation.
  const userPickedTabRef = useRef(false);

  // Debounce per-task workspace bumps so a burst of tool_results during a
  // single turn doesn't make Files / Changes blink every 200ms. The
  // refetch happens 1.2s after the last bump request.
  const bumpTimersRef = useRef({});
  useEffect(() => {
    return () => {
      for (const handle of Object.values(bumpTimersRef.current)) {
        window.clearTimeout(handle);
      }
    };
  }, []);
  const bumpWorkspaceVersion = useCallback((taskId) => {
    if (!taskId) { return; }
    const existing = bumpTimersRef.current[taskId];
    if (existing) { window.clearTimeout(existing); }
    bumpTimersRef.current[taskId] = window.setTimeout(() => {
      delete bumpTimersRef.current[taskId];
      refreshWorkspace(taskId, { onlyActive: true });
    }, 1200);
  }, []);

  // Tab switch → MessageForm remounts (it's keyed on
  // ``activeTaskId`` via SessionDetail), so its internal composer
  // state resets without us doing anything here. The old
  // ``setComposerValue('')`` on taskId change is no longer needed.

  const appendToInput = useCallback((fragment) => {
    const composer = composerRef.current;
    if (composer && typeof composer.appendFragment === 'function') {
      composer.appendFragment(fragment);
    }
  }, []);

  // Reconnect the active task's SSE stream when a diff comment
  // immediately triggers a Claude spawn (so the operator sees
  // Claude working without having to click into the chat pane).
  const sessionReconnectRef = useRef(null);
  const handleRegisterReconnect = useCallback((fn) => {
    sessionReconnectRef.current = fn;
  }, []);
  const handleCommentSpawned = useCallback(() => {
    sessionReconnectRef.current?.();
  }, []);
  const handleDiffCommentsChanged = useCallback(() => {
    bumpWorkspaceVersion(activeTaskId);
  }, [activeTaskId, bumpWorkspaceVersion]);

  // The git buttons in the session header (Merge master / Pull) mutate
  // the workspace clone on disk OUTSIDE the agent stream, so the normal
  // tool-result bump never fires. Bump explicitly so the Changes tab /
  // Files tree / open editor refetch the post-merge content.
  const handleWorkspaceMutated = useCallback((taskId) => {
    bumpWorkspaceVersion(taskId || activeTaskId);
  }, [activeTaskId, bumpWorkspaceVersion]);

  const setActiveTaskId = useCallback((taskId) => {
    userPickedTabRef.current = true;
    setActiveTaskIdState(taskId);
    // Remembered so a refresh or an app relaunch comes back to the task
    // the operator was actually working on, instead of nothing.
    writeLastActiveTask(taskId);
    attention.clear(taskId);
    // Force a polled /api/sessions fetch on every tab switch. The
    // OUTGOING tab's SessionDetail unmounts immediately and clears its
    // live ``agentStatusStore`` entry, so its dot falls back to the
    // polled ``session.working`` field — which is otherwise refreshed
    // only every 5s. Without an on-switch refresh the dot transiently
    // reads "idle" for the working background tab even though Claude
    // is still mid-turn there (operator report: "moving to the task
    // tab shows it's working; switching to another tab shows it idle
    // again"). The poll is cheap and only runs on an actual click.
    refresh();
  }, [attention, refresh]);

  // Restore the last-viewed task once the session list arrives.
  //
  // Runs at most once per mount and only while nothing is selected, so it
  // can never yank the operator off a tab they picked in the meantime —
  // sessions re-render on every poll, and a restore keyed on that would
  // fight them. The remembered id is checked against the CURRENT list: a
  // task finished or forgotten from another window is simply not restored.
  const restoredTabRef = useRef(false);
  useEffect(() => {
    if (restoredTabRef.current || activeTaskId || !sessions.length) { return; }
    restoredTabRef.current = true;
    const remembered = readLastActiveTask();
    if (!remembered) { return; }
    if (!sessions.some((session) => session.task_id === remembered)) { return; }
    // Counts as an operator pick: they chose this tab before, so a
    // background task going busy must not steal focus away from it.
    userPickedTabRef.current = true;
    setActiveTaskIdState(remembered);
  }, [sessions, activeTaskId]);

  // Drive the per-task view-data cache: whenever the viewed task changes,
  // make it active so the cache retains the last few tasks' data (tree /
  // diff / comments / …) in memory and revalidates in the background —
  // switching back is then instant instead of a full refetch. Every
  // activation path funnels through ``activeTaskId`` state, so one effect
  // covers them all (tab click, keyboard, adopt, auto-focus).
  useEffect(() => {
    if (activeTaskId) { activateTaskCache(activeTaskId); }
  }, [activeTaskId]);

  // Tab / Shift+Tab (and Ctrl+Tab / Ctrl+Shift+Tab) step through the tasks,
  // the menu open or not (guards against text fields + open dialogs so normal
  // focus tabbing still works there).
  // The tasks menu's own top-to-bottom order (pins, drag order, sub-tasks
  // under their main task), reported up by TabList so the keys walk what the
  // operator sees rather than the raw session list.
  const [visibleTabOrder, setVisibleTabOrder] = useState([]);
  useTaskTabShortcuts({
    sessions, activeTaskId, onSelect: setActiveTaskId,
    visibleOrder: visibleTabOrder,
  });

  // Ctrl/Cmd+P — "go to task". Tab/Shift+Tab only helps when the task is
  // a step or two away; with a full strip (most of it scrolled out of
  // sight) the only way to reach a task was to scroll and read every
  // pill. See hooks/useTaskPaletteShortcut.js for why this key.
  const [paletteOpen, setPaletteOpen] = useState(false);
  const openTaskPalette = useCallback(() => setPaletteOpen(true), []);
  // Picking a task from the palette must also bring its tab into view —
  // otherwise the operator lands on a task whose pill is still scrolled
  // off-screen, with no visual confirmation of where they are. Bumped
  // ONLY on an explicit pick, so a status poll can never move the strip.
  const [taskTabReveal, setTaskTabReveal] = useState(0);
  // Through a ref, like ``requestForgetTask``: ``setActiveTaskId`` is rebuilt on
  // most renders, and this goes to every tab, where a new function is a changed
  // prop that defeats ``memo(Tab)``.
  const setActiveTaskIdRef = useRef(setActiveTaskId);
  setActiveTaskIdRef.current = setActiveTaskId;
  const selectTaskAndReveal = useCallback((taskId) => {
    setActiveTaskIdRef.current(taskId);
    setTaskTabReveal((value) => value + 1);
  }, []);
  const closeTaskPalette = useCallback(() => setPaletteOpen(false), []);
  useTaskPaletteShortcut(openTaskPalette);
  // The palette searches the operator's tab RENAMES too — that is the
  // label they are looking at, so a search that ignored it would fail on
  // the exact word they typed. Read on open rather than subscribed: the
  // palette is short-lived and a rename mid-search is not a thing.
  const paletteNameFor = useCallback(
    (session) => tabNameFor(readTabNames(), session.task_id, session.task_summary),
    [],
  );

  // The tab "X" no longer forgets immediately — it stages the task
  // for a hard-confirm modal. Forgetting wipes the local clone and
  // is irreversible, so the operator must approve it in
  // ForgetTaskModal before anything is deleted.
  const [forgetCandidate, setForgetCandidate] = useState(null);
  // Before that dialog: UnpushedWorkWarning asks what the workspace would
  // lose and warns first when it holds work that was never pushed. Its
  // answer goes on to the delete dialog, which names the same repositories.
  const [forgetPreflight, setForgetPreflight] = useState(null);
  const [forgetUnpushedWork, setForgetUnpushedWork] = useState(null);
  // Read through a ref: this goes to every tab, and depending on ``sessions``
  // gave them all a new function, so one session changing redrew the strip.
  const sessionsRef = useRef(sessions);
  sessionsRef.current = sessions;
  const requestForgetTask = useCallback((taskId) => {
    if (!taskId) { return; }
    const session = sessionsRef.current.find((s) => s.task_id === taskId)
      || { task_id: taskId };
    setForgetPreflight(session);
  }, []);
  const continueToForgetTask = useCallback((answer) => {
    setForgetCandidate(forgetPreflight);
    setForgetUnpushedWork(answer || null);
    setForgetPreflight(null);
  }, [forgetPreflight]);
  const cancelForgetPreflight = useCallback(() => {
    setForgetPreflight(null);
  }, []);
  const openTaskInsteadOfForget = useCallback((taskId) => {
    setForgetPreflight(null);
    selectTaskAndReveal(taskId);
  }, [selectTaskAndReveal]);
  const cancelForgetTask = useCallback(() => {
    setForgetCandidate(null);
  }, []);

  // Open files for the middle pane, VS Code-tab style: every file the
  // operator opens gets its OWN tab (never replaces another tab's
  // content) via utils/fileTabs.js. Lifted to App so FilesTab
  // (rendered on the left) and EditorPane/DiffPane (rendered in the
  // centre) can talk through a single source of truth without
  // coupling them directly. The full tab list + which one is active
  // is remembered per task so switching tasks restores the operator's
  // whole set of open tabs instead of dropping the centre pane back
  // to empty.
  const [openTabs, setOpenTabs] = useState([]);
  const [activeTabKey, setActiveTabKey] = useState(null);
  // The open review-loop tabs: task ids, App-level (NOT per task) so several
  // tasks' loops stay open at once and switching the active task leaves them
  // alone. ``activeReviewLoopTab`` is the one the centre pane shows. Seeded
  // from localStorage so a reload restores the set.
  const [reviewLoopTabs, setReviewLoopTabs] = useState(() => readReviewLoopTabs().tabs);
  const [activeReviewLoopTab, setActiveReviewLoopTab] = useState(() => readReviewLoopTabs().active);
  // The "New task" draft: its tab exists while the draft is open (kept in
  // localStorage with the text); ``newTaskActive`` is whether the centre shows
  // it. Opening a file or a loop tab hides it, as it hides a loop.
  const newTaskDraft = useNewTaskDraft();
  const [newTaskActive, setNewTaskActive] = useState(false);
  const [fileTreeFocusTarget, setFileTreeFocusTarget] = useState(null);
  const openTabsRef = useRef([]);
  const activeTabKeyRef = useRef(null);
  // The strip's non-file tabs, for the file-tab handlers (which keep a stable
  // identity — the tree and the editors are handed them): the strip id of the
  // loop / draft tab on show ('' = a file), and the loop and draft tabs open.
  // Synced after every render, below where the shown tab is worked out.
  const stripRef = useRef({ shownStripId: '', loopTabIds: [], newTaskOpen: false });
  const openFileRequestRef = useRef(0);
  // Separate from openFileRequestRef because it drives RENDER (the strip
  // scrolls when it changes), while openFileRequestRef is bookkeeping
  // inside the tab model.
  const [tabRevealRequest, setTabRevealRequest] = useState(0);
  const fileTreeFocusRequestRef = useRef(0);

  // Close review-loop tabs. The loop tabs are App-level (not per task), so a
  // task's own ✕ and a deleted task both come through here; the one on show
  // moves to its neighbour (``closeReviewLoopTabs``).
  const dropReviewLoopTabs = useCallback((taskIds) => {
    const ids = new Set((taskIds || []).map(String));
    setReviewLoopTabs((prev) => {
      if (!prev.some((id) => ids.has(id))) { return prev; }
      setActiveReviewLoopTab((active) => closeReviewLoopTabs(prev, active, ids).active);
      return closeReviewLoopTabs(prev, '', ids).tabs;
    });
  }, []);
  // Every tab a task that is gone keeps open: its review loop tab, and its
  // file / plan / task tabs — the set remembered for it, and the strip when
  // they are the ones on screen. A deleted task's tabs used to stay open
  // (its review loop tab, always: it is not one of the task's own tabs).
  const closeTaskTabs = useCallback((taskIds) => {
    const ids = new Set((taskIds || []).map(String).filter(Boolean));
    if (!ids.size) { return; }
    dropReviewLoopTabs([...ids]);
    forgetFileTabs([...ids]);
    forgetBrowsers(ids);
    if (openTabsRef.current.some((tab) => ids.has(tab.taskId))) { showFileTabs([], null); }
  }, [dropReviewLoopTabs, forgetBrowsers]);

  // Everything that must happen LOCALLY once the server has forgotten a task.
  // Every delete reaches it through ``forgottenTasks`` (a task's ✕, the bulk
  // delete, Hand over's "also delete", a plan's sub-tasks, the plan board's
  // card delete), so none grows a second, drifting copy of it.
  const purgeForgottenTask = useCallback((taskId) => {
    // Forget the task in the shared view-data cache: purges its store slices
    // (tree / diff / comments / publish / PR) AND fans out to the registered
    // satellite purgers (chat-stream + file-content) — one call clears every
    // per-task cache. A later re-adopt reuses the same id but a FRESH clone,
    // so none of it may survive.
    forgetTaskCache(taskId);
    // Also drop this task's durable composer drafts so a forgotten task leaves
    // no orphaned base64 image data behind in IndexedDB. Best-effort.
    forgetQueuedMessages(taskId);
    clearImageDraft(taskId);
    if (activeTaskId === taskId) {
      setActiveTaskIdState('');
      userPickedTabRef.current = false;
      // Forgetting the task the operator was on must not leave it as the
      // one to restore — the next launch would try to reopen a task that
      // no longer exists.
      clearLastActiveTask();
    }
    closeTaskTabs([taskId]);
  }, [activeTaskId, closeTaskTabs]);
  useEffect(() => forgottenTasks.subscribe((taskIds) => {
    for (const taskId of taskIds) { purgeForgottenTask(taskId); }
  }), [purgeForgottenTask]);
  // A task that is gone keeps no tab open, however it went: a delete here
  // closes them at once (above); this catches the rest — deleted in another
  // window, or before deleting closed them (a loop tab restored from the
  // browser's storage). Kato's tab list is the record of what exists.
  useEffect(() => {
    if (!sessionsLoaded) { return; }
    const tracked = [...reviewLoopTabs, ...rememberedFileTabTaskIds(), ...browserTasks.keys()];
    const gone = vanishedTaskIds(tracked, sessions);
    if (gone.length) { closeTaskTabs(gone); }
  }, [sessions, sessionsLoaded, reviewLoopTabs, browserTasks, closeTaskTabs]);

  const doForgetTask = useCallback(async (taskId, markDone = false) => {
    if (!taskId) { return; }
    // Show the operator what's happening — silently failing was the
    // original bug. Backend now returns 500 with a concrete error
    // message when the workspace dir can't be removed (live process
    // file locks, antivirus, etc.), and 502 when ``markDone`` was asked
    // for but the ticket couldn't be moved to done — in THAT case the
    // server deleted nothing, so the tab is still there to retry from.
    const result = await forgetTaskWorkspace(taskId, { markDone });
    // What went (the task, and the sub-tasks its plan took with it — even a
    // failed delete may have taken those first) is cleared from the UI.
    forgottenTasks.announce(forgottenByDelete(taskId, result));
    if (!result.ok) {
      // Route the error text through the canonical apiErrorMessage
      // precedence (body.error → result.error → fallback) instead of
      // the previous hand-rolled chain, so this site agrees with every
      // other error toast on which message wins.
      toast.errorFromResult(result, {
        title: `Couldn't forget ${taskId}`,
        fallback: 'unknown error — see kato logs for details',
        durationMs: 12000,
      });
      // Refresh anyway so the operator sees the current state — a
      // partial cleanup (session record gone, workspace dir still
      // there) should still cause the tab to flicker its dot.
      refresh();
      return;
    }
    refresh();
    toast.show({
      kind: 'success',
      title: `Forgot ${taskId}`,
      message: markDone
        ? 'Ticket moved to Done. Workspace clone and Claude session removed.'
        : 'Workspace clone and Claude session removed.',
    });
    // The Docker containers its agent started went with it; one Docker
    // would not remove is said, never left to be found later.
    const containers = forgottenContainersToast(taskId, result.body?.containers);
    if (containers) { toastResult(containers); }
    // This task may have been a live plan's source: its sub-tasks went
    // with it too — said on its own, never silent on one that did not
    // fully clean up.
    const subTasks = forgottenSubTasksToast(result.body?.sub_tasks);
    if (subTasks) { toastResult(subTasks); }
  }, [refresh]);

  // ----- bulk delete -----
  //
  // Bounded concurrency, not a stampede. Each delete still terminates an agent
  // subprocess server-side (seconds), so firing 15 at once would open 15 Flask
  // threads all doing subprocess teardown. Three at a time keeps the run short
  // without that. The server no longer serialises them, so this is purely
  // about not being rude to it.
  const [bulkForgetOpen, setBulkForgetOpen] = useState(false);
  const runBulkForget = useCallback(async (taskIds) => {
    const ids = (taskIds || []).filter(Boolean);
    if (ids.length === 0) { return; }
    deleteQueue.enqueue(ids);
    const queue = [...ids];
    const WORKERS = 3;

    async function worker() {
      for (;;) {
        const taskId = queue.shift();
        if (!taskId) { return; }
        deleteQueue.starting(taskId);
        try {
          // markDone deliberately FALSE for bulk: moving the ticket is a
          // network round trip with retry/backoff that can take minutes per
          // task, and the operator said they update the board themselves.
          const result = await forgetTaskWorkspace(taskId, { markDone: false });
          forgottenTasks.announce(forgottenByDelete(taskId, result));
          if (result.ok) {
            deleteQueue.succeeded(taskId);
          } else {
            deleteQueue.failed(taskId, apiErrorMessage(result, 'delete failed'));
          }
        } catch (err) {
          deleteQueue.failed(taskId, String(err && err.message ? err.message : err));
        }
        refresh();
      }
    }

    await Promise.all(Array.from({ length: Math.min(WORKERS, ids.length) }, worker));
    refresh();
    const { done, failed } = deleteQueue.counts();
    // One loud FINAL report, the way every other kato action ends. Failures
    // are sticky so a partial run cannot scroll away unseen.
    toastResult({
      kind: failed > 0 ? 'warning' : 'success',
      title: failed > 0 ? 'Deleted with problems' : 'Tasks deleted',
      message: failed > 0
        ? `${done} deleted, ${failed} failed — the failed rows stay listed with their reason.`
        : `${done} task${done === 1 ? '' : 's'} deleted.`,
    });
  }, [refresh]);

  const confirmForgetTask = useCallback((markDone = false) => {
    const taskId = forgetCandidate?.task_id;
    setForgetCandidate(null);
    if (taskId) { doForgetTask(taskId, markDone); }
  }, [forgetCandidate, doForgetTask]);

  const [scanPending, setScanPending] = useState(false);
  // Busy for the whole SCAN, not just the trigger request.
  //
  // ``triggerScan`` only sets an event server-side and returns immediately —
  // the scan itself then runs on kato's scan-loop thread. Ending the busy
  // state when that POST resolved meant the button's spinner flashed for a few
  // milliseconds and went idle while kato was still scanning, which reads as
  // "the click did nothing". We now hold it until the server says the scan is
  // over (``/api/scan/status``), and ``waitForScanToFinish`` is bounded so a
  // wedged loop can never leave the button disabled for good.
  // Scan now — the ONE refresh: kato checks the tracker for new tasks and
  // review comments right away, then the task list reloads. It also re-probes
  // the agent CLI version + picker catalogues, so a CLI upgrade or settings
  // change shows in the banner / model picker with no kato restart. (A second
  // "Refresh" button did only that plus a list reload — the list polls itself
  // anyway — under the same icon, and read as the same thing.)
  const handleScanNow = useCallback(async () => {
    setScanPending(true);
    refreshAgentVersion();
    refreshCatalogs();
    try {
      await triggerScan();
      await waitForScanToFinish({ fetchStatus: fetchScanStatus });
      await refresh();
    } finally {
      // ``finally``: a rejected refresh used to leave the button disabled and
      // spinning with no way back except a page reload.
      setScanPending(false);
    }
  }, [refresh]);

  const onTaskClickFromNotification = useCallback((taskId) => {
    setActiveTaskId(taskId);
  }, [setActiveTaskId]);
  const notifications = useNotifications({
    activeTaskId,
    onTaskClick: onTaskClickFromNotification,
  });

  const routing = useNotificationRouting(notifications.notify, { activeTaskId });

  const handleStatusEntry = useCallback((entry) => {
    routing.onStatusEntry(entry);
  }, [routing]);

  const handlePendingPermissionChange = useCallback((taskId, pending) => {
    if (!taskId) { return; }
    if (pending) {
      attention.mark(taskId);
      return;
    }
    attention.clear(taskId);
  }, [attention]);

  const handleSessionEvent = useCallback((raw, taskId) => {
    routing.onSessionEvent(raw, taskId);
    if (!raw?.type || !taskId) { return; }
    if (raw.type === CLAUDE_EVENT.PERMISSION_REQUEST
        || raw.type === CLAUDE_EVENT.CONTROL_REQUEST) {
      // The webserver already auto-resolves a pending request against a
      // remembered decision before it's ever published over SSE (see
      // _maybe_auto_resolve_live_event in kato_webserver/app.py) — so
      // reaching here always means a real ask that needs the operator.
      attention.mark(taskId);
    } else if (raw.type === CLAUDE_EVENT.PERMISSION_RESPONSE
        || raw.type === CLAUDE_EVENT.RESULT) {
      attention.clear(taskId);
    }
    // Keep the right pane in sync with disk: bump on every tool result
    // (USER messages carrying tool_result payloads) and on turn end so
    // Files + Changes refetch as soon as the agent has touched anything.
    if (raw.type === CLAUDE_EVENT.USER || raw.type === CLAUDE_EVENT.RESULT) {
      bumpWorkspaceVersion(taskId);
    }
    // RESULT also implies the task may have transitioned state on the
    // ticket platform — refresh the session list now instead of waiting
    // up to REFRESH_INTERVAL_MS for the next poll tick.
    if (raw.type === CLAUDE_EVENT.RESULT) {
      refresh();
    }
    // Auto-focus the live task tab when kato starts working — but only if
    // the operator hasn't manually picked a tab yet. Triggered by ASSISTANT
    // events (the agent saying or doing something) rather than history
    // replay or status pings, so we follow real activity, not boot noise.
    if (raw.type === CLAUDE_EVENT.ASSISTANT
        && !userPickedTabRef.current
        && taskId !== activeTaskId) {
      setActiveTaskIdState(taskId);
    }
  }, [routing, attention, bumpWorkspaceVersion, refresh, activeTaskId]);

  const status = useStatusFeed(handleStatusEntry);
  const safetyState = useSafetyState();
  // First-run gate: when kato booted unconfigured, SetupModeGate overlays the
  // whole app with the setup wizard. ``refreshConfigStatus`` lets the wizard
  // re-check the moment it saves a setting.
  const { status: configStatus, refresh: refreshConfigStatus } = useConfigStatus();
  const refreshAgentConnection = useCallback(async () => {
    const result = await recheckConnections({ agentOnly: true });
    await refreshConfigStatus();
    return result;
  }, [refreshConfigStatus]);
  useSetupFinishedNote(configStatus);
  const lidAwake = useLidAwake();

  // Track viewport width so the chat's max can leave the centre pane its
  // minimum at any window size — a static cap squeezed the centre on
  // narrower screens.
  const [viewportWidth, setViewportWidth] = useState(
    () => (typeof window !== 'undefined' ? window.innerWidth : 1920),
  );
  useEffect(() => {
    const onResize = () => setViewportWidth(window.innerWidth);
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);
  const rightBounds = {
    minWidth: RIGHT_PANE_MIN_WIDTH,
    // Cap so the centre pane always keeps CENTER_PANE_MIN_WIDTH: dragging the
    // chat wider collapses the LEFT tree, never squeezes the centre below
    // usable. Still bounded by the absolute ceiling.
    maxWidth: Math.max(
      RIGHT_PANE_MIN_WIDTH,
      Math.min(RIGHT_PANE_MAX_WIDTH, viewportWidth - CENTER_PANE_MIN_WIDTH),
    ),
    anchor: 'right',
  };
  const chatResizer = useResizable({
    ...rightBounds, storageKey: RIGHT_PANE_STORAGE_KEY, defaultWidth: RIGHT_PANE_DEFAULT_WIDTH,
  });
  const browserResizer = useResizable({
    ...rightBounds, storageKey: 'kato.browserPaneWidth', defaultWidth: Math.round(viewportWidth * 0.4),
  });
  const resizer = browser.visible ? browserResizer : chatResizer;
  const resizeChat = browser.visible ? undefined : chatResizer.onPointerDown;
  const leftResizer = useResizable({
    storageKey: LEFT_PANE_STORAGE_KEY,
    defaultWidth: LEFT_PANE_DEFAULT_WIDTH,
    minWidth: LEFT_PANE_MIN_WIDTH,
    maxWidth: LEFT_PANE_MAX_WIDTH,
    anchor: 'left',
    snapDistance: LEFT_PANE_SNAP_DISTANCE,
  });
  // The orchestrator activity (what kato itself is doing) is a tab in the
  // centre strip, app-wide like the loops: ``activityOpen`` is whether the tab
  // exists, ``activityShown`` whether the centre shows it. It used to replace
  // the whole centre column, strip and all ("it should be a normal tab").
  const [activityOpen, setActivityOpen] = useState(false);
  const [activityShown, setActivityShown] = useState(false);
  // What the centre shows, set in ONE call: a file (no arguments), a loop's
  // tab, the draft or the activity — everything else hidden. Each "show X"
  // used to clear the others itself, four lines a time.
  const showInCentre = useCallback(({ loop = '', newTask = false, activity = false } = {}) => {
    hideBrowser();
    setActiveReviewLoopTab(loop);
    setNewTaskActive(newTask);
    setActivityShown(activity);
  }, [hideBrowser]);
  // The rail's status line opens (or returns to) the activity's tab.
  const openActivity = useCallback(() => {
    setActivityOpen(true);
    showInCentre({ activity: true });
  }, [showInCentre]);
  const hideActivity = useCallback(() => { setActivityShown(false); }, []);
  // Settings drawer state. Lives at App so the gear button in the
  // Header and the drawer rendered next to the layout share a
  // single boolean — no prop-drilling, no context.
  const [settingsOpen, setSettingsOpen] = useState(false);
  // The tab to open on ('' = wherever it was). Callers that pass an event
  // (an ``onClick``) open it where it was.
  const [settingsTab, setSettingsTab] = useState('');
  const openSettings = useCallback((tab) => {
    setSettingsTab(typeof tab === 'string' ? tab : '');
    setSettingsOpen(true);
  }, []);
  const closeSettings = useCallback(() => setSettingsOpen(false), []);
  // The Usage dialog is mounted only while open, so its transcript read
  // happens when the operator asks for it and never in the background.
  const [usageOpen, setUsageOpen] = useState(false);
  const openUsage = useCallback(() => setUsageOpen(true), []);
  const closeUsage = useCallback(() => setUsageOpen(false), []);
  const [releaseNotesOpen, setReleaseNotesOpen] = useState(false);
  const openReleaseNotes = useCallback(() => setReleaseNotesOpen(true), []);
  const closeReleaseNotes = useCallback(() => setReleaseNotesOpen(false), []);

  const pendingPermissions = usePendingPermissions();
  const activeSession = sessions.find((s) => s.task_id === activeTaskId) || null;
  const activeBannerBackend = useActiveBackend(
    activeTaskId, activeSession?.agent_backend || '',
  );
  // Task ids with an ask waiting, straight from the permission store. The
  // dialog now only opens for the task on screen, so this badge is how a
  // background task says it needs an answer.
  const pendingPermissionTaskIds = useMemo(
    () => pendingPermissions.list.map(
      (ask) => unpackPermissionEnvelope(ask).taskId,
    ),
    [pendingPermissions.list],
  );
  const attentionTaskIds = useMemo(() => {
    return mergePendingPermissionTaskIds(
      attention.taskIds, sessions, pendingPermissionTaskIds,
    );
  }, [attention.taskIds, sessions, pendingPermissionTaskIds]);
  const activeNeedsAttention = !!activeTaskId && attentionTaskIds.has(activeTaskId);
  // A review loop's tab names its task with the tasks menu row's own card.
  const reviewLoopTaskCard = useCallback((taskId) => {
    const session = sessions.find((entry) => entry.task_id === taskId);
    if (!session) { return null; }
    return taskTooltipModelFor(session, agentStatuses[taskId] || null, attentionTaskIds.has(taskId), 'Review loop of');
  }, [sessions, agentStatuses, attentionTaskIds]);
  const activeSessionKey = activeTaskId || '__none__';
  useEffect(() => {
    // The task's tabs come back — after a switch, and after a reload
    // (``rememberedFileTabs``).
    const remembered = rememberedFileTabs(activeTaskId);
    const tabs = remembered
      ? remembered.tabs.map((tab) => ({ ...tab, restoreViewState: true }))
      : [];
    showFileTabs(tabs, remembered ? remembered.activeKey : null);
    // A loop tab is NOT per task (``activeReviewLoopTab`` is left alone), so
    // the loop the operator was watching keeps showing across the switch.
    setFileTreeFocusTarget(null);
  }, [activeTaskId]);
  // Put ``tabs`` on the strip with ``activeKey`` on show — the ref and the
  // state together, so the handlers (which read the ref) and the render agree.
  function showFileTabs(tabs, activeKey) {
    openTabsRef.current = tabs;
    activeTabKeyRef.current = activeKey;
    setOpenTabs(tabs);
    setActiveTabKey(activeKey);
  }
  // Every tab change of the task on screen: shown, and remembered for when the
  // operator comes back to it. Flushing the ref into state also keeps a
  // view-state patch sitting in the ref from being lost on the re-render.
  const applyTabs = useCallback((tabs, activeKey) => {
    rememberFileTabs(activeTaskId, tabs, activeKey);
    showFileTabs(tabs, activeKey);
  }, [activeTaskId]);
  const handleOpenFile = useCallback((info) => {
    // ``info`` shape from FilesTab: { absolutePath, relativePath, repoId }.
    // ``repoId`` is required for the comments POST (the backend keys
    // comments by repo + relative path so a comment on
    // ``src/auth.py`` in repo A doesn't collide with the same path
    // in repo B).
    if (!info || !info.absolutePath) {
      rememberFileTabs(activeTaskId, [], null);
      showFileTabs([], null);
      return;
    }
    // Opening a file must take over the centre column, whatever showed there.
    showInCentre();
    openFileRequestRef.current += 1;
    // The operator just asked for this file — that is the one moment the
    // strip is allowed to move itself.
    setTabRevealRequest((value) => value + 1);
    // Every open either focuses an ALREADY-open tab for this repo+path
    // (same file, possibly toggling file<->diff view) or appends a
    // brand new tab right after the current one — it never replaces a
    // DIFFERENT file's tab (VS Code-style multi-file tabs).
    const before = openTabsRef.current;
    const upserted = upsertTab(
      before,
      activeTabKeyRef.current,
      { ...info, openRequestId: openFileRequestRef.current },
      activeTaskId,
    );
    const { activeKey } = upserted;
    // A NEW tab opens right after the tab on show — a review loop's or the
    // draft's too, not only a file's (``placeOpenedTab``).
    const { shownStripId } = stripRef.current;
    const placed = findTab(before, activeKey) ? upserted.tabs : placeOpenedTab(
      upserted.tabs, activeKey, shownStripId
        ? { stripId: shownStripId }
        : { after: findTab(before, activeTabKeyRef.current)?.after || '' },
    );
    // A new tab is inserted after the ACTIVE one, which would drop it into
    // the middle of the pinned block whenever a pinned tab is active. Pins
    // are only useful as a stable block at the front, so re-apply the split
    // here; it is a stable partition, so nothing else moves.
    applyTabs(sortPinnedFirst(placed), activeKey);
  }, [activeTaskId, applyTabs, showInCentre]);

  // The file tab on show, or '' while a loop / draft tab is.
  const shownFileKey = useCallback(
    () => (stripRef.current.shownStripId ? '' : activeTabKeyRef.current || ''), [],
  );
  // The file on show ``shownKey`` closes with ``closedKeys``: its neighbour in
  // the strip shows — a file, a loop or the draft, as closing any tab does
  // (``stripNeighbour``). Read before the tabs change. Returns the file to
  // make active ('' = none: a loop / the draft shows, or nothing is left).
  const showNeighbourOf = useCallback((shownKey, closedKeys) => {
    const { loopTabIds, activityOpen: activityTabOpen, newTaskOpen } = stripRef.current;
    const order = stripOrder(openTabsRef.current, { loopTaskIds: loopTabIds, activityOpen: activityTabOpen, newTaskOpen });
    const next = stripNeighbour(order, shownKey, closedKeys);
    if (next?.kind === STRIP_TAB_KIND.REVIEW_LOOP) { showInCentre({ loop: next.taskId }); }
    if (next?.kind === STRIP_TAB_KIND.ACTIVITY) { showInCentre({ activity: true }); }
    if (next?.kind === STRIP_TAB_KIND.NEW_TASK) { showInCentre({ newTask: true }); }
    return next?.kind === STRIP_TAB_KIND.FILE ? next.id : '';
  }, [showInCentre]);
  // The activity tab's ✕: on show, its neighbour in the strip shows, as for
  // any tab.
  const closeActivity = useCallback(() => {
    if (stripRef.current.shownStripId === ACTIVITY_STRIP_ID) {
      const file = showNeighbourOf(ACTIVITY_STRIP_ID, [ACTIVITY_STRIP_ID]);
      if (file) { applyTabs(openTabsRef.current, file); }
    }
    setActivityOpen(false);
    setActivityShown(false);
  }, [applyTabs, showNeighbourOf]);

  const handleCloseAllFileTabs = useCallback(() => {
    const shownKey = shownFileKey();
    if (shownKey) { showNeighbourOf(shownKey, openTabsRef.current.map((tab) => tab.key)); }
    applyTabs([], null);
  }, [applyTabs, showNeighbourOf, shownFileKey]);

  // Every tab of the centre strip, of any kind. A "New task" draft with
  // something written keeps its tab: closing it would throw the text away.
  const closeAllTabs = useCallback(() => {
    applyTabs([], null);
    dropReviewLoopTabs(stripRef.current.loopTabIds);
    setActivityOpen(false);
    setActivityShown(false);
    if (!isDraftDirty(readNewTaskDraft())) {
      discardNewTaskDraft();
      setNewTaskActive(false);
    }
  }, [applyTabs, dropReviewLoopTabs]);

  const handleCloseOtherFileTabs = useCallback((key) => {
    // Pinned tabs survive "close others" — pinning is the operator
    // saying "keep this one", and a bulk close that ignored it would
    // make the pin meaningless.
    const kept = openTabsRef.current.filter(
      (tab) => tab.key === key || tab.pinned,
    );
    applyTabs(kept, kept.some((tab) => tab.key === key) ? key : (kept[0]?.key ?? null));
  }, [applyTabs]);

  // Pinning REORDERS: the pinned tab moves into the block at the front of
  // the strip. A pin that left the tab where it was would be a badge, not a
  // pin — the reason to pin a file is to stop the next dozen you open from
  // pushing it off-screen, which only works if it moves and stays put.
  const handleToggleFileTabPin = useCallback((key) => {
    applyTabs(togglePin(openTabsRef.current, key), activeTabKeyRef.current);
  }, [applyTabs]);

  // Drag-to-reorder. The model refuses a cross-group drop (pinned vs not)
  // by returning the list unchanged, so an illegal drag is a no-op here
  // rather than something that needs handling at every call site.
  const handleReorderFileTabs = useCallback((fromKey, toKey) => {
    const list = openTabsRef.current;
    const moved = moveTab(list, fromKey, toKey);
    if (moved === list) { return; }
    // Dropped among the files that follow a loop (or the draft), it joins them.
    const after = findTab(list, toKey)?.after || '';
    applyTabs(patchTab(moved, fromKey, { after }), activeTabKeyRef.current);
  }, [applyTabs]);

  // Switch which already-open tab is active (file-tab-strip click).
  // Flushes openTabsRef into state first: view-state patches
  // (handleFileViewStateChange, below) only touch the ref between
  // renders, so a tab switch is the point where the ref's latest
  // scroll/cursor position needs to actually become visible state.
  const handleSelectFileTab = useCallback((key) => {
    showInCentre();
    applyTabs(openTabsRef.current, key);
  }, [applyTabs, showInCentre]);
  const handleCloseFileTab = useCallback((key) => {
    const neighbour = key === shownFileKey() ? showNeighbourOf(key, [key]) : '';
    // Not on show: ``closeTab`` keeps (or picks) the file behind the loop.
    const { tabs, activeKey } = closeTab(openTabsRef.current, activeTabKeyRef.current, key);
    applyTabs(tabs, neighbour || activeKey);
  }, [applyTabs, showNeighbourOf, shownFileKey]);
  // Open (or focus) the agent's plan as a tab among the task's files, "UNA-1
  // Plan". It used to cover the whole centre column, strip and all; everything
  // the centre shows is a tab now. Closing the tab sticks: ``usePlanWatch``
  // re-opens only on a strictly-newer plan mtime, never on the next poll.
  // ``taskId`` (from the watch) is the task whose plan is fresh: a poll that
  // ends after a task switch must not open a tab on the task now on screen.
  const handleOpenPlan = useCallback((taskId) => {
    if (!activeTaskId || (typeof taskId === 'string' && taskId !== activeTaskId)) { return; }
    handleOpenFile(planTab(activeTaskId));
  }, [activeTaskId, handleOpenFile]);
  // The review-loop pane's ✕ returns the centre to the file view; the loop tab
  // stays in the strip to reopen.
  const handleCloseReviewLoopView = useCallback(() => { setActiveReviewLoopTab(''); }, []);
  // Open (or focus) a task's review loop as a tab in the SHARED strip (the
  // one that also holds the file tabs, so the two live together). The tab is
  // added to the App-level set if new and made the active centre view — so a
  // loop on ANY task opens here, not only the one on screen, and the set
  // survives task switches (persisted for a reload too). ``activeReviewLoopTab``
  // being set is what makes the centre show the loop instead of a file.
  const openReviewLoopTab = useCallback((taskId) => {
    const id = String(taskId || '');
    if (!id) { return; }
    setReviewLoopTabs((prev) => (prev.includes(id) ? prev : [...prev, id]));
    showInCentre({ loop: id });
  }, [showInCentre]);
  const selectReviewLoopTab = useCallback((taskId) => {
    showInCentre({ loop: String(taskId || '') });
  }, [showInCentre]);
  // "New task": open (or return to) the draft in the centre strip.
  const openNewTask = useCallback(() => {
    openNewTaskDraft();
    showInCentre({ newTask: true });
  }, [showInCentre]);
  // The tab's close discards the draft (it asks first when anything is
  // written); the pane's ✕ only hides it, the tab stays to come back to.
  const closeNewTask = useCallback(() => {
    discardNewTaskDraft();
    setNewTaskActive(false);
  }, []);
  const hideNewTask = useCallback(() => { setNewTaskActive(false); }, []);
  // Created: the draft is already emptied; show the new task's tab once the
  // tab list has it (refresh first, or the reveal finds no pill to scroll to).
  const handleNewTaskCreated = useCallback(async (taskId) => {
    setNewTaskActive(false);
    await refresh();
    selectTaskAndReveal(taskId);
  }, [refresh, selectTaskAndReveal]);
  // Close one loop tab. Dropping the active one moves to a neighbour (the tab
  // that slid into its slot, else the one before it); the empty string means
  // the centre falls back to the file view.
  const closeReviewLoopTab = useCallback((taskId) => {
    dropReviewLoopTabs([String(taskId || '')]);
  }, [dropReviewLoopTabs]);
  // One place persists the set (task switches and reload survive from here),
  // so the handlers above only touch state.
  useEffect(() => {
    writeReviewLoopTabs(reviewLoopTabs, activeReviewLoopTab);
  }, [reviewLoopTabs, activeReviewLoopTab]);
  // The review loop view is opened from the header chip / button and from the
  // loop's messages in the chat (``reviewLoopView.open``). ``''`` means "the
  // task on screen" (the chat transcript only ever shows that one); a real id
  // opens that task's loop even when it is not the active task. ``seq`` tells
  // a new request from the replay every subscribe gets.
  const lastLoopViewRequestRef = useRef(0);
  useEffect(() => reviewLoopView.subscribe((request) => {
    if (request.seq === lastLoopViewRequestRef.current) { return; }
    lastLoopViewRequestRef.current = request.seq;
    const taskId = request.taskId || activeTaskId;
    if (!taskId) { return; }
    openReviewLoopTab(taskId);
  }), [activeTaskId, openReviewLoopTab]);
  // A task's plan board opens as a tab among its files (the toolbar button,
  // the plan pane). Only for the task on screen — its file tabs are the ones
  // showing. ``seq`` tells a new request from the replay every subscribe gets.
  // '' = the task on screen (what the chat transcript, which shows only it, asks for).
  const openPlanQueueTab = useCallback(
    (taskId, request) => handleOpenFile(planQueueTab(taskId, request.label)), [handleOpenFile],
  );
  useOpenRequests(planQueueView, activeTaskId, openPlanQueueTab);
  // The task's own definition (the header's title opens it), as a tab too.
  const openTaskDefinitionTab = useCallback(
    (taskId) => handleOpenFile(taskDefinitionTab(taskId)), [handleOpenFile],
  );
  useOpenRequests(taskDefinitionView, activeTaskId, openTaskDefinitionTab);
  const { content: planContent, available: planAvailable, loaded: planLoaded } = usePlanWatch(
    activeTaskId, handleOpenPlan,
  );
  const handleFileViewStateChange = useCallback((viewState) => {
    const key = activeTabKeyRef.current;
    if (!key || !viewState) { return; }
    // Ref-only update (no setOpenTabs) — this fires on every Monaco
    // scroll/cursor tick, so triggering a re-render here would be
    // wasteful. The value is only ever read back on tab-switch or
    // task-switch restore (both of which read the ref / the
    // remembered-per-task map fresh), never directly from render state.
    const tabs = patchTab(openTabsRef.current, key, viewState);
    openTabsRef.current = tabs;
    rememberFileTabs(activeTaskId, tabs, key);
  }, [activeTaskId]);
  // Flip one tab between its diff and its plain-file view. Tabs are keyed
  // by repo+path (not by view), so this merges into the SAME tab rather
  // than opening a second one for the same file.
  const handleToggleTabView = useCallback((key) => {
    const tab = findTab(openTabsRef.current, key);
    if (!tab) { return; }
    handleOpenFile({
      absolutePath: tab.absolutePath,
      relativePath: tab.relativePath,
      repoId: tab.repoId,
      view: tab.view === 'diff' ? 'file' : 'diff',
    });
  }, [handleOpenFile]);
  // Rendered-preview ⇄ source for a markdown tab. A patch, NOT a re-open:
  // ``handleOpenFile`` would bump ``openRequestId`` and re-focus the tab,
  // yanking the operator's scroll position back to the top on every flip.
  const handleToggleMarkdownView = useCallback((key) => {
    const tab = findTab(openTabsRef.current, key);
    if (!tab) { return; }
    // Through the ref like every other change: set on the state alone, the
    // next tab switch (which reads the ref) undid the operator's pick.
    applyTabs(patchTab(
      openTabsRef.current, key,
      { mdView: markdownViewFor(tab) === 'preview' ? 'source' : 'preview' },
    ), activeTabKeyRef.current);
  }, [applyTabs]);
  const handleFocusFileInTree = useCallback((target) => {
    const relativePath = String(target?.relativePath || target?.absolutePath || '').trim();
    if (!relativePath) { return; }
    fileTreeFocusRequestRef.current += 1;
    setFileTreeFocusTarget({
      repoId: String(target?.repoId || '').trim(),
      relativePath,
      requestId: fileTreeFocusRequestRef.current,
    });
  }, []);
  // Memoize so the context value is reference-stable across App
  // renders. Without this, EVERY ``useChatComposer()`` consumer
  // (FilesTab, ChangesTab via DiffFileWithComments, etc.)
  // re-renders on every App render — including the wasteful ones
  // that fire on tab focus changes / poll ticks.
  const composerContextValue = useMemo(() => ({ appendToInput }), [appendToInput]);
  // Guards against a stale previous task's tabs flashing into view during
  // the one render between activeTaskId changing and the restore effect
  // (above) committing the new task's tabs.
  const tabsForActiveTask = useMemo(
    () => openTabs.filter((tab) => tab.taskId === activeTaskId),
    [openTabs, activeTaskId],
  );
  const activeOpenFile = tabsForActiveTask.find((tab) => tab.key === activeTabKey) || null;
  // The review-loop tabs ride in the SAME strip as the file tabs. ``tone`` per
  // tab is the loop's state colour, read from the polled session list here so
  // the strip gets ready-to-render entries.
  const reviewLoopSummaryFor = (taskId) => (
    sessions.find((s) => s.task_id === taskId)?.review_loop || null
  );
  const reviewLoopTabList = reviewLoopTabEntries(reviewLoopTabs, reviewLoopSummaryFor);
  // A loop tab is the active centre view when ``activeReviewLoopTab`` is set;
  // otherwise the file tab is. The loop's session carries ``review_loop`` for
  // the pane — once a task has left the polled list a bare ``{ task_id }`` is
  // enough (the pane fetches the rounds by id).
  const showingActivity = activityShown && activityOpen;
  const showingNewTask = !showingActivity && newTaskActive && newTaskDraft.open;
  const showingReviewLoop = !showingActivity && !showingNewTask && !!activeReviewLoopTab;
  // What the file-tab handlers read about the rest of the strip (``stripRef``).
  useEffect(() => {
    let shownStripId = '';
    if (showingActivity) { shownStripId = ACTIVITY_STRIP_ID; }
    if (showingNewTask) { shownStripId = NEW_TASK_STRIP_ID; }
    if (showingReviewLoop) { shownStripId = loopStripId(activeReviewLoopTab); }
    stripRef.current = {
      shownStripId, loopTabIds: reviewLoopTabs, activityOpen, newTaskOpen: !!newTaskDraft.open,
    };
  });
  const reviewLoopSession = showingReviewLoop
    ? (sessions.find((s) => s.task_id === activeReviewLoopTab) || { task_id: activeReviewLoopTab })
    : null;
  // While a loop tab is active no file tab is "active", so the file tabs stay
  // unhighlighted behind it.
  const activeFileTabKey = showingReviewLoop || showingNewTask || showingActivity ? null : activeTabKey;
  const newTaskTab = buildNewTaskTabModel(newTaskDraft, {
    active: showingNewTask,
    hasOtherTabs: tabsForActiveTask.length + reviewLoopTabList.length > 0 || activityOpen,
  });
  const activityTab = activityOpen ? { active: showingActivity } : null;
  // The centre column is the shared tab strip and the pane of the tab on show.
  // EVERYTHING the centre shows is a tab: a body that covers the column and
  // hides the strip is not allowed (the plan was the last one).
  let filePane = activeOpenFile?.view === 'diff' ? (
    <DiffPane
      openFile={activeOpenFile}
      onCommentSpawned={handleCommentSpawned}
      onFocusFileInTree={handleFocusFileInTree}
      onCommentsChanged={handleDiffCommentsChanged}
      onViewStateChange={handleFileViewStateChange}
      onOpenFile={handleOpenFile}
    />
  ) : (
    <EditorPane
      openFile={activeOpenFile}
      onCommentSpawned={handleCommentSpawned}
      onViewStateChange={handleFileViewStateChange}
      // Cmd/Ctrl+click an import opens its file through the SAME opener the
      // file tree and the content search use, so a jump reuses an open tab
      // and respects pinning instead of being a second way to open a file.
      onOpenFile={handleOpenFile}
    />
  );
  // The plan board is a tab among the files, but a view of the task, not a
  // file: its own pane, nothing to load.
  if (activeOpenFile?.view === TAB_VIEW.PLAN_QUEUE) {
    filePane = <PlanQueueView taskId={activeOpenFile.taskId} onOpenTask={selectTaskAndReveal} />;
  }
  if (activeOpenFile?.view === TAB_VIEW.TASK) {
    filePane = <TaskDefinitionPane key={activeOpenFile.taskId} taskId={activeOpenFile.taskId} />;
  }
  // The tab is the task on screen's (tabs are per task), so is the plan read.
  if (activeOpenFile?.view === TAB_VIEW.PLAN) {
    filePane = <PlanPane content={planContent} loaded={planLoaded} taskId={activeOpenFile.taskId} />;
  }
  // The shared tab strip (file tabs + loop tabs) stacks directly above the
  // pane, so this body opts the card's content wrapper into the tab-strip
  // rules rather than adding another nested flex column. Below it, the loop
  // pane when a loop tab is active, otherwise the file/diff pane.
  let underStripPane = filePane;
  if (showingActivity) {
    underStripPane = <OrchestratorActivityFeed history={status.history} onClose={hideActivity} />;
  } else if (showingNewTask) {
    underStripPane = (
      <NewTaskPane
        sessions={sessions}
        onCreated={handleNewTaskCreated}
        onHide={hideNewTask}
        onOpenSettings={openSettings}
        chatAgent={configStatus?.chat_agent || ''}
        canCreateTickets={configStatus?.can_create_tickets === true}
        trackerName={ticketSystemLabel(configStatus?.issue_platform)}
      />
    );
  } else if (showingReviewLoop) {
    underStripPane = <ReviewLoopPane session={reviewLoopSession} onClose={handleCloseReviewLoopView} />;
  }
  const centerBody = (
    <>
      <FileTabStrip
        tabs={tabsForActiveTask}
        activeKey={activeFileTabKey}
        onSelect={handleSelectFileTab}
        onClose={handleCloseFileTab}
        onToggleView={handleToggleTabView}
        onToggleMarkdownView={handleToggleMarkdownView}
        onCloseAll={handleCloseAllFileTabs}
        onCloseEveryTab={closeAllTabs}
        onCloseOthers={handleCloseOtherFileTabs}
        onTogglePin={handleToggleFileTabPin}
        onReorder={handleReorderFileTabs}
        reviewLoopTabs={reviewLoopTabList}
        activeReviewLoopTab={activeReviewLoopTab}
        onSelectReviewLoop={selectReviewLoopTab}
        onCloseReviewLoop={closeReviewLoopTab}
        taskCardFor={reviewLoopTaskCard}
        activityTab={activityTab}
        onSelectActivity={openActivity}
        onCloseActivity={closeActivity}
        newTaskTab={newTaskTab}
        onSelectNewTask={openNewTask}
        onCloseNewTask={closeNewTask}
        // Only a tree click bumps this, so the strip scrolls the tab
        // into view then and never while the operator is scrolling.
        revealRequestId={tabRevealRequest}
      />
      {underStripPane}
    </>
  );
  const centerPane = (
    <PanelCard id="center-pane" contentClassName="center-pane-with-tabs">
      {centerBody}
    </PanelCard>
  );
  const layout = (
    <Layout
      rightWidth={resizer.width}
      leftWidth={leftResizer.width}
      filesCollapsed={leftResizer.collapsed}
      top={
        <TabList
          onDependenciesSaved={refresh}
          onOpenBulkForget={() => setBulkForgetOpen(true)}
          sessions={sessions}
          sessionsLoaded={sessionsLoaded}
          katoReachable={katoReachable}
          activeTaskId={activeTaskId}
          attentionTaskIds={attentionTaskIds}
          agentStatuses={agentStatuses}
          // Clicking a partially-visible pill scrolls it fully into view,
          // and so does picking a task from the palette. Both are explicit
          // intent; a status poll never bumps this.
          revealRequestId={taskTabReveal}
          onSelect={selectTaskAndReveal}
          onForget={requestForgetTask}
          onOpenAddTask={() => setAddTaskModalOpen(true)}
          onNewTask={openNewTask}
          onOpenTaskPalette={openTaskPalette}
          onScanNow={handleScanNow}
          scanPending={scanPending}
          onVisibleOrderChange={setVisibleTabOrder}
          trackerName={ticketSystemLabel(configStatus?.issue_platform)}
          // The app's chrome lives in the rail: there is no app bar.
          handle={<MenuHandle attentionCount={attentionTaskIds.size} />}
          footer={(
            <MenuFooter
              statusLatest={status.latest}
              statusStale={status.stale}
              statusConnected={status.connected}
              onStatusClick={openActivity}
              statusActive={showingActivity}
              onOpenSettings={openSettings}
              onOpenUsage={openUsage}
              onOpenReleaseNotes={openReleaseNotes}
              lidAwake={lidAwake}
            />
          )}
        />
      }
      browserOpen={browser.visible}
      browserClosing={browser.closing}
      browser={<BrowserPane browser={browser} onResizePointerDown={browserResizer.onPointerDown}
        onOpenFile={handleOpenFile} />}
      left={
        <RightPane
          activeTaskId={activeTaskId}
          activeTaskSummary={activeSession?.task_summary || ''}
          activeTaskBranch={activeSession?.branch_name || ''}
          focusFileTarget={fileTreeFocusTarget}
          // The plan board's tab is no file: nothing to reveal in the tree.
          openFile={isViewTab(activeOpenFile) ? null : activeOpenFile}
          onOpenFile={handleOpenFile}
          onResizePointerDown={leftResizer.onPointerDown}
        />
      }
      center={centerPane}
      right={
        <SessionDetail
          key={activeSessionKey}
          session={activeSession}
          needsAttention={activeNeedsAttention}
          onActivity={handleSessionEvent}
          onPendingPermissionChange={handlePendingPermissionChange}
          composerRef={composerRef}
          onResizePointerDown={resizeChat}
          browserOpen={browser.visible}
          onToggleBrowser={browser.toggle}
          onNewChatTab={browser.addChat}
          onOpenBrowserFiles={browser.openFiles}
          onOpenFile={handleOpenFile}
          onRegisterReconnect={handleRegisterReconnect}
          onWorkspaceMutated={handleWorkspaceMutated}
          onTicketStateChanged={refresh}
          planAvailable={planAvailable}
          onOpenPlan={handleOpenPlan}
          onForgetTask={doForgetTask}
        />
      }
    />
  );

  return (
    <>
      <ToastContainer />
      {/* ``hidden`` while the Settings drawer is open: the gate's overlay
          (z-index 1500) would otherwise paint OVER the drawer (1000) and
          dead-end the wizard's "Open full settings" path. Kept mounted (not
          unmounted) so the wizard's typed state survives the round-trip. */}
      <SetupModeGate
        status={configStatus}
        hidden={settingsOpen}
        onRefreshStatus={refreshConfigStatus}
        onOpenFullSettings={openSettings}
      />
      <SafetyBanner state={safetyState} />
      {/* The tab the operator is on, not the record's (polled) value — the
          banner's Upgrade button runs THAT CLI's upgrade command, and a
          button labelled "update Codex" that ran `claude update` is exactly
          the bug this reads around. */}
      <AgentVersionBanner backend={activeBannerBackend} />
      {/* Started before signing in (quick start's "sign in later"), or Grok
          never signed in: asked for the agent in front — the tab on screen,
          else the one new tasks start on. */}
      <AgentSignInBanner agent={agentInFront(configStatus, activeBannerBackend)} />
      <ConnectionProblemsBanner
        problems={configStatus?.connection_problems}
        onOpenSettings={openSettings}
        onRefreshAgent={refreshAgentConnection}
      />
      <UiBuildBanner />
      {usageOpen ? <UsageDialog onClose={closeUsage} /> : null}
      {releaseNotesOpen ? <ReleaseNotesDialog onClose={closeReleaseNotes} /> : null}
      <SettingsDrawer
        open={settingsOpen}
        initialTab={settingsTab}
        onClose={closeSettings}
        notificationProps={{
          enabled: notifications.enabled,
          supported: notifications.supported,
          permission: notifications.permission,
          kindPrefs: notifications.kindPrefs || {},
          onSetKindEnabled: notifications.setKindEnabled,
          onToggle: notifications.toggle,
        }}
      />
      <ChatComposerContext.Provider value={composerContextValue}>
        {layout}
      </ChatComposerContext.Provider>
      {/* The SINGLE permission-approval modal for EVERY task, driven by the
          shared permissionStore (authoritative poll + the focused task's
          live SSE). Surfaces the dialog no matter which task is in view and
          without a page refresh. */}
      <GlobalPermissionContainer
        activeTaskId={activeTaskId}
        onSelectTask={selectTaskAndReveal}
        // Passed down rather than polled again in the modal: App already
        // holds this value, and the SERVER is its authority — the modal must
        // not offer a time-boxed approval the backend would then decline to
        // honour, which would look exactly like a dead button.
        timedGrantOutsideWorkspace={!!safetyState?.timed_grant_outside_workspace}
      />
      {/* Cmd+Tab-style: where a Tab / Ctrl+Tab switch landed, for a moment. */}
      <TaskSwitcher
        sessions={sessions}
        order={visibleTabOrder}
        activeTaskId={activeTaskId}
        agentStatuses={agentStatuses}
        attentionTaskIds={attentionTaskIds}
      />
      {paletteOpen && (
        <TaskPalette
          sessions={sessions}
          nameFor={paletteNameFor}
          agentStatuses={agentStatuses}
          onSelect={selectTaskAndReveal}
          onClose={closeTaskPalette}
        />
      )}
      {forgetPreflight && (
        <UnpushedWorkWarning
          key={forgetPreflight.task_id}
          session={forgetPreflight}
          onContinue={continueToForgetTask}
          onCancel={cancelForgetPreflight}
          onOpenTask={openTaskInsteadOfForget}
        />
      )}
      {forgetCandidate && (
        <ForgetTaskModal
          session={forgetCandidate}
          unpushedWork={forgetUnpushedWork}
          onConfirm={confirmForgetTask}
          onCancel={cancelForgetTask}
        />
      )}
      {bulkForgetOpen && (
        <BulkForgetModal
          sessions={sessions}
          onRun={runBulkForget}
          onClose={() => {
            // Keep FAILED rows — the operator has not read them yet. Done
            // rows are already gone from the task list itself.
            deleteQueue.clearFinished();
            setBulkForgetOpen(false);
          }}
        />
      )}
      {addTaskModalOpen && (
        <AdoptTaskModal
          alreadyAdoptedIds={new Set(sessions.map((s) => s.task_id))}
          onClose={() => setAddTaskModalOpen(false)}
          onAdopted={(body) => {
            // Refresh the session list so the adopted task's tab
            // appears, then auto-select it so the operator lands
            // on the new chat without an extra click.
            refresh();
            const adoptedId = String(body?.task_id || '').trim();
            if (adoptedId) { setActiveTaskId(adoptedId); }
          }}
        />
      )}
    </>
  );
}
