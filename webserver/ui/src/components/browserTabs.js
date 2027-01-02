import { closeTab } from '../utils/fileTabs.js';
import { chatName, sideChatId } from '../utils/sideChat.js';
import { readOpenBrowserIds, writeOpenBrowserIds } from '../utils/pinnedTabs.js';
import { isExternalHttpLink } from '../utils/tauriLinks.js';

export const EMPTY_BROWSER = { tabs: [], activeKey: null, open: false };
export const BROWSER_ICON = 'globe';
export const TERMINAL_ICON = 'terminal';
export const CHAT_ICON = 'comment';

// Restore layout only. URLs can contain tokens, and reloading must never start a shell.
export function restoreBrowserTasks() {
  return new Map(readOpenBrowserIds().map((id, index) => {
    return [id, addBrowserTabs(EMPTY_BROWSER, index + 1, [null])];
  }));
}

export function rememberBrowserTasks(previous, tasks) {
  const ids = new Set([...previous.keys(), ...tasks.keys()]);
  const changed = [...ids].filter((id) => !!previous.get(id)?.open !== !!tasks.get(id)?.open);
  if (!changed.length) { return; }
  // Keep changes to other tasks made in a second window.
  const open = new Set(readOpenBrowserIds());
  for (const id of changed) {
    if (tasks.get(id)?.open) { open.add(id); }
    else { open.delete(id); }
  }
  writeOpenBrowserIds([...open]);
}

export function browserAddress(input) {
  const text = input.trim();
  const local = /^(?:localhost|127(?:\.\d{1,3}){3}|0\.0\.0\.0|\[::1\])(?:[:/?#]|$)/i.test(text);
  const scheme = local ? 'http://' : 'https://';
  const explicit = /^https?:\/\//i.test(text);
  const host = text.split(/[/?#]/, 1)[0];
  const bareDomain = /^[^:@\s]+\.[^:@\s]+(:\d+)?$/.test(host);
  if (/[\\\r\n\t]/.test(text) || !(local || explicit || bareDomain)) {
    return null;
  }
  try {
    const url = new URL(explicit ? text : scheme + text);
    if (url.username || url.password || !isExternalHttpLink(url.href)) { return null; }
    return url;
  } catch {
    return null;
  }
}

export function addBrowserTabs(state, firstKey, files) {
  const added = files.map((file, index) => {
    return { key: firstKey + index, entries: [], index: -1, file };
  });
  const active = state.tabs.find((tab) => tab.key === state.activeKey);
  const reuseBlank = files[0] && active && !active.terminal && !active.chat && !active.file && !active.entries.length;
  const tabs = reuseBlank ? state.tabs.filter((tab) => tab !== active) : state.tabs;
  return { open: true, tabs: [...tabs, ...added], activeKey: firstKey };
}

export function closeBrowserTab(state, key) {
  const next = closeTab(state.tabs, state.activeKey, key);
  return { ...next, open: next.tabs.length > 0 };
}

// Page-internal navigation stays inside the cross-origin frame.
export function navigateBrowser(state, destination) {
  const tabs = state.tabs.map((tab) => {
    if (tab.key !== state.activeKey) { return tab; }
    if (typeof destination === 'number') {
      return { ...tab, index: tab.index + destination };
    }
    const entries = [...tab.entries.slice(0, tab.index + 1), destination];
    return { ...tab, entries, index: entries.length - 1 };
  });
  return { ...state, tabs };
}

export function browserTabsByTask(tasks, taskId, state) {
  const next = new Map(tasks);
  if (state.tabs.length) { next.set(taskId, state); }
  else { next.delete(taskId); }
  return next;
}

export function addTerminalTab(state, key, taskId) {
  const number = Math.max(0, ...state.tabs.map((tab) => tab.terminal || 0)) + 1;
  const tab = { key, taskId, terminal: number, entries: [], index: -1 };
  return { open: true, tabs: [...state.tabs, tab], activeKey: key };
}

// The lowest number not open: a chat whose tab was closed keeps its history, and
// is the next one opened.
export function addChatTab(state, key, taskId) {
  const open = new Set(state.tabs.map((tab) => tab.chat));
  let number = 1;
  while (open.has(number)) { number += 1; }
  const tab = { key, taskId, chat: number, entries: [], index: -1 };
  return { open: true, tabs: [...state.tabs, tab], activeKey: key };
}

export function browserTabInfo(tab) {
  if (tab.chat) {
    const label = chatName(sideChatId(tab.taskId, tab.chat));
    return { label, title: `${label} · chat on ${tab.taskId} · double-click to rename`, icon: CHAT_ICON };
  }
  if (tab.terminal) {
    const label = `Terminal ${tab.terminal}`;
    return { label, title: `${label} · ${tab.taskId}`, icon: TERMINAL_ICON };
  }
  const address = tab.entries[tab.index];
  return {
    label: tab.file?.name || address?.host || 'Browser',
    title: tab.file?.name || address?.href || 'New browser tab',
    icon: tab.file ? 'file' : BROWSER_ICON,
  };
}
