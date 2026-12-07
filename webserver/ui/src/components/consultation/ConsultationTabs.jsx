import { cx } from '../../utils/cx.js';
import { deriveAgentStatus } from '../../utils/agentStatus.js';
import AgentBackendTabStatus from '../AgentBackendTabStatus.jsx';
import Icon from '../Icon.jsx';

export default function ConsultationTabs({ configured, active, running, setupReason, onSetup, onSelect }) {
  const status = running ? deriveAgentStatus({ live: true, working: true }, null, false, 'Consultant') : null;
  const tabName = status ? `Consultant ${status.label}` : 'Consultant';
  const tab = configured && (
    <div className={cx('agent-backend-tab', active && 'is-active')}>
      <button type="button" role="tab" className="agent-backend-tab-button" aria-label={tabName}
        aria-selected={active} onClick={onSelect}>
        <Icon name="chat-line" className="consultation-tab-icon" /> Consultant
        <AgentBackendTabStatus status={status} />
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
