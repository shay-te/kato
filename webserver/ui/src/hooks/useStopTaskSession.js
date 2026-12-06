import { useCallback } from 'react';
import { postSession } from '../api.js';
import { gitActionKey } from '../stores/gitActionStore.js';
import { pauseQueuedMessages } from '../utils/queuedMessagesStore.js';
import { useBusyAction } from './useBusyAction.js';

export function useStopTaskSession(taskId, onStopped) {
  const scope = gitActionKey(taskId, 'stop-session');
  const [stopping, run] = useBusyAction(async (target) => {
    pauseQueuedMessages(target);
    return postSession(target, 'stop');
  }, { enabled: Boolean(scope), scope, onDone: onStopped });
  const stop = useCallback(() => {
    return run(taskId);
  }, [run, taskId]);
  return [stopping, stop];
}
