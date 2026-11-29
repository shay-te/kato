"""Hand a task over to a teammate, so THEIR kato picks it up.

The operator picks someone the ticket can be assigned to (the header's "Hand
over"). Kato then, in this order:

1. assigns the ticket to them, and reads the assignee back
   (``tracker_assignment.assign_verified``) — nothing after runs if this fails;
2. tags it ``kato:wait-editing``, so their kato opens it as an editing chat and
   waits for them instead of implementing it unasked — nothing after runs if
   this fails either: a ticket released without the tag would be run
   autonomously by a kato its owner is not watching. Unless the operator chose
   ``wait_for_them=False`` (the picker's "Their kato waits for them",
   unticked): then their kato is MEANT to start on it by itself, and the tag is
   taken off instead — a ticket handed on usually came here wearing it. A
   failure there is reported and does not stop the hand-over: their kato then
   waits for them, the safe side;
3. clears what would stop their kato from picking it up: deletes the blocking
   comments this kato's account wrote (``pickup_block.clear_pickup_block``) —
   never a person's;
4. posts one comment saying who has it now, signed with this kato's name. It is
   also an operator override (``kato: retry approved …``): should a delete in 3
   have failed, or a tracker refused it, every kato version still reads the
   earlier blocks as cleared;
5. moves the ticket to Open (``TaskMoves``) — the queue their kato reads, LAST,
   so their kato sees the ticket only once all of the above is on it;
6. stops this task's agent here (the header's Stop). The workspace is left as
   it is: kato never deletes on its own.

The result's ``landed`` says the ticket is theirs AND in their kato's queue
(assigned, tagged — when the operator asked for the tag — moved to Open). Only then may the operator's "also delete it
from my tasks" go ahead: a ticket that stopped half way is still this kato's
to sort out, and its workspace is where that happens.

Refused while this task's agent is mid-turn (``TaskBusyError``), and for a task
no one else's kato can see (a local task, a tracker that cannot hand over —
``HandoverUnavailableError``). Every step's outcome is reported.
"""

from __future__ import annotations

from collections.abc import Callable

from kato_core_lib.data_layers.data.fields import TaskTags
from kato_core_lib.data_layers.service.connection_health import provider_label
from kato_core_lib.data_layers.service.pickup_block import clear_pickup_block
from kato_core_lib.data_layers.service.restart_resume.running_agents import is_mid_turn
from kato_core_lib.data_layers.service.task_moves import HANDED_OVER, OPEN, TaskMoves
from kato_core_lib.data_layers.service.tracker_assignment import assign_verified
from kato_core_lib.helpers.agent_name_utils import agent_name
from kato_core_lib.helpers.logging_utils import configure_logger

HANDED_OVER_COMMENT = (
    'kato: retry approved — handed over to {name} by {by}. Their kato will pick it up.'
)

STEP_ASSIGN = 'assign'
STEP_TAG = 'tag'
STEP_UNTAG = 'untag'
STEP_COMMENTS = 'comments'
STEP_NOTE = 'note'
STEP_OPEN = 'open'
STEP_STOP = 'stop'

# Why a task cannot be handed over, shown as the greyed-out button's tooltip
# (AGENTS.md → "Never hide a button"). Each says HOW hand-over works and what
# this task lacks for it — "created in kato" alone left the operator asking why
# that mattered. YouTrack and Jira are the trackers whose clients
# ``supports_handover``; name a new one here when its client gains it.
HOW_HANDOVER_WORKS = (
    'Hand over gives a task to a teammate through its ticket: kato assigns the ticket to them in '
    'YouTrack or Jira, and their kato picks it up from there.'
)
LOCAL_TASK_REASON = (
    f'{HOW_HANDOVER_WORKS} This task was created here in kato, not in a ticket system, so there is '
    'no ticket to assign — only your kato knows about it.'
)
NO_TRACKER_REASON = (
    f'{HOW_HANDOVER_WORKS} No ticket system is connected to this kato, so there is no ticket to assign.'
)
NO_HANDOVER_REASON = (
    HOW_HANDOVER_WORKS + ' This task\'s ticket is in {tracker}, and kato cannot assign {tracker} '
    'tickets to a teammate yet.'
)


class HandoverUnavailableError(ValueError):
    pass


class TaskBusyError(RuntimeError):
    pass


