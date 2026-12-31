import { CLAUDE_EVENT } from '../constants/claudeEvent.js';
import { CODEX_EVENT, CODEX_ITEM, isCodexTerminal } from '../constants/codexEvent.js';
import { ENTRY_SOURCE } from '../constants/entrySource.js';
import { messageBlocks, messageContentText } from '../utils/messageContent.js';
import { KEEP_PLANNING_REASON } from '../utils/permissionEnvelope.js';
import { hasJobOutput } from './agentMapHelpers.js';

const COMMAND_EVENTS = new Set([CODEX_EVENT.ITEM_STARTED, CODEX_EVENT.ITEM_UPDATED, CODEX_EVENT.ITEM_COMPLETED]);
const MAX_LOG_BYTES = 16 * 1024;

export function displayLog(log) {
  if (!log) { return null; }
  const value = log.output;
  const text = typeof value === 'string' ? value : messageContentText({ content: value });
  const data = new TextEncoder().encode(text);
  const clipped = data.length > MAX_LOG_BYTES;
  return {
    output: clipped ? new TextDecoder().decode(data.subarray(-MAX_LOG_BYTES)).replace(/^\uFFFD/, '') : text,
    truncated: clipped || log.truncated === true,
    total_bytes: log.total_bytes || data.length,
  };
}

export function toolActivity(tools, block) {
  const activity = tools.get(block.id);
  if (block.name === 'ExitPlanMode' && activity?.failed
      && displayLog(activity.log)?.output === KEEP_PLANNING_REASON) {
    return { ...activity, status: 'Planning continues', failed: false };
  }
  return activity;
}

function commandOutput(item, complete) {
  const exit = Number.isInteger(item.exit_code) ? item.exit_code : null;
  const failed = item.status === 'failed' || (exit !== null && exit !== 0);
  const status = failed ? 'Failed' : complete ? 'Completed' : 'Running';
  return {
    status: exit === null ? status : `${status} · exit ${exit}`,
    running: !complete && !failed,
    failed,
    log: { output: item.aggregated_output, truncated: item.truncated, total_bytes: item.total_bytes },
  };
}

function resultOutput(block) {
  const failed = block.is_error === true;
  return {
    status: failed ? 'Failed' : 'Completed', failed,
    toolId: block.tool_use_id,
    log: block.content == null ? null : { output: block.content },
  };
}

// The rollout and live stream can give one execution different ids. Pair only
// matching completions delivered at the same time, once per occurrence.
function replayedCommands(entries) {
  const saved = new Map();
  const duplicates = new Set();
  for (const entry of entries) {
    const raw = entry?.raw;
    if (raw?.type !== CODEX_EVENT.ITEM_COMPLETED || raw.item?.type !== CODEX_ITEM.COMMAND_EXECUTION) { continue; }
    const key = raw.item.command;
    const previous = saved.get(key);
    if (previous && previous.source !== entry.source && (
      (raw.item.id && previous.raw.item.id === raw.item.id)
      || Math.abs(previous.receivedAtEpoch - entry.receivedAtEpoch) < 1
    )) {
      duplicates.add(entry.source === ENTRY_SOURCE.HISTORY ? entry : previous);
      saved.delete(key);
    } else { saved.set(key, entry); }
  }
  return duplicates;
}

// A started command keeps its place and React key while updates replace its output.
export function chatActivity(entries, backgroundJobs, turnInFlight) {
  const rows = [];
  const tools = new Map();
  const commands = new Map();
  const pending = new Map();
  const foreground = new Set();
  const duplicates = replayedCommands(entries);
  for (const entry of entries) {
    if (duplicates.has(entry)) { continue; }
    const raw = entry?.raw;
    if (!raw) { rows.push(entry); continue; }
    if (raw.type === CLAUDE_EVENT.USER) {
      for (const block of messageBlocks(raw, 'tool_result')) {
        const id = block.tool_use_id;
        foreground.delete(id);
        const previous = tools.get(id);
        if (id && !previous?.finishedJob && (!previous?.log || block.content != null)) {
          tools.set(id, resultOutput(block));
        }
      }
    } else if (raw.type === CLAUDE_EVENT.ASSISTANT && turnInFlight && entry.source !== ENTRY_SOURCE.HISTORY) {
      for (const block of messageBlocks(raw, 'tool_use')) {
        if (block.id && block.name === 'Bash' && !tools.has(block.id)) {
          foreground.add(block.id);
        }
      }
    } else if (raw.type === CLAUDE_EVENT.RESULT) {
      foreground.clear();
    } else if (raw.type === CLAUDE_EVENT.SYSTEM && raw.subtype === 'task_notification' && raw.tool_use_id) {
      const failed = raw.status === 'failed';
      const status = raw.status === 'stopped' ? 'Stopped' : failed ? 'Failed' : 'Completed';
      foreground.delete(raw.tool_use_id);
      tools.set(raw.tool_use_id, { status, failed, log: { output: raw.summary }, finishedJob: true });
    }

    const item = raw.item;
    if (COMMAND_EVENTS.has(raw.type) && item?.type === CODEX_ITEM.COMMAND_EXECUTION) {
      const done = raw.type === CODEX_EVENT.ITEM_COMPLETED;
      const previous = item.id && pending.get(item.id);
      const start = previous?.start || raw;
      const current = { ...previous?.current, ...item };
      commands.set(start, { command: String(current.command || '').trim(), ...commandOutput(current, done) });
      if (done) { pending.delete(item.id); }
      else if (item.id) { pending.set(item.id, { start, current }); }
      if (previous) { continue; }
    }
    if (isCodexTerminal(raw.type) || raw.type === CODEX_EVENT.TURN_STARTED) {
      for (const { start } of pending.values()) {
        commands.set(start, { ...commands.get(start), running: false, status: 'Ended' });
      }
      pending.clear();
    }
    rows.push(entry);
  }
  for (const id of foreground) { tools.set(id, { status: 'Running', running: true }); }
  for (const [id, job] of Object.entries(backgroundJobs?.jobs || {})) {
    if (hasJobOutput(job)) { tools.set(id, { status: 'Running', running: true, job }); }
  }
  return { rows, tools, commands };
}
