# Environment Reference — kato

The list below catalogs every environment key kato reads (set them in the Settings UI → `~/.kato/settings.json`, or export them in your shell). For provider-specific setup snippets see [readmeIssuePlatforms.md](readmeIssuePlatforms.md) and [readmeOpenHands.md](readmeOpenHands.md).

## Ticket And Repository

| Variable | What it does |
| --- | --- |
| `KATO_ISSUE_PLATFORM` | Selects the active issue platform. Supported values are `youtrack`, `jira`, `github`, `gitlab`, `bitbucket`, and `local` — no tracker: every task is created in kato's New task tab, and no tracker keys are needed. Unset means `youtrack`. |
| `KATO_AGENT_BACKEND` | Selects the active agent backend. Supported values are `openhands` (default) and `claude`. |
| `YOUTRACK_API_BASE_URL` | YouTrack API base URL. |
| `YOUTRACK_API_TOKEN` | YouTrack API token. |
| `YOUTRACK_PROJECT` | YouTrack project key used to fetch tasks. |
| `YOUTRACK_ASSIGNEE` | YouTrack assignee to scan for tasks. |
| `YOUTRACK_PROGRESS_STATE_FIELD` | YouTrack field used for the in-progress transition. |
| `YOUTRACK_PROGRESS_STATE` | YouTrack value used for the in-progress transition. |
| `YOUTRACK_REVIEW_STATE_FIELD` | YouTrack field used for the review transition. |
| `YOUTRACK_REVIEW_STATE` | YouTrack value used for the review transition. |
| `YOUTRACK_DONE_STATE_FIELD` | YouTrack field used for the done transition (the forget dialog’s “this task is done” checkbox). |
| `YOUTRACK_DONE_STATE` | YouTrack value used for the done transition. Operator-triggered only — kato never closes a ticket on its own. |
| `YOUTRACK_ISSUE_STATES` | YouTrack issue states that qualify for processing. |
| `JIRA_API_BASE_URL` | Jira API base URL. |
| `JIRA_API_TOKEN` | Jira API token. |
| `JIRA_EMAIL` | Jira user email for authentication. |
| `JIRA_PROJECT` | Jira project key used to fetch tasks. |
| `JIRA_ASSIGNEE` | Jira assignee to scan for tasks. |
| `JIRA_PROGRESS_STATE_FIELD` | Jira field used for the in-progress transition. |
| `JIRA_PROGRESS_STATE` | Jira value used for the in-progress transition. |
| `JIRA_REVIEW_STATE_FIELD` | Jira field used for the review transition. |
| `JIRA_REVIEW_STATE` | Jira value used for the review transition. |
| `JIRA_DONE_STATE_FIELD` | Jira field used for the done transition (the forget dialog’s “this task is done” checkbox). |
| `JIRA_DONE_STATE` | Jira value used for the done transition. Operator-triggered only — kato never closes a ticket on its own. |
| `JIRA_ISSUE_STATES` | Jira issue states that qualify for processing. |
| `GITHUB_API_BASE_URL` | GitHub API base URL. On a self-hosted GitHub, also how Kato recognises that host for pull requests. |
| `GITHUB_API_TOKEN` | GitHub API token. Also used for GitHub git push and PR creation when needed. |
| `GITHUB_OWNER` | GitHub repository owner used to scope issues. |
| `GITHUB_REPO` | GitHub repository name used to scope issues. |
| `GITHUB_ASSIGNEE` | GitHub assignee to scan for tasks. |
| `GITHUB_PROGRESS_STATE_FIELD` | GitHub Issues field used for the in-progress transition. |
| `GITHUB_PROGRESS_STATE` | GitHub Issues value used for the in-progress transition. |
| `GITHUB_REVIEW_STATE_FIELD` | GitHub Issues field used for the review transition. |
| `GITHUB_REVIEW_STATE` | GitHub Issues value used for the review transition. |
| `GITHUB_DONE_STATE_FIELD` | GitHub Issues field used for the done transition (the forget dialog’s “this task is done” checkbox). |
| `GITHUB_DONE_STATE` | GitHub Issues value used for the done transition. Operator-triggered only — kato never closes a ticket on its own. |
| `GITHUB_ISSUE_STATES` | GitHub Issues states that qualify for processing. |
| `GITLAB_API_BASE_URL` | GitLab API base URL. On a self-hosted GitLab, also how Kato recognises that host for pull requests. |
| `GITLAB_API_TOKEN` | GitLab API token. Also used for GitLab git push and merge request creation when needed. |
| `GITLAB_PROJECT` | GitLab project path used to scope issues. |
| `GITLAB_ASSIGNEE` | GitLab assignee to scan for tasks. |
| `GITLAB_PROGRESS_STATE_FIELD` | GitLab Issues field used for the in-progress transition. |
| `GITLAB_PROGRESS_STATE` | GitLab Issues value used for the in-progress transition. |
| `GITLAB_REVIEW_STATE_FIELD` | GitLab Issues field used for the review transition. |
| `GITLAB_REVIEW_STATE` | GitLab Issues value used for the review transition. |
| `GITLAB_DONE_STATE_FIELD` | GitLab Issues field used for the done transition (the forget dialog’s “this task is done” checkbox). |
| `GITLAB_DONE_STATE` | GitLab Issues value used for the done transition. Operator-triggered only — kato never closes a ticket on its own. |
| `GITLAB_ISSUE_STATES` | GitLab Issues states that qualify for processing. |
| `BITBUCKET_API_BASE_URL` | Bitbucket Issues API base URL. |
| `BITBUCKET_API_TOKEN` | Bitbucket API token. Used as the password for Bitbucket git auth and Bitbucket REST API auth. |
| `BITBUCKET_USERNAME` | Bitbucket username used for git push auth. |
| `BITBUCKET_API_EMAIL` | Atlassian account email used for Bitbucket REST API auth with API tokens. |
| `BITBUCKET_WORKSPACE` | Bitbucket workspace used to scope issues. |
| `BITBUCKET_REPO_SLUG` | Bitbucket repository slug used to scope issues. |
| `BITBUCKET_ASSIGNEE` | Bitbucket assignee to scan for tasks. |
| `BITBUCKET_PROGRESS_STATE_FIELD` | Bitbucket Issues field used for the in-progress transition. |
| `BITBUCKET_PROGRESS_STATE` | Bitbucket Issues value used for the in-progress transition. |
| `BITBUCKET_REVIEW_STATE_FIELD` | Bitbucket Issues field used for the review transition. |
| `BITBUCKET_REVIEW_STATE` | Bitbucket Issues value used for the review transition. |
| `BITBUCKET_DONE_STATE_FIELD` | Bitbucket Issues field used for the done transition (the forget dialog’s “this task is done” checkbox). |
| `BITBUCKET_DONE_STATE` | Bitbucket Issues value used for the done transition. Operator-triggered only — kato never closes a ticket on its own. |
| `KATO_DONE_STATES` | Comma-separated ticket states that also mean done, beside the provider's done state (e.g. `Waiting Deploy`). A plan's sub-task in one is finished (it then waits for its merge), and a ticket closed into one gets a release note. Read fresh: no restart. |
| `BITBUCKET_ISSUE_STATES` | Bitbucket Issues states that qualify for processing. |
| `AZURE_API_BASE_URL` | Azure DevOps host for every Azure Repos repository. Leave blank: each repository's own host is used (`https://dev.azure.com`, or your Azure DevOps Server). |
| `AZURE_API_TOKEN` | Azure DevOps personal access token (Code: Read & write). Used for git push over HTTPS and for pull requests and their review comments. Azure Boards is not a task provider. |
| `AZURE_USERNAME` | Sign-in name (usually the email) of the account the token belongs to — reviewers @-mention it to address kato on a pull request. |
| `REPOSITORY_ROOT_PATH` | Root folder where the agent scans for checked-out repositories. |
| `MOUNT_DOCKER_DATA_ROOT` | Host folder that holds all Docker bind-mounted data under one parent directory. |
| `KATO_IGNORED_REPOSITORY_FOLDERS` | Comma-separated folder names to exclude from repository auto-discovery. |

