import { formatRelativeTime } from './relativeTime.js';

// The day a skill was added here, then when it was updated, last checked, and
// last changed on GitHub, as ``[{text, title}]`` (the title is the exact time).
export function skillTimes(skill, nowSeconds) {
  const times = [
    ['Updated', skill.updated_at],
    ['Checked', skill.checked_at],
    ['Changed on GitHub', skill.changed_at],
  ].filter(([, at]) => Number(at) > 0).map(([word, at]) => ({
    text: `${word} ${formatRelativeTime(Math.max(0, nowSeconds - at))}`,
    title: new Date(at * 1000).toLocaleString(),
  }));
  if (!(Number(skill.added_at) > 0)) { return times; }
  const added = new Date(skill.added_at * 1000);
  const day = added.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
  return [{ text: `Added ${day}`, title: added.toLocaleString() }, ...times];
}

// Skills kato did not add, by where they came from: ``[[label, skills], …]``.
export function otherSkillGroups(skills) {
  const groups = new Map();
  for (const skill of skills || []) {
    if (skill.source === 'github') { continue; }
    groups.set(skill.source_label, [...(groups.get(skill.source_label) || []), skill]);
  }
  return [...groups].sort(([a], [b]) => a.localeCompare(b));
}

// What a run of adds / updates did: ``{done, failed}`` in words ('' = none).
// ``results``: ``[{name, status: 'added' | 'updated' | 'newest'}]`` or ``{name, error}``.
export function skillResults(results) {
  const named = (status) => results.filter((entry) => entry.status === status).map((entry) => entry.name);
  const parts = [
    [named('added'), (names) => `Added ${names}.`],
    [named('updated'), (names) => `Updated ${names} to the newest version.`],
    [named('newest'), (names) => `Already the newest: ${names}.`],
  ].filter(([names]) => names.length).map(([names, say]) => say(names.join(', ')));
  return {
    done: parts.join(' '),
    failed: results.filter((entry) => entry.error).map((entry) => `${entry.name}: ${entry.error}`),
  };
}
