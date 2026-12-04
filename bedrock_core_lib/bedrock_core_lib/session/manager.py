"""Manage active Amazon Bedrock chats."""

from agent_core_lib.agent_core_lib.data.agent_backend import AgentBackend
from agent_core_lib.agent_core_lib.session.per_turn_manager import PerTurnSessionManager
from bedrock_core_lib.bedrock_core_lib.session.streaming import StreamingBedrockSession


class BedrockSessionManager(PerTurnSessionManager):
    """Start, find, and stop Bedrock chats."""

    AGENT_BACKEND = AgentBackend.BEDROCK.value
    SESSION_CLASS = StreamingBedrockSession
    DISPLAY_NAME = 'Amazon Bedrock'
    SESSION_OPTIONS = ('permission_mode', 'disallowed_tools', 'max_turns', 'docker_mode_on')
