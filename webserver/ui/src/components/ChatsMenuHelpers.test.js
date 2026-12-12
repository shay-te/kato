import { test } from 'node:test';
import assert from 'node:assert/strict';
import { AGENT_SESSION_ID } from '../constants/sessionFields.js';
import { chatMeta, chatTitle } from './ChatsMenuHelpers.js';

test('chatTitle uses the first user message as the menu name', () => {
  assert.equal(
    chatTitle({ first_user_message: '  Fix payment tests  ' }),
    'Fix payment tests',
  );
});

test('chatTitle falls back to a short session id label', () => {
  assert.equal(
    chatTitle({ [AGENT_SESSION_ID]: 'abcdef1234567890' }),
    'Chat abcdef12...',
  );
});

test('chatTitle uses the task summary for a workspace-prefixed preview and keeps saved names', () => {
  const chat = { first_user_message: 'WORKSPACE SCOPE — STRICT BOUNDARY (read this first): YOU...' };
  assert.equal(chatTitle(chat, 'Fix payment tests'), 'Fix payment tests');
  assert.equal(chatTitle({ ...chat, name: 'Investigation' }, 'Fix payment tests'), 'Investigation');
});

test('chatMeta marks the active chat as current', () => {
  assert.equal(chatMeta({ active: true, turn_count: 8 }), 'current');
});

test('chatMeta formats detached chat turn counts', () => {
  assert.equal(chatMeta({ turn_count: 1 }), '1 turn');
  assert.equal(chatMeta({ turn_count: 3 }), '3 turns');
});
