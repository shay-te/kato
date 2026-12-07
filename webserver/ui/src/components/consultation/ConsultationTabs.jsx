import { cx } from '../../utils/cx.js';
import Icon from '../Icon.jsx';

export default function ConsultationTabs({ configured, active, running, setupReason, onSetup, onSelect }) {
  const tab = configured && (
    <div className={cx('agent-backend-tab', active && 'is-active')}>
      <button type="button" role="tab" className="agent-backend-tab-button" aria-selected={active} onClick={onSelect}>
        <Icon name="chat-line" /> Consultant
        <span className="consultation-tab-status">{running ? 'Working' : ''}</span>
      </button>
    </div>
  );
  const tooltip = setupReason || 'Set up Multi Chat Consultant';
  return (
    <>
      {tab}
      <button type="button" className="pane-maximize-btn consultation-add"
        aria-label="Set up Multi Chat Consultant" title={tooltip} disabled={!!setupReason} onClick={onSetup}>
        <Icon name="plus" />
      </button>
    </>
  );
}
