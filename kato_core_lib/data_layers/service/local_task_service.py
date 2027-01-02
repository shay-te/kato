"""Create a task in kato itself — no issue tracker — and get it to work.

The operator fills the "New task" form (title, description, repositories, how
to start). This service:

1. checks everything BEFORE writing anything — the repositories exist and the
   branch is usable — so a refused task leaves no record, no folder and no tab
   behind;
2. records it in the local task store as IN PROGRESS (the operator started it,
   as moving a ticket to In Progress does) and creates its workspace record,
   which is what makes its tab appear at once, still "provisioning";
3. ``prepare`` then clones the repositories and checks out the task branch —
   through the exact steps a ``kato:wait-planning`` ticket takes, so a local
   task can never end up branching inside the operator's own checkouts.

What the chat is told first depends on how the operator chose to start it.
Its task definition (title + description) is prepended by the chat spawn
itself, so the opening message only says what to do with it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from kato_core_lib.data_layers.data.fields import TaskTags
from kato_core_lib.data_layers.data.task import Task
from kato_core_lib.data_layers.service.local_task_routing import (
    LocalAwareTaskService,
    local_task_as_task,
)
from kato_core_lib.data_layers.service.task_branch_choice import unusable_branch_reason
from kato_core_lib.helpers.autopilot_store import set_automation_level
from kato_core_lib.helpers.kato_tag_utils import (
    automation_level_from_tags,
    build_branch_tag,
    build_repository_tag,
    effort_tag,
    model_tag,
)
from kato_core_lib.helpers.logging_utils import configure_logger
from local_task_core_lib.local_task_core_lib.data.local_task import LocalTaskState

START_PLAN = 'plan'
START_IMPLEMENT = 'implement'
START_CHAT = 'chat'
START_AUTOPILOT = 'autopilot'
START_AUTO_WAIT = 'auto-wait'
START_MODES = (START_PLAN, START_IMPLEMENT, START_CHAT, START_AUTOPILOT, START_AUTO_WAIT)

# The two starts that are a kato tag on the task: kato runs it by itself.
START_AUTOMATION_TAG = {START_AUTOPILOT: TaskTags.AUTOPILOT, START_AUTO_WAIT: TaskTags.AUTO_WAIT}

# The agent mode each start runs in ('' = kato's configured default mode).
# The automation starts pick nothing: their level already means Auto mode.
START_PERMISSION_MODE = {
    START_PLAN: 'plan', START_IMPLEMENT: '', START_CHAT: '',
    START_AUTOPILOT: '', START_AUTO_WAIT: '',
}

_OPENING_MESSAGE = {
    START_PLAN: (
        'Plan this task. Read the code it touches, then propose a step-by-step '
        'implementation plan. Do not change anything until I approve the plan.'
    ),
    START_IMPLEMENT: 'Implement this task.',
    START_AUTOPILOT: 'Implement this task.',
    START_AUTO_WAIT: 'Implement this task.',
}


_NOT_PREPARED_MESSAGE = (
    '✗ the task branch could not be prepared, so the agent was not started. '
    "Kato's log says why."
)


def opening_message(start_mode: str) -> str:
    """What the chat is told first; '' for "just open the chat"."""
    return _OPENING_MESSAGE.get(start_mode, '')


class LocalTaskRejected(ValueError):
    """The task was not created; ``str()`` says why, for the operator."""


class LocalTaskService(object):

    def __init__(
        self,
        *,
        task_service: LocalAwareTaskService,
        repository_service,
        workspace_manager,
        prepare_workspace: Callable[[Task], object],
        ticket_creator=None,
        logger=None,
    ) -> None:
        self._task_service = task_service
        self._repository_service = repository_service
        self._workspace_manager = workspace_manager
        self._prepare_workspace = prepare_workspace
        self._ticket_creator = ticket_creator
        self.logger = logger or configure_logger(self.__class__.__name__)

    @property
    def can_create_tickets(self) -> bool:
        return self._ticket_creator is not None and self._ticket_creator.available()

    def create(
        self, summary: str, description: str, repository_ids: Iterable[str], branch: str = '',
        *, on_tracker: bool = False, problems: list[str] | None = None,
        model: str = '', effort: str = '', start_mode: str = '',
    ) -> Task:
        """Record the task. ``branch`` names its branch; empty = the task id.

        ``on_tracker`` files it as a ticket too, under the ticket's id; what
        the tracker refused after that is appended to ``problems``.
        """
        summary = str(summary or '').strip()
        if not summary:
            raise LocalTaskRejected('give the task a title')
        repository_ids = _unique_ids(repository_ids)
        if not repository_ids:
            raise LocalTaskRejected('pick at least one repository')
        tags = [build_repository_tag(repository_id) for repository_id in repository_ids]
        if start_mode in START_AUTOMATION_TAG:
            tags.append(START_AUTOMATION_TAG[start_mode])
        repositories = self._resolve(Task(summary=summary, description=description, tags=tags))
        branch = str(branch or '').strip()
        if branch:
            self._refuse_unusable_branch(branch, repositories)
        if on_tracker:
            # The ticket says what it runs on, so any kato picking it up does.
            tags += [tag for tag in (model_tag(model), effort_tag(effort)) if tag]
            task = self._create_ticket(summary, description, tags, problems)
        else:
            task = local_task_as_task(self._task_service.local_tasks.create(
                summary, description, tags=tags, state=LocalTaskState.IN_PROGRESS,
            ))
        self._workspace_manager.create(
            task_id=task.id,
            task_summary=task.summary,
            task_description=task.description,
            repository_ids=[str(repository.id) for repository in repositories],
        )
        # kato's own copy: it holds even where the tracker refused a tag.
        own_tags = [*(tags if on_tracker else []), *([build_branch_tag(branch)] if branch else [])]
        for tag in own_tags:
            self._workspace_manager.add_tag(task.id, tag)
        if start_mode in START_AUTOMATION_TAG:
            # Before the chat is spawned: its mode and instructions read this.
            set_automation_level(task.id, automation_level_from_tags(tags))
        self.logger.info('task %s created: %s', task.id, task.summary)
        return task

    def _create_ticket(self, summary, description, tags, problems) -> Task:
        if not self.can_create_tickets:
            raise LocalTaskRejected('this issue tracker cannot create tickets from kato')
        try:
            task_id, failed = self._ticket_creator.create(summary, description, tags)
        except Exception as exc:
            raise LocalTaskRejected(f'the ticket was not created: {exc}') from exc
        if problems is not None:
            problems.extend(failed)
        return Task(id=task_id, summary=summary, description=description, tags=tags)

    def _refuse_unusable_branch(self, branch: str, repositories: list) -> None:
        reason = unusable_branch_reason(
            branch, repositories, self._repository_service, self._workspace_manager,
        )
        if reason:
            raise LocalTaskRejected(reason)

    def prepare(self, task_id: str) -> bool:
        """Clone the task's repositories and check out its branch.

        True when the branch is ready. A failure goes on the task's preparation
        log, the one place the operator is looking: the last line there says
        "starting agent", and without this the task simply stopped there. The
        caller then does not start the agent on it.
        """
        if self._task_service.is_local(task_id):
            task = self._task_service.get_task(task_id)
        else:
            task = self._recorded_task(task_id)
        if task is None:
            self.logger.warning('task %s is gone; nothing to prepare', task_id)
            return False
        context = self._prepare_workspace(task)
        ready = bool(getattr(context, 'expected_branch', ''))
        if not ready:
            self._workspace_manager.append_preflight_log(task_id, _NOT_PREPARED_MESSAGE)
        return ready

    def _recorded_task(self, task_id: str) -> Task | None:
        """A ticket created here, as kato recorded it: not every tracker can
        be asked for one ticket, and a tag it refused is only here."""
        record = self._workspace_manager.get(task_id)
        if record is None:
            return None
        return Task(
            id=task_id, summary=record.task_summary, description=record.task_description,
            tags=list(record.tags),
        )

    def _resolve(self, task: Task) -> list:
        try:
            return list(self._repository_service.resolve_task_repositories(task) or [])
        except Exception as exc:
            raise LocalTaskRejected(f'unknown repository: {exc}') from exc


def _unique_ids(repository_ids: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    kept: list[str] = []
    for repository_id in repository_ids or ():
        text = str(repository_id or '').strip()
        if text and text.lower() not in seen:
            seen.add(text.lower())
            kept.append(text)
    return kept
