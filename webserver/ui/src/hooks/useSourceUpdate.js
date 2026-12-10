import { useSyncExternalStore } from 'react';
import { stopTaskSourceUpdate, updateTaskSource } from '../api.js';
import { gitActionKey, gitActionStore } from '../stores/gitActionStore.js';
import { toast } from '../stores/toastStore.js';
import { useBusyAction } from './useBusyAction.js';

export function useSourceUpdate(taskId, { repositoryId, onDone } = {}) {
  const updateKey = gitActionKey(taskId, 'update-source');
  const requestedKey = gitActionKey(taskId, 'stop-source-update-requested');
  const requested = useSyncExternalStore(
    gitActionStore.subscribe,
    () => gitActionStore.isBusy(requestedKey),
    () => false,
  );
  const [callingStop, stop] = useBusyAction(() => stopTaskSourceUpdate(taskId), {
    scope: gitActionKey(taskId, 'stop-source-update'),
    onDone: (result) => {
      if (!gitActionStore.isBusy(updateKey)) { return; }
      if (result.ok) {
        gitActionStore.setBusy(requestedKey, true);
      } else {
        toast.errorFromResult(result, { title: 'Could not stop source update' });
      }
    },
  });
  const [updating, run] = useBusyAction(async () => {
    try {
      return await updateTaskSource(taskId, repositoryId);
    } finally {
      gitActionStore.setBusy(requestedKey, false);
    }
  }, { scope: updateKey, onDone, enabled: !callingStop });
  const stopping = callingStop || requested;
  const stopLabel = stopping ? 'Stopping source update…' : 'Stop source update';
  const stopHelp = stopping
    ? 'Stop requested. Waiting for the current repository operation to finish.'
    : 'Stop source update after the current repository operation. Completed changes stay in place.';
  return { updating: updating || callingStop, stopping, stopLabel, stopHelp, stop, run };
}