class TaskHandover(object):
    def __init__(
        self,
        *,
        task_service,
        task_state_service,
        session_manager,
        signed_by: Callable[[], str] = agent_name,
        logger=None,
    ) -> None:
        self._task_service = task_service
        self._task_state_service = task_state_service
        self._session_manager = session_manager
        self._signed_by = signed_by
        self.logger = logger or configure_logger(self.__class__.__name__)

    def unavailable_reason(self, task_id: str) -> str:
        """Why ``task_id`` cannot be handed over ('' = it can)."""
        if self._tracker(task_id) is not None:
            return ''
        is_local = getattr(self._task_service, 'is_local', None)
        if callable(is_local) and is_local(task_id):
            return LOCAL_TASK_REASON
        provider = str(getattr(self._task_service, 'provider_name', '') or '').strip()
        if provider.lower() == 'local':
            return NO_TRACKER_REASON
        return NO_HANDOVER_REASON.format(tracker=provider_label(provider) if provider else 'this ticket system')

    def users(self, task_id: str) -> list[dict[str, str]]:
        """Everyone the ticket can be handed to: ``[{handle, name}]``."""
        tracker = self._available_tracker(task_id)
        return [{'handle': user.handle, 'name': user.name} for user in tracker.list_assignable_users(task_id)]

    def hand_over(
        self,
        task_id: str,
        handle: str,
        name: str = '',
        *,
        stop_agent: Callable[[str], str],
        wait_for_them: bool = True,
    ) -> dict:
        task = str(task_id or '').strip()
        handle = str(handle or '').strip()
        if not handle:
            raise ValueError('pick who the task goes to')
        tracker = self._available_tracker(task)
        if is_mid_turn(self._session_manager, task):
            raise TaskBusyError(f'{task}\'s agent is working — wait for it to finish, or stop it first')
        person = str(name or '').strip() or handle
        steps: list[dict] = []
        landing = LANDING_STEPS if wait_for_them else LANDING_STEPS_UNTAGGED
        if not self._run(steps, STEP_ASSIGN, lambda: assign_verified(tracker, task, handle)):
            return _result(task, handle, person, steps, landing)
        if not wait_for_them:
            self._run(steps, STEP_UNTAG, lambda: self._task_service.remove_tag(task, TaskTags.WAIT_EDITING))
        elif not self._run(steps, STEP_TAG, lambda: self._task_service.add_tag(task, TaskTags.WAIT_EDITING)):
            return _result(task, handle, person, steps, landing)
        self._run(steps, STEP_COMMENTS, lambda: self._clear_comments(tracker, task))
        self._run(steps, STEP_NOTE, lambda: self._task_service.add_comment(
            task, HANDED_OVER_COMMENT.format(name=person, by=self._signed_by() or 'kato'),
        ))
        self._run(steps, STEP_OPEN, lambda: TaskMoves(self._task_state_service, logger=self.logger).move(
            task, OPEN, HANDED_OVER,
        ))
        self._run(steps, STEP_STOP, lambda: stop_agent(task))
        return _result(task, handle, person, steps, landing)

    def _clear_comments(self, tracker, task: str) -> str:
        cleared = clear_pickup_block(tracker, self._task_service, task, delete_own=True)
        if cleared.problems:
            raise RuntimeError('; '.join(cleared.problems))
        count = len(cleared.deleted)
        if not count:
            return 'nothing of kato\'s blocked it'
        return f'deleted {count} of kato\'s comment{"s" if count != 1 else ""}'

    def _run(self, steps: list[dict], step: str, work: Callable[[], object]) -> bool:
        try:
            detail = work()
        except Exception as exc:
            self.logger.exception('handing over: step %s failed', step)
            steps.append({'step': step, 'ok': False, 'detail': str(exc) or exc.__class__.__name__})
            return False
        steps.append({'step': step, 'ok': True, 'detail': detail if isinstance(detail, str) else ''})
        return True

    def _available_tracker(self, task_id: str):
        reason = self.unavailable_reason(task_id)
        if reason:
            raise HandoverUnavailableError(reason)
        return self._tracker(task_id)

    def _tracker(self, task_id: str):
        lookup = getattr(self._task_service, 'handover_tracker', None)
        return lookup(task_id) if callable(lookup) else None

# What makes the ticket theirs and visible to their kato. The comments, the
# note and this kato's own Stop are reported, but none of them decides it.
# Untagged on purpose, taking an old tag off is not part of it either: a tag
# left on only makes their kato wait for them.
LANDING_STEPS = (STEP_ASSIGN, STEP_TAG, STEP_OPEN)
LANDING_STEPS_UNTAGGED = (STEP_ASSIGN, STEP_OPEN)


def _result(task: str, handle: str, name: str, steps: list[dict], landing: tuple[str, ...]) -> dict:
    succeeded = {step['step'] for step in steps if step['ok']}
    assigned = STEP_ASSIGN in succeeded
    problems = [step for step in steps if not step['ok']]
    if not assigned:
        status = 'failed'
    elif problems:
        status = 'handed_over_with_problems'
    else:
        status = 'handed_over'
    return {
        'task_id': task,
        'status': status,
        'landed': all(step in succeeded for step in landing),
        'assignee': {'handle': handle, 'name': name},
        'steps': steps,
    }
