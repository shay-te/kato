import { formatTokens } from '../utils/chatCost.js';
import { countNoun } from '../utils/pluralize.js';
import { formatElapsed } from './reviewLoop/reviewLoopHelpers.js';

export function sessionDescription({ models, modelId, usage, agentName }) {
  const id = usage?.model || modelId;
  const model = models.find((entry) => entry.id === id)?.label || id || agentName;
  return usage?.used_tokens > 0 ? `${model} · ${formatTokens(usage.used_tokens)} tokens in context` : model;
}

export function mapSummary(count, agentName) {
  if (count) { return `${countNoun(count, 'background task')} · Select a task for details`; }
  if (agentName === 'Claude') { return 'No background tasks running'; }
  return `Background task reporting is unavailable for ${agentName}.`;
}

export function jobDescription(job, now) {
  const kind = ['local agent', 'agent', 'subagent'].includes(job.kind)
    ? 'subagent' : job.kind || 'background task';
  return job.startedAt ? `${kind} · ${formatElapsed(now - job.startedAt)}` : kind;
}

export function jobTitle(job) {
  return job.title || job.kind || 'Background task';
}

export function hasJobOutput(job) {
  return Boolean(job.taskId) && ['', 'shell', 'monitor', 'local monitor'].includes(job.kind);
}

export function jobStatus(job, now, stopping) {
  const status = stopping ? 'Stopping' : job.taskId ? 'Running' : 'Starting';
  return `${status} · ${jobDescription(job, now)}`;
}

export function stopReason(job, busy, waiting) {
  if (!job.taskId) { return 'Stop needs the task ID. The agent has not reported it yet.'; }
  if (busy) { return 'Sending the request to stop this background task.'; }
  if (waiting) { return 'Stop requested. Waiting for the agent to confirm the task has ended.'; }
  return '';
}
