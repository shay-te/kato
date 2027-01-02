import { lazy, Suspense, useState, useSyncExternalStore } from 'react';
import { BROWSER_ICON, CHAT_ICON, TERMINAL_ICON, browserTabInfo } from './browserTabs.js';
import { renameSideChat, sideChatId, sideChatNames } from '../utils/sideChat.js';
import { MAX_TAB_NAME_LENGTH } from '../utils/taskTabNames.js';
import { useHorizontalWheelScroll } from '../hooks/useHorizontalWheelScroll.js';
import { useRevealActive } from '../hooks/useRevealActive.js';
import { useFileSelection } from '../hooks/useFileSelection.js';
import { MAXIMIZED_PANE } from '../utils/maximizedPanePref.js';
import { cx } from '../utils/cx.js';
import BrowserPage from './BrowserPage.jsx';
import BrowserDocument from './BrowserDocument.jsx';
import Icon from './Icon.jsx';
import MaximizePaneButton from './MaximizePaneButton.jsx';
import PanelCard from './PanelCard.jsx';

function loadTerminal() {
  return import('./TerminalPage.jsx');
}

function preloadTerminal() {
  loadTerminal().catch((error) => { console.warn('Terminal preload failed', error); });
}

const TerminalPage = lazy(loadTerminal);
const SideChat = lazy(() => { return import('./SideChat.jsx'); });

function AddTabButton({ icon, ...props }) {
  return (
    <button type="button" className="session-action" {...props}>
      <Icon name={icon} />
      <Icon name="plus" className="browser-add-plus" />
    </button>
  );
}

function BrowserTab({ tab, browser }) {
  useSyncExternalStore(sideChatNames.subscribe, sideChatNames.read);
  const [renaming, setRenaming] = useState(false);
  const { label, title, icon } = browserTabInfo(tab);
  const startRename = tab.chat ? () => { setRenaming(true); } : undefined;
  const commitRename = (name) => {
    setRenaming(false);
    renameSideChat(sideChatId(tab.taskId, tab.chat), name);
  };
  const active = browser.activeKey === tab.key;
  const className = cx('file-tab', active && 'active');
  const select = () => { browser.select(tab.key); };
  const close = () => { browser.close(tab.key); };
  let closeHint = tab.terminal ? 'Close this tab and end its shell session' : 'Close this tab';
  if (tab.chat) { closeHint = 'Close this tab. The chat keeps its history: open a new chat tab to return to it'; }
  return (
    <li className={className}>
      {renaming ? (
        <input className="browser-rename" aria-label={`New name for the ${label} tab`}
          defaultValue={label} autoFocus maxLength={MAX_TAB_NAME_LENGTH}
          onFocus={(event) => { event.target.select(); }}
          onBlur={(event) => { commitRename(event.target.value); }}
          onKeyDown={(event) => {
            if (event.key === 'Enter') { commitRename(event.target.value); }
            if (event.key === 'Escape') { setRenaming(false); }
            event.stopPropagation();
          }} />
      ) : (
        <button type="button" className="browser-select" data-tooltip={title} aria-pressed={active}
          onClick={select} onDoubleClick={startRename}>
          <Icon name={icon} />
          <span className="file-tab-label">{label}</span>
        </button>
      )}
      {tab.chat && !renaming && (
        <button type="button" className="file-tab-close-btn" aria-label={`Rename ${label} tab`}
          data-tooltip="Rename tab" onClick={startRename}>
          <Icon name="edit" />
        </button>
      )}
      <button type="button" className="file-tab-close-btn" aria-label={`Close ${label} tab`} data-tooltip={closeHint} onClick={close}>
        <Icon name="xmark" />
      </button>
    </li>
  );
}

export default function BrowserPane({ browser, onResizePointerDown, onOpenFile }) {
  const wheelRef = useHorizontalWheelScroll(useRevealActive('.file-tab.active', browser.visible));
  const { pick, inputProps, dragging, dropProps } = useFileSelection(browser.openFiles);
  if (!browser.tasks.size) { return null; }
  const resize = browser.visible ? onResizePointerDown : undefined;
  const tabs = browser.tabs.map((tab) => {
    return <BrowserTab key={tab.key} tab={tab} browser={browser} />;
  });
  // Keep the live documents mounted across tab and task switches.
  const pages = Array.from(browser.tasks.values(), (task) => {
    return task.tabs.map((tab) => {
      const active = browser.visible && browser.activeKey === tab.key;
      if (tab.terminal) {
        const loading = active && (
          <div className="browser-empty" role="status"><Icon name="spinner" spin />Starting shell…</div>
        );
        return (
          <Suspense key={tab.key} fallback={loading}>
            <TerminalPage taskId={tab.taskId} active={active} loading={loading} />
          </Suspense>
        );
      }
      if (tab.chat) {
        // Mounted only while on show: each open chat holds a live connection,
        // and the browser allows only a few.
        const chatId = sideChatId(tab.taskId, tab.chat);
        return active && (
          <Suspense key={tab.key} fallback={null}>
            <SideChat key={chatId} chatId={chatId} onOpenFile={onOpenFile} />
          </Suspense>
        );
      }
      if (tab.file) {
        return <BrowserDocument key={tab.key} file={tab.file} active={active} />;
      }
      return <BrowserPage key={tab.key} tab={tab} active={active} navigate={browser.navigate} />;
    });
  }).flat();
  const dropHint = dragging && <div className="browser-drop">Drop files to preview locally</div>;
  return (
    <PanelCard className="browser-pane" resizerId="right-pane-resizer" onResizePointerDown={resize}>
      <div className="browser-workspace" {...dropProps}>
        <div className="file-tab-bar">
          <nav className="file-tab-strip" aria-label="Browser tabs" ref={wheelRef}>
            <ul className="file-tab-list">{tabs}</ul>
          </nav>
          <input {...inputProps} aria-label="Choose local files" />
          <AddTabButton icon="folder-open" aria-label="Open local files"
            data-tooltip="Open local files here without attaching them to the chat" onClick={pick} />
          <AddTabButton icon={CHAT_ICON} aria-label="New chat tab"
            data-tooltip="Another chat on this task, running beside the main one. Both work in the same files"
            onClick={browser.addChat} />
          <AddTabButton icon={TERMINAL_ICON} aria-label="New terminal tab"
            data-tooltip="Open a local shell in this task’s workspace with your user permissions"
            onPointerEnter={preloadTerminal} onFocus={preloadTerminal}
            onClick={browser.addTerminal} />
          <AddTabButton icon={BROWSER_ICON} aria-label="New browser tab"
            data-tooltip="New browser tab" onClick={browser.add} />
          <MaximizePaneButton pane={MAXIMIZED_PANE.BROWSER} />
          <button type="button" className="session-action" aria-label="Close browser pane"
            data-tooltip="Hide this pane and keep browser and terminal tabs running" onClick={browser.hide}><Icon name="xmark" /></button>
        </div>
        {pages}
        {dropHint}
      </div>
    </PanelCard>
  );
}
