"""New task's Autopilot / Auto-wait starts: the kato tag and the recorded level."""

import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from kato_core_lib.data_layers.service.local_task_service import (
    START_AUTO_WAIT, START_AUTOPILOT, START_IMPLEMENT, LocalTaskService,
)
from kato_core_lib.helpers.autopilot_store import automation_level


class LocalTaskAutomationStartTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = patch.dict(os.environ, {'KATO_AUTOPILOT_PATH': os.path.join(folder.name, 'a.json')})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _create(self, start_mode):
        tickets = MagicMock()
        tickets.create.return_value = ('UNA-7', [])
        workspaces = MagicMock()
        repositories = MagicMock()
        repositories.resolve_task_repositories.return_value = [MagicMock(id='api')]
        service = LocalTaskService(
            task_service=MagicMock(), repository_service=repositories,
            workspace_manager=workspaces, prepare_workspace=MagicMock(), ticket_creator=tickets,
        )
        service.create('Title', '', ['api'], on_tracker=True, start_mode=start_mode)
        return tickets.create.call_args.args[2], workspaces

    def test_each_start_tags_the_ticket_and_records_the_level(self):
        for mode in (START_AUTOPILOT, START_AUTO_WAIT):
            tags, workspaces = self._create(mode)
            self.assertIn(f'kato:{mode}', tags)
            workspaces.add_tag.assert_any_call('UNA-7', f'kato:{mode}')
            self.assertEqual(automation_level('UNA-7'), mode)

    def test_an_ordinary_start_adds_no_automation_tag(self):
        tags, _ = self._create(START_IMPLEMENT)
        self.assertEqual(tags, ['kato:repo:api'])
        self.assertEqual(automation_level('UNA-7'), '')


if __name__ == '__main__':
    unittest.main()
