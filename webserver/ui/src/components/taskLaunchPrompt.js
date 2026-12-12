// Match the task block emitted by the implementation and validation prompt builders.
const TASK_BLOCK = /(?:^|\n)(?:Implement task|Validate the implementation for task) ([^\r\n]+)\.\r?\n\r?\n<UNTRUSTED_WORKSPACE_FILE source="task:\1">\r?\n([\s\S]*?)\r?\n<\/UNTRUSTED_WORKSPACE_FILE>(?=\r?\n|$)/;

export function parseTaskLaunchPrompt(text) {
  const match = TASK_BLOCK.exec(text);
  if (!match) { return null; }
  const [, taskId, ticket] = match;
  const ticketText = ticket.trim();
  return { taskId, text: ticketText || `Open task ${taskId} for its details.` };
}

export function isTaskLaunchPreview(text) {
  return text.startsWith('WORKSPACE SCOPE — STRICT BOUNDARY (read this first):');
}
