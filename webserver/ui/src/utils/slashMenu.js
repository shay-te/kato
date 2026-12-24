// Typing ``/`` at the start of a message pops up what can be run here: the
// chat's commands and its skills. Pure logic; MessageForm draws and wires it.

import { commandsForBackend } from '../constants/claudeCommands.js';

// Only a message that STARTS with the slash is a command, and a second slash
// makes it a path ("/Users/me"): neither "and/or" nor a path opens the popup.
export function detectSlashQuery(text, caret) {
  const before = String(text || '').slice(0, Math.max(0, Number(caret) || 0));
  const match = /^(\s*)\/([\w:.-]*)$/.exec(before);
  return match
    ? { active: true, query: match[2], start: match[1].length }
    : { active: false, query: '', start: -1 };
}

// The chat's skills as ``[{name, description}]``, null when not known yet.
// ``running`` is what the chat's own Claude listed when it last started; a skill
// added from a link since then works on the next message, so it is offered too.
// Before Claude has started, what is on this computer stands in.
export function chatSkills(running, installed) {
  if (!running && !installed) { return null; }
  const byName = new Map((installed || []).map((skill) => [skill.name, skill]));
  const names = new Set(running || []);
  for (const skill of installed || []) {
    if (skill.typed && (!running || skill.source === 'github')) { names.add(skill.name); }
  }
  return [...names]
    .sort((a, b) => a.localeCompare(b))
    .map((name) => ({ name, description: byName.get(name)?.description || '' }));
}

export function slashItems(agentBackend, skills) {
  const commands = commandsForBackend(agentBackend)
    .filter((entry) => !entry.disabledReason)
    .map((entry) => ({ name: entry.command.slice(1), description: entry.description, kind: 'command' }));
  const taken = new Set(commands.map((item) => item.name));
  const backend = String(agentBackend || '').trim().toLowerCase();
  const usable = !backend || backend === 'claude' ? skills || [] : [];
  // Skills on top: the commands also have the actions menu.
  return [
    ...usable.filter((skill) => !taken.has(skill.name)).map((skill) => ({ ...skill, kind: 'skill' })),
    ...commands,
  ];
}

// Best first: the exact name, names starting with it, a word of the name
// starting with it (``figma:use``), the name containing it, then the description.
export function filterSlashItems(items, query) {
  const needle = String(query || '').toLowerCase();
  if (!needle) { return items; }
  return items
    .map((item, order) => ({ item, order, rank: rankOf(item, needle) }))
    .filter(({ rank }) => rank < 5)
    .sort((a, b) => a.rank - b.rank || a.order - b.order)
    .map(({ item }) => item);
}

function rankOf(item, needle) {
  const name = item.name.toLowerCase();
  if (name === needle) { return 0; }
  if (name.startsWith(needle)) { return 1; }
  if (name.split(/[:_.-]/).some((word) => word.startsWith(needle))) { return 2; }
  if (name.includes(needle)) { return 3; }
  return needle.length > 2 && item.description.toLowerCase().includes(needle) ? 4 : 5;
}

// Put ``/name `` where the typed ``/query`` is, keeping what follows it.
export function applySlash(text, start, name) {
  const after = text.slice(start).replace(/^\/[\w:.-]*\s?/, '');
  const command = `${text.slice(0, start)}/${name} `;
  return { text: command + after, caret: command.length };
}
