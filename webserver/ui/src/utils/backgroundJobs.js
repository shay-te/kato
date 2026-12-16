import { messageBlocks } from './messageContent.js';

// Which background jobs a Claude session is still waiting on — read from its
// own events. The SAME rule as the server's
// claude_core_lib/claude_core_lib/session/background_jobs.py (the session's
// ``is_working``); tests/test_background_jobs_parity.py runs both on the same
// cases, so the tab dot never disagrees with the server about it.
//
// A job is outstanding from its start (a ``run_in_background`` call, a
// Monitor, a Workflow, or the CLI's ``task_started`` with is_backgrounded)
// until it is REPORTED finished — in the same turn or a later one: the CLI's
// ``task_notification`` / ``task_updated`` (finished status) /
// ``background_tasks_changed`` list, or an older CLI's ``<task-notification>``
// user message. It used to be "the last turn used a background tool", which
// never ended for a job that finished inside its own turn.
//
// Pure and immutable: ``observeBackgroundEvent`` returns a new state.

export const BACKGROUND_TOOLS = new Set(['Monitor', 'Workflow']);
export const FINISHED_STATUSES = new Set(
  ['completed', 'failed', 'killed', 'stopped', 'cancelled', 'error'],
);
const NOTIFICATION_PREFIX = '<task-notification>';
const TOOL_USE_ID = /<tool-use-id>\s*([^<\s]+)\s*<\/tool-use-id>/;

export function emptyBackgroundJobs() {
  return { jobs: Object.create(null), unnamed: 0 };
}

function label(value) {
  return typeof value === 'string' ? value.trim() : '';
}

function jobDetails(previous, data, receivedAt, sessionId, snapshot) {
  const kind = label(data.task_type) || snapshot?.kind || previous?.kind || '';
  const started = Number(data.start_time) / 1000;
  return {
    taskId: String(data.task_id || previous?.taskId || ''),
    sessionId: label(sessionId) || snapshot?.sessionId || previous?.sessionId || '',
    title: label(data.description) || snapshot?.title || previous?.title || label(data.command),
    kind: ['Bash', 'local_bash'].includes(kind) ? 'shell' : kind.toLowerCase().replaceAll('_', ' '),
    startedAt: Number.isFinite(started) && started > 0 ? started : snapshot?.startedAt || previous?.startedAt || receivedAt,
    workflow: previous?.workflow || kind === 'Workflow',
    progress: snapshot?.progress || previous?.progress || '',
  };
}

export function observeBackgroundEvent(state, raw, receivedAt = 0) {
  const current = state || emptyBackgroundJobs();
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) { return current; }
  const next = {
    jobs: Object.assign(Object.create(null), current.jobs),
    unnamed: current.unnamed,
  };
  if (raw.type === 'assistant') {
    for (const block of messageBlocks(raw, 'tool_use')) {
      if (!startsBackgroundWork(block)) { continue; }
      let key = String(block.id || '');
      if (!key) {
        next.unnamed += 1;
        key = `unnamed-tool-use-${next.unnamed}`;
      }
      next.jobs[key] = jobDetails(next.jobs[key], {
        task_type: block.name, description: block.input?.description, command: block.input?.command,
      }, receivedAt, raw.session_id);
    }
  } else if (raw.type === 'system') {
    observeSystem(next, raw, receivedAt);
  } else if (raw.type === 'user') {
    for (const block of messageBlocks(raw, 'tool_result')) {
      if (block.is_error === true) { finish(next, { toolUseId: String(block.tool_use_id || '') }); }
    }
    observeNotificationText(next, raw);
  }
  delete next.jobs[''];
  return next;
}

export function outstandingBackgroundJobs(state) {
  return Object.keys((state && state.jobs) || {}).sort();
}

export function hasBackgroundJobs(state) {
  return outstandingBackgroundJobs(state).length > 0;
}

export function hasBackgroundWorkflow(state) {
  return Object.values(state?.jobs || {}).some((job) => job.workflow);
}

