import { useMaximizedPane } from '../hooks/useMaximizedPane.js';
import { MAXIMIZED_PANE, toggleMaximizedPane } from '../utils/maximizedPanePref.js';
import Icon from './Icon.jsx';

const WORDS = {
  [MAXIMIZED_PANE.CHAT]: {
    label: 'Maximize chat',
    title: 'Give the chat the whole window',
    restoreTitle: 'Restore the files and preview panes',
  },
  [MAXIMIZED_PANE.CENTER]: {
    label: 'Maximize file view',
    title: 'Give the file view the whole window',
    restoreTitle: 'Restore the files tree and the chat',
  },
  [MAXIMIZED_PANE.BROWSER]: {
    label: 'Maximize browser',
    title: 'Give the browser the whole window',
    restoreTitle: 'Restore the chat and files (Escape)',
  },
};

// THE maximize toggle of a pane — the chat's header and the centre's tab strip
// both render this (everything the centre shows is a tab under that strip). The same control restores: whoever hid two panes must not have to
// guess where the way back is.
export default function MaximizePaneButton({ pane }) {
  const maximized = useMaximizedPane() === pane;
  const words = WORDS[pane];
  const icon = maximized ? 'restore' : 'maximize';
  const title = maximized ? words.restoreTitle : words.title;
  const label = maximized ? 'Restore panes' : words.label;
  const toggle = () => { toggleMaximizedPane(pane); };
  return (
    <button
      type="button"
      className="pane-maximize-btn"
      aria-pressed={maximized}
      onClick={toggle}
      data-tooltip={title}
      aria-label={label}
    >
      <Icon name={icon} />
    </button>
  );
}
