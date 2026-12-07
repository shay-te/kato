import { useState } from 'react';
import { MAX_CHAT_NAME_LENGTH } from '../../constants/sessionFields.js';
import Icon from '../Icon.jsx';

export default function ConsultationTitle({ name, busy, running, onRename }) {
  const [draft, setDraft] = useState(null);
  const title = name || 'Consultant';
  const renameReason = running
    ? 'Wait for the review or reply to finish before renaming the consultation.'
    : busy ? 'Wait for the current action to finish.' : 'Rename consultation';

  async function submit(event) {
    event.preventDefault();
    const result = await onRename(draft);
    if (result?.ok) { setDraft(null); }
  }

  function cancel() { setDraft(null); }

  const content = draft === null ? (
    <>
      <span className="agent-chat-bar-title" title={title}>{title}</span>
      <button className="pane-maximize-btn" type="button" aria-label="Rename consultation"
        title={renameReason} disabled={busy || running} onClick={() => setDraft(name || '')}>
        <Icon name="edit" />
      </button>
    </>
  ) : (
    <form className="consultation-name-form" onSubmit={submit}>
      <input className="settings-drawer-input" aria-label="Consultation name" value={draft}
        maxLength={MAX_CHAT_NAME_LENGTH} placeholder="Consultant" autoFocus
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={(event) => { if (event.key === 'Escape') { event.preventDefault(); cancel(); } }} />
      <button className="pane-maximize-btn" type="submit" disabled={busy || running} aria-label="Save consultation name"
        title={busy || running ? renameReason : 'Save consultation name'}><Icon name="check" /></button>
      <button className="pane-maximize-btn" type="button" aria-label="Cancel rename" title="Cancel rename" onClick={cancel}>
        <Icon name="xmark" />
      </button>
    </form>
  );
  return <div className="agent-chat-bar">{content}</div>;
}