// The jobs still running after ``events`` (oldest first) — sorted keys.
export function outstandingFromEvents(events) {
  let state = emptyBackgroundJobs();
  for (const raw of events || []) { state = observeBackgroundEvent(state, raw); }
  return outstandingBackgroundJobs(state);
}

function observeSystem(next, raw, receivedAt) {
  const taskId = String(raw.task_id || '');
  const toolUseId = String(raw.tool_use_id || '');
  if (raw.subtype === 'task_started') {
    const key = toolUseId || taskId;
    if (raw.is_backgrounded === true || next.jobs[key]) {
      const snapshot = next.jobs[taskId];
      if (key !== taskId && snapshot?.taskId === taskId) { delete next.jobs[taskId]; }
      next.jobs[key] = jobDetails(next.jobs[key], raw, receivedAt, raw.session_id, snapshot);
    }
  } else if (raw.subtype === 'task_notification') {
    finish(next, { toolUseId, taskId });
  } else if (raw.subtype === 'task_updated' || raw.subtype === 'task_progress') {
    const patch = raw.subtype === 'task_progress' ? { description: raw.description } : raw.patch;
    const status = patch && typeof patch === 'object' && !Array.isArray(patch)
      ? String(patch.status || '') : '';
    if (FINISHED_STATUSES.has(status)) {
      finish(next, { taskId });
    } else if (taskId && label(patch?.description)) {
      for (const [key, job] of Object.entries(next.jobs)) {
        if (job.taskId === taskId) { next.jobs[key] = { ...job, progress: label(patch.description) }; }
      }
    }
  } else if (raw.subtype === 'background_tasks_changed') {
    takeSnapshot(next, raw.tasks, receivedAt, raw.session_id);
  }
}

// The CLI's own list: a job it knows the task of and no longer lists is over;
// one it lists that is not followed yet is followed now.
function takeSnapshot(next, tasks, receivedAt, sessionId) {
  const running = new Map();
  if (Array.isArray(tasks)) {
    for (const task of tasks) {
      if (task && typeof task === 'object' && !Array.isArray(task)) {
        const id = String(task.task_id || '');
        if (id) { running.set(id, task); }
      }
    }
  }
  for (const [key, job] of Object.entries(next.jobs)) {
    if (!job.taskId) { continue; }
    const task = running.get(job.taskId);
    if (task) {
      next.jobs[key] = jobDetails(job, task, receivedAt, sessionId);
      running.delete(job.taskId);
    } else { delete next.jobs[key]; }
  }
  for (const [taskId, task] of running) {
    next.jobs[taskId] = jobDetails(null, task, receivedAt, sessionId);
  }
}

function observeNotificationText(next, raw) {
  const text = messageText(raw).trimStart();
  if (!text.startsWith(NOTIFICATION_PREFIX)) { return; }
  const named = TOOL_USE_ID.exec(text);
  if (named) {
    finish(next, { toolUseId: named[1] });
  } else {
    next.jobs = Object.create(null);
  }
}

function finish(next, { toolUseId = '', taskId = '' }) {
  for (const [key, job] of Object.entries(next.jobs)) {
    if ((toolUseId && key === toolUseId) || (taskId && (taskId === key || taskId === job.taskId))) {
      delete next.jobs[key];
    }
  }
}

function startsBackgroundWork(block) {
  if (BACKGROUND_TOOLS.has(String(block.name || ''))) { return true; }
  const input = block.input;
  return !!input && typeof input === 'object' && !Array.isArray(input)
    && input.run_in_background === true;
}

function messageText(raw) {
  const message = raw.message;
  const content = message && typeof message === 'object' ? message.content : null;
  if (typeof content === 'string') { return content; }
  if (Array.isArray(content)) {
    return content
      .filter((block) => block && typeof block === 'object' && block.type === 'text')
      .map((block) => String(block.text || ''))
      .join('');
  }
  return '';
}
