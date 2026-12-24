import assert from 'node:assert/strict';
import test from 'node:test';

import { otherSkillGroups, skillResults, skillTimes } from './skillText.js';

test('only the times that are known are shown', () => {
  const now = 1_000_000;
  assert.deepEqual(
    skillTimes({ updated_at: now - 7200, checked_at: now + 5, changed_at: null }, now).map((time) => time.text),
    ['Updated 2h ago', 'Checked just now'],
  );
});

test('skills kato did not add are grouped by where they came from', () => {
  const skills = [
    { name: 'a', source: 'github', source_label: 'o/r' },
    { name: 'figma:x', source: 'plugin', source_label: 'Plugin figma' },
    { name: 'mine', source: 'folder', source_label: 'Added by hand' },
    { name: 'figma:y', source: 'plugin', source_label: 'Plugin figma' },
  ];
  assert.deepEqual(otherSkillGroups(skills).map(([label, list]) => [label, list.length]),
    [['Added by hand', 1], ['Plugin figma', 2]]);
  assert.deepEqual(otherSkillGroups(null), []);
});

test('a run says what happened to every skill, failures apart', () => {
  assert.deepEqual(skillResults([
    { name: 'a', status: 'updated' }, { name: 'b', status: 'newest' }, { name: 'c', error: 'gone' }, { name: 'd', status: 'added' },
  ]), { done: 'Added d. Updated a to the newest version. Already the newest: b.', failed: ['c: gone'] });
});

test('the day a skill was added comes first, as a date', () => {
  const at = new Date(2026, 11, 24, 12).getTime() / 1000;
  const [added, updated] = skillTimes({ added_at: at, updated_at: at + 60 }, at + 120);
  assert.match(added.text, /^Added .*2026/);
  assert.match(added.text, /24/);
  assert.match(updated.text, /^Updated /);
});
