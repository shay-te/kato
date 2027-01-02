import { useState } from 'react';
import {
  finishTask,
  mergeDefaultBranch,
  postChatMessage,
  triggerScan,
} from '../api.js';
import { AGENT_SESSION_ID } from '../constants/sessionFields.js';
import FastPromptButtons from './FastPromptButtons.jsx';
import ReviewLoopButton from './reviewLoop/ReviewLoopButton.jsx';
import PlanQueueButton from './planQueue/PlanQueueButton.jsx';
import { taskDefinitionView } from './taskDefinition/taskDefinitionView.js';
import ReviewLoopChip from './reviewLoop/ReviewLoopChip.jsx';
import HandOverButton from './HandOverButton.jsx';
import TicketStateSelect from './TicketStateSelect.jsx';
import HeaderSeparator from './HeaderSeparator.jsx';
import PullRequestList from './PullRequestList.jsx';
import RenameBranchButton from './RenameBranchButton.jsx';
import TaskContainersChip from './TaskContainersChip.jsx';
import { useBusyAction } from '../hooks/useBusyAction.js';
import { gitActionKey } from '../stores/gitActionStore.js';
import { usePushApproval } from '../hooks/usePushApproval.js';
import { useTaskPublish } from '../hooks/useTaskPublish.js';
import { useSourceUpdate } from '../hooks/useSourceUpdate.js';
import { cx } from '../utils/cx.js';
import { gitActionTooltip, recordGitActionNow } from '../utils/lastGitAction.js';
import { deriveTabStatus, tabStatusTitle } from '../utils/tabStatus.js';
import { deriveAgentStatus } from '../utils/agentStatus.js';
import { SESSION_LIFECYCLE } from '../hooks/useSessionStream.js';
import { toast, toastResult } from '../stores/toastStore.js';
import { backendLabel } from './AgentBackendChip.jsx';
import { useActiveBackend } from '../stores/activeBackendStore.js';
import { useStopTaskSession } from '../hooks/useStopTaskSession.js';
import Icon, { BusyIcon } from './Icon.jsx';
import TabTooltip from './TabTooltip.jsx';
import { useHoverCard } from '../hooks/useHoverCard.js';
import { buildTaskTooltipModel } from '../utils/taskTooltipModel.js';
import { taskBranchOfItsOwn } from '../utils/taskBranch.js';
import {
  formatFinishResult,
  formatMergeResult,
  formatMergeConflicts,
  formatPullResult,
  formatUpdateSourceResult,
  mergeButtonLabel,
  mergeButtonTitle,
  mergeConflictInstruction,
} from './sessionHeaderFormatters.js';