## Kato Runtime

| Variable | What it does |
| --- | --- |
| `OPENHANDS_BASE_URL` | Base URL for the primary OpenHands server. |
| `OPENHANDS_API_KEY` | API key for the primary OpenHands server. |
| `OPENHANDS_SKIP_TESTING` | Skips the testing validation conversation and publishes after implementation. |
| `OPENHANDS_TESTING_CONTAINER_ENABLED` | Enables the optional dedicated testing OpenHands container. |
| `OPENHANDS_TESTING_BASE_URL` | Base URL for the dedicated testing OpenHands server. |
| `OPENHANDS_TESTING_PORT` | Host port used for the optional testing container. |
| `OPENHANDS_CONTAINER_LOG_ALL_EVENTS` | Enables all OpenHands event logging inside the `openhands` container. |
| `KATO_LOG_LEVEL` | Log level for the agent app process. |
| `KATO_WORKFLOW_LOG_LEVEL` | Log level for workflow-specific logs. |
| `OPENHANDS_POLL_INTERVAL_SECONDS` | Delay between Kato conversation polling attempts. |
| `OPENHANDS_MAX_POLL_ATTEMPTS` | Maximum number of times the agent waits for an Kato conversation result. |
| `OPENHANDS_TASK_SCAN_INTERVAL_SECONDS` | Delay between task scan cycles. |
| `KATO_FAILURE_EMAIL_ENABLED` | Enables failure notification emails. |
| `KATO_FAILURE_EMAIL_TEMPLATE_ID` | Template id used for failure notification emails. |
| `KATO_FAILURE_EMAIL_TO` | Recipient address for failure notification emails. |
| `KATO_FAILURE_EMAIL_SENDER_NAME` | Sender name for failure notification emails. |
| `KATO_FAILURE_EMAIL_SENDER_EMAIL` | Sender email for failure notification emails. |
| `KATO_COMPLETION_EMAIL_ENABLED` | Enables completion notification emails. |
| `KATO_COMPLETION_EMAIL_TEMPLATE_ID` | Template id used for completion notification emails. |
| `KATO_COMPLETION_EMAIL_TO` | Recipient address for completion notification emails. |
| `KATO_COMPLETION_EMAIL_SENDER_NAME` | Sender name for completion notification emails. |
| `KATO_COMPLETION_EMAIL_SENDER_EMAIL` | Sender email for completion notification emails. |
| `EMAIL_CORE_LIB_SEND_IN_BLUE_API_KEY` | SendInBlue API key used by `email-core-lib`. |
| `SLACK_WEBHOOK_URL_ERRORS_EMAIL` | Slack webhook used by `email-core-lib` error reporting. |

