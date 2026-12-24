import assert from 'node:assert/strict';
import test from 'node:test';

import { filterSkills, latestAgentSkills } from './agentSkills.js';

const init = (skills) => ({ raw: { type: 'system', subtype: 'init', skills } });

test('no init yet is null, not an empty list', () => {
  assert.equal(latestAgentSkills(undefined), null);
  assert.equal(latestAgentSkills([{ raw: { type: 'assistant' } }, { raw: { type: 'system', subtype: 'preflight' } }]), null);
});

test('the NEWEST init wins, sorted, without blanks or repeats', () => {
  const events = [
    init(['old-skill']),
    { raw: { type: 'assistant' } },
    init(['simplify', 'figma:figma-use', ' ', 'simplify', 42, 'deep-research']),
    { raw: { type: 'result' } },
  ];
  assert.deepEqual(latestAgentSkills(events), ['deep-research', 'figma:figma-use', 'simplify']);
  assert.deepEqual(latestAgentSkills([init(undefined)]), []);
});

test('a search matches every word anywhere in the name, a leading slash ignored', () => {
  const skills = ['deep-research', 'figma:figma-use', 'figma:figma-spec', 'simplify'];
  assert.deepEqual(filterSkills(skills, ''), skills);
  assert.deepEqual(filterSkills(skills, '/FIG use'), ['figma:figma-use']);
  assert.deepEqual(filterSkills(skills, 'nothing'), []);
});
