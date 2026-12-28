import { addTaskRepositories } from '../api.js';
import { toast } from '../stores/toastStore.js';
import { REPOSITORY_TAG_PREFIX } from '../utils/katoTags.js';
import { addRepositoryReport } from './repositoryReport.js';
import RepositoryPickerModal from './RepositoryPickerModal.jsx';

// "+ Add repository" picker for the Files tab: the shared repository picker
// (every repo in kato's inventory, the ones already on the task left out; tick
// as many as you want), and on confirm the platform-side tag writes + workspace
// clones in one call — the clones run together.
export default function AddRepositoryModal({
  taskId,
  alreadyAttachedIds = new Set(),
  onClose,
  onAdded,
}) {
  async function onConfirm(repos) {
    const result = await addTaskRepositories(taskId, repos.map((repo) => repo.id));
    if (!result.ok) {
      toast.errorFromResult(result, {
        title: 'Could not add repository',
        fallback: 'add failed',
        durationMs: 12000,
      });
      return;
    }
    const body = result.body || {};
    const report = addRepositoryReport(body);
    toast.show({
      kind: report.needsAttention || report.nothingNew ? 'warning' : 'success',
      title: 'Add repository',
      message: report.lines.join('\n'),
      // An action that did not fully complete never expires (durationMs 0): a
      // timer would take the report away before it is read.
      durationMs: report.needsAttention ? 0 : 8000,
    });
    if (typeof onAdded === 'function') { onAdded(body); }
    onClose();
  }

  return (
    <RepositoryPickerModal
      ariaLabel="Add repository to task"
      title={<>Add repository to {taskId}</>}
      onClose={onClose}
      helpText={(
        <>
          Pick one or more repositories from kato's inventory — your picks stay
          selected while you search. Kato will tag the task
          with <code>{REPOSITORY_TAG_PREFIX}&lt;id&gt;</code> (in kato, and on the
          ticket when the issue tracker allows it) and clone them into this task's
          workspace. Repositories already attached to the task are filtered out.
        </>
      )}
      alreadyAttachedIds={alreadyAttachedIds}
      allAttachedText="Every repository in the inventory is already attached to this task."
      confirmLabel="Add to task"
      busyLabel="Adding…"
      onPick={onConfirm}
    />
  );
}
