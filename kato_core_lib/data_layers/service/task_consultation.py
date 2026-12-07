"""Connect task consultations to configured agents, storage, and the plan writer."""

import hashlib
import json
from pathlib import Path

from agent_backend_core_lib.agent_backend_core_lib.client.agent_client_factory import AgentClientFactory
from agent_backend_core_lib.agent_backend_core_lib.platform import AgentPlatform
from multi_chat_core_lib.multi_chat_core_lib.service import ConsultationConflict, MultiChatService
from utils_core_lib.utils_core_lib.atomic_write import atomic_write_json

from kato_core_lib.data_layers.service.implementation_service import ImplementationService
from kato_core_lib.data_layers.service.read_only_investigation import read_only_task_investigation
from kato_core_lib.helpers.kato_paths_utils import kato_home_path
from kato_core_lib.helpers.chat_name_store import normalize_chat_name
from kato_core_lib.helpers.plan_writer import PLAN_FILENAME, read_task_plan, write_plan
from kato_core_lib.helpers.workspace_repo_utils import task_workspace_root


class TaskConsultation(MultiChatService):
    """Run selected read-only providers inside one task workspace."""

    backends = tuple(platform.value for platform in AgentPlatform if platform != AgentPlatform.OPENHANDS)

    def __init__(self, *, config, workspace_manager, docker_mode_on, state_dir=None):
        self._workspace_manager = workspace_manager
        self._directory = Path(state_dir or kato_home_path('consultations', env_key='KATO_CONSULTATIONS_DIR'))
        self._config = config
        self._factory = AgentClientFactory(
            max_retries=0, testing=True, docker_mode_on=docker_mode_on,
            permission_bypass_allowed=False,
        )
        super().__init__(backends=self.backends, investigate=self._ask_agent, load=self._read, save=self._write)

    def workspace_ready(self, task_id):
        return bool(task_workspace_root(self._workspace_manager, task_id))

    def ask(self, task_id, question, *, review_of=None):
        if not self.workspace_ready(task_id):
            raise ConsultationConflict('Prepare the task workspace before running a consultation.')
        return super().ask(task_id, question, review_of=review_of)

    def rename(self, task_id, name):
        return super().rename(task_id, normalize_chat_name(name) if isinstance(name, str) else None)

    def save_plan(self, task_id, turn_id, *, replace=False):
        root = task_workspace_root(self._workspace_manager, task_id)
        if not root:
            raise ConsultationConflict('Prepare the task workspace before saving the plan.')
        answer = self.answer(task_id, turn_id)
        current = read_task_plan(self._workspace_manager, task_id)
        if current == answer.strip():
            return
        if not write_plan(root, answer, replace=replace):
            if not replace and (Path(root) / PLAN_FILENAME).exists():
                raise ConsultationConflict('This task already has a plan. Confirm replacement to save this answer.')
            raise OSError('Could not write the task plan.')

    def _ask_agent(self, task_id, model, prompt, cancel):
        provider = self._factory.build(AgentPlatform(model['backend']), self._config)
        task = self._workspace_manager.get(task_id)
        if task is not None:
            prompt += '\n\nTask context (reference only):\n' + json.dumps(
                {'title': task.task_summary, 'description': task.task_description}, ensure_ascii=False,
            )
        return read_only_task_investigation(
            ImplementationService(provider), self._workspace_manager, task_id, prompt,
            log_label='multi-chat consultation', cancel_event=cancel,
            timeout_seconds=600, model=model['model'], require_workspace=True,
        )

    def _path(self, task_id):
        key = hashlib.sha256(task_id.encode()).hexdigest()
        return self._directory / f'{key}.json'

    def _read(self, task_id):
        try:
            return json.loads(self._path(task_id).read_text(encoding='utf-8'))
        except FileNotFoundError:
            return None

    def _write(self, task_id, state):
        atomic_write_json(self._path(task_id), state, raise_on_error=True)
