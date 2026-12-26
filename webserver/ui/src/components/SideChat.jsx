import { useEffect } from 'react';
import EventLog from './EventLog.jsx';
import MessageForm from './MessageForm.jsx';
import WorkingIndicator from './WorkingIndicator.jsx';
import { useAgentMode } from '../hooks/useAgentMode.js';
import { useContextUsage } from '../hooks/useContextUsage.js';
import { useModelAndEffort } from '../hooks/useModelAndEffort.js';
import { useSessionStream } from '../hooks/useSessionStream.js';
import { useStopTaskSession } from '../hooks/useStopTaskSession.js';
import { permissionStore } from '../stores/permissionStore.js';
import { deliverChatMessage } from '../utils/deliverChatMessage.js';

const BACKEND = 'claude';
const AGENT_NAME = 'Claude';

// Another chat on the task, running beside its own: its own session and
// history, in the task's folder. Approval asks are drawn where every ask is
// (GlobalPermissionContainer), named after this chat.
export default function SideChat({ chatId, onOpenFile }) {
  const stream = useSessionStream(chatId);
  const modelAndEffort = useModelAndEffort(chatId, BACKEND);
  const agentMode = useAgentMode(chatId, stream);
  const contextUsage = useContextUsage(chatId, stream.turnInFlight);
  const [stopping, stop] = useStopTaskSession(chatId);

  useEffect(() => {
    if (stream.pendingPermission) { permissionStore.push(chatId, stream.pendingPermission, ''); }
  }, [chatId, stream.pendingPermission]);
  useEffect(
    () => permissionStore.registerAuditSink(chatId, stream.appendLocalEvent),
    [chatId, stream.appendLocalEvent],
  );

  function send(text, images = [], { fromKato = false } = {}) {
    return deliverChatMessage({
      stream, chatId, text, images, backend: BACKEND, agentName: AGENT_NAME, fromKato,
    });
  }

  const working = (
    <WorkingIndicator
      active={stream.turnInFlight}
      waitingForApproval={!!stream.pendingPermission}
      lastEventAt={stream.lastEventAt}
      onContinue={() => send('continue', [], { fromKato: true })}
    />
  );

  return (
    <div className="side-chat">
      <EventLog
        taskId={chatId}
        agentName={AGENT_NAME}
        entries={stream.events}
        backgroundJobs={stream.backgroundJobs}
        turnInFlight={stream.turnInFlight}
        onOpenFile={onOpenFile}
        footer={working}
      />
      <MessageForm
        taskId={chatId}
        agentBackend={BACKEND}
        turnInFlight={stream.turnInFlight}
        backgroundJobs={stream.backgroundJobs}
        onSubmit={send}
        {...modelAndEffort}
        agentMode={agentMode.mode}
        onAgentModeChange={agentMode.change}
        agentModeHeldBy={agentMode.heldByTag}
        contextUsage={contextUsage}
        onStop={stop}
        stopping={stopping}
      />
    </div>
  );
}
