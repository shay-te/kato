"""Declarative schema for every operator-editable env setting.

One source of truth the planning-UI Settings drawer renders from.
Each section becomes a tab; each field knows its type, help text,
and (for the dangerous ones) warnings. The webserver's
``/api/all-settings`` route serves this schema + the resolved
values and accepts writes for any key whose name appears here — the
schema IS the write whitelist, so a payload can't smuggle a key
the UI doesn't declare.

Field ``type``:
  * ``text``    — single-line string
  * ``secret``  — string rendered as a password input
  * ``number``  — integer / float (stored as a string in .env land)
  * ``bool``    — ``"true"`` / ``"false"``
  * ``select``  — one of ``options``
  * ``textarea`` — multi-line string (``max_length`` caps it)

Provider + repo-root keys are deliberately NOT here — they have
dedicated tabs (Task provider / Git provider / Repositories) with
custom logic (active-platform switch, path validation). Everything
else kato reads from the environment is covered below.
"""

from __future__ import annotations

import math

from agent_core_lib.helpers.command_policy import (
    CONFIGURABLE_CATEGORIES,
    CommandPolicy,
)
from bedrock_core_lib.session.wire_protocol import DEFAULT_MAX_TURNS as BEDROCK_MAX_TURNS
from kato_core_lib.helpers.chat_agent_utils import CHAT_AGENTS
from kato_core_lib.helpers.claude_model_settings_utils import CLAUDE_MODEL_KEY
from kato_core_lib.helpers.agent_git_access_utils import AGENT_GIT_STRICT_KEY
from kato_core_lib.helpers.lessons_path_utils import AUTO_PUSH_SKILLS_KEY, SHARED_SKILLS_KEY
from kato_core_lib.helpers.automation_switches_utils import (
    RUN_TESTS_KEY,
    STOP_CONTAINERS_ON_DONE_KEY,
)
from kato_core_lib.helpers.plan_mode_store import DEFAULT_MODE_CHOICES
from kato_core_lib.helpers.review_loop_guidance import REVIEW_TIMEOUT_ENV, review_loop_prompt_fields
from kato_core_lib.helpers.standing_instructions_utils import (
    STANDING_INSTRUCTIONS_KEY,
    STANDING_INSTRUCTIONS_MAX_CHARS,
)

LOG_LEVELS = ['debug', 'info', 'warning', 'error', 'critical']

# ``bool`` fields whose UNSET value means ON. The settings store has no
# concept of "not written yet" once rendered, so without this the toggle
# would draw unchecked while the code behind it defaults to enabled —
# an off-looking switch that is actually on. ``/api/all-settings`` fills
# these with ``"true"`` when nothing is stored so the picker always
# reflects what kato will really do.
DEFAULT_ON_BOOL_KEYS: frozenset[str] = frozenset({
    AGENT_GIT_STRICT_KEY,
    RUN_TESTS_KEY,
    STOP_CONTAINERS_ON_DONE_KEY,
    # On unless switched off in the code that reads them — they used to draw
    # an unchecked switch while kato ran them.
    'KATO_RELEASE_NOTES_ENABLED',
    'KATO_SECURITY_SCANNER_ENABLED',
    'KATO_ALLOW_CLI_UPGRADE',
    'KATO_REVIEW_COMMENTS_ENABLED',
    'KATO_REVIEW_COMMENTS_REQUIRE_MENTION',
    # Each per-turn chat CLI gets its tab by default (the YAML defaults are
    # "true"); without these the Enable switch drew unchecked while the tab
    # was there.
    'KATO_CODEX_ENABLED',
    'KATO_GROK_ENABLED',
    'KATO_OPENCODE_ENABLED',
})

# Action Guard posture — the per-category decision selects in the Settings UI.
# Defaults are DERIVED from the engine's secure default so the schema, the
# resolver, and the boot banner can never drift from the enforcement code.
# Env key is ``KATO_ACTION_GUARD_<CATEGORY>`` (value: block | ask | allow);
# the master switch is ``KATO_ACTION_GUARD_ENABLED`` (true | false).
ACTION_GUARD_DECISION_OPTIONS = ['block', 'ask', 'allow']
ACTION_GUARD_ENV_PREFIX = 'KATO_ACTION_GUARD_'
_ACTION_GUARD_DEFAULT_POLICY = CommandPolicy.secure_default()
ACTION_GUARD_SECURE_DEFAULTS: dict[str, str] = {
    'KATO_ACTION_GUARD_ENABLED': 'true',
}
for _category in CONFIGURABLE_CATEGORIES:
    ACTION_GUARD_SECURE_DEFAULTS[f'{ACTION_GUARD_ENV_PREFIX}{_category.value.upper()}'] = (
        _ACTION_GUARD_DEFAULT_POLICY.decide(_category).value
    )

# Operator-facing label + one-line risk description per category.
_ACTION_GUARD_FIELD_META: dict[str, tuple[str, str]] = {
    'destructive_fs': (
        'Destructive filesystem',
        'rm -rf, find -delete, recursive chmod. Catastrophic forms '
        '(rm -rf /, mkfs, dd to a device, fork bombs) always block.'),
    'credential_read': (
        'Credential / secret reads',
        'Access to ~/.ssh, ~/.aws, private keys, /etc/shadow, the macOS '
        'Keychain. The classic antivirus-triggering pattern.'),
    'network_exfil': (
        'Network exfiltration',
        'Reverse shells and uploading local files to a remote host '
        '(curl -d @, scp, nc). Reverse shells always block.'),
    'remote_exec': (
        'Remote code execution',
        'curl … | sh, bash -c "$(curl …)" and friends. No legitimate '
        'use — always blocks.'),
    'persistence': (
        'Persistence / startup edits',
        'Writes to ~/.bashrc, crontab, ~/.ssh/authorized_keys, '
        'LaunchAgents, systemd units.'),
    'priv_esc': (
        'Privilege escalation',
        'sudo, doas, docker, kubectl — runs with host/elevated rights.'),
    'sandbox_escape': (
        'Sandbox escape',
        'nsenter, unshare, chroot — step around the workspace sandbox. '
        'No legitimate use — always blocks.'),
    'out_of_scope': (
        'Out-of-workspace paths',
        'Reads/writes that resolve outside the task workspace clone.'),
    'network_tool': (
        'Network / connector tools',
        'Tools that reach the network or a third-party service — WebFetch, '
        'web search, any MCP connector. Off-machine data flow.'),
    'external_capability': (
        'New / unrecognized capabilities',
        'Any tool Kato does not know as a safe local tool — e.g. a NEW Claude '
        'capability. Defaults to Ask so you approve every new one.'),
}
_ACTION_GUARD_FIELDS: list[tuple] = [
    ('KATO_ACTION_GUARD_ENABLED', 'bool', 'Action Guard enabled',
     'Master switch for content-aware action blocking (the permission-path '
     'guard). The non-overridable CLI denylist floor stays on regardless. '
     'Takes effect on the next agent action — no restart needed.', {}),
    # Lives HERE, not under Sandbox. It was filed there because the gate it
    # relaxes is the out-of-workspace one — but an operator looking for it is
    # not thinking about sandboxes, they are thinking "the approval popup for
    # docker": "no no sandbok. approval when the agent want to run docker. we
    # talked about it 10 minutes to rememebt the decicition". Settings belong
    # in the section matching the question they are asked to answer.
    #
    # The label leads with the words that question uses — docker, 10 min —
    # so it is findable by scanning, not only by reading every description.
    ('KATO_TIMED_GRANT_OUTSIDE_WORKSPACE', 'bool',
     'Remember a docker approval for 10 minutes',
     'Adds an "Allow for 10 min" button to the approval popup for docker / '
     'podman commands (and WebFetch / WebSearch) that reach OUTSIDE the task '
     'folder. Approve once and kato stops asking for that program until the '
     'window lapses. Without this the button never appears on `docker run -v '
     '/host/path:/data`, because a volume mount is an absolute host path by '
     'nature — which is most real docker commands. Off by default.',
     {'warning': 'Widens WHERE a 10-minute window applies, never what can '
                 'receive one: still only docker / podman and the network '
                 'tools. "Allow always" is still NEVER offered outside the '
                 'task folder, and a high-risk Action Guard category still '
                 'refuses. Grants live in memory only — they expire on their '
                 'own and die with a kato restart.'}),
]
for _category in CONFIGURABLE_CATEGORIES:
    _label, _help = _ACTION_GUARD_FIELD_META[_category.value]
    _ACTION_GUARD_FIELDS.append((
        f'{ACTION_GUARD_ENV_PREFIX}{_category.value.upper()}', 'select',
        _label, _help, {'options': ACTION_GUARD_DECISION_OPTIONS},
    ))

