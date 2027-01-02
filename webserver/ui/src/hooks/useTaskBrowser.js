import { useCallback, useEffect, useRef, useState } from 'react';
import {
  EMPTY_BROWSER, addBrowserTabs, addChatTab, addTerminalTab, browserTabsByTask, closeBrowserTab, navigateBrowser,
  rememberBrowserTasks, restoreBrowserTasks,
} from '../components/browserTabs.js';
import { forgetSideChatNames } from '../utils/sideChat.js';
import { useEscapeKey } from './useEscapeKey.js';
import { useMaximizedPane } from './useMaximizedPane.js';
import { MAXIMIZED_PANE, writeMaximizedPane } from '../utils/maximizedPanePref.js';

// How long the pane takes to slide out; ``browser-pane-out`` in app.scss lasts
// the same.
export const BROWSER_CLOSE_MS = 200;

// The same query the stylesheet animates under: with no animation to wait for,
// the pane closes at once.
function motionWelcome() {
  return !!window.matchMedia?.('(prefers-reduced-motion: no-preference)').matches;
}

function restoreLayout() {
  writeMaximizedPane(MAXIMIZED_PANE.NONE);
}

export function useTaskBrowser(taskId) {
  const [tasks, setTasks] = useState(restoreBrowserTasks);
  const nextKey = useRef(tasks.size + 1);
  const previousTasks = useRef(tasks);
  useEffect(() => {
    rememberBrowserTasks(previousTasks.current, tasks);
    previousTasks.current = tasks;
  }, [tasks]);
  const current = tasks.get(taskId) || EMPTY_BROWSER;
  const maximized = useMaximizedPane();
  const full = maximized === MAXIMIZED_PANE.BROWSER;
  const visible = current.open && (!maximized || full);
  useEscapeKey(restoreLayout, full);
  useEffect(() => {
    // The last active task arrives after the first session list loads.
    if (full && !current.open && (taskId || !tasks.size)) { restoreLayout(); }
  }, [full, current.open, taskId, tasks.size]);
  // The task whose pane is sliding out. Only an explicit close animates: a
  // task switch that happens to hide the pane just switches.
  const [closingTask, setClosingTask] = useState(null);
  const closeTimer = useRef(null);
  const closing = visible && closingTask === taskId;
  const update = useCallback((change) => {
    setTasks((prev) => {
      const state = prev.get(taskId) || EMPTY_BROWSER;
      return browserTabsByTask(prev, taskId, change(state));
    });
  }, [taskId]);

  const forget = useCallback((taskIds) => {
    forgetSideChatNames(taskIds);
    setTasks((prev) => {
      const next = new Map(prev);
      for (const id of taskIds) { next.delete(id); }
      return next;
    });
  }, []);

  // Apply ``change`` (which closes the pane) once it has slid out. A second
  // close while it slides does nothing.
  const closeThen = useCallback((change) => {
    function finish() {
      closeTimer.current = null;
      setClosingTask(null);
      restoreLayout();
      update(change);
    }
    if (!visible || !motionWelcome()) { finish(); return; }
    if (closeTimer.current) { return; }
    setClosingTask(taskId);
    closeTimer.current = { timer: setTimeout(finish, BROWSER_CLOSE_MS), finish };
  }, [taskId, update, visible]);

  // Anything that wants the pane again first completes the close under way, so
  // the close can never undo it.
  const finishClosing = useCallback(() => {
    if (!closeTimer.current) { return; }
    clearTimeout(closeTimer.current.timer);
    closeTimer.current.finish();
  }, []);

  const hide = useCallback(() => {
    if (!current.open) { return; }
    closeThen((state) => { return { ...state, open: false }; });
  }, [current.open, closeThen]);

  function openFiles(files) {
    finishClosing();
    if (maximized && !full) { restoreLayout(); }
    const firstKey = nextKey.current;
    nextKey.current += files.length;
    update((state) => { return addBrowserTabs(state, firstKey, files); });
  }
  function add() { openFiles([null]); }
  function addTerminal() {
    finishClosing();
    const key = nextKey.current++;
    update((state) => { return addTerminalTab(state, key, taskId); });
  }
  function addChat() {
    finishClosing();
    if (maximized && !full) { restoreLayout(); }
    const key = nextKey.current++;
    update((state) => { return addChatTab(state, key, taskId); });
  }
  function toggle() {
    if (closing) {
      clearTimeout(closeTimer.current.timer);
      closeTimer.current = null;
      setClosingTask(null);
      return;
    }
    if (visible) { hide(); return; }
    restoreLayout();
    if (!current.tabs.length) { add(); return; }
    update((state) => { return { ...state, open: true }; });
  }
  function select(activeKey) {
    update((state) => { return { ...state, activeKey }; });
  }
  function close(key) {
    const drop = (state) => { return closeBrowserTab(state, key); };
    if (current.tabs.length === 1) { closeThen(drop); return; }
    update(drop);
  }
  function navigate(destination) {
    update((state) => { return navigateBrowser(state, destination); });
  }
  return { ...current, visible, closing, tasks, forget, hide, toggle, add, addTerminal, addChat, openFiles, select, close, navigate };
}
