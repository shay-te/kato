from agent_core_lib.data.fields import ImplementationFields
from provider_client_base.data.fields import (
    PullRequestFields,
    ReviewCommentFields,
)


class TaskCommentFields(object):
    AUTHOR = 'author'
    # Stable handle (login/accountId), NOT the rendered display name —
    # the only field that can answer "did this host write this comment?".
    AUTHOR_ID = 'author_id'
    BODY = 'body'
    ALL_COMMENTS = 'all_comments'


class StatusFields(object):
    STATUS = 'status'
    UPDATED = 'updated'
    READY_FOR_REVIEW = 'ready_for_review'
    PARTIAL_FAILURE = 'partial_failure'
    NO_CHANGES = 'no_changes'
    SKIPPED = 'skipped'
    TESTING_FAILED = 'testing_failed'


class TaskFields(object):
    ID = 'task_id'
    SUMMARY = 'task_summary'


class EmailFields(object):
    EMAIL = 'email'
    SUBJECT = 'subject'
    MESSAGE = 'message'
    OPERATION = 'operation'
    ERROR = 'error'
    CONTEXT = 'context'
    TASK_ID = 'task_id'
    TASK_SUMMARY = 'task_summary'
    PULL_REQUEST_TITLE = 'pull_request_title'
    PULL_REQUEST_URL = 'pull_request_url'
    PULL_REQUEST_SUMMARY = 'pull_request_summary'


# Every kato-recognized task tag is namespaced under ``kato:`` so it can't
# collide with user-defined ticket labels. These segment names are the single
# source of truth — build/parse tags via ``kato_core_lib.helpers.kato_tag_utils``
# instead of hand-writing ``kato:...`` strings.
KATO_TAG_NAMESPACE = 'kato'


class RepositoryFields(object):
    ID = 'id'
    DISPLAY_NAME = 'display_name'
    LOCAL_PATH = 'local_path'
    PROVIDER_BASE_URL = 'provider_base_url'
    OWNER = 'owner'
    REPO_SLUG = 'repo_slug'
    DESTINATION_BRANCH = 'destination_branch'
    BITBUCKET_USERNAME = 'bitbucket_username'
    BITBUCKET_API_EMAIL = 'bitbucket_api_email'
    ALIASES = 'aliases'
    # ``kato:repo:<repo-folder-name>`` — names a repository for a task.
    REPOSITORY_TAG_SEGMENT = 'repo'
    REPOSITORY_TAG_PREFIX = f'{KATO_TAG_NAMESPACE}:{REPOSITORY_TAG_SEGMENT}:'


