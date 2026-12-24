import { cx } from '../../utils/cx.js';
import { deriveAgentStatus } from '../../utils/agentStatus.js';
import AgentBackendTabStatus from '../AgentBackendTabStatus.jsx';
import Icon from '../Icon.jsx';

export default function ConsultationTabs({ configured, active, running, name = 'Consultant', setupReason, onSetup, onSelect }) {
  const status = running ? deriveAgentStatus({ live: true, working: true }, null, false, 'Consultant') : null;
  const tabName = status ? `${name} ${status.label}` : name;
  const tab = configured && (
    <div className={cx('agent-backend-tab', active && 'is-active')}>
      <button type="button" role="tab" className="agent-backend-tab-button" aria-label={tabName}
        aria-selected={active} onClick={onSelect}>
        <Icon name="chat-line" className="consultation-tab-icon" />
        <span className="consultation-tab-name" data-tooltip={name}>{name}</span>
        <AgentBackendTabStatus status={status} />
      </button>
    </div>
  );
  const action = configured ? 'Change the Consultant\'s models' : 'Set up Multi Chat Consultant';
  const tooltip = setupReason || action;
  return (
    <>
      {tab}
      <button type="button" className="pane-maximize-btn consultation-add"
        aria-label={action} data-tooltip={tooltip} disabled={!!setupReason} onClick={onSetup}>
        <Icon name="plus" />
      </button>
    </>
  );
}
