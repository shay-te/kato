"""``kato:autopilot``: kato presses Done for the operator once the work is finished.

Done is the operator's own Done button — ``publish.finish_task_planning_session(
task, by_operator=True)``: push, pull request, the ticket's move, the Slack
post. Nothing here publishes in a way of its own.

The work is finished when:

* a chat (a ``kato:wait-planning`` ticket, a local task) — the agent printed
  ``<KATO_TASK_DONE>``, which a task on autopilot is told to do
  (``helpers/autopilot_guidance_utils.py``);
* a task kato ran by itself — it parked after its tests.

Then a ``kato:review-loop`` tag runs that loop first, and only a CLEAN loop
presses Done. A loop that ends any other way (stuck, out of rounds, stopped,
failed, nothing to review) leaves the task to the operator, as does a
``kato:wait-before-git-push`` tag: that tag says "ask me before pushing", and
it is the stricter statement. Whatever autopilot decides, it says so in the
task's status feed.

``kato:auto-wait`` takes the same road and stops before Done: the work, then
— only when the ticket also has a ``kato:review-loop`` tag — the review loop
(kato's park starts it, ``AgentService._review_loop_rounds``), then the
operator's own Done. Neither level implies a loop: auto-wait used to default to
the full rounds, and an untagged Auto task ran five review rounds nobody asked
for (2026-11-30). Its done token never publishes, whatever the loop says. With
both tags, auto-wait wins (``helpers/autopilot_store.py``).

A tagged auto-wait task is reviewed ONCE, at its first finish. The agent prints the done
token after every request the operator makes later too (its prompt tells it to
finish by itself), and each one started a whole new loop: "whenever I tell him
a prompt to fix something he will start the review loops again … wastes
tokens" (2026-11-17). So a task that already had a loop (``already_reviewed``)
gets none from a done token; the loop view's button starts another.
"""

from __future__ import annotations

import threading
from typing import Callable

from kato_core_lib.helpers.autopilot_store import AUTO_WAIT, automation_level, is_autopilot
from kato_core_lib.helpers.late_binding import provider_for
from kato_core_lib.helpers.mission_logging_utils import log_mission_step

#: The review loop's verdict that lets autopilot press Done.
CLEAN_REVIEW = 'clean'

#: Said when an auto-wait task finishes with no ``kato:review-loop`` tag.
_NO_LOOP_ASKED = (
    'auto-wait: the agent is done; no review loop was asked for (tag the ticket '
    'kato:review-loop for one) — the task waits for you to press Done'
)


def _run_in_thread(work: Callable[[], object], name: str) -> None:
    threading.Thread(target=work, name=name, daemon=True).start()


