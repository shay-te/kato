"""Composition root for the agent backend.

Single ``CoreLib`` subclass that exposes the chosen backend
behind one attribute (``self.agent``) typed as the shared
``AgentProvider`` Protocol.
"""

from __future__ import annotations

from typing import Any

from agent_provider_contracts.agent_provider_contracts.agent_provider import (
    AgentProvider,
)
from core_lib.core_lib import CoreLib

from agent_backend_core_lib.agent_backend_core_lib.client.agent_client_factory import (
    AgentClientFactory,
)
from agent_backend_core_lib.agent_backend_core_lib.platform import AgentPlatform


class AgentBackendCoreLib(CoreLib):
    """Compose the configured agent backend."""

    def __init__(
        self,
        platform: AgentPlatform,
        cfg: Any,
        max_retries: int,
        *,
        testing: bool = False,
        docker_mode_on: bool = False,
        read_only_tools_on: bool = False,
        workspace_refusal_guidance: str = '',
        self_reply_prefixes: tuple = (),
        claude_model_resolver=None,
    ) -> None:
        super().__init__()
        factory = AgentClientFactory(
            max_retries=max_retries,
            testing=testing,
            docker_mode_on=docker_mode_on,
            read_only_tools_on=read_only_tools_on,
            workspace_refusal_guidance=workspace_refusal_guidance,
            self_reply_prefixes=self_reply_prefixes,
            claude_model_resolver=claude_model_resolver,
        )
        self.agent: AgentProvider = factory.build(platform, cfg)
