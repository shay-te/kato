import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseTaskLaunchPrompt } from './taskLaunchPrompt.js';

test('a validation prompt with Windows line endings keeps the exact ticket content', () => {
  const text = [
    'Validate the implementation for task LOCAL-2.', '',
    '<UNTRUSTED_WORKSPACE_FILE source="task:LOCAL-2">',
    'Check the timer', '', 'Verify it pauses when the tab is hidden.',
    '</UNTRUSTED_WORKSPACE_FILE>', 'Agent instructions',
  ].join('\r\n');
  assert.deepEqual(parseTaskLaunchPrompt(text), {
    taskId: 'LOCAL-2',
    text: 'Check the timer\r\n\r\nVerify it pauses when the tab is hidden.',
  });
});

test('ordinary chat, incomplete frames, and mismatched ticket sources are left alone', () => {
  assert.equal(parseTaskLaunchPrompt('Implement task LOCAL-2. Please check the timer.'), null);
  const opener = 'Implement task LOCAL-2.\n\n<UNTRUSTED_WORKSPACE_FILE source="task:LOCAL-2">';
  assert.equal(parseTaskLaunchPrompt(`${opener}\nCheck the timer`), null);
  const otherTicket = opener.replace('task:LOCAL-2', 'task:LOCAL-3');
  assert.equal(parseTaskLaunchPrompt(`${otherTicket}\nCheck the timer\n</UNTRUSTED_WORKSPACE_FILE>`), null);
});

test('an empty task frame shows a reference to the ticket', () => {
  const prompt = 'Implement task LOCAL-2.\n\n<UNTRUSTED_WORKSPACE_FILE source="task:LOCAL-2">\n\n</UNTRUSTED_WORKSPACE_FILE>';
  assert.deepEqual(parseTaskLaunchPrompt(prompt), { taskId: 'LOCAL-2', text: 'Open task LOCAL-2 for its details.' });
});
