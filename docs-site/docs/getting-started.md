---
sidebar_position: 3
title: Get started
---

# Get started

Kato runs locally and opens a planning UI in your browser. You'll need
**Python 3**, **Git**, and a coding-agent CLI on PATH (the `claude` CLI for the
default Claude backend).

## 5-minute start

```bash
git clone <this-repo>
cd kato

kato bootstrap     # one-time: Python venv + dependencies
kato configure     # interactive wizard for your .env (ticket platform, repos, LLM)
kato doctor        # checks your config is valid
kato up            # starts kato + opens the planning UI in your browser
```

`kato` is the single operator entry point. Other handy subcommands:

```bash
kato test          # run the test suite
kato doctor        # validate connections, credentials, sandbox readiness
```

## What you configure

The `kato configure` wizard writes a `.env` with:

- **Ticket platform** — YouTrack / Jira / GitHub / GitLab / Bitbucket, plus the
  `assignee` Kato scans for. (Leave it as your bot user, or `me`/`currentUser()`
  — Kato resolves your real identity so the @-mention filter still works.)
- **Repositories** — either an explicit list, or a `REPOSITORY_ROOT_PATH` that
  Kato walks to auto-discover `.git` folders. You approve which repos Kato may
  touch from the UI.
- **Agent backend** — `claude` (default) or `openhands`, plus the model
  alias (`opus` / `sonnet` / `haiku`) which always tracks the latest.

Settings made in the UI persist to `~/.kato/settings.json`; `.env` is the
read-only fallback (precedence: shell env > `settings.json` > `.env`).

## How a task flows

1. Kato scans for tickets assigned to its bot user.
2. It clones each repo into an isolated per-task workspace and prepares a branch.
3. The agent implements the change; you watch the **live diff** and can comment
   to steer it.
4. When you're happy, click **Done — Push** — Kato pushes the branch, opens the
   PR, and moves the ticket to *In Review*.

## Configure the review loop

Open **Settings → Review loop**. For manual reviews, choose the reviewer
model, round limit and stages. These choices save immediately in this browser
and stay in sync with the task pane. Automatic reviews use the default model
and stages and take their round limit from the task tag.

For both kinds of review, set the timeout for each independent review or
expand **Reviewer**, **Fixer**, **Self-check** or **Testing** instructions.
Use **View built-in prompt** to see an example with placeholder task data.
Add up to 4,000 characters per stage and click **Save**. Clear a field and
save to restore the built-in behavior.

Kato saves these settings locally in `~/.kato/settings.json` by default.
The timeout applies to the next review. New and resumed loops use the saved
instructions. Only the corresponding stage receives each addition, so keep
secrets out of the text you send to the model.

## Review follow-up edits

The `kato:review-loop` tag requests one automatic review loop per task. The
initial loop can still run several rounds. After that, you can keep making
changes in chat without triggering another loop, even after restarting Kato.

Use **Review loop** to run another review, or click **Done** when you're
ready to publish. Autopilot waits for you on follow-up edits because the
earlier review covered a different version of the code.

## Run a native code review in chat

Open **/ (Actions)** in any Claude or Codex task chat, or type the command
in the message box. The menu runs one review and leaves your draft in place.
It does not start Kato's Review Loop or publish changes.

| Chat | Menu command | What it reviews |
| --- | --- | --- |
| Claude Code | `/code-review` | Claude's current diff. Type `/code-review high main` to specify effort and a branch. |
| Codex | `/review` | Staged, unstaged and untracked changes in the chat's current repository. Type `/review --base main` for a branch comparison or `/review --commit <sha>` for one commit. |

Codex also accepts `/code-review` in Kato. The review runs in a separate,
read-only process. Findings appear in the chat, and your next message resumes
the original conversation. Quote the findings you want Codex to act on.

## Finish a split task

Subtasks merge into the main task's branch. A finished Plan board means the
subtasks are complete or cancelled. The main task keeps its own ticket status,
even with Autopilot enabled. Review the combined changes and click **Done** in
the main task's header to open its pull request and move it to *In Review*.

The task menu keeps subtasks under their main task. If a status filter matches
the main task or any subtask, the menu shows the whole group. Pinning a subtask
moves it to the top of that group. The **Delete tasks** dialog filters each
ticket individually.

## Open a task terminal

Open the right pane in the task header, then click the **>_** icon (**New terminal tab**).
Each tab starts a separate shell in the task's workspace. You can switch tasks,
hide the pane, or open a file without interrupting the shell. Close the tab
to end the session. Reloading the page ends all terminal sessions in that page.

Kato remembers whether the right pane was open for each task in this browser.
After a reload or restart, an open pane starts with a blank **Browser** tab.
Web addresses, local previews and shell sessions stay out of the saved layout.

On macOS and Linux, Kato uses your shell. On Windows it uses PowerShell
through ConPTY, with cmd.exe as a fallback. Windows installations need the
webserver's Windows-only dependency, pywinpty. An install made before the
terminal existed lacks it: the terminal tab says so, and
`pip install -e ./webserver` (with kato's Python) adds it.

Use this feature on a trusted, single-user computer. Commands run with the
permissions of the account running Kato and can access files outside the
task folder. Agent approval rules do not apply to commands you type.
Keep the server on loopback and avoid forwarding its port.

## Follow background work

Open **Agent map** below Claude's message box. Its badge counts all active
background tasks, including subagents and shell commands. Each row shows the
status, elapsed time when available, and latest reported progress. Select a
row to read details or stop that task. This view relies on Claude's background
events. Other providers may have no activity to display.

Next: [Approvals](./approvals) and [Security](./security).
