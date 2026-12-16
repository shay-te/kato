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

function BrowserTab({ tab, browser }) {
  const address = tab.entries[tab.index];
  const label = tab.file?.name || address?.host || 'Browser';
  const title = tab.file?.name || address?.href || 'New browser tab';
  const icon = tab.file ? 'file' : 'globe';
  const active = browser.activeKey === tab.key;
  const className = cx('file-tab', active && 'active');
  const select = () => { browser.select(tab.key); };
  const close = () => { browser.close(tab.key); };
  return (
    <li className={className}>
      <button type="button" className="browser-select" title={title} aria-pressed={active} onClick={select}>
        <Icon name={icon} />
        <span className="file-tab-label">{label}</span>
      </button>
      <button type="button" className="file-tab-close-btn" aria-label={`Close ${label} tab`} onClick={close}>
        <Icon name="xmark" />
      </button>
    </li>
  );
}

export default function BrowserPane({ browser, onResizePointerDown }) {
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
          <button type="button" className="session-action" aria-label="Open local files"
            data-tooltip="Open local files here without attaching them to the chat" onClick={pick}>
            <Icon name="folder-open" />
          </button>
          <button type="button" className="session-action" aria-label="New browser tab"
            data-tooltip="New browser tab" onClick={browser.add}><Icon name="plus" /></button>
          <MaximizePaneButton pane={MAXIMIZED_PANE.BROWSER} />
          <button type="button" className="session-action" aria-label="Close browser pane"
            data-tooltip="Hide the browser and keep its tabs" onClick={browser.hide}><Icon name="xmark" /></button>
        </div>
        {pages}
        {dropHint}
      </div>
    </PanelCard>
  );
}
