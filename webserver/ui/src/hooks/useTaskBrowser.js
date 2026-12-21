import { useCallback, useEffect, useRef, useState } from 'react';
import {
  EMPTY_BROWSER, addBrowserTabs, addTerminalTab, browserTabsByTask, closeBrowserTab, navigateBrowser,
  rememberBrowserTasks, restoreBrowserTasks,
} from '../components/browserTabs.js';
import { useEscapeKey } from './useEscapeKey.js';
import { useMaximizedPane } from './useMaximizedPane.js';
import { MAXIMIZED_PANE, writeMaximizedPane } from '../utils/maximizedPanePref.js';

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
  const update = useCallback((change) => {
    setTasks((prev) => {
      const state = prev.get(taskId) || EMPTY_BROWSER;
      return browserTabsByTask(prev, taskId, change(state));
    });
  }, [taskId]);

  const forget = useCallback((taskIds) => {
    setTasks((prev) => {
      const next = new Map(prev);
      for (const id of taskIds) { next.delete(id); }
      return next;
    });
  }, []);

  const hide = useCallback(() => {
    if (!current.open) { return; }
    restoreLayout();
    update((state) => { return { ...state, open: false }; });
  }, [current.open, update]);

  function openFiles(files) {
    if (maximized && !full) { restoreLayout(); }
    const firstKey = nextKey.current;
    nextKey.current += files.length;
    update((state) => { return addBrowserTabs(state, firstKey, files); });
  }
  function add() { openFiles([null]); }
  function addTerminal() {
    const key = nextKey.current++;
    update((state) => { return addTerminalTab(state, key, taskId); });
  }
  function toggle() {
    if (visible) { hide(); return; }
    restoreLayout();
    if (!current.tabs.length) { add(); return; }
    update((state) => { return { ...state, open: true }; });
  }
  function select(activeKey) {
    update((state) => { return { ...state, activeKey }; });
  }
  function close(key) {
    if (current.tabs.length === 1) { restoreLayout(); }
    update((state) => { return closeBrowserTab(state, key); });
  }
  function navigate(destination) {
    update((state) => { return navigateBrowser(state, destination); });
  }
  return { ...current, visible, tasks, forget, hide, toggle, add, addTerminal, openFiles, select, close, navigate };
}
