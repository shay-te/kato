import types
import unittest
from unittest.mock import Mock

from kato_core_lib.data_layers.service.ticket_creation import TicketCreator


class TicketCreatorTests(unittest.TestCase):
    def setUp(self):
        self.tracker = Mock()
        self.tracker.create_issue.return_value = 'UNA-9'
        self.tracker.current_user.return_value = 'kato'
        self.tracker.get_issues_status.return_value = {'UNA-9': types.SimpleNamespace(exists=True, assignee='kato')}
        self.tasks = Mock(bot_login='me')
        self.tasks.subtask_tracker.return_value = self.tracker
        self.states = Mock()
        self.calls = Mock()
        self.calls.attach_mock(self.tracker.create_issue, 'create')
        self.calls.attach_mock(self.tasks.add_tag, 'tag')
        self.calls.attach_mock(self.states.move_task_to_in_progress, 'move')
        self.calls.attach_mock(self.tracker.assign_issue, 'assign')
        self.creator = TicketCreator(
            task_service=self.tasks, task_state_service=self.states, project='UNA',
        )

    def test_created_tagged_moved_and_only_then_assigned(self):
        self.assertEqual(self.creator.create('s', 'd', ['kato:repo:a', 'kato:repo:b']), ('UNA-9', []))
        self.assertEqual([c[0] for c in self.calls.mock_calls], ['create', 'tag', 'tag', 'move', 'assign'])

    def test_a_ticket_that_did_not_move_is_left_unassigned(self):
        self.states.move_task_to_in_progress.side_effect = RuntimeError('no')
        task_id, problems = self.creator.create('s', 'd', [])
        self.assertEqual(task_id, 'UNA-9')
        self.assertEqual(len(problems), 1)
        self.tracker.assign_issue.assert_not_called()

    def test_a_refused_tag_is_reported_and_the_rest_goes_on(self):
        self.tasks.add_tag.side_effect = RuntimeError('refused')
        _task_id, problems = self.creator.create('s', 'd', ['kato:repo:a'])
        self.assertIn('refused', problems[0])
        self.tracker.assign_issue.assert_called_once()


if __name__ == '__main__':
    unittest.main()
