import assert from 'node:assert/strict';
import test from 'node:test';

import { applySlash, chatSkills, detectSlashQuery, filterSlashItems, slashItems } from './slashMenu.js';

test('only a message that starts with a slash opens the popup', () => {
  assert.deepEqual(detectSlashQuery('/', 1), { active: true, query: '', start: 0 });
  assert.deepEqual(detectSlashQuery('  /figma:us later', 11), { active: true, query: 'figma:us', start: 2 });
  for (const [text, caret] of [['and/or', 6], ['/Users/me', 9], ['/simplify now', 13], ['hi /x', 5], ['', 0], ['/x', 0], [null, null]]) {
    assert.equal(detectSlashQuery(text, caret).active, false, text);
  }
});

const INSTALLED = [
  { name: 'tdd', description: 'Test first.', typed: true, source: 'github' },
  { name: 'mine', description: 'Mine.', typed: true, source: 'folder' },
  { name: 'hidden', description: '', typed: false, source: 'github' },
];

test('the skills are what the chat listed, plus ones added from a link since', () => {
  assert.equal(chatSkills(null, null), null);
  assert.deepEqual(chatSkills(['simplify', 'mine'], INSTALLED), [
    { name: 'mine', description: 'Mine.' }, { name: 'simplify', description: '' }, { name: 'tdd', description: 'Test first.' },
  ]);
  assert.deepEqual(chatSkills(null, INSTALLED).map((skill) => skill.name), ['mine', 'tdd']);
  assert.deepEqual(chatSkills([], null), []);
});

test('commands come first and a skill is never listed twice', () => {
  const skills = [{ name: 'code-review', description: '' }, { name: 'tdd', description: '' }];
  const claude = slashItems('claude', skills);
  assert.equal(claude.filter((item) => item.name === 'code-review').length, 1);
  assert.deepEqual(claude.at(-1), { name: 'tdd', description: '', kind: 'skill' });
  assert.ok(slashItems('codex', skills).every((item) => item.kind === 'command'));
  assert.ok(!slashItems('grok', null).some((item) => item.name === 'code-review'));
});

test('the best match is first', () => {
  const items = ['reuse', 'figma:use', 'user', 'use', 'other', 'nothing']
    .map((name) => ({ name, description: name === 'other' ? 'How to USE it' : '' }));
  assert.deepEqual(filterSlashItems(items, 'Use').map((item) => item.name), ['use', 'user', 'figma:use', 'reuse', 'other']);
  assert.equal(filterSlashItems(items, ''), items);
});

test('a pick replaces what was typed and keeps the rest', () => {
  assert.deepEqual(applySlash('/sim', 0, 'simplify'), { text: '/simplify ', caret: 10 });
  assert.deepEqual(applySlash(' /sim the parser', 1, 'simplify'), { text: ' /simplify the parser', caret: 11 });
});