export default function SessionHeader({
  session,
  needsAttention = false,
  onStopped,
  onResume,
  onChatChanged = null,
  onChatSwitchPending = null,
  streamLifecycle,
  turnInFlight = false,
  awaitingBackground = false,
  backgroundIsWorkflow = false,
  searchSlot = null,
  onSendPrompt = null,
  onWorkspaceMutated = null,
  onTicketStateChanged,
  browserOpen,
  onToggleBrowser,
  onNewChatTab,
  // The tab's own delete (App's ``doForgetTask``), for Hand over's "also
  // delete it from my tasks". Not given: that option is not offered.
  onRemoveTask = null,
}) {
  const [resuming, setResuming] = useState(false);
  const pushApproval = usePushApproval(session);
  const taskPublish = useTaskPublish(session?.task_id || '');

  // Manual scan trigger — fires the autonomous scan job NOW so the
  // operator doesn't have to wait for the 3-minute auto-tick.
  // Refreshes review comments + task status for THIS task (and
  // every other live task as a side effect — the underlying job
  // iterates all assigned + review tasks). Keeps the operator in
  // control of when provider APIs (Bitbucket / GitHub / GitLab)
  // get hit, instead of the old 30s firehose.
  const [syncing, onSyncNow] = useBusyAction(async () => {
    const result = await triggerScan();
    if (result.ok) {
      toast.show({
        kind: 'success',
        title: 'Scan triggered',
        message: 'Kato is checking for new tasks, status changes, and review comments.',
      });
    } else {
      toast.errorFromResult(result, {
        title: 'Scan failed', fallback: 'unknown error', durationMs: 5000,
      });
    }
  });

  // Stop the live subprocess, then hand the result up to the parent.
  const [stopping, onStop] = useStopTaskSession(session?.task_id, onStopped);

  // Fetch + merge the repo's default branch into the task branch
  // (the agent's clone can't run git itself). On conflict the
  // markers are left in the tree and we tell the chat agent —
  // listing the exact files — to resolve them.
  // ``scope``: a merge across a multi-repo task runs for many seconds, and
  // this header unmounts on a tab switch. Without it the operator came back
  // to an idle-looking button while the merge was still running — and the
  // obvious next move is to click it again.
  const [mergingDefault, onMergeDefault] = useBusyAction(
    () => mergeDefaultBranch(session.task_id),
    {
      scope: gitActionKey(session?.task_id, 'merge'),
      onDone: async (result) => {
        // Record that the operator ran a merge from here (shown in the merge
        // tooltip) — before the refresh so the re-render reads the new time.
        recordGitActionNow(session.task_id, 'merge');
        if (typeof taskPublish.refresh === 'function') {
          taskPublish.refresh();
        }
        const body = result.body || {};
        if (!result.ok && !body.has_conflicts && !body.merged) {
          toast.errorFromResult(result, {
            title: 'Merge failed', fallback: 'merge failed', durationMs: 12000,
          });
          return;
        }
        // The merge mutated the workspace clone on disk — a clean merge
        // brought origin/<default> in, a conflicted one left markers in
        // the tree. Bump the workspace version so the Changes tab / Files
        // tree / open editor refetch instead of showing pre-merge content.
        if (typeof onWorkspaceMutated === 'function') {
          onWorkspaceMutated(session.task_id);
        }
        const conflicted = Array.isArray(body.conflicted_repositories)
          ? body.conflicted_repositories : [];
        if (conflicted.length > 0) {
          const defaultBranch =
            conflicted[0]?.default_branch || 'the default branch';
          // Tell the agent to resolve — it can't run git, but it CAN
          // edit the conflicted files. kato's normal commit/push then
          // finalises the merge.
          const sent = await postChatMessage(
            session.task_id, mergeConflictInstruction(conflicted, `origin/${defaultBranch}`),
          );
          // The toast NAMES each conflicted repository (+ file count) so the
          // operator knows where to look; the per-file resolution went to
          // Claude above.
          // Sticky like every other unfinished outcome: conflict markers are
          // sitting in the working tree and the operator needs to know which
          // repos they are in.
          toastResult(formatMergeConflicts(conflicted, {
            chatDelivered: !!(sent && sent.ok),
            taskId: session.task_id,
          }));
          return;
        }
        // Clean / skipped / failed / nothing — one toast that NAMES every
        // repo merged from the default branch (formatMergeResult). The
        // conflict path above is handled separately (it messages Claude).
        // Via toastResult, so a run with ANY blocked or failed repo is red
        // and waits for a click. It used to be a 6s amber card, which is how
        // one refusing repo out of twenty-five went unnoticed for five
        // clicks of this button.
        toastResult(formatMergeResult(result, session.task_id));
      },
    },
  );

  const sourceUpdate = useSourceUpdate(session?.task_id, {
    onDone: (result) => {
      if (typeof taskPublish.refresh === 'function') {
        taskPublish.refresh();
      }
      // Keep the per-repository result visible until dismissed.
      toastResult(formatUpdateSourceResult(result), { defaultMs: 0 });
    },
  });

  // Scoped like the other long actions: Done pushes + opens the PR, which
  // takes as long as a push does, and the operator switches away while it
  // runs.
  const [finishing, onFinish] = useBusyAction(
    () => finishTask(session.task_id),
    {
      scope: gitActionKey(session?.task_id, 'finish'),
      onDone: (result) => {
        // Force a publish-state refresh so the Push/PR buttons reflect
        // the new state immediately (PR exists, nothing to push).
        if (typeof taskPublish.refresh === 'function') {
          taskPublish.refresh();
        }
        // Multi-line message is fine — the toast component renders <pre> and
        // wraps long lines.
        toastResult(formatFinishResult(result, session.task_id));
      },
    },
  );

  // The title's hover card: the task row's own, built by the same function.
  const titleHover = useHoverCard();

  if (!session) { return null; }
  const baseStatus = deriveTabStatus(session);
  const agentSessionId = session[AGENT_SESSION_ID] || '';
  // Session is "resumable" when the streaming subprocess isn't
  // running — the operator stopped it, it ended on its own, or the
  // tab loaded against a record with no live process. In those
  // states the Stop button morphs into Resume so the operator has
  // an explicit way to respawn (instead of typing "please continue"
  // into the chat as a workaround).
  const isResumable = !stopping && (
    streamLifecycle === SESSION_LIFECYCLE.CLOSED
    || streamLifecycle === SESSION_LIFECYCLE.IDLE
    || streamLifecycle === SESSION_LIFECYCLE.MISSING
  );

  async function onResumeClick() {
    if (resuming) { return; }
    if (typeof onResume !== 'function') { return; }
    setResuming(true);
    try {
      await onResume();
    } finally {
      setResuming(false);
    }
  }

  async function onPull() {
    if (taskPublish.pullBusy) { return; }
    const result = await taskPublish.pull();
    if (typeof taskPublish.refresh === 'function') {
      taskPublish.refresh();
    }
    // A pull advances the workspace clone on disk — bump
    // the workspace version so the Changes tab / Files tree / open
    // editor refetch the new content instead of staying stale.
    if (typeof onWorkspaceMutated === 'function') {
      onWorkspaceMutated(session.task_id);
    }
    // A plan's main task MERGES its remote branch when both sides moved; a
    // merge that conflicts left markers in the files, so the agent is told
    // which ones — as Merge master does.
    const conflicted = (result?.ok && result.body?.conflicted_repositories) || [];
    let chatDelivered = false;
    if (conflicted.length > 0) {
      const branch = conflicted[0]?.branch || taskPublish.branch
        || session.branch_name || session.task_id;
      const sent = await postChatMessage(
        session.task_id, mergeConflictInstruction(conflicted, `origin/${branch}`),
      );
      chatDelivered = !!(sent && sent.ok);
    }
    toastResult(formatPullResult(result, { chatDelivered }));
  }

  // One derivation drives BOTH the dot and the chip — the same value the tab
  // surfaces use — so the header and tab can never disagree (UNA-2492). The
  // header is always the active task, so the live stream feeds it directly.
  // ``awaitingBackground`` MUST be included: liveKind counts it as "working"
  // (a Monitor / run_in_background wait), and the tab badge already passes it
  // via agentStatusStore — omitting it here made the header read "idle" while
  // the tab read "working" during a background wait.
  // One name for every agent-facing string in this header — the status
  // pill, the resume/stop tooltips, the review and Done copy.
  // 'Agent' (capitalised) not 'the agent': it is used as a NAME in the
  // status pill ('Agent: working') as well as in prose.
  // The tab the operator is ON, not the polled record — the same
  // substitution that sent Codex-tab messages tagged "claude".
  const activeBackend = useActiveBackend(
    session?.task_id || '', session?.agent_backend || '',
  );
  const agentName = backendLabel(activeBackend) || 'Agent';
  // The OTHER agents' status is shown on their own tabs
  // (AgentBackendTabs), beside the name it describes. A second row of
  // chips up here restated the same facts one surface away from what
  // they referred to.

  const agent = deriveAgentStatus(
    session,
    { lifecycle: streamLifecycle, turnInFlight, awaitingBackground, backgroundIsWorkflow },
    needsAttention,
    agentName,
  );
  const stopLabel = stopping ? 'Stopping…' : 'Stop';
  const stopTooltip = stopping
    ? `Kato is stopping the ${agentName} subprocess.`
    : `Stop the live ${agentName} subprocess for this task. The chat history is preserved.`;
  const resumeLabel = resuming ? 'Resuming…' : 'Resume';
  const pushLabel = pushApproval.busy ? 'Pushing…' : 'Approve push';
  const approvePushButton = pushApproval.awaiting && (
    <button
      id="session-approve-push"
      type="button"
      className="session-action"
      data-tooltip="Approve push: kato will push the branch and open the pull request."
      onClick={pushApproval.approve}
      disabled={pushApproval.busy}
      aria-label={pushLabel}
    >
      <BusyIcon busy={pushApproval.busy} idle="check" />
    </button>
  );

  // ── Git action buttons: ONE operation at a time ─────────────────────────
  // Push / Pull / Merge share a single gate — enabled only when (1) kato has
  // reported this task's state (ready), (2) the repos are provisioned (a
  // clone exists), and (3) NO other git op is already running (so you can't,
  // e.g., pull while a merge is mid-flight). Deliberately NO per-button "is
  // there anything to do?" pre-check: the buttons stay clickable, repeat
  // clicks are fine (a no-op just toasts "already up to date"), and each
  // tooltip shows when you last ran it — no remote-state guessing.
  const anyGitOpBusy = taskPublish.pushBusy || taskPublish.pullBusy
    || taskPublish.prBusy || mergingDefault || sourceUpdate.updating;
  let gitBlockedReason = '';  // '' → ready to run a git op
  if (!taskPublish.publishStateReady && !taskPublish.publishStateError) {
    gitBlockedReason = "Loading this task's git status — one moment…";
  } else if (taskPublish.publishStateError) {
    gitBlockedReason = "Can't load this task's git status — the server isn't "
      + 'responding. Reopen the task to retry.';
  } else if (!taskPublish.hasWorkspace) {
    gitBlockedReason = 'No git workspace clone for this task — nothing to act on.';
  } else if (anyGitOpBusy) {
    gitBlockedReason = 'Another git action is already running — only one at a time.';
  }
  const gitDisabled = gitBlockedReason !== '';
  const pushTip = gitActionTooltip(session.task_id, 'push',
    'Send this task branch to its remote. If everything is already pushed, nothing changes.', gitBlockedReason);
  const pullTip = gitActionTooltip(session.task_id, 'pull',
    'Bring remote changes into the workspace clone. Kato tells you if the branch is already in sync.', gitBlockedReason);
  const mergeTip = gitActionTooltip(session.task_id, 'merge',
    mergeButtonTitle(taskPublish.mergeBranch, agentName), gitBlockedReason);
  const mergeAriaLabel = mergingDefault ? 'Merging…' : mergeButtonLabel(taskPublish.mergeBranch);
  // PR + Update-source also honour "one git op at a time" (gitDisabled), on
  // top of their own guards (PR: skip when every repo already has one).
  const prDisabled = gitDisabled || taskPublish.hasPullRequest;
  const prTitle = prTitleFor(taskPublish);
  // Per AGENTS.md "no logic inside JSX": every label / element /
  // condition that the return statement consumes is precomputed
  // here so the JSX below is pure rendering.
  const taskSummary = session.task_summary || '';
  // Session id chip lives only next to the ``Claude: <status>`` pill on
  // The agent session id is NOT shown here any more. It is a per-backend
  // fact, and one chip in the global task header could only ever name one
  // backend's session — on a task with both a Claude and a Codex chat it
  // showed a single id and silently implied it was whichever tab you were
  // looking at. It now sits in the chat bar beside the chats control, where
  // the backend it belongs to is unambiguous. See AgentBackendTabs.
  const pushButtonLabel = taskPublish.pushBusy ? 'Pushing…' : 'Push';
  const pullButtonLabel = taskPublish.pullBusy ? 'Pulling…' : 'Pull';
  const prButtonLabel = taskPublish.prBusy ? 'Opening PR…' : 'Pull request';
  // Update-source pushes the task branch then pulls each source repo — also a
  // git op, so it honours the same one-at-a-time gate.
  const updateSourceDisabled = sourceUpdate.updating ? sourceUpdate.stopping : gitDisabled;
  // ``gitBlockedReason`` FIRST — it is the same gate that actually disabled
  // the button, and it distinguishes "still loading" and "couldn't load" from
  // "there is genuinely no workspace".
  //
  // Reading ``hasWorkspace`` first said "No workspace for this task" whenever
  // the publish fetch had FAILED, because a failed fetch keeps the empty
  // default (``hasWorkspace: false``). So a server that was merely unreachable
  // was reported as a task with no clone on disk — the operator went looking
  // for a provisioning problem that did not exist. Every other button already
  // leads with this reason; this one was the outlier.
  const startUpdateSourceTitle = gitBlockedReason
    || 'Update source — push the task branch, then for each repo under REPOSITORY_ROOT_PATH: fetch, checkout the task branch, and pull. Lets you test the task on your live running system. Refuses if a source repo has uncommitted changes.';
  const updateSourceLabel = sourceUpdate.updating ? sourceUpdate.stopLabel : 'Update source';
  const updateSourceTitle = sourceUpdate.updating ? sourceUpdate.stopHelp : startUpdateSourceTitle;
  const updateSourceAction = sourceUpdate.updating ? sourceUpdate.stop : sourceUpdate.run;
  const updateSourceIcon = sourceUpdate.updating ? 'stop' : 'refresh';
  const updateSourceClass = cx('session-action', sourceUpdate.updating && 'is-danger');
  const finishLabel = finishing ? 'Finishing…' : 'Done';
  const stopOrResumeButton = isResumable ? (
    <button
      id="session-resume"
      type="button"
      className="session-action is-warning"
      data-tooltip={`Resume the ${agentName} session — kato will respawn the subprocess and ask ${agentName} to pick up where it left off.`}
      onClick={onResumeClick}
      disabled={resuming || typeof onResume !== 'function'}
      aria-label={resumeLabel}
    >
      <BusyIcon busy={resuming} idle="play" />
    </button>
  ) : (
    <button
      id="session-stop"
      type="button"
      className="session-action is-danger"
      data-tooltip={stopTooltip}
      onClick={onStop}
      // Enabled whenever this Stop variant is rendered. The
      // ``isResumable`` branch above already swapped to Resume when
      // the subprocess isn't live — so if we're rendering Stop, the
      // subprocess IS alive and stoppable. The previous
      // ``baseStatus !== ACTIVE`` guard silently DISABLED Stop while
      // Claude was WORKING (the exact moment operators want to use
      // it) because ``deriveTabStatus`` flips to ``WORKING`` while
      // ``session.working === true`` — the bug the operator
      // reported as "stop button doesn't stop the work".
      disabled={stopping}
      aria-label={stopLabel}
    >
      <BusyIcon busy={stopping} idle="stop" />
    </button>
  );

  return (
    <>
      <header id="session-header">
        <div className="session-header-info">
          <span
            id="session-status-dot"
            className={agent.dotClass}
            // Same source as the dot's own colour. It used to be
            // ``tabStatusTitle(baseStatus)``, a second derivation off the
            // polled ``working`` flag, so the dot and its tooltip could
            // describe different states.
            data-tip-title={agentName}
            data-tooltip={agent.title}
          />
          <strong id="session-task-id">{session.task_id}</strong>
          {/* The branch, when the task has one of its own (New task's
              "Branch name", or a rename). Named after the task id it says
              nothing, so it is left out — the id is right beside it. */}
          {taskBranchOfItsOwn(session) && (
            <span
              id="session-task-branch"
              data-tooltip={`Works on branch ${session.branch_name}`}
            >
              {session.branch_name}
            </span>
          )}
          {/* The title opens the task's own definition — its description,
              what the agent was given — as a tab: there was no way to read
              it again once the task started. */}
          <button
            type="button"
            id="session-task-summary"
            ref={titleHover.ref}
            aria-label={`${taskSummary} — read the task's description`}
            onClick={() => taskDefinitionView.open(session.task_id)}
          >
            {taskSummary}
            {titleHover.anchor && (
              <TabTooltip
                anchor={titleHover.anchor}
                model={buildTaskTooltipModel(session, baseStatus, needsAttention, agent)}
                placement="below"
              />
            )}
          </button>
          <TicketStateSelect key={session.task_id} session={session} onChanged={onTicketStateChanged} />
          {/* Where the task's review loop is right now. In the title area, not
              among the actions: the title truncates to make room, so the
              buttons never move when a loop starts or ends. */}
          <ReviewLoopChip loop={session.review_loop || null} taskId={session.task_id} />
          {/* Re-read when the agent's status changes: a turn that ran
              ``docker compose up`` shows its containers once it ends. */}
          <TaskContainersChip taskId={session.task_id} refreshKey={agent.kind} />
        </div>
        <div className="session-header-actions">
          {/* No status chip here. It lives ON each agent tab now, beside the
              name it describes — a chip up here could only ever describe one
              agent, and duplicated what the tab already says. */}
          <ReviewLoopButton session={session} />
          <PlanQueueButton session={session} />
          <HeaderSeparator />
          <FastPromptButtons agentName={agentName} onSendPrompt={onSendPrompt} />
          {searchSlot}
          {/* Git operations, fenced on both sides: push / merge / pull / PR /
              open-PR / update-source act on the REPOS, and reading them as
              part of the chat controls beside them is how a Push gets clicked
              for a Search. */}
          <HeaderSeparator />
          {approvePushButton}
          <button
            id="session-push"
            type="button"
            className="session-action"
            {...pushTip}
            onClick={taskPublish.push}
            disabled={gitDisabled}
            aria-label={pushButtonLabel}
          >
            <BusyIcon busy={taskPublish.pushBusy} idle="arrow-up" />
          </button>
          <button
            id="session-merge-default"
            type="button"
            className="session-action"
            {...mergeTip}
            onClick={onMergeDefault}
            disabled={gitDisabled}
            aria-label={mergeAriaLabel}
          >
            <BusyIcon busy={mergingDefault} idle="merge" />
          </button>
          <button
            id="session-pull"
            type="button"
            className="session-action"
            {...pullTip}
            onClick={onPull}
            disabled={gitDisabled}
            aria-label={pullButtonLabel}
          >
            <BusyIcon busy={taskPublish.pullBusy} idle="arrow-down" />
          </button>
          <button
            id="session-pull-request"
            type="button"
            className="session-action"
            data-tooltip={prTitle}
            onClick={taskPublish.createPullRequest}
            disabled={prDisabled}
            aria-label={prButtonLabel}
          >
            <BusyIcon busy={taskPublish.prBusy} idle="pull-request" />
          </button>
          {/* The task's pull requests, per repository: open or copy each. */}
          <PullRequestList
            repositories={taskPublish.pullRequestRepositories}
            status={taskPublish.pullRequestStatus}
            fetchError={taskPublish.pullRequestFetchError}
            lookupError={taskPublish.pullRequestLookupError}
            onOpen={taskPublish.refresh}
          />
          <RenameBranchButton
            taskId={session.task_id}
            branch={taskPublish.branch}
            disabled={gitDisabled}
            onRenamed={taskPublish.refresh}
          />
          <button
            id="session-update-source"
            type="button"
            className={updateSourceClass}
            data-tooltip={updateSourceTitle}
            onClick={updateSourceAction}
            disabled={updateSourceDisabled}
            aria-label={updateSourceLabel}
          >
            <BusyIcon busy={sourceUpdate.stopping} idle={updateSourceIcon} />
          </button>
          {/* ...and closed here: Done / Sync / Stop are task-lifecycle
              actions, not git ones. */}
          <HeaderSeparator />
          <button
            id="session-finish"
            type="button"
            className="session-action is-primary"
            data-tooltip={`Done — push pending changes, open a PR if missing, and move the ticket to In Review. Same flow ${agentName} can trigger by emitting <KATO_TASK_DONE>.`}
            onClick={onFinish}
            disabled={finishing}
            aria-label={finishLabel}
          >
            <BusyIcon busy={finishing} idle="check" />
          </button>
          <button
            id="session-sync"
            type="button"
            className="session-action"
            data-tooltip="Sync now — run a scan immediately to pick up new review comments, status changes, and PR updates without waiting for the next 3-minute auto-tick."
            onClick={onSyncNow}
            disabled={syncing}
            aria-label={syncing ? 'Syncing…' : 'Sync now'}
          >
            <BusyIcon busy={syncing} idle="history" />
          </button>
          <HandOverButton taskId={session.task_id} onRemoveHere={onRemoveTask} />
          {stopOrResumeButton}
          {/* The right pane: neither git nor the task's lifecycle. */}
          <HeaderSeparator />
          <NewChatButton onOpen={onNewChatTab} />
          <BrowserToggle open={browserOpen} onToggle={onToggleBrowser} />
        </div>
      </header>
    </>
  );
}

