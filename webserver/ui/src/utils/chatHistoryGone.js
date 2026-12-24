import { CLAUDE_EVENT } from '../constants/claudeEvent.js';
import { isNewerPrompt } from './safeguardError.js';

// Claude's own words, when it answers too late for the send to fail on them.
const NOT_FOUND = /^No conversation found with session ID:/;

// Is this agent's chat known to be deleted? Read off the error in the chat
// itself, so "Start new chat" is there whenever the error is (it used to be
// component state, lost on leaving the task and coming back). A newer prompt
// makes it stale; a new chat clears the entries.
export function chatHistoryIsGone(entries, agentBackend) {
  const list = Array.isArray(entries) ? entries : [];
  for (let i = list.length - 1; i >= 0; i -= 1) {
    if (list[i]?.historyGoneFor !== undefined) { return list[i].historyGoneFor === agentBackend; }
    const raw = list[i]?.raw;
    if (raw?.type === CLAUDE_EVENT.RESULT) {
      return raw.is_error === true && [raw.result, ...(raw.errors || [])].some((text) => NOT_FOUND.test(text || ''));
    }
    if (isNewerPrompt(list[i])) { return false; }
  }
  return false;
}
