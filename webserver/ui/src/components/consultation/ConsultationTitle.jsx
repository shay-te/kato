import { useState } from 'react';
import { MAX_CHAT_NAME_LENGTH } from '../../constants/sessionFields.js';
import Icon from '../Icon.jsx';

export default function ConsultationTitle({ name, busy, running, onRename, onEditModels }) {
  const [draft, setDraft] = useState(null);
  const title = name || 'Consultant';
  const renameReason = running
    ? 'Wait for the review or reply to finish before renaming the consultation.'
    : busy ? 'Wait for the current action to finish.' : 'Rename consultation';
  const modelsReason = running
    ? 'Stop the consultation or wait for it to finish before changing models.'
    : busy ? 'Wait for the current action to finish.' : 'Change models — add, remove or switch the agents consulted';

  async function submit(event) {
    event.preventDefault();
    const result = await onRename(draft);
    if (result?.ok) { setDraft(null); }
  }

  function cancel() { setDraft(null); }

  const content = draft === null ? (
    <>
      <span className="agent-chat-bar-title" data-tooltip={title}>{title}</span>
      <button className="pane-maximize-btn" type="button" aria-label="Rename consultation"
        data-tooltip={renameReason} disabled={busy || running} onClick={() => setDraft(name || '')}>
        <Icon name="edit" />
      </button>
      <button className="pane-maximize-btn" type="button" aria-label="Change models"
        data-tooltip={modelsReason} disabled={busy || running || !onEditModels} onClick={onEditModels}>
        <Icon name="gear" />
      </button>
    </>
  ) : (
    <form className="consultation-name-form" onSubmit={submit}>
      <input className="settings-drawer-input" aria-label="Consultation name" value={draft}
        maxLength={MAX_CHAT_NAME_LENGTH} placeholder="Consultant" autoFocus
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={(event) => { if (event.key === 'Escape') { event.preventDefault(); cancel(); } }} />
      <button className="pane-maximize-btn" type="submit" disabled={busy || running} aria-label="Save consultation name"
        data-tooltip={busy || running ? renameReason : 'Save consultation name'}><Icon name="check" /></button>
      <button className="pane-maximize-btn" type="button" aria-label="Cancel rename" data-tooltip="Cancel rename" onClick={cancel}>
        <Icon name="xmark" />
      </button>
    </form>
  );
  return <div className="agent-chat-bar">{content}</div>;
}
