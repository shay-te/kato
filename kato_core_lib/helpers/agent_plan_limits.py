"""How much of an agent's plan is used and when it resets — what each agent can tell.

Codex keeps it in its own rollouts (``codex_core_lib.helpers.plan_limits``).
Claude Code and Grok show it only inside their own interactive ``/usage``, so for
them the answer is where to look, never a guess.
"""

from __future__ import annotations

from collections.abc import Callable

from kato_core_lib.helpers.agent_backend_readiness import backend_label

_ONLY_INSIDE_THE_CLI = {
    'claude': ('Claude Code does not tell other programs how much of its plan is left or when it '
               'resets. Type /usage in Claude Code to see it.'),
    'grok': ('Grok does not tell other programs how much of its plan is left or when it resets '
             '(it says only "try again later"). Run grok in a terminal and type /usage to see it.'),
}


def agent_plan_limits(backend: str, *, codex_limits: Callable[[], dict | None] | None = None) -> dict:
    """``{'backend', 'limits': {...} | None, 'note': str}`` — ``limits`` only when known."""
    backend = str(backend or '').strip().lower()
    if backend == 'codex':
        if codex_limits is None:
            from codex_core_lib.codex_core_lib.helpers.plan_limits import codex_plan_limits
            codex_limits = codex_plan_limits
        try:
            limits = codex_limits()
        except Exception:
            limits = None
        note = '' if limits else 'Codex has not recorded its plan usage yet — it does after its next run.'
        return {'backend': backend, 'limits': limits, 'note': note}
    note = _ONLY_INSIDE_THE_CLI.get(backend) or (
        f'{backend_label(backend)} does not tell other programs how much of its plan is left.'
    )
    return {'backend': backend, 'limits': None, 'note': note}
