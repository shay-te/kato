"""A task written in kato, filed as a ticket on the tracker too.

Created UNASSIGNED (kato's pickup only takes tickets assigned to its user),
tagged, moved to In Progress, and only then assigned: an assigned ticket still
in the queue would be picked up and implemented a second time. So when the
move fails the ticket is left unassigned, and the operator is told.
"""

from __future__ import annotations

from kato_core_lib.data_layers.service.task_moves import IN_PROGRESS, KATO_STARTED_IT, TaskMoves
from kato_core_lib.data_layers.service.tracker_assignment import assign_verified, polled_user
from kato_core_lib.helpers.logging_utils import configure_logger


class TicketCreator(object):
    def __init__(self, *, task_service, task_state_service, project: str, logger=None) -> None:
        self._task_service = task_service
        self._task_state_service = task_state_service
        self._project = str(project or '').strip()
        self.logger = logger or configure_logger(self.__class__.__name__)

    def available(self) -> bool:
        return self._task_service.subtask_tracker() is not None

    def create(self, summary: str, description: str, tags: list[str]) -> tuple[str, list[str]]:
        """``(ticket id, what did not work)``. Raises only when no ticket exists."""
        tracker = self._task_service.subtask_tracker()
        if tracker is None:
            raise RuntimeError('this issue tracker cannot create tickets from kato')
        task_id = tracker.create_issue(self._project, summary, description)
        problems = []
        for tag in tags:
            try:
                self._task_service.add_tag(task_id, tag)
            except Exception as exc:
                problems.append(f'tag {tag} was not added: {exc}')
        try:
            TaskMoves(self._task_state_service).move(task_id, IN_PROGRESS, KATO_STARTED_IT)
            assign_verified(tracker, task_id, polled_user(self._task_service.bot_login, tracker.current_user))
        except Exception as exc:
            self.logger.warning('ticket %s was created but not started on the tracker: %s', task_id, exc)
            problems.append(f'it was not moved to In Progress and assigned: {exc}')
        return task_id, problems
