import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chatActivity, displayLog } from './chatActivity.js';
import { hasInlineScript, isVisualFence, previewDocument } from './htmlPreview.js';

function command(type, command, id, options = {}) {
  return { source: 'server', raw: { type, item: { type: 'command_execution', id, command, ...options } } };
}

test('parallel command updates keep the original ordering, repeated ids start fresh after completion', () => {
  const a = command('item.started', 'build', 'a');
  const b = command('item.started', 'test', 'b');
  const last = command('item.completed', 'lint', 'a', { exit_code: 0 });
  const { rows, commands } = chatActivity([
    a, b, command('item.updated', 'test', 'b', { aggregated_output: 'progress' }),
    command('item.completed', 'build', 'a', { exit_code: 1 }), last,
  ]);
  assert.deepEqual(rows, [a, b, last]);
  assert.equal(commands.get(a.raw).failed, true);
  assert.equal(commands.get(b.raw).log.output, 'progress');
  assert.equal(commands.get(last.raw).status, 'Completed · exit 0');
  assert.equal(a.raw.item.exit_code, undefined);
});

test('a completed or failed turn cannot leave earlier commands running', () => {
  const bash = { type: 'tool_use', name: 'Bash', id: 'b' };
  const call = { source: 'server', raw: { type: 'assistant', message: { content: [bash] } } };
  const cmd = command('item.started', 'old', 'a');
  const { tools, commands } = chatActivity([
    call, { raw: { type: 'result' } }, cmd, { raw: { type: 'turn.failed' } },
  ], null, true);
  assert.equal(tools.size, 0);
  assert.equal(commands.get(cmd.raw).running, false);
  assert.equal(chatActivity([{ ...call, source: 'history' }], null, true).tools.size, 0);
});

test('a disk replay overlapping the live log only renders one command, including out-of-order delivery', () => {
  const live = { ...command('item.completed', 'ls', 'item_1'), receivedAtEpoch: 200 };
  const saved = { ...command('item.completed', 'ls', 'call_1'), receivedAtEpoch: 200.1, source: 'history' };
  const earlier = { ...saved, receivedAtEpoch: 100 };
  assert.deepEqual(chatActivity([earlier, saved, live]).rows, [earlier, live]);
  assert.deepEqual(chatActivity([live, saved]).rows, [live]);
  assert.deepEqual(chatActivity([live, live]).rows, [live, live]);
});

test('only textual output is displayed, clipped by bytes at a character boundary', () => {
  assert.equal(displayLog(null), null);
  assert.equal(displayLog({ output: [{ type: 'image', data: 'secret' }] }).output, '');
  const large = displayLog({ output: 'א'.repeat(10000) + '!' });
  assert.equal(large.output, 'א'.repeat(8191) + '!');
  assert.equal(large.truncated, true);
  assert.equal(large.total_bytes, 20001);
  assert.equal(displayLog({ output: 'end', truncated: true, total_bytes: 25000 }).total_bytes, 25000);
});

test('only visual fences get a preview and the restrictive policy precedes the document', () => {
  assert.equal(isVisualFence('HTML'), true);
  assert.equal(isVisualFence('html_render'), true);
  assert.equal(isVisualFence('javascript'), false);
  assert.equal(hasInlineScript('<button onclick="go()">'), true);
  assert.equal(hasInlineScript('<p>script</p>'), false);
  for (const run of [false, true]) {
    const doc = previewDocument('<html><script>go()</script></html>', run);
    assert.ok(doc.indexOf('Content-Security-Policy') < doc.indexOf('<html>'));
    for (const directive of ["default-src 'none'", "base-uri 'none'", "form-action 'none'"]) {
      assert.ok(doc.includes(directive));
    }
  }
});
