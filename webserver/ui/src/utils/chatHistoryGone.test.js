import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chatHistoryIsGone } from './chatHistoryGone.js';

const GONE = { source: 'local', kind: 'error', text: 'send failed', historyGoneFor: 'claude' };
const NOTE = { source: 'local', kind: 'system', text: 'x' };
const PROMPT = { source: 'local', kind: 'user', text: 'again' };

test('the error keeps the offer up until a newer prompt', () => {
  assert.equal(chatHistoryIsGone([PROMPT, GONE, NOTE], 'claude'), true);
  assert.equal(chatHistoryIsGone([GONE, PROMPT], 'claude'), false);
});

test('another agent, another error and an empty chat offer nothing', () => {
  assert.equal(chatHistoryIsGone([GONE], 'codex'), false);
  assert.equal(chatHistoryIsGone([NOTE], 'claude'), false);
  assert.equal(chatHistoryIsGone(null, 'claude'), false);
});

test('the same answer arriving late, as the turn that failed, counts too', () => {
  const said = (fields) => [PROMPT, { source: 'server', raw: { type: 'result', ...fields } }];
  const text = 'No conversation found with session ID: d57c';
  assert.equal(chatHistoryIsGone(said({ is_error: true, result: text }), 'claude'), true);
  assert.equal(chatHistoryIsGone(said({ is_error: true, errors: [text] }), 'claude'), true);
  assert.equal(chatHistoryIsGone(said({ is_error: true, result: 'overloaded' }), 'claude'), false);
  assert.equal(chatHistoryIsGone(said({ is_error: false, result: text }), 'claude'), false);
});