function NewChatButton({ onOpen }) {
  const hint = onOpen
    ? 'New chat tab · another chat on this task, in the right pane'
    : 'Select a task to open a chat tab.';
  return (
    <button type="button" className="session-action" aria-label="Open a new chat tab"
      data-tooltip={hint} disabled={!onOpen} tabIndex={onOpen ? undefined : -1} onClick={onOpen}>
      <Icon name="comment" />
      <Icon name="plus" className="browser-add-plus" />
    </button>
  );
}

function BrowserToggle({ open = false, onToggle }) {
  const label = open ? 'Hide browser pane' : 'Open browser pane';
  const hint = onToggle ? `${label} · Browser, files and terminal` : 'Select a task to open its browser, files and terminal.';
  const tabIndex = onToggle ? undefined : -1;
  return (
    <button type="button" className="session-action browser-toggle" aria-label={label}
      aria-pressed={open} data-tooltip={hint} disabled={!onToggle} tabIndex={tabIndex} onClick={onToggle}>
      <Icon name="panel-right" />
    </button>
  );
}

// Persistent header shown when NO task is selected. The bar must
// never disappear (a header that hides/shows as you click around is
// jarring) — so we keep the exact same shell, show a "Select a task"
// title on the left, and render the full action row on the right but
// inert (disabled + not focusable). No layout jump when a task is
// then selected and the real SessionHeader takes over.
function placeholderButton(b) {
  return (
    <button
      key={b.icon}
      type="button"
      className={cx('session-action', b.primary && 'is-primary')}
      disabled
      tabIndex={-1}
      aria-label={b.label}
      data-tooltip="Select a task to use this action."
    >
      <Icon name={b.icon} />
    </button>
  );
}

