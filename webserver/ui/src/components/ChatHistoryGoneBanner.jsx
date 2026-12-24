import { startTaskChat } from '../api.js';
import { useBusyAction } from '../hooks/useBusyAction.js';
import { toast } from '../stores/toastStore.js';
import Icon, { BusyIcon } from './Icon.jsx';

// Above the message box when the message could not be sent because the chat's
// history was deleted (Claude Code removes chats unused for about 30 days).
// Trying again never helps, so it offers the one thing that does. The operator
// presses it: kato never starts a new chat by itself.
export default function ChatHistoryGoneBanner({ taskId, agentBackend = '', onPending, onStarted }) {
  const [starting, start] = useBusyAction(() => {
    onPending(true);
    return startTaskChat(taskId, '', agentBackend);
  }, {
    onDone: (result) => {
      if (result?.ok) { onStarted(result.body); return; }
      onPending(false);
      toast.errorFromResult(result, { title: 'New chat not started', fallback: 'could not reach kato' });
    },
  });
  return (
    <div className="safeguard-flag-banner" role="alert">
      <Icon name="warning" />
      <div className="safeguard-flag-body">
        <p className="safeguard-flag-headline">This chat’s history was deleted</p>
        <p className="safeguard-flag-explain">
          Claude Code removes chats that were not used for about 30 days. Your files and branch
          are safe. Start a new chat, then send your message again.
        </p>
      </div>
      <button type="button" className="safeguard-flag-retry" onClick={start} disabled={starting}>
        <BusyIcon busy={starting} idle="plus" />
        <span>Start new chat</span>
      </button>
    </div>
  );
}
