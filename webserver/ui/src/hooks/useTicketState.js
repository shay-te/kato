import { changeTicketState, fetchTicketStateChoices } from '../api.js';
import { gitActionKey } from '../stores/gitActionStore.js';
import { toast } from '../stores/toastStore.js';
import { ticketStateOf } from '../utils/ticketStateFilter.js';
import { useBusyAction } from './useBusyAction.js';
import { usePickerData } from './usePickerData.js';

// Keys are the tracker's move targets. Display names are configurable per workflow.
const STAGES = new Map([
  ['open', { icon: 'status-backlog', description: 'This task is queued for work.' }],
  ['in progress', { icon: 'status-in-progress', description: 'Work is underway.' }],
  ['in review', { icon: 'status-in-review', description: 'The work is ready for review or verification.' }],
  ['done', { icon: 'status-done', description: 'The task is marked complete.' }],
]);

// The tracker's other states have no step of the workflow, so their look comes
// from the name: one that says it waits ("Waiting Deploy", "Pending release",
// "On hold") gets a clock. Any other keeps no icon — a guess would mislead.
const WAITING = { icon: 'status-waiting', description: 'The task is waiting, for example for a deploy.' };
const WAITING_NAME = /\b(a?wait(s|ing)?|pending|on hold|scheduled)\b/i;

function stageOf(state, target) {
  return STAGES.get(target) || (WAITING_NAME.test(state) ? WAITING : undefined);
}

const STATUS_HELP = 'Changing status updates any linked ticket immediately and keeps the task in Kato. '
  + 'It never pushes or merges code. '
  + 'Use the green Done button to push changes and open a pull request.';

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
  const options = choices.map((state) => {
    return { value: state, label: state, ...stageOf(state, data.targets?.[state]) };
  });
  const selected = options.find((option) => option.value === current);
  if (!selected) {
    options.unshift({
      value: current, label: current || 'Status', disabled: true,
      description: current ? 'This is the current status. It is outside the configured workflow.' : 'Choose a status below.',
      icon: stageOf(current)?.icon,
    });
  }
  const meaning = selected?.description;
  return {
    current, options, change, busy, disabled: !!reason,
    tooltip: reason || (meaning ? `${meaning} ${STATUS_HELP}` : STATUS_HELP),
  };
}