class TaskTags(object):
    """Kato-recognized task tag prefixes/values.

    Every tag is namespaced under ``kato:`` (``KATO_TAG_NAMESPACE``) so it
    can't collide with user-defined ticket labels. The strings are built from
    the namespace + a segment rather than hand-written; build/parse them via
    ``kato_core_lib.helpers.kato_tag_utils``.
    """

    # Planning gate: hold a task in the planning UI before kato runs it.
    WAIT_PLANNING = f'{KATO_TAG_NAMESPACE}:wait-planning'

    # Editing gate: the same "park it and open a chat tab" hold as
    # WAIT_PLANNING, minus the planning. The workspace is cloned and the
    # branch checked out, but the agent is told to produce NO plan and to
    # start editing directly once the operator hands it the go-ahead (plus
    # whatever clone directory / extra files the task needs). Use this when
    # plan-then-work is pure latency because you already know the fix.
    WAIT_EDITING = f'{KATO_TAG_NAMESPACE}:wait-editing'

    # Hold-before-publish gate. When this tag is on a task, kato runs
    # the agent and commits to the local task branch as usual, but
    # stops before pushing the branch and opening the PR. Removing the
    # tag (via the planning UI's "Approve push" button or the platform
    # tag UI) lets the next scan tick proceed with publish. Kato — not
    # Claude — performs the push when approved.
    WAIT_BEFORE_GIT_PUSH = f'{KATO_TAG_NAMESPACE}:wait-before-git-push'

    # Review on finish: once a task kato ran by itself parks, ``kato:review-loop``
    # starts its review loop with the default rounds and
    # ``kato:review-loop:<rounds>`` picks them. No tag, no loop — it spends tokens,
    # so it is asked for per ticket. Parse it via ``kato_tag_utils``.
    REVIEW_LOOP = f'{KATO_TAG_NAMESPACE}:review-loop'

    # Autopilot: the task's chat starts in Auto mode, and once its work is
    # finished — and its review loop came back clean, when it has one — kato
    # presses Done for it (the operator's own Done: push, pull request, ticket,
    # Slack). The tag is the operator saying so in advance, per ticket.
    AUTOPILOT = f'{KATO_TAG_NAMESPACE}:autopilot'

    # Auto-wait: like autopilot up to the end — the chat starts in Auto, kato
    # does the work, and the review loop runs (default rounds, or the ticket's
    # ``kato:review-loop:<n>``) — then it WAITS: the operator presses Done. With
    # both tags, auto-wait wins (not pressing Done is the stricter statement).
    # Read the level via ``kato_tag_utils.automation_level_from_tags``.
    AUTO_WAIT = f'{KATO_TAG_NAMESPACE}:auto-wait'

    # Model pick: ``kato:model:<family>`` runs the task on that family's
    # latest model; ``kato:model:<family>:<version>`` pins one release
    # (``kato:model:sonnet:5.5``). Parse it via ``kato_tag_utils``.
    MODEL_SEGMENT = 'model'
    MODEL_PREFIX = f'{KATO_TAG_NAMESPACE}:{MODEL_SEGMENT}:'
    # Reasoning effort: ``kato:agent_effort:<AgentEffort>``, for any agent.
    EFFORT_PREFIX = f'{KATO_TAG_NAMESPACE}:agent_effort:'

    # Branch name: ``kato:branch:<branch>`` in kato's OWN tags on a task (the
    # workspace metadata) is the branch it works on: named in "New task", taken
    # from a ticket's tag (``task_branch_choice``), or set by a rename. No such
    # tag = the branch is the task id. Read via ``kato_tag_utils.task_branch``.
    BRANCH_SEGMENT = 'branch'
    BRANCH_PREFIX = f'{KATO_TAG_NAMESPACE}:{BRANCH_SEGMENT}:'

    # Triage workflow: when ``TRIAGE_INVESTIGATE`` is on a task, kato
    # spends one Claude turn investigating (read-only — no edits, no
    # PRs) and replaces it with one of the outcome tags below. The
    # original triage tag is removed once the outcome tag lands.
    TRIAGE_SEGMENT = 'triage'
    TRIAGE_PREFIX = f'{KATO_TAG_NAMESPACE}:{TRIAGE_SEGMENT}:'
    TRIAGE_INVESTIGATE = f'{TRIAGE_PREFIX}investigate'

    # Priority/urgency outcomes — the issue is real, kato classifies
    # how soon it should be worked.
    TRIAGE_CRITICAL = f'{TRIAGE_PREFIX}critical'
    TRIAGE_HIGH = f'{TRIAGE_PREFIX}high'
    TRIAGE_MEDIUM = f'{TRIAGE_PREFIX}medium'
    TRIAGE_LOW = f'{TRIAGE_PREFIX}low'

    # Disposition outcomes — the issue won't be worked as-is.
    TRIAGE_DUPLICATE = f'{TRIAGE_PREFIX}duplicate'
    TRIAGE_WONTFIX = f'{TRIAGE_PREFIX}wontfix'
    TRIAGE_INVALID = f'{TRIAGE_PREFIX}invalid'
    TRIAGE_NEEDS_INFO = f'{TRIAGE_PREFIX}needs-info'

    # Optional extras.
    TRIAGE_BLOCKED = f'{TRIAGE_PREFIX}blocked'
    TRIAGE_QUESTION = f'{TRIAGE_PREFIX}question'


TRIAGE_OUTCOME_TAGS = (
    TaskTags.TRIAGE_CRITICAL,
    TaskTags.TRIAGE_HIGH,
    TaskTags.TRIAGE_MEDIUM,
    TaskTags.TRIAGE_LOW,
    TaskTags.TRIAGE_DUPLICATE,
    TaskTags.TRIAGE_WONTFIX,
    TaskTags.TRIAGE_INVALID,
    TaskTags.TRIAGE_NEEDS_INFO,
    TaskTags.TRIAGE_BLOCKED,
    TaskTags.TRIAGE_QUESTION,
)
