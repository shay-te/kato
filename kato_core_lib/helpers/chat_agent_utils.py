"""Select and initialize the first chat for a new task."""

from __future__ import annotations

from agent_core_lib.agent_core_lib.session.record import AgentSessionRecord
from kato_core_lib.helpers.kato_settings_store_utils import live_setting

CHAT_AGENT_KEY = 'KATO_CHAT_AGENT'
INSTALLABLE_CHAT_AGENTS = ('claude', 'codex', 'grok', 'opencode')
CHAT_AGENTS = (*INSTALLABLE_CHAT_AGENTS, 'bedrock')


def normalized_chat_agent(value: object) -> str:
    """``value`` as a chat agent name, or '' when it is not one."""
    agent = str(value or '').strip().lower()
    if agent == 'gpt':
        return 'codex'
    return agent if agent in CHAT_AGENTS else ''


def chat_agent(env: dict | None = None) -> str:
    """The operator's pick for new tasks' chats ('' = none made)."""
    return normalized_chat_agent(live_setting(CHAT_AGENT_KEY, env))


def preferred_chat_agent(manager, agent: str) -> str:
    """Return a wired preference when it differs from the router default."""
    available = getattr(manager, 'available_backends', None)
    if not agent or not callable(available) or agent not in available():
        return ''
    default = getattr(manager, 'default_backend', None)
    default = default() if callable(default) else default
    return '' if agent == default else agent


def start_on_chosen_agent(manager, task_id: str, agent: str, *, task_summary: str = '') -> bool:
    """Write ``task_id``'s first chat record on ``agent``; whether it did."""
    agent = preferred_chat_agent(manager, agent)
    if not agent:
        return False
    get_record = getattr(manager, 'get_record', None)
    save_record = getattr(manager, 'save_record', None)
    if not (callable(get_record) and callable(save_record)):
        return False
    if get_record(task_id) is not None:
        return False
    save_record(AgentSessionRecord(
        task_id=str(task_id).strip(), task_summary=str(task_summary or ''), agent_backend=agent,
    ))
    return True