export function SessionHeaderPlaceholder() {
  const buttons = [
    { icon: 'search', label: 'Search' },
    { icon: 'arrow-up', label: 'Push' },
    { icon: 'merge', label: 'Merge default branch' },
    { icon: 'arrow-down', label: 'Pull' },
    { icon: 'pull-request', label: 'Open pull request' },
    { icon: 'external-link', label: 'Open pull request in a new tab' },
    { icon: 'edit', label: 'Rename branch' },
    { icon: 'refresh', label: 'Update source' },
    { icon: 'check', label: 'Finish', primary: true },
    { icon: 'history', label: 'Sync now' },
    { icon: 'user-handover', label: 'Hand over' },
    { icon: 'comment', label: 'Chats' },
    { icon: 'stop', label: 'Stop' },
  ];
  return (
    <header id="session-header" className="is-empty">
      <div className="session-header-info">
        <span id="session-status-dot" className="status-dot status-dot-idle" />
        <span id="session-task-summary" className="is-placeholder">
          Select a task
        </span>
        <TicketStateSelect />
      </div>
      {/* Same groups as the live header, or the bar rearranges itself the
          moment a task is picked. */}
      <div className="session-header-actions" aria-hidden="true">
        <ReviewLoopButton disabled />
        <PlanQueueButton disabled />
        <HeaderSeparator />
        <FastPromptButtons disabled />
        {buttons.slice(0, 1).map(placeholderButton)}
        <HeaderSeparator />
        {buttons.slice(1, 8).map(placeholderButton)}
        <HeaderSeparator />
        {buttons.slice(8).map(placeholderButton)}
        <HeaderSeparator />
        <NewChatButton />
        <BrowserToggle />
      </div>
    </header>
  );
}

function prTitleFor(state) {
  if (!state.hasWorkspace) {
    return 'No workspace yet — kato needs to provision the task before you can open a PR.';
  }
  // BEFORE the has/hasn't answer, because it says that answer is unreliable.
  // A rejected credential makes "no pull request" indistinguishable from
  // "kato cannot see your pull requests", and the operator acts on it by
  // opening a duplicate.
  if (state.pullRequestLookupError) {
    return state.pullRequestLookupError;
  }
  if (state.hasPullRequest) {
    const url = (state.pullRequestUrls && state.pullRequestUrls[0]) || '';
    return url
      ? `Pull request already exists: ${url}`
      : 'Pull request already exists for this task.';
  }
  if (state.prBusy) { return 'Opening pull request…'; }
  return 'Push the branch and open a pull request.';
}

// The Claude agent indicator (chip + dot) now derives from the shared
// utils/agentStatus.js → deriveAgentStatus, so the header and the tab badge
// can't disagree. (Former describeClaudeStatus lived here.)
