// A side chat's id is `<task>~chat<n>`: another chat on the same task, with its
// own session, working in the task's folder. The server's rule is
// kato_core_lib/helpers/side_chat_utils.py.
const SIDE_CHAT_ID = /^(.+)~chat([1-9][0-9]*)$/;

export function sideChatId(taskId, number) {
  return `${taskId}~chat${number}`;
}

// The main chat is the task's first, so side chat 1 reads as "Chat 2".
export function sideChatLabel(number) {
  return `Chat ${number + 1}`;
}

// The task a chat belongs to: itself, unless it is a side chat.
export function owningTask(chatId) {
  const match = SIDE_CHAT_ID.exec(String(chatId || ''));
  return match ? match[1] : String(chatId || '');
}

// How a waiting chat is named to the operator.
export function chatName(chatId) {
  const match = SIDE_CHAT_ID.exec(String(chatId || ''));
  return match ? `${match[1]} · ${sideChatLabel(Number(match[2]))}` : String(chatId || '');
}
