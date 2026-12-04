"""Stream Bedrock worker events through the shared chat implementation."""

import sys
from typing import Any

from agent_core_lib.agent_core_lib.helpers.read_only_tools import is_read_only_tool_set
from agent_core_lib.agent_core_lib.session.per_turn_session import PerTurnCliSession
from bedrock_core_lib.bedrock_core_lib.session.wire_protocol import (
    DEFAULT_MAX_TURNS, validate_worker_mode, worker_arguments,
)


_EDIT_MODES = frozenset({'acceptEdits', 'bypassPermissions'})


class StreamingBedrockSession(PerTurnCliSession):
    """Resume a local transcript and stream events for each Bedrock turn."""

    DISPLAY_NAME = 'Amazon Bedrock'
    DEFAULT_BINARY = sys.executable
    PROMPT_ON_STDIN = True
    restart_on_permission_mode_change = True

    def __init__(self, **kwargs: Any) -> None:
        self.permission_mode = kwargs.pop('permission_mode', 'default')
        self.disallowed_tools = kwargs.pop('disallowed_tools', '')
        validate_worker_mode(docker_mode_on=kwargs.pop('docker_mode_on', False))
        # Auto uses the same scoped file tools as Edit automatically.
        self._read_only = (
            self.permission_mode not in _EDIT_MODES or is_read_only_tool_set(self.disallowed_tools)
        )
        self._max_turns = kwargs.pop('max_turns', None) or DEFAULT_MAX_TURNS
        super().__init__(**kwargs)

    def _translate_event(self, raw):
        return [raw]

    def _default_command(self, *, prompt, resume_id):
        return worker_arguments(
            model=self._model, additional_dirs=self._additional_dirs, resume_id=resume_id,
            max_turns=self._max_turns,
            read_only=self._read_only or self._sandbox_mode == 'read-only',
        )