class AutopilotFinisher(object):
    """Decides, at each "the work is finished" moment, whether to press Done."""

    def __init__(
        self,
        *,
        press_done: Callable[[str], dict],
        read_task: Callable[[str], object],
        review_rounds: Callable[[object], int],
        start_review_loop: Callable[[object], None],
        already_reviewed: Callable[[str], bool],
        holds_push: Callable[[object], bool],
        runner_in_flight: Callable[[str], bool],
        logger,
        run_in_background: Callable[[Callable[[], object], str], None] = _run_in_thread,
    ) -> None:
        self._press_done = press_done
        self._read_task = read_task
        self._review_rounds = review_rounds
        self._start_review_loop = start_review_loop
        self._already_reviewed = already_reviewed
        self._holds_push = holds_push
        self._runner_in_flight = runner_in_flight
        self._get_logger = provider_for(logger)
        self._background = run_in_background

    def agent_said_done(self, task_id: object) -> bool:
        """The agent printed the done token. True when autopilot took it over,
        and the caller must not publish by itself."""
        task_id = _norm(task_id)
        level = automation_level(task_id)
        if not level:
            return False
        if self._runner_in_flight(task_id):
            # A task kato runs by itself still has its tests to pass; it
            # parks after them, and that is where Done is pressed — or, on
            # auto-wait, where its review loop starts.
            self._say(task_id, (
                'auto-wait: the agent is done; kato\'s own run parks next (its review loop '
                'runs then, if the ticket asks for one)'
                if level == AUTO_WAIT
                else 'autopilot: the agent is done; Done is pressed once kato\'s own run parks'
            ))
            return True
        if level == AUTO_WAIT:
            self._review_then_wait(task_id)
            return True
        try:
            task = self._read_task(task_id)
        except Exception:
            self._get_logger().exception('autopilot: could not read task %s', task_id)
            task = None
        if task is None:
            # Without the task its review-loop and push tags are unknown, and
            # guessing could push work the operator asked to see first.
            self._say(task_id, 'autopilot: could not read the task, so Done was not pressed — press it yourself')
            return True
        if self._leaves_push_to_operator(task_id, task):
            return True
        if self._review_rounds(task):
            self._say(task_id, 'autopilot: the agent is done; the review loop runs before Done')
            self._start_review_loop(task)
            return True
        self.press(task_id)
        return True

    def task_parked(self, task) -> dict | None:
        """A task kato ran by itself parked after its tests. Its review loop
        (if tagged) was started by the park. The Done result, or None."""
        task_id = _norm(getattr(task, 'id', ''))
        if automation_level(task_id) == AUTO_WAIT:
            self._say(task_id, (
                'auto-wait: the review loop runs; Done is yours once it is over'
                if self._review_rounds(task)
                else _NO_LOOP_ASKED
            ))
            return None
        if not is_autopilot(task_id) or self._leaves_push_to_operator(task_id, task):
            return None
        if self._review_rounds(task):
            self._say(task_id, 'autopilot: Done is pressed once the review loop is clean')
            return None
        return self.press(task_id)

    def review_loop_finished(self, task_id: object, status: object) -> None:
        """A review loop ended. A clean one presses Done (in the background:
        this is called on the loop's own thread)."""
        task_id = _norm(task_id)
        level = automation_level(task_id)
        if not level:
            return
        verdict = str(getattr(status, 'value', status) or '')
        if level == AUTO_WAIT:
            self._say(
                task_id,
                f'auto-wait: the review loop ended {_said(verdict)} — the task waits for you to press Done',
            )
            return
        if verdict != CLEAN_REVIEW:
            self._say(
                task_id,
                f'autopilot: the review loop ended {_said(verdict)}, '
                'so Done was not pressed — the task is yours',
            )
            return
        self._background(lambda: self.press(task_id), f'autopilot-done-{task_id}')

    def press(self, task_id: str) -> dict | None:
        """Press Done — the button's own call — and say how it went."""
        self._say(task_id, 'autopilot: pressing Done (push, pull request, ticket)')
        try:
            result = self._press_done(task_id) or {}
        except Exception:
            self._get_logger().exception('autopilot: Done failed for task %s', task_id)
            self._say(task_id, 'autopilot: Done failed — see the log; press it yourself')
            return None
        if result.get('finished'):
            where = 'Done' if result.get('moved_to_done') else 'In Review'
            self._say(task_id, f'autopilot: Done pressed — the task moved to {where}')
        else:
            why = str(result.get('move_error') or result.get('error') or 'nothing was published')
            self._say(task_id, f'autopilot: Done did not finish the task: {why}')
        return result

    def _review_then_wait(self, task_id: str) -> None:
        """Auto-wait's done token from a chat: its review loop starts — only
        when the ticket's ``kato:review-loop`` tag asks for one, and not when
        the task had one already — and nothing is pushed: whatever the loop
        says, Done stays the operator's."""
        if self._already_reviewed(task_id):
            self._say(task_id, (
                'auto-wait: the agent is done; this task already had its review loop, so none '
                'starts again — start one from the review loop button if you want another'
            ))
            return
        try:
            task = self._read_task(task_id)
        except Exception:
            self._get_logger().exception('auto-wait: could not read task %s', task_id)
            task = None
        if task is None:
            self._say(task_id, 'auto-wait: could not read the task, so its review loop did not start')
            return
        if not self._review_rounds(task):
            self._say(task_id, _NO_LOOP_ASKED)
            return
        self._say(task_id, 'auto-wait: the agent is done; the review loop runs, then Done is yours')
        self._start_review_loop(task)

    def _leaves_push_to_operator(self, task_id: str, task) -> bool:
        if not self._holds_push(task):
            return False
        self._say(
            task_id,
            'autopilot: the task also asks to wait before pushing, so Done was not pressed — '
            'the task is yours',
        )
        return True

    def _say(self, task_id: str, message: str) -> None:
        log_mission_step(self._get_logger(), task_id, message)


def _said(verdict: str) -> str:
    return verdict.replace('_', ' ') or 'without a verdict'


def _norm(task_id: object) -> str:
    return str(task_id or '').strip()
