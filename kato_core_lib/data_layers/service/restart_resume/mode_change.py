"""After a mode change restarted a working chat: tell the agent to carry on.

Leaving Plan or Explain needs a new process (the mode is fixed when the agent
starts), so the old one is stopped, mid-turn or not. Without this the work just
ended there, and the operator found a silent chat they had to write to.
"""

from __future__ import annotations

from kato_core_lib.data_layers.service.restart_resume.resumer import RESUMED, AgentResumer
from kato_core_lib.data_layers.service.restart_resume.wiring import run_in_background
from kato_core_lib.data_layers.service.review_loop_adapters import KatoChatChannel
from kato_core_lib.helpers.logging_utils import configure_logger

#: Labelled as kato's own. A plan or a question cut off by the restart was never
#: answered, and the new mode must not read as a yes to it.
MODE_CHANGE_PROMPT = (
    'Kato — continuing after a mode change\n\n'
    'The operator changed this chat\'s mode while you were working, and kato restarted '
    'you to apply it. Continue the work from where you stopped. A command that was '
    'running did not finish: run it again if you still need its result. If you were '
    'waiting for the operator to approve a plan or answer a question, they have not: '
    'ask again.'
)


def continue_after_mode_change(
    task_id: str, *, session_manager, workspace_manager, comment_runs,
    run_later=run_in_background, logger=None,
) -> None:
    """Restart the chat in its new mode and tell it to go on, off this thread.

    Not when the mode is Plan or Explain by then, nor when the chat is already
    running again (the operator wrote to it first)."""
    logger = logger or configure_logger('ModeChange')
    resumer = AgentResumer(
        channel=KatoChatChannel(
            comment_runs=comment_runs, session_manager=session_manager,
            workspace_manager=workspace_manager, label='continue after a mode change',
        ),
        session_manager=session_manager, workspace_manager=workspace_manager, logger=logger,
    )

    def work() -> None:
        outcome = resumer.resume_one(task_id, MODE_CHANGE_PROMPT)
        if outcome == RESUMED:
            logger.info('task %s: restarted its agent in the new mode and told it to continue', task_id)
        else:
            logger.warning('task %s: its agent was stopped by a mode change, but %s', task_id, outcome)

    run_later(work)