The `openhands` container reuses the same `OPENHANDS_LLM_*` and `AWS_*` values from the shared `.env` file, so the Bedrock configuration is defined once. `OPENHANDS_CONTAINER_LOG_ALL_EVENTS` is the only service-specific override for that container.

## OpenHands Container

| Variable | What it does |
| --- | --- |
| `OPENHANDS_PORT` | Host port exposed for the OpenHands container. |
| `OPENHANDS_LOG_LEVEL` | OpenHands container log level. |
| `OH_SECRET_KEY` | OpenHands secret key used to persist secrets safely across restarts. |
| `OPENHANDS_STATE_DIR` | Host path for OpenHands state storage. |
| `OPENHANDS_WEB_URL` | Public URL that OpenHands should advertise. |
| `OPENHANDS_RUNTIME` | Runtime backend used by OpenHands. |
| `KATO_AGENT_SERVER_IMAGE_REPOSITORY` | Agent server image repository used by the OpenHands container. |
| `KATO_AGENT_SERVER_IMAGE_TAG` | Agent server image tag used by the OpenHands container. |
| `OPENHANDS_SSH_AUTH_SOCK_HOST_PATH` | Host SSH agent socket path forwarded into Docker for SSH git remotes. |

## OpenHands LLM

| Variable | What it does |
| --- | --- |
| `OPENHANDS_LLM_MODEL` | Primary OpenHands model name. |
| `OPENHANDS_LLM_API_KEY` | API key for the primary OpenHands model. |
| `OPENHANDS_LLM_BASE_URL` | Optional custom base URL for the primary OpenHands model. OpenRouter typically uses `https://openrouter.ai/api/v1`. |
| `OPENHANDS_MODEL_SMOKE_TEST_ENABLED` | Runs an extra startup model smoke test during connection validation. |
| `OPENHANDS_TESTING_LLM_MODEL` | Model name used by the dedicated testing OpenHands server. |
| `OPENHANDS_TESTING_LLM_API_KEY` | API key used by the dedicated testing OpenHands server. |
| `OPENHANDS_TESTING_LLM_BASE_URL` | Base URL used by the dedicated testing OpenHands server. OpenRouter testing models should use `https://openrouter.ai/api/v1`. |
| `OPENHANDS_LLM_API_VERSION` | Optional API version passed through to the OpenHands LLM config. |
| `OPENHANDS_LLM_NUM_RETRIES` | Optional LLM retry count passed through to OpenHands. |
| `OPENHANDS_LLM_TIMEOUT` | Optional LLM timeout passed through to OpenHands. |
| `OPENHANDS_LLM_DISABLE_VISION` | Optional OpenHands flag to disable vision features. |
| `OPENHANDS_LLM_DROP_PARAMS` | Optional OpenHands flag for dropping unsupported model params. |
| `OPENHANDS_LLM_CACHING_PROMPT` | Optional caching prompt passed through to OpenHands. |
| `AWS_ACCESS_KEY_ID` | AWS access key for Bedrock-backed models or AWS auth in Docker. |
| `AWS_SECRET_ACCESS_KEY` | AWS secret key for Bedrock-backed models or AWS auth in Docker. |
| `AWS_REGION_NAME` | AWS region used for Bedrock-backed models or AWS auth in Docker. |
| `AWS_SESSION_TOKEN` | Optional AWS session token for temporary Bedrock credentials. |
| `AWS_BEARER_TOKEN_BEDROCK` | Bedrock bearer token alternative to AWS access keys. |

