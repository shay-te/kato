"""Use Bedrock Runtime as a coding backend through the shared provider API."""

from __future__ import annotations

import os
from tempfile import TemporaryDirectory
from threading import Event

from agent_core_lib.agent_core_lib.helpers.cancellable_process import run_cancellable
from agent_core_lib.agent_core_lib.per_turn_cli_shared import PerTurnCliAgentBehaviour
from bedrock_core_lib.bedrock_core_lib.session.wire_protocol import (
    DEFAULT_MAX_TURNS, validate_worker_mode, worker_arguments,
)
from sandbox_core_lib.sandbox_core_lib.workspace_delimiter import wrap_untrusted_workspace_content


class BedrockCliClient(PerTurnCliAgentBehaviour):
    """Run task prompts through the direct Bedrock worker."""

    CLI_DISPLAY_NAME = 'Amazon Bedrock'

    def validate_connection(self) -> None:
        if not self._model:
            raise ValueError('Set the Amazon Bedrock model ID or inference profile')
        self._run_model_access_validation()
        self._model_access_smoke_test_ran = True

    def _wrap_untrusted(self, text, *, source_path):
        return self._wrap_untrusted_text(text, source_path=source_path)

    @classmethod
    def _wrap_untrusted_text(cls, text, *, source_path):
        return wrap_untrusted_workspace_content(text, source_path=source_path)

    @staticmethod
    def _tool_guardrails_text():
        return 'Use the workspace file tools to inspect and edit files. Shell commands are unavailable.'

    def _translate_wire_event(self, raw):
        return [raw]

    def _run_model_access_validation(self):
        with TemporaryDirectory() as workspace:
            self._invoke(
                self.SMOKE_TEST_PROMPT, cwd=workspace, additional_dirs=[],
                model=self._model, resume_id='', read_only=True, probe=True,
                timeout=self.SMOKE_TEST_TIMEOUT_SECONDS, label='Bedrock model access',
                cancel_event=None,
            )

    def _run_prompt(
        self, *, prompt, cwd, additional_dirs, agent_session_id='', log_label='',
        task_id='', sandbox_override='', cancel_event=None, timeout_seconds=0, model='',
    ):
        return self._invoke(
            prompt, cwd=cwd, additional_dirs=additional_dirs, model=model or self._model,
            resume_id=agent_session_id, read_only=sandbox_override == 'read-only',
            probe=False, timeout=timeout_seconds or self._timeout_seconds,
            label=log_label or task_id or self.CLI_DISPLAY_NAME, cancel_event=cancel_event,
        )

    def _invoke(self, prompt, *, cwd, additional_dirs, model, resume_id, read_only,
                probe, timeout, label, cancel_event):
        validate_worker_mode(
            docker_mode_on=self._docker_mode_on, bypass_permissions=self._bypass_permissions,
        )
        command = worker_arguments(
            model=model, additional_dirs=additional_dirs, resume_id=resume_id,
            max_turns=self._max_turns or DEFAULT_MAX_TURNS, read_only=read_only, probe=probe,
        )
        process = run_cancellable(
            command, input_text=prompt, cwd=cwd or None, env=dict(os.environ),
            timeout_seconds=timeout, cancel_event=cancel_event if cancel_event is not None else Event(),
            logger=self.logger, label=label,
        )
        return self._parse_completed_process(process, log_label=label)
