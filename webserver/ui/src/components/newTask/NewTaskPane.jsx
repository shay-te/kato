import { clipboardFiles } from '../../utils/imageAttachment.js';
import { DependencyPicker } from '../TaskDependencies.jsx';
import { useEffect, useRef, useState } from 'react';
import { cx } from '../../utils/cx.js';
import { createLocalTask } from '../../api.js';
import { useAgentChoices } from '../../hooks/useAgentChoices.js';
import { useBusyAction } from '../../hooks/useBusyAction.js';
import { useFileSelection } from '../../hooks/useFileSelection.js';
import { toast, toastResult } from '../../stores/toastStore.js';
import Icon, { BusyIcon } from '../Icon.jsx';
import MarkdownContent from '../MarkdownContent.jsx';
import NewTaskAgentPickers from './NewTaskAgentPickers.jsx';
import { agentLabel } from '../../utils/quickStart.js';
import NewTaskAttachments, { attachFiles } from './NewTaskAttachments.jsx';
import NewTaskRepositories from './NewTaskRepositories.jsx';
import NewTaskStartMode from './NewTaskStartMode.jsx';
import { rememberRepositorySelection } from './repositorySetStore.js';
import { discardNewTaskDraft, updateNewTaskDraft, useNewTaskDraft } from './newTaskDraftStore.js';
import { draftPayload, START_MODE,
  draftProblems, effectiveEffort, effectiveModel } from './newTaskHelpers.js';
import {
  clearNewTaskAttachmentDraft,
  readNewTaskAttachmentDraft,
  writeNewTaskAttachmentDraft,
} from '../../utils/newTaskAttachmentDraft.js';

