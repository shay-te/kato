import { CLAUDE_EVENT, CLAUDE_SYSTEM_SUBTYPE } from '../constants/claudeEvent.js';

// The skills this chat's agent can run, as the Claude CLI lists them in its
// own ``system/init`` event (the operator's, the repository's and plugins'
// skills, e.g. ``figma:figma-use``). Typed as ``/<skill> …`` they run over
// kato's transport like in the terminal. ``null`` = no init seen yet (the
// agent has not started in this tab), never "no skills".
export function latestAgentSkills(events) {
  const list = Array.isArray(events) ? events : [];
  for (let index = list.length - 1; index >= 0; index -= 1) {
    const raw = list[index]?.raw;
    if (raw?.type === CLAUDE_EVENT.SYSTEM && raw.subtype === CLAUDE_SYSTEM_SUBTYPE.INIT) {
      const names = Array.isArray(raw.skills) ? raw.skills : [];
      const clean = names.filter((name) => typeof name === 'string' && name.trim()).map((name) => name.trim());
      return [...new Set(clean)].sort((a, b) => a.localeCompare(b));
    }
  }
  return null;
}

// "fig use", "/figma-use" and "FIGMA" all find figma:figma-use.
export function filterSkills(skills, query) {
  const words = String(query || '').toLowerCase().replace(/^\//, '').split(/\s+/).filter(Boolean);
  if (!words.length) { return skills; }
  return skills.filter((name) => words.every((word) => name.toLowerCase().includes(word)));
}
