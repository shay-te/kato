import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  hasJobOutput, jobDescription, jobStatus, jobTitle, mapSummary, sessionDescription, stopReason,
} from './agentMapHelpers.js';

test('the map names the live model, then the configured model or agent, and omits unknown usage', () => {
  const props = { models: [{ id: 's', label: 'Sonnet' }], agentName: 'Claude' };
  assert.equal(sessionDescription(props), 'Claude');
  assert.equal(sessionDescription({ ...props, modelId: 's' }), 'Sonnet');
  assert.equal(sessionDescription({ ...props, modelId: 's', usage: { model: 'Opus', used_tokens: 456 } }),
    'Opus · 456 tokens in context');
  assert.match(mapSummary(1, 'Claude'), /1 background task ·/);
  assert.match(mapSummary(2, 'Claude'), /2 background tasks ·/);
});

test('jobs use the reported clock and a name even with partial event metadata', () => {
  const job = { kind: 'shell', startedAt: 100 };
  assert.equal(jobTitle({}), 'Background task');
  assert.equal(jobTitle(job), 'shell');
  assert.equal(jobDescription({}, 0), 'background task');
  assert.equal(jobStatus(job, 90, false), 'Starting · shell · 0s');
  const running = { ...job, taskId: 'b1' };
  assert.equal(jobStatus(running, 182, false), 'Running · shell · 1m 22s');
  assert.equal(jobStatus(running, 182, true), 'Stopping · shell · 1m 22s');
});

test('job controls explain pending state and only request output from log-producing jobs', () => {
  const job = { taskId: 'b1', kind: 'monitor' };
  assert.match(stopReason({}, false, false), /task ID/);
  assert.match(stopReason(job, true, false), /Sending/);
  assert.match(stopReason(job, false, true), /Waiting/);
  assert.equal(stopReason(job, false, false), '');
  assert.equal(hasJobOutput(job), true);
  assert.equal(hasJobOutput({ ...job, kind: 'workflow' }), false);
  assert.equal(hasJobOutput({ ...job, taskId: '' }), false);
});