## Claude CLI Backend

| Variable | What it does |
| --- | --- |
| `KATO_CLAUDE_BINARY` | Path to (or PATH name of) the Claude Code CLI binary. Defaults to `claude`. |
| `KATO_CLAUDE_MODEL` | Optional model id passed via `--model` (e.g. `claude-opus-4-7`). Empty uses the CLI default. |
| `KATO_CLAUDE_MAX_TURNS` | Optional cap on agent turns per task, passed via `--max-turns`. Empty means no cap. |
| `KATO_CLAUDE_EFFORT` | Optional reasoning depth passed via `--effort` (`low`/`medium`/`high`/`xhigh`/`max`). Empty leaves Claude on its built-in default. |
| `KATO_CLAUDE_DEFAULT_MODE` | The mode a task starts in until you pick another in the composer: empty = Edit automatically, `default` = Manual, `explain`, `plan`, or `bypassPermissions` = Auto. Covers the chat and the autonomous run. Tasks tagged `kato:wait-planning` still start in Plan, and a task you already picked a mode for keeps it. Settings → Claude agent; applies from the next message. |
| `KATO_CLAUDE_ALLOWED_TOOLS` | Comma-separated allowlist passed via `--allowedTools`. |
| `KATO_CLAUDE_DISALLOWED_TOOLS` | Comma-separated denylist passed via `--disallowedTools`. |
| `KATO_CLAUDE_BYPASS_PERMISSIONS` | When `true`, kato runs Claude with `--permission-mode bypassPermissions` (no per-tool prompts) inside the hardened Docker sandbox. When `false` (the default), kato runs in `acceptEdits` mode and routes any permission asks back over the planning UI. Refused under root, refused under CI/Docker/cron (no TTY for confirmation), and double-prompted on the terminal at every interactive startup. See [BYPASS_PROTECTIONS.md](BYPASS_PROTECTIONS.md). |
| `KATO_CLAUDE_TIMEOUT_SECONDS` | Idle limit: how long a task kato started may go with no output before kato gives up on it. Defaults to 1800. Minimum 60. Waiting for your approval does not count. |
| `KATO_CLAUDE_MAX_RUN_SECONDS` | The most a task kato started may run in total. Defaults to 28800 (8 hours). Waiting for your approval does not count. |
| `KATO_LID_AWAKE_ENABLED` | Keep running with the lid closed. Defaults to off. Mac and Windows need `kato lid-awake setup` once. Read fresh, no restart. |
| `KATO_LID_AWAKE_HEARTBEAT_PATH` | Where the heartbeat file lives. Defaults to `~/.kato/lid-awake.heartbeat`. Set it before running `kato lid-awake setup`: the watchdog stores this path. |
| `KATO_CLAUDE_MODEL_SMOKE_TEST_ENABLED` | Runs a small `claude -p` prompt during startup validation. Off by default. |
| `KATO_LESSONS_PATH` | Path to the lessons document or [shared skills index](docs-site/docs/skills.md). Defaults to `KATO_WORKSPACES_ROOT/lessons.md`. |
| `KATO_SKILLS_DIR` | Shared Markdown folder for index links, including product and repository skills. Defaults to `skills/` beside the index. Restart Kato after changing it. |
| `KATO_AUTO_PUSH_SKILLS_ON_DONE` | When enabled, Done can commit and push Markdown changes in the custom skills checkout to its configured upstream. This includes product overviews. Off by default. |
| `KATO_RELEASE_NOTES_ENABLED` | Keep release notes: a dated line per task that reaches Done ("Finish & forget" with done ticked, the plan board's "Count as done", or a ticket closed in YouTrack / Jira). Default on. Read fresh on every write — no restart. |
| `KATO_RELEASE_NOTES_PATH` | The release-notes markdown file. Empty = `~/.kato/release-notes.md`. Refused inside `KATO_WORKSPACES_ROOT` (a file there would be committed with a task). |
| `KATO_RELEASE_NOTES_DESTINATION` | `file` (default) or `file_and_google_doc`: also copy the file into a Google Doc after each new entry. The Doc is a read-only copy; task titles and summaries leave the machine. |
| `KATO_RELEASE_NOTES_GOOGLE_DOC_URL` | The Google Doc the notes are copied into. Share it with the service account's email as an Editor. |
| `KATO_RELEASE_NOTES_GOOGLE_CREDENTIALS_PATH` | JSON key file of the Google service account that writes the Doc (Google Drive API enabled in its project). |
| `KATO_TASK_PUBLISH_MAX_RETRIES` | Retries for the publish step (per-repo PR creation + the move-to-review transition). Implementation work is not re-run. Defaults to `2` (up to 3 attempts) with exponential backoff. |
| `KATO_TASK_COMMENTS_ENABLED` | Whether comments on the ticket (YouTrack/Jira/GitHub/GitLab/Bitbucket issues) are folded into the task the agent works from. **Off by default** — the agent sees only the ticket description. Set to `true` to opt in. |
| `KATO_TASK_COMMENTS_REQUIRE_MENTION` | Only meaningful when the above is on. `true` (default) takes a ticket comment ONLY when it `@mentions` the kato user — a comment tagging nobody, or tagging someone else, never becomes an instruction. `false` restores the older, looser rule (take everything except comments tagging other people). Kato's mention identity is the configured `assignee`; when that is unset or an alias (`me`, `currentUser()`) it is resolved from the platform's current-user endpoint, and if it cannot be resolved the strict rule takes **no** comments rather than guessing. |
| `KATO_REVIEW_COMMENTS_ENABLED` | Master switch for the **pull-request review-comment** loop (Bitbucket/GitHub/GitLab). **On by default.** Set to `false` and kato makes no comment-polling call to the git host at all, refuses to start a review-fix batch that was already queued, and — when flipped from the Settings UI — terminates the review-comment run already in flight (the same teardown as the Stop button, so no workspace restore and no retry). Read fresh from `~/.kato/settings.json` on every check, so it applies **immediately, without a restart**. Does not affect ticket pickup, ticket comments (`KATO_TASK_COMMENTS_ENABLED`), or the diff comments you write in kato's own Files tab. |
| `KATO_REVIEW_COMMENTS_REQUIRE_MENTION` | **On by default.** Kato acts on a pull-request review comment ONLY when it `@mentions` kato's own user, and ignores every other comment on the PR — including ones that tag nobody, which are reviewers talking to each other. Set to `false` for the older, looser rule (act on everything except comments tagging someone else). Kato's mention identity is its code-host login (`BITBUCKET_USERNAME` / `GITHUB_ASSIGNEE` / …) plus the ticket-platform assignee — so you tag *that* account, which is why a dedicated kato user is worth setting up (see readmeIssuePlatforms.md). **Fails closed:** if that identity can't be resolved, no mention can match and kato answers nothing. Read fresh on every check — applies immediately, no restart. |
| `KATO_WORKSPACE_REVIEW_TTL_SECONDS` | How long a workspace in `review` state persists before the cleanup loop deletes it, regardless of whether the ticket is still in the review bucket. Default `3600` (1 hour). Set to `0` to disable TTL-based cleanup (legacy behavior: workspace persists until the ticket leaves both assigned and review). Review-comment processing for cleaned tickets re-clones on demand. |
| `KATO_SANDBOX_AUDIT_REQUIRED` | Refuse the spawn when the sandbox audit log cannot be written, instead of proceeding unaudited. |
| `AGENT_SANDBOX_MAX_CONTAINER_SECONDS` | Ceiling on how long ONE sandbox container may live. Default `8h`; `0` disables. A wedged agent otherwise holds its workspace mount and credentials open indefinitely, and nothing notices because nothing died. |
| `AGENT_SANDBOX_EGRESS_PROXY_IP` | Set by kato INTO the container — not something an operator configures. Carries the address of that task's SNI-pinning egress proxy: the in-container firewall then permits TCP/443 to that address only, and disables DNS entirely (with egress proxy-pinned there is nothing left to resolve). |

The active issue provider comes from `kato.issue_platform`, which defaults to `youtrack`.
Issue states can be configured directly in `.env` with `YOUTRACK_ISSUE_STATES`, `JIRA_ISSUE_STATES`, `GITHUB_ISSUE_STATES`, `GITLAB_ISSUE_STATES`, and `BITBUCKET_ISSUE_STATES`.
The review-state target also comes from the active provider config:
- YouTrack uses `kato.youtrack.review_state_field` and `kato.youtrack.review_state`.
- Jira uses `kato.jira.review_state_field` and `kato.jira.review_state`.
- GitHub Issues uses `kato.github_issues.review_state_field` and `kato.github_issues.review_state`.
- GitLab Issues uses `kato.gitlab_issues.review_state_field` and `kato.gitlab_issues.review_state`.
- Bitbucket Issues uses `kato.bitbucket_issues.review_state_field` and `kato.bitbucket_issues.review_state`.
Processed task state, processed review-comment ids, and pull-request comment context are kept in memory during a run so the agent can skip already-completed work and poll for new review comments without writing local state.
If email notifications are enabled, install the optional dependency set with `python -m pip install -e ".[notifications]"`.
The email body text comes from [`completion_email.j2`](kato_core_lib/templates/email/completion_email.j2) and [`failure_email.j2`](kato_core_lib/templates/email/failure_email.j2), rendered with Jinja2 template variables at runtime.
The Hydra config is registered through [`hydra_plugins/kato/kato_searchpath.py`](hydra_plugins/kato/kato_searchpath.py), so standard Hydra overrides work. Example:

```bash
python -m kato_core_lib.main kato.retry.max_retries=7
```

## Direct Amazon Bedrock backend

Open **Settings → Agents → Amazon Bedrock**. Enter an **Amazon Bedrock model**,
turn on **Enable Bedrock chat**, and restart Kato. Task chats then show an
**Amazon Bedrock** tab. Set `KATO_BEDROCK_ENABLED=true` and
`KATO_BEDROCK_MODEL=<model ID or inference profile ID>` for the equivalent
environment configuration.

To use Bedrock for unattended ticket work as well, select `bedrock` under
**Settings → General → Agent backend** (`KATO_AGENT_BACKEND=bedrock`).

Choose **Default chat for new tasks** in **Settings → General** to open new
manual chats on Claude, Amazon Bedrock, or GPT through Codex. Enable the
corresponding chat tab first. When the configured model is unavailable,
Kato can prepare the task workspace so you can pick an available chat.


Choose a model that supports Converse with client-side tools. A model copied
from OpenHands may include a `bedrock/` prefix, which is removed before the
request. Set `AWS_REGION`
or `AWS_REGION_NAME` and configure AWS credentials through the AWS SDK credential
chain or `AWS_BEARER_TOKEN_BEDROCK`. The credentials need `bedrock:InvokeModel`
for the configured model. See the [Bedrock provider notes](bedrock_core_lib/README.md)
for tool and transcript behavior.
