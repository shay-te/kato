import { changeTicketState, fetchTicketStateChoices } from '../api.js';
import { gitActionKey } from '../stores/gitActionStore.js';
import { toast } from '../stores/toastStore.js';
import { ticketStateOf } from '../utils/ticketStateFilter.js';
import { useBusyAction } from './useBusyAction.js';
import { usePickerData } from './usePickerData.js';

function blockedReason(taskId, busy, loading, error, reason, choices) {
  if (!taskId) { return 'Select a task to change its status.'; }
  if (busy) { return 'Kato is updating the task status.'; }
  if (loading) { return 'Kato is loading the available task statuses.'; }
  if (error) { return `Cannot load task statuses. ${error} Reopen the task to try again.`; }
  if (reason) { return `Cannot change task status. ${reason}`; }
  if (!choices.length) { return 'Kato found no available statuses for this task.'; }
  return '';
}

export function useTicketState(session, onChanged) {
  const taskId = session?.task_id;
  const current = ticketStateOf(session);
  const { data, loading, error } = usePickerData(
    () => taskId ? fetchTicketStateChoices(taskId) : null, [taskId],
  );
  const choices = Array.isArray(data?.choices) ? data.choices : [];
  const [busy, change] = useBusyAction(async (state) => {
    if (state === current || !choices.includes(state)) { return; }
    const result = await changeTicketState(taskId, state);
    if (!result.ok || result.body?.ticket_state !== state) {
      toast.errorFromResult(result, {
        title: `Could not change status for ${taskId}`, fallback: 'Kato could not confirm the new status.',
      });
      return;
    }
    toast.show({ kind: 'success', taskId, message: `Task status changed to ${state}.` });
    await onChanged?.();
  }, { scope: gitActionKey(taskId, 'ticket-state') });
  const reason = blockedReason(taskId, busy, loading, error, data?.reason, choices);
  return {
    current, choices, change, busy, disabled: !!reason,
    tooltip: reason || 'Change the task status. This keeps the task in Kato and does not publish any code.',
    showCurrent: !choices.includes(current),
  };
}
