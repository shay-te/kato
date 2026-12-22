// Claude CLI slash commands that actually work through kato's transport.
//
// Kato talks to the CLI over `claude -p --output-format stream-json
// --input-format stream-json`, which is NOT the interactive REPL. Most slash
// commands are REPL-only and answer "<command> isn't available in this
// environment." — verified against CLI 2.1.179 by sending each one down this
// exact transport:
//
//   work        /compact  /clear  /context  /cost  /usage
//   2.1.353     /code-review (also /review)
//   refuse      /status /help /model /memory /agents /mcp /rewind
//               /permissions /output-style /config /export /doctor
//               /add-dir /vim /bug
//   unknown     /todos
//
// So this list is the working set, not the CLI's full menu. Offering the
// others would be a dropdown that mostly answers "not available here", which
// is worse than not offering them: it reads as kato being broken.
//
// Custom project commands (`.claude/commands/*.md`) still work — type them.

const CLAUDE_REVIEW = {
  command: '/code-review',
  description: 'Ask Claude Code to review the current diff once. Type /code-review followed by a branch, path or PR number to change the target.',
};
const CODEX_REVIEW = {
  command: '/review',
  description: 'Run one read-only Codex review of staged, unstaged and untracked changes. Type /review --base main to compare branches.',
};

export function isNativeReview(text) {
  const command = text.split(/\s+/, 1)[0];
  return command === CLAUDE_REVIEW.command || command === CODEX_REVIEW.command;
}

export function commandsForBackend(agentBackend) {
  const backend = String(agentBackend || '').trim().toLowerCase();
  if (backend === 'codex') { return [CODEX_REVIEW, ...SESSION_COMMANDS]; }
  if (!backend || backend === 'claude') { return CLAUDE_COMMANDS; }
  const reason = 'Native code review is available in Claude and Codex chats. Switch to one of those tabs to review changes.';
  return [{ ...CLAUDE_REVIEW, disabledReason: reason }, ...SESSION_COMMANDS];
}

const SESSION_COMMANDS = [
  {
    command: '/compact',
    label: 'Compact',
    description:
      'Summarise the conversation so far and continue in the SAME session. '
      + 'Use it when the context bar runs low — kato never does this on its own.',
  },
  {
    command: '/context',
    label: 'Context',
    description: 'Print a breakdown of what is filling the context window.',
  },
  {
    command: '/cost',
    label: 'Cost',
    description: 'Show token spend for this session.',
  },
  {
    command: '/usage',
    label: 'Usage',
    description: 'Show plan usage and limits for your account.',
  },
  {
    command: '/clear',
    label: 'Clear',
    description:
      'Wipe the conversation history and keep working in the same session. '
      + 'The agent forgets everything above this point — it cannot be undone.',
    destructive: true,
  },
];

export const CLAUDE_COMMANDS = [CLAUDE_REVIEW, ...SESSION_COMMANDS];
