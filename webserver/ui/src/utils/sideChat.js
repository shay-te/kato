// A side chat's id is `<task>~chat<n>`: another chat on the same task, with its
// own session, working in the task's folder. The server's rule is
// kato_core_lib/helpers/side_chat_utils.py.
import { createPreferenceStore } from './createPreferenceStore.js';
import { MAX_TAB_NAME_LENGTH } from './taskTabNames.js';

const SIDE_CHAT_ID = /^(.+)~chat([1-9][0-9]*)$/;

export function sideChatId(taskId, number) {
  return `${taskId}~chat${number}`;
}

// The task a chat belongs to: itself, unless it is a side chat.
export function owningTask(chatId) {
  const match = SIDE_CHAT_ID.exec(String(chatId || ''));
  return match ? match[1] : String(chatId || '');
}

// The operator's own names, by chat id. Kept when the tab is closed, as the
// chat is.
export const sideChatNames = createPreferenceStore({
  key: 'kato.sideChatNames.v1',
  defaults: {},
  coerce: (parsed) => Object.fromEntries(Object.entries(parsed)
    .map(([id, name]) => [id, String(name || '').trim().slice(0, MAX_TAB_NAME_LENGTH)])
    .filter(([, name]) => name)),
});

// A blank name goes back to the default one.
export function renameSideChat(chatId, name) {
  sideChatNames.write({ ...sideChatNames.read(), [chatId]: name });
}

export function forgetSideChatNames(taskIds) {
  const gone = new Set(taskIds);
  sideChatNames.write(Object.fromEntries(Object.entries(sideChatNames.read())
    .filter(([id]) => !gone.has(owningTask(id)))));
}

// How a chat is named to the operator. The main chat is the task's first, so
// side chat 1 of UNA-1230 reads as "UNA-1230-2" until it is renamed.
export function chatName(chatId) {
  const match = SIDE_CHAT_ID.exec(String(chatId || ''));
  if (!match) { return String(chatId || ''); }
  return sideChatNames.read()[chatId] || `${match[1]}-${Number(match[2]) + 1}`;
}