// "New task": a task written here, in kato — no tracker. The description
// takes the whole height (it can be a full spec); the settings sit in a narrow
// column beside it. Everything typed is kept as a draft in this browser.
// ``onHide`` only returns the centre to the file view; the draft stays in its
// tab. Discarding it is the tab's close, which asks first.
// ``chatAgent``: the agent a new task starts on when it is not the default
// (quick start's pick — Codex, Grok, OpenCode). The model and effort lists are
// the default agent's, so they are not offered then: the task runs on its own
// agent's default, and its chat's picker changes it.
export default function NewTaskPane({ sessions = [], onCreated, onHide, onOpenSettings = null, chatAgent = '',
  canCreateTickets = false, trackerName = '',
}) {
  const draft = useNewTaskDraft();
  const [previewing, setPreviewing] = useState(false);
  const choices = useAgentChoices();
  const { models } = choices;
  const levels = choices.effort.levels;
  const model = effectiveModel(draft.model, models);
  const effort = effectiveEffort(draft.effort, choices.effort);
  const problems = draftProblems(draft);
  const namedByTracker = canCreateTickets && draft.onTracker;
  const ticketSystem = trackerName || 'The tracker';
  if (chatAgent && draft.startMode === START_MODE.AUTOPILOT) {
    problems.push('Autopilot needs the default agent — pick another way to start');
  }

  // Attached files live in their own IndexedDB draft (newTaskAttachmentDraft)
  // rather than the localStorage one above: this pane unmounts on every tab
  // switch, so without it the files would vanish while the rest of the draft
  // survives even a reload. ``settledRef`` plays the same role as the
  // composer's own ``imagesSettledRef`` — it blocks a still-in-flight hydrate
  // from clobbering a file the operator already picked before it resolved.
  const [files, setFiles] = useState([]);
  const attachmentsSettledRef = useRef(false);
  useEffect(() => {
    let cancelled = false;
    readNewTaskAttachmentDraft().then((stored) => {
      if (cancelled || attachmentsSettledRef.current) { return; }
      if (stored.length > 0) { setFiles(stored); }
      attachmentsSettledRef.current = true;
    });
    return () => { cancelled = true; };
  }, []);
  function handleFilesChange(next) {
    attachmentsSettledRef.current = true;
    setFiles(next);
  }
  useEffect(() => {
    if (attachmentsSettledRef.current) { writeNewTaskAttachmentDraft(files); }
  }, [files]);

  const [creating, create] = useBusyAction(async () => {
    const picked = chatAgent ? { model: '', effort: '' } : { model, effort };
    const result = await createLocalTask(draftPayload(draft, picked, { canCreateTickets }), files);
    if (!result.ok) {
      toast.errorFromResult(result, { title: 'The task was not created' });
      return;
    }
    const taskId = result.body.task_id;
    toastResult({
      kind: 'success',
      title: `${taskId} created`,
      message: draft.dependsOn?.length
        ? 'Waiting for the selected tasks to be done and merged.'
        : 'Cloning its repositories — the chat starts when they are ready.',
      taskId,
    });
    const problems = result.body.problems || [];
    if (problems.length) {
      toast.show({ kind: 'error', title: `${taskId}: the ticket needs a look`, message: problems.join('\n'), durationMs: 0 });
    }
    rememberRepositorySelection(draft.repositories);
    discardNewTaskDraft();
    clearNewTaskAttachmentDraft();
    setFiles([]);
    onCreated(taskId);
  }, { enabled: problems.length === 0 });

  // The description IS the task's prompt, so a screenshot or a document
  // pasted or dropped there has to land as an attachment — it used to do
  // nothing (paste) or make the browser open the file over the draft (drop).
  // Dropping anywhere on the pane counts; a drop the Attachments section
  // already took (it calls preventDefault) is not added twice.
  function addFiles(picked) {
    const added = attachFiles(files, picked, handleFilesChange);
    if (added > 0) {
      toast.show({
        kind: 'success',
        title: added === 1 ? 'Attached 1 file' : `Attached ${added} files`,
        message: 'Listed under Attachments — the agent reads them from the start.',
        durationMs: 4000,
      });
    }
  }
  const { dropProps } = useFileSelection(addFiles);
  function handleDescriptionPaste(event) {
    const picked = clipboardFiles(event.clipboardData);
    if (picked.length === 0) { return; }  // plain text pastes as usual
    event.preventDefault();
    addFiles(picked);
  }

  const editor = previewing ? (
    <div className="new-task-preview"><MarkdownContent>{draft.description || '_Nothing written yet._'}</MarkdownContent></div>
  ) : (
    <textarea
      className="new-task-description"
      aria-label="Description"
      placeholder="What should be done? Paste the spec, acceptance criteria, links… (markdown)"
      value={draft.description}
      onChange={(event) => updateNewTaskDraft({ description: event.target.value })}
      onPaste={handleDescriptionPaste}
    />
  );
  const createIcon = creating ? <BusyIcon /> : <Icon name="play" />;
  const blockedHint = problems.length ? <p className="new-task-problems">{problems.join(' · ')}</p> : null;
  return (
    <section
      id="new-task-pane"
      aria-label="New task"
      {...dropProps}
    >
      <header className="new-task-header">
        <Icon name="edit" />
        <h3 className="new-task-heading">New task</h3>
        <button
          type="button"
          className="new-task-close"
          aria-label="Hide the new task"
          data-tooltip="Back to the file view — the draft stays in its tab"
          onClick={onHide}
        >
          <Icon name="xmark" />
        </button>
      </header>
      <div className="new-task-body">
        <div className="new-task-main">
          <input
            className="new-task-title"
            aria-label="Title"
            placeholder="Title"
            value={draft.title}
            onChange={(event) => updateNewTaskDraft({ title: event.target.value })}
          />
          <div className="new-task-editor-tabs" role="tablist">
            <button type="button" role="tab" aria-selected={!previewing}
              className={cx('new-task-editor-tab', !previewing && 'active')}
              onClick={() => setPreviewing(false)}>Write</button>
            <button type="button" role="tab" aria-selected={previewing}
              className={cx('new-task-editor-tab', previewing && 'active')}
              onClick={() => setPreviewing(true)}>Preview</button>
          </div>
          {editor}
        </div>
        <aside className="new-task-side">
          <NewTaskRepositories
            selected={draft.repositories}
            onChange={(repositories) => updateNewTaskDraft({ repositories })}
            onOpenSettings={onOpenSettings}
          />
          <label
            className="new-task-section new-task-ticket"
            data-tooltip={canCreateTickets
              ? 'Creates the ticket with a kato:repo: tag for each repository, In Progress and assigned to kato'
              : 'Needs YouTrack or Jira, connected in Settings → Task provider'}
          >
            <input
              type="checkbox"
              checked={canCreateTickets && draft.onTracker}
              disabled={!canCreateTickets}
              onChange={(event) => updateNewTaskDraft({ onTracker: event.target.checked })}
            />
            <span>Create task on {(canCreateTickets && trackerName) || 'YouTrack / Jira'}</span>
          </label>
          <DependencyPicker sessions={sessions} selected={draft.dependsOn || []}
            onChange={(dependsOn) => updateNewTaskDraft({ dependsOn })} />
          <NewTaskAttachments files={files} onChange={handleFilesChange} />
          <label
            className="new-task-section new-task-field"
            data-tooltip={namedByTracker
              ? `${ticketSystem} creates the task and its code, and the branch is named after it`
              : undefined}
          >
            <span className="new-task-field-label">Branch name</span>
            <input
              disabled={namedByTracker}
              placeholder={namedByTracker
                ? `${ticketSystem} creates the code — it names the branch`
                : 'Empty: the task id, like LOCAL-1'}
              spellCheck={false}
              autoCapitalize="off"
              autoCorrect="off"
              value={namedByTracker ? '' : draft.branch}
              onChange={(event) => updateNewTaskDraft({ branch: event.target.value })}
            />
          </label>
          <NewTaskStartMode
            value={draft.startMode}
            chatAgent={chatAgent}
            onChange={(startMode) => updateNewTaskDraft({ startMode })}
          />
          {chatAgent ? (
            <p className="new-task-agent-note">
              Runs on <strong>{agentLabel(chatAgent)}</strong>, with its own default model — change the
              model in the task’s chat. (Settings → General → Agent for new tasks.)
            </p>
          ) : (
            <NewTaskAgentPickers
              models={models}
              levels={levels}
              model={model}
              effort={effort}
              onChange={updateNewTaskDraft}
            />
          )}
          {blockedHint}
          <button
            type="button"
            className="new-task-create"
            disabled={creating || problems.length > 0}
            onClick={create}
          >
            {createIcon}
            Create
          </button>
        </aside>
      </div>
    </section>
  );
}