# Keys whose value must be a valid http/https URL when non-empty.
# Covers both schema fields and provider/git-host fields that live
# outside the schema (task-providers, git-providers tabs).
_URL_KEYS: frozenset[str] = frozenset({
    'OPENHANDS_BASE_URL',
    'OPENHANDS_TESTING_BASE_URL',
    'OPENHANDS_WEB_URL',
    'OPENHANDS_LLM_BASE_URL',
    'YOUTRACK_API_BASE_URL',
    'JIRA_API_BASE_URL',
    'GITHUB_API_BASE_URL',
    'GITLAB_API_BASE_URL',
    'BITBUCKET_API_BASE_URL',
    'AZURE_API_BASE_URL',
})

# Keys whose value must look like an email address when non-empty.
_EMAIL_KEYS: frozenset[str] = frozenset({
    'KATO_FAILURE_EMAIL_TO',
    'KATO_FAILURE_EMAIL_SENDER_EMAIL',
    'KATO_COMPLETION_EMAIL_TO',
    'KATO_COMPLETION_EMAIL_SENDER_EMAIL',
    'KATO_OPERATOR_EMAIL',
})

# Each entry: (key, type, label, help, extra). ``extra`` is a dict:
#   options=[...]         for select
#   warning="..."         renders an amber inline warning
#   danger="..."          renders a red inline warning + needs the
#                          operator to tick a confirm box before the
#                          value can flip on (frontend-enforced)
#   placeholder="..."     input placeholder
#   max_length=N          refuse a longer value on save (any type)
SETTINGS_SCHEMA: list[dict] = [
    {
        'id': 'general',
        'label': 'General',
        'title': 'General',
        'description': 'Core orchestration knobs — backend, logging, '
                       'parallelism, workspace + discovery.',
        'fields': [
            ('KATO_AGENT_BACKEND', 'select', 'Agent backend',
             'Which agent runs implementation/testing/review work.',
             {'group': 'Agent defaults', 'options': ['openhands', 'claude', 'bedrock']}),
            ('KATO_CHAT_AGENT', 'select', 'Default chat for new tasks',
             'Select the first chat tab for a new task. Tickets kato runs by '
             'itself still use the agent backend above.',
             {'group': 'Agent defaults', 'options': list(CHAT_AGENTS),
              'option_labels': {'claude': 'Claude', 'codex': 'GPT (Codex)', 'grok': 'Grok',
                                'opencode': 'OpenCode', 'bedrock': 'Amazon Bedrock'}}),
            ('KATO_LOG_LEVEL', 'select', 'Log level',
             'Root log verbosity.', {'group': 'Logging and retries', 'options': LOG_LEVELS}),
            ('KATO_WORKFLOW_LOG_LEVEL', 'select', 'Workflow log level',
             'Verbosity for the task-workflow logger.',
             {'group': 'Logging and retries', 'options': LOG_LEVELS}),
            ('KATO_EXTERNAL_API_MAX_RETRIES', 'number',
             'External API max retries',
             'Retries for ticket/git provider API calls.', {'group': 'Logging and retries'}),
            ('KATO_WORKSPACES_ROOT', 'text', 'Workspaces root',
             'Per-task clone folder. Empty = ~/.kato/workspaces.', {'group': 'Workspaces'}),
            ('KATO_MAX_PARALLEL_TASKS', 'number', 'Max parallel tasks',
             'How many tasks execute concurrently (1 = sequential).',
             {'group': 'Task workflow'}),
            ('KATO_DONE_STATES', 'text', 'States that mean done',
             'Comma-separated ticket states that count as done beside the '
             'task provider\'s done state, e.g. "Waiting Deploy". A plan\'s '
             'sub-task in one of them is finished (it then waits for its '
             'merge), and a ticket closed into one gets a release note. '
             'Applies at once, no restart.', {'group': 'Task workflow'}),
            # ``panel`` moves a field OUT of its section's generic tab and
            # into the named bespoke panel — these two decide which repos
            # kato may touch at all, so they sit beside the repository
            # folder they narrow, not in a general grab-bag.
            ('KATO_IGNORED_REPOSITORY_FOLDERS', 'text',
             'Ignored repo folders',
             'Comma-separated folder names excluded from auto-discovery. '
             'A task that references an ignored repo fails its repository '
             'scan — check the activity log for the repo name.',
             {'panel': 'repositories'}),
            ('KATO_REPOSITORY_DENYLIST', 'text', 'Repository denylist',
             'Comma-separated repo ids kato must NEVER touch '
             '(secrets-vault, regulated-data, …). Boot-time refusal.',
             {'panel': 'repositories'}),
            ('KATO_WEBSERVER_PORT', 'number', 'Webserver port',
             'Host port for the planning UI (Flask).', {'group': 'Host and audit'}),
            ('KATO_TASK_PUBLISH_MAX_RETRIES', 'number',
             'Publish max retries',
             'Retries for the publish step (PR + move-to-review).', {'group': 'Task workflow'}),
            (REVIEW_TIMEOUT_ENV, 'number', 'Per-review timeout (seconds)',
             'How long each independent review can run before the loop stops. '
             'The default is 7200 seconds (2 hours). Values below 60 use 60 seconds.',
             {'panel': 'review-loop', 'placeholder': '7200'}),
            *review_loop_prompt_fields(),
            ('KATO_AUTO_PUSH_ENABLED', 'bool',
             'Autonomous push + PR',
             'Off by default. Kato finishes a task, then parks it and '
             'waits for the push button — it never pushes a branch or '
             'opens a pull request on its own. Turn ON to let the scan '
             'loop publish without asking. The UI Push / Done buttons '
             'are operator actions and are never affected.', {'panel': 'automation'}),
            # Settings → Automation: what kato does on its own in a task.
            (RUN_TESTS_KEY, 'bool', 'Run tests',
             'On by default. Off: kato skips its testing step after the agent '
             'finishes, tells every chat it starts not to run the tests (unless '
             'you ask in the chat), and the review loop runs no tests. Writing '
             'tests is still allowed. Kato\'s own step stops at once; a chat '
             'already running keeps the instructions it started with.',
             {'panel': 'automation'}),
            (STOP_CONTAINERS_ON_DONE_KEY, 'bool', 'Stop the task\'s containers on Done',
             'On by default. When a task reaches Done, kato stops the Docker '
             'containers its agent started in the task folder (a database, a dev '
             'server). Stopped, not removed: one command starts them again. Off: '
             'they keep running until you stop them from the task header.',
             {'panel': 'automation'}),
            # Shown in its OWN tab (Settings → Strict git), which explains it.
            (AGENT_GIT_STRICT_KEY, 'bool', 'Strict git',
             'On by default: the agent edits files and kato makes every commit. '
             'Turn OFF to let the agent also commit, amend, squash, rebase, '
             'reset, merge, cherry-pick and tag on its own task branch when you '
             'ask. In both modes only kato pushes, and only when you press '
             'Push / Done; the agent never switches branch, talks to the remote '
             'or changes git config. Claude, Codex, Grok and OpenCode chats '
             'alike; never in '
             'Auto. A running chat switches on its next message.',
             {'panel': 'strict-git',
              # Asked in a popup before the switch goes OFF (SettingConfirmDialog).
              'confirm': {
                  'when': 'false',
                  'title': 'Turn strict git off?',
                  'lead': 'The agent will be able to change the history of its own '
                          'task branch when you ask it to.',
                  'effects': [
                      'It may commit, amend, squash, rebase, reset, merge, '
                      'cherry-pick and tag on the task branch.',
                      'It still cannot push, pull, switch branch or change git '
                      'config. Only kato pushes, when you press Push or Done.',
                      'While the agent is working, kato\'s git buttons wait for '
                      'its turn to end.',
                      'If it rewrites commits that were already pushed, kato will '
                      'not push the branch until they are put back.',
                      'Claude, Codex, Grok and OpenCode chats alike, never in '
                      'Auto mode. Running '
                      'chats switch on their next message.',
                  ],
                  'confirm_label': 'Turn strict git off',
              }}),
            ('KATO_PUBLISH_FOLLOWS_PROJECT_CONVENTIONS', 'bool',
             'Commits/PRs follow the repo\'s own conventions',
             'Off by default. When on, kato reads the repository\'s own '
             'CLAUDE.md (else AGENTS.md) and asks the model to write the '
             'commit message, pull request title and description to match '
             'it. No such file, or the extra call fails: kato\'s own plain '
             'text, unchanged. The agent\'s own PR description (when it '
             'wrote one) still wins over this either way. With Strict git '
             'off, commits the agent made itself keep their own messages '
             '(it reads CLAUDE.md anyway); this shapes kato\'s commit of '
             'what is left uncommitted, and the pull request.', {'panel': 'automation'}),
            ('KATO_LID_AWAKE_ENABLED', 'bool',
             'Keep running with the lid closed',
             'Off by default. Kato keeps this computer awake with the lid closed: '
             'all the time on the charger, and only while an agent is working on '
             'battery, down to 20% (Windows: charger only). Mac and Windows need '
             '`kato lid-awake setup` once in a terminal; until then the computer '
             'only stops idling to sleep while an agent works. Applies within '
             'seconds, no restart.',
             {'group': 'Host and audit', 'warning': 'Leave the laptop on a hard surface, never in a bag: '
                         'it keeps running and getting warm with the lid shut.'}),
            ('KATO_TASK_COMMENTS_ENABLED', 'bool',
             'Read ticket comments',
             'Off by default. When on, comments on the ticket '
             '(YouTrack/Jira/…) are added to the task the agent works '
             'from. Off = the agent sees only the description.', {'panel': 'automation'}),
            ('KATO_TASK_COMMENTS_REQUIRE_MENTION', 'bool',
             'Only @-mentioned comments',
             'Requires the above. Takes a ticket comment ONLY when it '
             '@-mentions the kato user — untagged chatter between people '
             'never becomes instructions. Leave on.', {'panel': 'automation'}),
            ('KATO_REVIEW_COMMENTS_ENABLED', 'bool',
             'Pull PR review comments',
             'On by default. Turn OFF to stop kato polling Bitbucket / '
             'GitHub / GitLab / Azure DevOps for new pull-request review '
             'comments — and '
             'to stop any review-comment run already in flight. Applies '
             'immediately, no restart. Ticket pickup is unaffected.', {'panel': 'automation'}),
            ('KATO_REVIEW_COMMENTS_REQUIRE_MENTION', 'bool',
             'Only @-mentioned PR comments',
             'On by default. Kato answers ONLY pull-request comments that '
             '@-mention its own user and ignores the rest — including '
             'reviewer-to-reviewer chatter that tags nobody. Turn OFF to '
             'act on everything except comments tagging someone else. '
             'Applies immediately, no restart.', {'panel': 'automation'}),
            ('KATO_WORKSPACE_REVIEW_TTL_SECONDS', 'number',
             'Workspace review TTL (s)',
             'How long a review-state workspace survives before '
             'cleanup. 0 = disable TTL cleanup.', {'group': 'Workspaces'}),
            ('KATO_OPERATOR_EMAIL', 'text', 'Operator email',
             'Recorded as who answered, in the Action Guard audit log. Audit only.', {'group': 'Host and audit'}),
            ('KATO_DEDUPE_READS', 'bool',
             'Skip re-reading unchanged files',
             'When the agent asks to read a file it already read in this '
             'chat, and the file has not changed, tell it so instead of '
             'sending the contents again. Measured at ~13% of everything '
             'tools put in context. It can always force a re-read by asking '
             'for a line range. Off by default.', {'group': 'Prompt context'}),
            ('KATO_LESSONS_PATH', 'text',
             'Lessons index path',
             'Path to lessons.md, the index for shared skills. '
             'Leave empty to use lessons.md in the workspaces folder.',
             {'group': 'Prompt context'}),
            (SHARED_SKILLS_KEY, 'text', 'Shared skills folder',
             'Folder Kato agents use for shared skills. Kato does not block the '
             'agent from this folder: Claude reads, edits and creates files in '
             'it without asking you (hidden files and shell commands still ask). '
             'Leave empty to use the skills folder next to the lessons index. '
             'Restart Kato to apply.',
             {'group': 'Prompt context'}),
            (AUTO_PUSH_SKILLS_KEY, 'bool', 'Automatically push skills when a task is done',
             'Commit Markdown changes in the custom shared skills checkout and '
             'push to the current branch\'s configured upstream when you mark a task done.',
             {'group': 'Prompt context', 'requires_saved_field': SHARED_SKILLS_KEY}),
            # Lifted into the Prompts tab: it is prompt text, and that tab is
            # where an operator looks for "what kato tells the agent".
            (STANDING_INSTRUCTIONS_KEY, 'textarea',
             'Standing instructions',
             'Your own instructions, added to the agent\'s prompt on every '
             'task — after the lessons-file directive, in the system prompt, '
             'so they hold for the whole task, resumed chats included. Use it '
             'for rules you would otherwise repeat on every task. Applies to '
             'the next chat kato starts — no restart; a chat already running '
             'keeps the instructions it started with. Claude chats only. '
             f'Up to {STANDING_INSTRUCTIONS_MAX_CHARS:,} characters.',
             {'panel': 'prompts', 'max_length': STANDING_INSTRUCTIONS_MAX_CHARS,
              'placeholder': 'e.g. Write commit-ready code with tests. '
                             'Answer in English. Never touch the vendor/ folder.'}),
        ],
    },
    {
        'id': 'release_notes',
        'label': 'Release notes',
        'title': 'Release notes',
        'description': 'Every task that reaches Done gets a dated line in a release-notes '
                       'document. Changes apply to the next finished task — no restart.',
        'fields': [
            ('KATO_RELEASE_NOTES_ENABLED', 'bool', 'Keep release notes',
             'Add a dated line for each task that reaches Done — "Finish & forget" '
             'with done ticked, the plan board\'s "Count as done", or a ticket closed '
             'in YouTrack / Jira. On unless switched off.', {'panel': 'automation'}),
            ('KATO_RELEASE_NOTES_PATH', 'text', 'Release notes file',
             'The markdown file the notes are kept in. Empty = '
             '~/.kato/release-notes.md. It must be outside the workspaces folder '
             '(a file there would be committed with a task).',
             {'group': 'Local notes', 'placeholder': '~/.kato/release-notes.md'}),
            ('KATO_RELEASE_NOTES_DESTINATION', 'select', 'Where the notes go',
             'file = the markdown file only. file_and_google_doc = the file, and a '
             'copy into a Google Doc after each new entry. With the copy, task titles '
             'and summaries leave this machine, and the Doc is a read-only copy: '
             'edit the file, not the Doc.',
             {'group': 'Delivery', 'options': ['file', 'file_and_google_doc']}),
            ('KATO_RELEASE_NOTES_GOOGLE_DOC_URL', 'text', 'Google Doc link',
             'The Doc the notes are copied into (used with file_and_google_doc). '
             'Share it with the service account\'s email as an Editor.',
             {'group': 'Delivery', 'placeholder': 'https://docs.google.com/document/d/…/edit'}),
            ('KATO_RELEASE_NOTES_GOOGLE_CREDENTIALS_PATH', 'text',
             'Google service-account key file',
             'JSON key of a Google service account: Google Cloud → IAM → Service '
             'accounts → Keys → Add key → JSON. Enable the Google Drive API in that '
             'project.', {'group': 'Delivery', 'placeholder': '~/.kato/google-service-account.json'}),
        ],
    },
    {
        'id': 'claude_agent',
        'label': 'Claude agent',
        'title': 'Claude agent',
        'description': 'Used when Agent backend = claude. Auth: set '
                       'CLAUDE_CODE_OAUTH_TOKEN (Max/Pro) OR '
                       'ANTHROPIC_API_KEY (pay-per-token).',
        'fields': [
            ('KATO_CLAUDE_BINARY', 'text', 'Claude binary',
             'Path to the `claude` CLI. Plain `claude` works on PATH.',
             {'group': 'Agent and model'}),
            (CLAUDE_MODEL_KEY, 'text', 'Default model',
             'Used for new Claude tasks unless they have a model override. '
             'Save to apply immediately. Clear the field to use Claude Code\'s own default.',
             {'group': 'Agent and model', 'placeholder': 'claude-sonnet-4-6', 'picker': 'claude',
              'empty_label': 'Not set — Claude Code\'s own default'}),
            ('KATO_CLAUDE_FALLBACK_MODEL', 'text', 'Safeguard fallback model',
             'Pinned model to retry on when the API\'s safeguards flag a '
             'session (the one-click "retry on a lower version" the chat '
             'offers). A full id, not an alias — aliases always resolve to '
             'the latest, which is the version that was flagged. '
             'Not set = no retry offered.',
             {'group': 'Agent and model', 'placeholder': 'claude-opus-4-8', 'picker': 'claude',
              'empty_label': 'Not set — no retry on a lower version'}),
            ('KATO_CLAUDE_MAX_TURNS', 'number', 'Max turns',
             'Cap on agent turns per REPLY — every chat message and every run kato starts '
             'stops with "Reached maximum number of turns" once it uses this many. Empty = no '
             'cap (recommended). A CLAUDE_CODE_MAX_TURNS in the shell kato starts from caps it '
             'too.', {'group': 'Run limits and startup checks'}),
            ('KATO_CLAUDE_EFFORT', 'select', 'Reasoning effort',
             'Passed via --effort. Higher = more tokens/time.',
             {'group': 'Agent and model', 'options': ['', 'low', 'medium', 'high', 'xhigh', 'max']}),
            ('KATO_CLAUDE_DEFAULT_MODE', 'select', 'Default mode for new tasks',
             'The mode a task\'s chat starts in until you pick another in the '
             'composer — for the autonomous run too. Tasks tagged '
             'kato:wait-planning still start in Plan. Applies from the next '
             'message; a task you already picked a mode for keeps it.',
             {'group': 'Tool permissions', 'options': list(DEFAULT_MODE_CHOICES),
              'option_labels': {
                  '': 'Edit automatically', 'default': 'Manual', 'explain': 'Explain',
                  'plan': 'Plan', 'bypassPermissions': 'Auto',
              },
              'warning': 'Auto approves everything the Action Guard clears, on '
                         'every task that has no mode of its own.'}),
            ('KATO_CLAUDE_ALLOWED_TOOLS', 'text', 'Allowed tools',
             'Comma-separated --allowedTools. Empty → safe default '
             'when bypass is off.', {'group': 'Tool permissions'}),
            ('KATO_CLAUDE_DISALLOWED_TOOLS', 'text', 'Disallowed tools',
             'Comma-separated --disallowedTools.', {'group': 'Tool permissions'}),
            ('KATO_CLAUDE_TIMEOUT_SECONDS', 'number',
             'Idle limit (s)',
             'How long a task kato started may go without any output from '
             'Claude before kato gives up on it. Default 1800. A task still '
             'producing output is never stopped by this, and waiting for your '
             'approval does not count.', {'group': 'Run limits and startup checks'}),
            ('KATO_CLAUDE_MAX_RUN_SECONDS', 'number',
             'Longest run (s)',
             'The most a task kato started may run in total, for one that '
             'keeps going but never finishes. Default 28800 (8 hours). '
             'Waiting for your approval does not count.', {'group': 'Run limits and startup checks'}),
            ('KATO_CLAUDE_MODEL_SMOKE_TEST_ENABLED', 'bool',
             'Model smoke test',
             'Boot-time model-access check. Off by default (spend).',
             {'group': 'Run limits and startup checks'}),
            ('KATO_ALLOW_CLI_UPGRADE', 'bool', 'In-app CLI upgrade',
             'Show an "Upgrade" button on the update banner that runs '
             '`npm install -g @anthropic-ai/claude-code@latest` on the host '
             '(claude backend, non-Docker). On by default; each upgrade still '
             'needs your in-app confirmation. Uncheck to hard-disable.',
             {'group': 'Run limits and startup checks', 'warning': 'Runs a package install on the kato host. Uncheck '
                         'this if the planning UI is reachable beyond '
                         'localhost.'}),
            ('ANTHROPIC_API_KEY', 'secret', 'Anthropic API key',
             'Pay-per-token auth. Use this OR the OAuth token.', {'group': 'Anthropic credentials'}),
            ('CLAUDE_CODE_OAUTH_TOKEN', 'secret',
             'Claude Code OAuth token',
             'Max/Pro plan token from `claude setup-token`. '
             'Recommended for Docker.', {'group': 'Anthropic credentials'}),
        ],
    },
    {
        'id': 'codex_agent',
        'label': 'Codex agent',
        'title': 'Codex agent',
        'description': 'The OpenAI Codex CLI. Codex gets its own chat tab '
                       'alongside Claude by default — each tab is its own '
                       'conversation with its own history. Auth lives in '
                       'the CLI itself (`codex login`).',
        'fields': [
            # ON by default — a missing CLI shows a setup panel in the tab
            # rather than hiding the tab, so this only exists for operators
            # who want the Codex tab gone entirely.
            ('KATO_CODEX_ENABLED', 'bool', 'Enable Codex',
             'On by default. Gives Codex its own chat tab; if the `codex` '
             'binary is missing the tab shows setup instructions instead of '
             'a chat. Uncheck to remove the tab. Needs a kato restart.', {'group': 'Agent and model'}),
            ('KATO_CODEX_BINARY', 'text', 'Codex binary',
             'Path to the `codex` CLI. Plain `codex` works on PATH.', {'group': 'Agent and model'}),
            ('KATO_CODEX_MODEL', 'text', 'Model override',
             'Model name passed to the CLI. Empty = Codex default.', {'group': 'Agent and model'}),
            ('KATO_CODEX_MAX_TURNS', 'number', 'Max turns',
             'Cap on agent turns per task. Empty = no cap.', {'group': 'Run limits and startup checks'}),
            ('KATO_CODEX_EFFORT', 'select', 'Reasoning effort',
             'Codex routes this through `model_reasoning_effort` in '
             '~/.codex/config.toml rather than a per-spawn flag.',
             {'group': 'Agent and model', 'options': ['', 'low', 'medium', 'high', 'xhigh', 'max']}),
            ('KATO_CODEX_ALLOWED_TOOLS', 'text', 'Allowed tools',
             'Comma-separated allow-list. Empty → safe default when '
             'bypass is off.', {'group': 'Tool permissions'}),
            ('KATO_CODEX_DISALLOWED_TOOLS', 'text', 'Disallowed tools',
             'Comma-separated deny-list.', {'group': 'Tool permissions'}),
            ('KATO_CODEX_TIMEOUT_SECONDS', 'number',
             'Per-task timeout (s)',
             'Subprocess timeout for the Codex CLI per task.', {'group': 'Run limits and startup checks'}),
            ('KATO_CODEX_MODEL_SMOKE_TEST_ENABLED', 'bool',
             'Model smoke test',
             'Boot-time model-access check. Off by default (spend).',
             {'group': 'Run limits and startup checks'}),
        ],
    },
    {
        'id': 'grok_agent',
        'label': 'Grok agent',
        'title': 'Grok agent',
        'description': 'xAI\'s Grok Build CLI. Grok gets its own chat tab '
                       'alongside Claude by default — each tab is its own '
                       'conversation with its own history. Auth lives in the '
                       'CLI itself (`grok login`, or XAI_API_KEY). Each turn '
                       'runs inside Grok\'s workspace sandbox, and the command '
                       'floor (strict git included) is enforced as Grok deny '
                       'rules. Grok has no Docker sandbox image, so it offers '
                       'no bypass switch.',
        'fields': [
            ('KATO_GROK_ENABLED', 'bool', 'Enable Grok',
             'On by default. Gives Grok its own chat tab; if the `grok` '
             'binary is missing the tab shows setup instructions instead of '
             'a chat. Uncheck to remove the tab. Needs a kato restart.', {'group': 'Agent and model'}),
            ('KATO_GROK_BINARY', 'text', 'Grok binary',
             'Path to the `grok` CLI. Plain `grok` works on PATH.', {'group': 'Agent and model'}),
            ('KATO_GROK_MODEL', 'text', 'Model override',
             'Model id passed with `-m` (e.g. grok-4.6). Empty = Grok default.', {'group': 'Agent and model'}),
            ('KATO_GROK_MAX_TURNS', 'number', 'Max turns',
             'Cap on agent turns per run (`--max-turns`). Empty = no cap.', {'group': 'Run limits and startup checks'}),
            ('KATO_GROK_EFFORT', 'select', 'Reasoning effort',
             'Passed as `--reasoning-effort`; which levels a model accepts '
             'is the model\'s own.',
             {'group': 'Agent and model', 'options': ['', 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']}),
            ('KATO_GROK_ALLOWED_TOOLS', 'text', 'Allowed tools',
             'Comma-separated Grok `--allow` rules (Claude-style, e.g. '
             '`Bash(npm test*)`).', {'group': 'Tool permissions'}),
            ('KATO_GROK_DISALLOWED_TOOLS', 'text', 'Disallowed tools',
             'Comma-separated Grok `--deny` rules, added to the command floor.', {'group': 'Tool permissions'}),
            ('KATO_GROK_TIMEOUT_SECONDS', 'number',
             'Per-task timeout (s)',
             'Subprocess timeout for the Grok CLI per task.', {'group': 'Run limits and startup checks'}),
            ('KATO_GROK_MODEL_SMOKE_TEST_ENABLED', 'bool',
             'Model smoke test',
             'Boot-time model-access check. Off by default (spend).',
             {'group': 'Run limits and startup checks'}),
        ],
    },
    {
        'id': 'opencode_agent',
        'label': 'OpenCode agent',
        'title': 'OpenCode agent',
        'description': 'The OpenCode CLI (any provider: Anthropic, OpenAI, '
                       'local models, …). OpenCode gets its own chat tab '
                       'alongside Claude by default — each tab is its own '
                       'conversation with its own history. Providers are '
                       'connected in the CLI itself (`opencode auth login`). '
                       'OpenCode has no OS sandbox: kato passes it permission '
                       'rules on every turn — edits allowed, the command floor '
                       '(strict git included) denied, nothing outside the task '
                       'folder. It has no Docker sandbox image, so it offers no '
                       'bypass switch.',
        'fields': [
            ('KATO_OPENCODE_ENABLED', 'bool', 'Enable OpenCode',
             'On by default. Gives OpenCode its own chat tab; if the '
             '`opencode` binary is missing the tab shows setup instructions '
             'instead of a chat. Uncheck to remove the tab. Needs a kato '
             'restart.', {'group': 'Agent and model'}),
            ('KATO_OPENCODE_BINARY', 'text', 'OpenCode binary',
             'Path to the `opencode` CLI. Plain `opencode` works on PATH.', {'group': 'Agent and model'}),
            ('KATO_OPENCODE_MODEL', 'text', 'Model override',
             'A `provider/model` id (e.g. anthropic/claude-sonnet-4-5). '
             'Empty = OpenCode\'s own default.', {'group': 'Agent and model'}),
            ('KATO_OPENCODE_EFFORT', 'select', 'Reasoning effort',
             'Sent as the model\'s variant; which variants exist depends on '
             'the model, and OpenCode refuses one the model lacks.',
             {'group': 'Agent and model', 'options': ['', 'minimal', 'low', 'medium', 'high', 'max']}),
            ('KATO_OPENCODE_TIMEOUT_SECONDS', 'number',
             'Per-task timeout (s)',
             'Subprocess timeout for the OpenCode CLI per task.', {'group': 'Run limits and startup checks'}),
            ('KATO_OPENCODE_MODEL_SMOKE_TEST_ENABLED', 'bool',
             'Model smoke test',
             'Boot-time model-access check. Off by default (spend).',
             {'group': 'Run limits and startup checks'}),
        ],
    },
    {
        'id': 'sandbox',
        'label': 'Sandbox',
        'title': 'Sandbox & permission bypass',
        'description': 'The containment + prompt layers. These change '
                       'how much the agent can do WITHOUT asking. Read '
                       'every warning — some of these make kato refuse '
                       'to boot in certain environments.',
        'fields': [
            ('KATO_CLAUDE_DOCKER', 'bool', 'Docker sandbox',
             'Wrap every Claude spawn in the hardened Docker sandbox '
             '(workspace bind-mount only, default-DROP egress '
             'firewall, capability drop, read-only rootfs, audit '
             'log). Independent of bypass.',
             {'warning': 'Requires a working Docker daemon. Kato '
                         'REFUSES to boot if this is true and Docker '
                         'is unavailable — it will not silently fall '
                         'back to host execution.'}),
            ('KATO_CLAUDE_ALLOWED_READ_ONLY_TOOLS', 'bool',
             'Pre-approve read-only tools',
             'Skip the per-tool prompt for a hardcoded read-only '
             'Bash allowlist (grep / cat / ls / find …).',
             {'warning': 'Requires Docker sandbox = true. Without the '
                         'sandbox even `grep` runs on the host and can '
                         'read SSH keys / any file you can read — kato '
                         'refuses at startup if this is on and Docker '
                         'is off.'}),
            ('KATO_CLAUDE_BYPASS_PERMISSIONS', 'bool',
             'Bypass ALL permission prompts',
             'The agent runs every tool (Bash, Edit, Write, …) with '
             'NO prompt, inside the Docker sandbox. See '
             'BYPASS_PROTECTIONS.md / SECURITY.md.',
             {'danger': 'DANGEROUS. Kato will REFUSE to start if: it '
                        'runs as root; Docker sandbox is off; the '
                        'environment is non-interactive (CI / cron / '
                        'systemd / Docker); or you answer "no" at '
                        'either startup confirmation prompt. When on, '
                        'kato writes an unmissable banner. Only enable '
                        'if you understand BYPASS_PROTECTIONS.md.'}),
            ('KATO_CODEX_BYPASS_PERMISSIONS', 'bool',
             'Bypass ALL permission prompts (Codex)',
             'The Codex equivalent of the switch above — every tool runs '
             'with NO prompt, inside the Docker sandbox.',
             {'danger': 'DANGEROUS. Same refusal conditions as the Claude '
                        'switch above: root, no Docker sandbox, or a '
                        'non-interactive environment all block startup. '
                        'Read BYPASS_PROTECTIONS.md first.'}),
        ],
    },
    {
        'id': 'action_guard',
        'label': 'Action Guard',
        'title': 'Action Guard — block harmful agent actions',
        'description': 'Per-category posture for what the agent is allowed to '
                       'do. BLOCK refuses the action and tells the agent why; '
                       'ASK pops an approval prompt; ALLOW passes through. '
                       'No-legitimate-use actions (reverse shells, fork bombs, '
                       'mkfs, dd-to-device, sandbox escape) always block and '
                       'cannot be loosened. Changes take effect on the next '
                       'agent action — no restart needed.',
        'fields': _ACTION_GUARD_FIELDS,
    },
    {
        'id': 'security_scanner',
        'label': 'Security scanner',
        'title': 'Pre-execution security scanner',
        'description': 'Scans each task\'s workspace clone for '
                       'committed secrets / vulnerable deps / '
                       'dangerous patterns before the agent runs. '
                       'Blocks on CRITICAL by default.',
        'fields': [
            ('KATO_SECURITY_SCANNER_ENABLED', 'bool',
             'Security scan before the agent starts',
             'Master switch. OFF is NOT recommended for teams that '
             'ship to production.',
             {'panel': 'automation', 'warning': 'Disabling removes the committed-secret / '
                         'vulnerable-dep gate entirely.'}),
            ('KATO_SECURITY_RUNNER_ENV_FILE', 'bool',
             'Runner: .env / secret scan',
             'Scan for committed .env files and hardcoded secrets '
             '(API keys, tokens, passwords) in the workspace.', {'group': 'Scanner runner and checks'}),
            ('KATO_SECURITY_RUNNER_DETECT_SECRETS', 'bool',
             'Runner: detect-secrets',
             'Run Yelp detect-secrets to find high-entropy strings '
             'and known secret patterns across all committed files.', {'group': 'Scanner runner and checks'}),
            ('KATO_SECURITY_RUNNER_BANDIT', 'bool',
             'Runner: bandit (Python)',
             'Run bandit static analysis on Python files to catch '
             'common security issues (SQL injection, shell injection, '
             'insecure deserialization, etc.).', {'group': 'Scanner runner and checks'}),
            ('KATO_SECURITY_RUNNER_SAFETY', 'bool',
             'Runner: safety (deps)',
             'Check Python dependencies against the Safety DB for '
             'known CVEs. Blocks on CRITICAL vulnerabilities.', {'group': 'Scanner runner and checks'}),
            ('KATO_SECURITY_RUNNER_NPM_AUDIT', 'bool',
             'Runner: npm-audit',
             'Run npm audit on Node.js projects. Off by default — '
             'noisy transitive-dep CVEs.', {'group': 'Scanner runner and checks'}),
            ('KATO_SECURITY_TIMEOUT_SECRETS', 'number',
             'Timeout: secrets (s)',
             'Max seconds for the secret-scan runner before it is '
             'killed. Increase for very large repos.', {'group': 'Scanner timeouts'}),
            ('KATO_SECURITY_TIMEOUT_DEPENDENCIES', 'number',
             'Timeout: dependencies (s)',
             'Max seconds for the dependency-vulnerability runner.', {'group': 'Scanner timeouts'}),
            ('KATO_SECURITY_TIMEOUT_CODE_PATTERNS', 'number',
             'Timeout: code patterns (s)',
             'Max seconds for the bandit / code-pattern runner.', {'group': 'Scanner timeouts'}),
        ],
    },
    {
        'id': 'email_slack',
        'label': 'Email & Slack',
        'title': 'Email & Slack notifications',
        'description': 'Server-side notifications kato sends on task '
                       'failure / completion. (Browser notifications '
                       'are the separate Notifications tab.)',
        'fields': [
            ('EMAIL_CORE_LIB_SEND_IN_BLUE_API_KEY', 'secret',
             'Brevo API key',
             'API key used to send failure and completion emails through Brevo.', {'group': 'Email delivery (Brevo)'}),
            ('KATO_FAILURE_EMAIL_ENABLED', 'bool',
             'Failure email enabled',
             'Send an email when a task fails. Requires Brevo API key '
             'and sender and recipient details in Email & Slack.', {'panel': 'automation'}),
            ('KATO_FAILURE_EMAIL_TEMPLATE_ID', 'number',
             'Brevo template ID for failures',
             'Brevo transactional template ID used for failure emails.', {'group': 'Failure emails'}),
            ('KATO_FAILURE_EMAIL_TO', 'text', 'Failure recipient email',
             'Recipient email address for failure notifications.', {'group': 'Failure emails'}),
            ('KATO_FAILURE_EMAIL_SENDER_NAME', 'text',
             'Failure sender name',
             'Display name shown in the From field of failure emails.', {'group': 'Failure emails'}),
            ('KATO_FAILURE_EMAIL_SENDER_EMAIL', 'text',
             'Failure sender email',
             'From address for failure notification emails.', {'group': 'Failure emails'}),
            ('KATO_COMPLETION_EMAIL_ENABLED', 'bool',
             'Completion email enabled',
             'Send an email when a task completes successfully.', {'panel': 'automation'}),
            ('KATO_COMPLETION_EMAIL_TEMPLATE_ID', 'number',
             'Brevo template ID for completed tasks',
             'Brevo transactional template ID for completion emails.', {'group': 'Completion emails'}),
            ('KATO_COMPLETION_EMAIL_TO', 'text',
             'Completion recipient email',
             'Recipient email address for completion notifications.', {'group': 'Completion emails'}),
            ('KATO_COMPLETION_EMAIL_SENDER_NAME', 'text',
             'Completion sender name',
             'Display name in the From field of completion emails.', {'group': 'Completion emails'}),
            ('KATO_COMPLETION_EMAIL_SENDER_EMAIL', 'text',
             'Completion sender email',
             'From address for completion notification emails.', {'group': 'Completion emails'}),
            ('SLACK_WEBHOOK_URL_ERRORS_EMAIL', 'secret',
             'Slack error webhook URL',
             'Incoming webhook URL for a Slack channel. Kato posts '
             'task failure summaries here.', {'group': 'Slack notifications'}),
            # ``secret``: it is usually an Incoming Webhook URL, and that URL
            # is the credential — kept masked on screen like the token.
            ('KATO_SLACK_DONE_CHANNEL', 'secret',
             'Slack channel for finished tasks',
             'Simplest: the channel\'s Incoming Webhook URL (https://hooks.slack.com/services/…; '
             'in Slack: your app → Incoming Webhooks → Add New Webhook) — nothing else is needed. '
             'Or the channel\'s link (the channel\'s name → Copy link) plus the bot token below. '
             'When you press Done on a task, its title and the links to its pull requests are '
             'posted there, once per task, and the Done message says so. Empty = nothing is '
             'posted. Applies to the next task, no restart.', {'group': 'Slack notifications'}),
            ('KATO_SLACK_BOT_TOKEN', 'secret',
             'Slack bot token',
             'Only with a channel link (not needed for a webhook URL): the bot token (xoxb-…) '
             'of a Slack app with the chat:write scope, invited to the channel '
             '(/invite @your-app).', {'group': 'Slack notifications'}),
            ('KATO_AGENT_NAME', 'text',
             'Agent name',
             'How your kato signs the tasks it posts as done, so the team sees whose agent '
             'finished each one ("Finished by Shay\'s kato"). Empty = your git user.name on '
             'this computer + "\'s kato". Applies to the next post, no restart.', {'group': 'Slack notifications'}),
        ],
    },
    {
        'id': 'openhands',
        'label': 'OpenHands',
        'title': 'OpenHands backend',
        'description': 'OpenHands server, containers, and testing. '
                       'Configure the primary model under Agents → OpenRouter.',
        'fields': [
            ('OPENHANDS_BASE_URL', 'text', 'Base URL',
             'URL of the running OpenHands server, e.g. '
             'http://localhost:3000.', {'group': 'OpenHands server'}),
            ('OPENHANDS_API_KEY', 'secret', 'API key',
             'API key for authenticating with the OpenHands server.', {'group': 'OpenHands server'}),
            ('OPENHANDS_SKIP_TESTING', 'bool', 'Skip task tests (legacy)',
             'Startup override for the dedicated test container and post-task '
             'testing. For day-to-day testing, use Automation → Run tests.', {'group': 'Testing container'}),
            ('OPENHANDS_TESTING_CONTAINER_ENABLED', 'bool',
             'Testing container enabled',
             'Spin up a separate OpenHands container dedicated to '
             'running tests (isolated from the implementation run).', {'group': 'Testing container'}),
            ('OPENHANDS_TESTING_BASE_URL', 'text', 'Testing base URL',
             'URL of the testing-only OpenHands container, if separate '
             'from the implementation container.', {'group': 'Testing container'}),
            ('OPENHANDS_TESTING_PORT', 'number', 'Testing port',
             'Host port for the testing OpenHands container.', {'group': 'Testing container'}),
            ('OPENHANDS_CONTAINER_LOG_ALL_EVENTS', 'bool',
             'Log all container events',
             'Stream every OpenHands event (tool calls, observations) '
             'to kato logs. Verbose — use for debugging only.', {'group': 'Containers and runtime'}),
            ('OPENHANDS_PORT', 'number', 'Container port',
             'Host port exposed by the OpenHands Docker container.', {'group': 'Containers and runtime'}),
            ('OPENHANDS_PULL_POLICY', 'select', 'Pull policy',
             'When to pull the OpenHands Docker image: missing = only '
             'if not cached, always = on every start, never = never.',
             {'group': 'Containers and runtime', 'options': ['missing', 'always', 'never']}),
            ('OPENHANDS_LOG_LEVEL', 'select', 'Log level',
             'Log verbosity inside the OpenHands container.',
             {'group': 'Containers and runtime', 'options': LOG_LEVELS}),
            ('OH_SECRET_KEY', 'secret', 'OH secret key',
             'Stable random secret for OpenHands secret persistence.',
             {'group': 'Containers and runtime'}),
            ('OPENHANDS_STATE_DIR', 'text', 'State dir',
             'Directory on the host where OpenHands persists agent '
             'state between runs.', {'group': 'Containers and runtime'}),
            ('OPENHANDS_WEB_URL', 'text', 'Web URL',
             'Public URL of the OpenHands UI, used when generating '
             'links in PR comments.', {'group': 'OpenHands server'}),
            ('OPENHANDS_RUNTIME', 'text', 'Runtime',
             'OpenHands runtime backend, e.g. docker or e2b.', {'group': 'Containers and runtime'}),
            ('OPENHANDS_SSH_AUTH_SOCK_HOST_PATH', 'text',
             'SSH auth sock host path',
             'Host path of the SSH agent socket, bind-mounted into '
             'the container so the agent can push to git.', {'group': 'Containers and runtime'}),
            ('OPENHANDS_TESTING_LLM_MODEL', 'text', 'Testing LLM model',
             'Model used by the testing container. Defaults to the '
             'primary LLM model if unset.', {'group': 'Testing container'}),
            ('OPENHANDS_TESTING_LLM_API_KEY', 'secret',
             'Testing LLM API key',
             'API key for the testing container LLM. Defaults to the '
             'primary LLM API key if unset.', {'group': 'Testing container'}),
            ('OPENHANDS_TESTING_LLM_BASE_URL', 'text',
             'Testing LLM base URL',
             'Base URL for the testing container LLM. Defaults to the '
             'primary LLM base URL if unset.', {'group': 'Testing container'}),
            ('OPENHANDS_POLL_INTERVAL_SECONDS', 'number',
             'Poll interval (s)',
             'How often kato polls the OpenHands server for task '
             'status updates.', {'group': 'Polling and scanning'}),
            ('OPENHANDS_MAX_POLL_ATTEMPTS', 'number', 'Max poll attempts',
             'Maximum number of status polls before kato declares '
             'the task timed out.', {'group': 'Polling and scanning'}),
            ('OPENHANDS_TASK_SCAN_INTERVAL_SECONDS', 'number',
             'Scan interval (s)',
             'How often the OpenHands task-scan loop checks for new '
             'assigned tasks.', {'group': 'Polling and scanning'}),
        ],
    },
    {
        'id': 'infra',
        'label': 'Docker / infra',
        'title': 'Docker & infrastructure',
        'description': 'Compose / image config for containerised runs.',
        'fields': [
            ('MOUNT_DOCKER_DATA_ROOT', 'text', 'Docker data root',
             'Override Docker\'s data root directory on the host. '
             'Useful when the default /var/lib/docker is on a small '
             'partition.', {}),
            ('KATO_AGENT_SERVER_IMAGE_REPOSITORY', 'text',
             'Agent server image repo',
             'Docker image repository for the kato agent server '
             'container, e.g. ghcr.io/myorg/kato-agent.', {}),
            ('KATO_AGENT_SERVER_IMAGE_TAG', 'text',
             'Agent server image tag',
             'Docker image tag to pull for the agent server, '
             'e.g. latest or a specific SHA.', {}),
        ],
    },
    {
        'id': 'aws',
        'label': 'Amazon Bedrock',
        'title': 'Amazon Bedrock',
        'description': 'Connect directly to Amazon Bedrock. The AWS credentials '
                       'are also used by OpenHands when it uses a Bedrock model.',
        'fields': [
            ('KATO_BEDROCK_ENABLED', 'bool', 'Enable Bedrock chat',
             'Add a Bedrock tab to task chats after restarting kato. Selecting '
             'Bedrock as the agent backend in General also enables its chat.', {'group': 'Model and limits'}),
            ('KATO_BEDROCK_MODEL', 'text', 'Amazon Bedrock model',
             'Foundation model ID or inference profile that supports Converse and tools.', {'group': 'Model and limits'}),
            ('KATO_BEDROCK_MAX_TURNS', 'number', 'Maximum model calls per turn',
             f'Limits model rounds per turn. Defaults to {BEDROCK_MAX_TURNS}.', {'group': 'Model and limits'}),
            ('KATO_BEDROCK_TIMEOUT_SECONDS', 'number', 'Per-task timeout (s)',
             'Maximum time to wait for one-shot task work. Defaults to 1800 seconds.', {'group': 'Model and limits'}),
            ('AWS_ACCESS_KEY_ID', 'text', 'Access key id',
             'AWS IAM access key ID for authenticating with Bedrock.', {'group': 'AWS connection'}),
            ('AWS_SECRET_ACCESS_KEY', 'secret', 'Secret access key',
             'AWS IAM secret access key paired with the access key ID.', {'group': 'AWS connection'}),
            ('AWS_REGION_NAME', 'text', 'Region',
             'AWS region where your Bedrock models are available, '
             'e.g. us-east-1.', {'group': 'AWS connection'}),
            ('AWS_SESSION_TOKEN', 'secret', 'Session token',
             'Temporary session token for short-lived IAM credentials '
             '(STS AssumeRole). Leave blank for long-lived keys.', {'group': 'AWS connection'}),
            ('AWS_BEARER_TOKEN_BEDROCK', 'secret', 'Bedrock bearer token',
             'Bearer token for direct Bedrock API authentication '
             '(alternative to IAM key/secret).', {'group': 'AWS connection'}),
        ],
    },
    {
        'id': 'openrouter',
        'label': 'OpenRouter',
        'title': 'OpenHands model provider',
        'description': 'Configure the primary model for OpenHands. '
                       'Use a model starting with openrouter/ to route through OpenRouter.',
        'fields': [
            ('OPENHANDS_LLM_MODEL', 'text', 'Model',
             'Model identifier accepted by OpenHands. Start typing openrouter/ '
             'to search the OpenRouter catalogue, or enter a model for another provider.',
             {'group': 'Model and connection', 'placeholder': 'openrouter/openai/gpt-4o', 'datalist': 'openrouter'}),
            ('OPENHANDS_LLM_API_KEY', 'secret', 'Provider API key',
             'API key for the selected model provider. Use your OpenRouter key '
             'for models with the openrouter/ prefix.', {'group': 'Model and connection'}),
            ('OPENHANDS_LLM_BASE_URL', 'text', 'Provider base URL',
             'Endpoint override for the selected provider. Enter '
             'https://openrouter.ai/api/v1 for OpenRouter.',
             {'group': 'Model and connection', 'placeholder': 'https://openrouter.ai/api/v1'}),
            ('OPENHANDS_MODEL_SMOKE_TEST_ENABLED', 'bool', 'Model smoke test',
             'Make one API call at startup to verify model access.', {'group': 'Model and connection'}),
            ('OPENHANDS_LLM_API_VERSION', 'text', 'API version',
             'API version required by some providers, such as Azure OpenAI.', {'group': 'Request options'}),
            ('OPENHANDS_LLM_NUM_RETRIES', 'number', 'Retries',
             'Number of times to retry a failed LLM call before giving up.',
             {'group': 'Request options'}),
            ('OPENHANDS_LLM_TIMEOUT', 'number', 'Timeout (s)',
             'Per-request timeout for model API calls.', {'group': 'Request options'}),
            ('OPENHANDS_LLM_DISABLE_VISION', 'text', 'Disable vision',
             'Set to true to disable image inputs for models without vision support.', {'group': 'Request options'}),
            ('OPENHANDS_LLM_DROP_PARAMS', 'text', 'Drop parameters',
             'Comma-separated model parameters to omit from requests.', {'group': 'Request options'}),
            ('OPENHANDS_LLM_CACHING_PROMPT', 'text', 'Cache the system prompt',
             'Set to true to enable Anthropic prompt caching.', {'group': 'Request options'}),
        ],
    },
]


def _schema_type_lookup() -> dict[str, dict]:
    """Return {key: {type, options?, ...}} for every schema-declared field."""
    lookup: dict[str, dict] = {}
    for section in SETTINGS_SCHEMA:
        for key, ftype, _label, _help, extra in section['fields']:
            if key not in lookup:
                lookup[key] = {'type': ftype, **(extra or {})}
    return lookup


def _check_type(key: str, val: str, meta: dict) -> str | None:
    ftype = meta.get('type', 'text')
    max_length = meta.get('max_length')
    if max_length and len(val) > max_length:
        return f'{key}: at most {max_length:,} characters; got {len(val):,}'
    if ftype == 'select':
        options: list[str] = meta.get('options', [])
        if options and val not in options:
            return f'{key}: must be one of {options}; got "{val}"'
    elif ftype == 'number':
        try:
            parsed = float(val)
            if not math.isfinite(parsed) or parsed < 0:
                raise ValueError
        except (ValueError, TypeError):
            return f'{key}: must be a non-negative number; got "{val}"'
    elif ftype == 'bool' and val not in ('true', 'false'):
        return f'{key}: must be "true" or "false"; got "{val}"'
    return None


def _check_url(key: str, val: str) -> str | None:
    if key in _URL_KEYS and not val.startswith(('http://', 'https://')):
        return f'{key}: must be an http:// or https:// URL; got "{val}"'
    return None


def _check_email(key: str, val: str) -> str | None:
    if key not in _EMAIL_KEYS:
        return None
    parts = val.split('@', 1)
    if len(parts) != 2 or not parts[0] or '.' not in parts[1]:
        return f'{key}: must be a valid email address; got "{val}"'
    return None


def validate_settings_values(updates: dict[str, str]) -> list[str]:
    """Validate a settings dict before it is persisted.

    Covers:
    - ``select`` fields: value must be one of the declared options
    - ``number`` fields: value must parse as a finite non-negative number
    - ``bool`` fields: value must be ``"true"`` or ``"false"``
    - ``max_length``: value must be no longer than that
    - URL keys: value must start with ``http://`` or ``https://``
    - Email keys: value must contain ``@`` with a dotted domain

    Empty-string values are skipped — clearing a field is always valid.
    Returns a (possibly empty) list of human-readable error strings.
    """
    lookup = _schema_type_lookup()
    errors: list[str] = []
    for key, raw in updates.items():
        val = str(raw).strip()
        if not val:
            continue
        for check in (
            _check_type(key, val, lookup.get(key, {})),
            _check_url(key, val),
            _check_email(key, val),
        ):
            if check:
                errors.append(check)
    from kato_core_lib.helpers.release_notes_settings_utils import settings_errors
    errors.extend(settings_errors(updates))
    return errors


def all_settings_keys() -> set[str]:
    """Every key the generic settings route may write — the whitelist."""
    keys: set[str] = set()
    for section in SETTINGS_SCHEMA:
        for field in section['fields']:
            keys.add(field[0])
    return keys


# What a settings tab keeps under "Advanced": whole field groups, plus single
# keys from a group that is otherwise everyday. A tab with none of these (or
# nothing but these) shows no General / Advanced switch.
_ADVANCED_GROUPS = {
    'general': ('Logging and retries', 'Workspaces'),
    'claude_agent': ('Run limits and startup checks',),
    'codex_agent': ('Run limits and startup checks', 'Tool permissions'),
    'grok_agent': ('Run limits and startup checks', 'Tool permissions'),
    'opencode_agent': ('Run limits and startup checks',),
    'security_scanner': ('Scanner timeouts',),
    'openhands': ('Testing container', 'Containers and runtime', 'Polling and scanning'),
    'openrouter': ('Request options',),
}
_ADVANCED_KEYS = frozenset({
    'KATO_TASK_PUBLISH_MAX_RETRIES',
    'KATO_WEBSERVER_PORT',
    'KATO_OPERATOR_EMAIL',
    'KATO_DEDUPE_READS',
    'KATO_CLAUDE_BINARY',
    'KATO_CLAUDE_FALLBACK_MODEL',
    'KATO_CLAUDE_ALLOWED_TOOLS',
    'KATO_CLAUDE_DISALLOWED_TOOLS',
    'KATO_CODEX_BINARY',
    'KATO_GROK_BINARY',
    'KATO_OPENCODE_BINARY',
    'KATO_BEDROCK_MAX_TURNS',
    'KATO_BEDROCK_TIMEOUT_SECONDS',
    'AWS_SESSION_TOKEN',
    'KATO_FAILURE_EMAIL_TEMPLATE_ID',
    'KATO_FAILURE_EMAIL_SENDER_NAME',
    'KATO_FAILURE_EMAIL_SENDER_EMAIL',
    'KATO_COMPLETION_EMAIL_TEMPLATE_ID',
    'KATO_COMPLETION_EMAIL_SENDER_NAME',
    'KATO_COMPLETION_EMAIL_SENDER_EMAIL',
    'OPENHANDS_MODEL_SMOKE_TEST_ENABLED',
})


def schema_for_api() -> list[dict]:
    """JSON-serialisable schema (tuples → dicts) for the GET response."""
    out = []
    for section in SETTINGS_SCHEMA:
        fields = []
        for key, ftype, label, help_text, extra in section['fields']:
            entry = {
                'key': key,
                'type': ftype,
                'label': label,
                'help': help_text,
            }
            entry.update(extra or {})
            advanced_groups = _ADVANCED_GROUPS.get(section['id'], ())
            if key in _ADVANCED_KEYS or entry.get('group') in advanced_groups:
                entry['advanced'] = True
            fields.append(entry)
        out.append({
            'id': section['id'],
            'label': section['label'],
            'title': section['title'],
            'description': section['description'],
            'fields': fields,
        })
    return out
