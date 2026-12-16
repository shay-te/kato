import { closeTab } from '../utils/fileTabs.js';
import { isExternalHttpLink } from '../utils/tauriLinks.js';

export const EMPTY_BROWSER = { tabs: [], activeKey: null, open: false };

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
  const reuseBlank = files[0] && active && !active.file && !active.entries.length;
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
