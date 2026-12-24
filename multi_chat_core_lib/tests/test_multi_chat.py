import copy
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from multi_chat_core_lib.multi_chat_core_lib.consultation import ConsultationError, _ask, selection
from multi_chat_core_lib.multi_chat_core_lib.service import ConsultationConflict, MultiChatService

MODELS = [{'backend': 'a', 'model': 'a-1'}, {'backend': 'a', 'model': 'a-2'}, {'backend': 'b', 'model': ''}]
BACKENDS = ['a', 'b']


class MultiChatTests(unittest.TestCase):
    def setUp(self):
        self.disk = {}

    def service(self, investigate):
        def save(task, state):
            self.disk[task] = copy.deepcopy(state)

        return MultiChatService(
            backends=BACKENDS, investigate=investigate,
            load=lambda task: copy.deepcopy(self.disk.get(task)), save=save,
        )

    def completed(self, service, task='task'):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            state = service.state(task)
            if not state['running']:
                return state['turns'][-1]
            time.sleep(0.005)
        self.fail('consultation did not finish')

    def test_validation(self):
        self.assertEqual(selection(MODELS, 1, BACKENDS)['master'], 1)
        for models, master in [
            (None, 0), ([], 0), (MODELS, True), (MODELS, 3), (MODELS, -1),
            ([None, {}], 0), ([{'backend': 'c'}, MODELS[0]], 0),
            ([{'backend': 'a', 'model': None}, MODELS[0]], 0),
            ([{'backend': 'a', 'model': '--flag'}, MODELS[0]], 0),
            ([MODELS[0], MODELS[0]], 0),
        ]:
            with self.subTest(models=models, master=master), self.assertRaises(ConsultationError):
                selection(models, master, BACKENDS)

    def test_independent_parallel_replies_and_one_synthesis_then_follow_up(self):
        writers = threading.Barrier(3)
        calls = []

        def investigate(task, model, prompt, cancel):
            calls.append((model, prompt))
            if 'Write one answer' in prompt:
                return 'Combined plan.'
            writers.wait(timeout=2)
            if model == MODELS[2]:
                raise RuntimeError('provider rate limit')
            return f"Unique finding from {model['model']}"

        service = self.service(investigate)
        service.configure('task', MODELS, 1)
        with self.assertLogs('multi_chat_core_lib', level='WARNING'):
            service.ask('task', 'First question')
            first = self.completed(service)
            self.assertEqual(first['answer'], 'Combined plan.')
            self.assertEqual(first['master'], MODELS[1])
            self.assertEqual(first['replies'][2]['error'], 'The provider reported a usage or rate limit. The agent said: provider rate limit')
            self.assertEqual(len(calls), 4)
            master, synthesis = calls[-1]
            self.assertEqual(master, MODELS[1])
            self.assertIn('Unique finding from a-1', synthesis)
            self.assertIn('Unique finding from a-2', synthesis)
            resumed = self.service(investigate)
            resumed.ask('task', 'Follow-up')
            self.assertEqual(self.completed(resumed)['answer'], first['answer'])
        for _, prompt in calls[4:]:
            self.assertIn('First question', prompt)
            self.assertIn('Combined plan.', prompt)
            self.assertIn('Follow-up', prompt)
        self.assertEqual(len(calls), 8)
        self.assertEqual(service.answer('task', first['id']), 'Combined plan.')
        self.assertEqual(service.state('other')['turns'], [])
        with self.assertRaises(ConsultationError):
            service.answer('other', first['id'])

    def test_stop_prevents_synthesis_and_rejects_overlapping_turn(self):
        entered = threading.Event()
        calls = []

        def investigate(task, model, prompt, cancel):
            calls.append(prompt)
            entered.set()
            cancel.wait(2)
            return 'An individual reply.'

        service = self.service(investigate)
        service.configure('task', MODELS, 0)
        service.ask('task', 'Question')
        self.assertTrue(entered.wait(2))
        with self.assertRaises(ConsultationConflict):
            service.ask('task', 'Overlapping question')
        with self.assertRaises(ConsultationConflict):
            service.configure('task', MODELS, 1)
        with self.assertRaises(ConsultationConflict):
            service.rename('task', 'In progress')
        service.stop('task')
        self.assertEqual(self.completed(service)['error'], 'Consultation stopped.')
        self.assertFalse(any('Write one answer' in prompt for prompt in calls))
        self.assertFalse(service.stop('task')['running'])

    def test_thread_name_and_exact_user_prompt_are_persisted(self):
        service = self.service(lambda *args: 'Answer.')
        with self.assertRaises(ConsultationError):
            service.rename('task', 'Name')
        with self.assertRaises(ConsultationError):
            service.rename('task', None)
        service.configure('task', MODELS, None)
        self.assertEqual(service.rename('task', 'Named')['name'], 'Named')
        question = ' First line\n  Second line\n'
        service.ask('task', question)
        turn = self.completed(service)
        self.assertEqual(turn['question'], question)
        self.assertGreater(turn['asked_at'], 0)
        self.assertEqual(self.service(lambda *args: '').state('task')['name'], 'Named')

    def test_review_runs_one_round_with_the_current_team_and_preserves_the_draft(self):
        calls = []

        def investigate(task, model, prompt, cancel):
            calls.append((model, prompt))
            if 'Facilitate an anonymous Delphi round' in prompt:
                return '{"decisions":[{"proposal":"Specify how the plan is verified","for":"Catch regressions"}]}'
            if 'Independently assess' in prompt:
                position = 'oppose' if model['backend'] == 'b' else 'support'
                return '{"votes":[{"id":1,"position":"%s","reason":"Check verification."}]}' % position
            if 'Revise the draft' in prompt:
                return 'Revised plan.\n<!-- consultation-changes -->\nAdded verification.'
            return 'Original plan.'

        service = self.service(investigate)
        service.configure('task', MODELS, 1)
        service.ask('task', 'Plan the change')
        first = self.completed(service)
        service.configure('task', [*MODELS[:2], {'backend': 'b', 'model': 'b-2'}], 1)
        with self.assertRaises(ConsultationError):
            service.ask('task', None, review_of='unknown')
        service.ask('task', None, review_of=first['id'])
        revised = self.completed(service)
        self.assertEqual(revised['review_of'], first['id'])
        self.assertEqual(revised['master'], MODELS[1])
        self.assertEqual(revised['answer'], 'Revised plan.')
        self.assertEqual(revised['changes'], 'Added verification.')
        self.assertEqual(service.answer('task', first['id']), 'Original plan.')
        self.assertEqual(len(calls), 9)
        # The panel set NOW reviews, never the one that wrote the answer (b's model was replaced).
        self.assertEqual([reply['model'] for reply in revised['replies']], ['a-1', 'a-2', 'b-2'])
        self.assertEqual(revised['decisions'][0]['status'], 'majority')
        self.assertEqual(revised['decisions'][0]['oppose'], 1)
        self.assertIn('Original plan.', calls[4][1])
        for _, prompt in calls[5:8]:
            self.assertNotIn('Original plan.', prompt)
            self.assertIn('Plan the change', prompt)
            self.assertNotIn('a-1', prompt)
            self.assertNotIn('"majority"', prompt)
        self.assertIn('Specify how the plan is verified', calls[-1][1])
        service.ask('task', None, review_of=revised['id'])
        self.assertEqual(self.completed(service)['decisions'][0]['status'], 'majority')
        self.assertEqual(len(calls), 14)
        next_agenda = calls[9][1]
        self.assertIn('previous_decisions', next_agenda)
        self.assertIn('"position": "oppose", "reason": "Check verification."', next_agenda)
        self.assertEqual(next_agenda.count('"position": "support"'), 1)
        self.assertNotIn('"support": 2', next_agenda)

    def test_review_preserves_an_original_answer_when_revision_is_empty(self):
        def investigate(task, model, prompt, cancel):
            if 'Facilitate an anonymous Delphi round' in prompt:
                return '{"decisions":[{"proposal":"Keep tests"}]}'
            if 'Independently assess' in prompt:
                return '{"votes":[{"id":1,"position":"support","reason":"Tests verify the change."}]}'
            if 'Revise the draft' in prompt:
                return '<!-- consultation-changes -->\nOnly a summary.'
            return 'Original plan.'

        service = self.service(investigate)
        service.configure('task', MODELS, 0)
        service.ask('task', 'Question')
        original = self.completed(service)
        service.ask('task', None, review_of=original['id'])
        review = self.completed(service)
        self.assertFalse(review['answer'])
        self.assertEqual(review['error'], 'The moderator returned an empty revision.')
        self.assertEqual(service.answer('task', original['id']), 'Original plan.')

    def test_invalid_agenda_or_ballots_do_not_generate_a_revision(self):
        for agenda in ('bad JSON', '{"decisions":[{"proposal":"Keep tests"}]}'):
            with self.subTest(agenda=agenda):
                calls = []

                def investigate(task, model, prompt, cancel):
                    calls.append(prompt)
                    if 'Facilitate an anonymous Delphi round' in prompt:
                        return agenda
                    return 'Original plan.'

                service = self.service(investigate)
                service.configure('task', MODELS, None)
                service.ask('task', 'Question')
                original = self.completed(service)
                self.assertEqual(original['master'], MODELS[0])
                service.ask('task', None, review_of=original['id'])
                review = self.completed(service)
                self.assertFalse(review['answer'])
                self.assertTrue(review['error'])
                self.assertFalse(any('Revise the draft' in prompt for prompt in calls))

    def test_cancelled_ballot_or_failed_summary_keeps_the_original_answer(self):
        for stop_during_ballot in (True, False):
            with self.subTest(stop_during_ballot=stop_during_ballot):
                def investigate(task, model, prompt, cancel):
                    if 'Facilitate an anonymous Delphi' in prompt:
                        return '{"decisions":[{"proposal":"Verify changes"}]}'
                    if 'Independently assess' in prompt:
                        if stop_during_ballot:
                            cancel.set()
                        return '{"votes":[{"id":1,"position":"support","reason":"Catches regressions"}]}'
                    if 'Revise the draft' in prompt:
                        return ''
                    return 'Original plan.'

                service = self.service(investigate)
                service.configure('task', MODELS, None)
                service.ask('task', 'Question')
                original = self.completed(service)
                service.ask('task', None, review_of=original['id'])
                review = self.completed(service)
                expected = 'Consultation stopped.' if stop_during_ballot else 'The agent returned an empty reply.'
                self.assertEqual(review['error'], expected)
                self.assertEqual(review['decisions'][0]['proposal'], 'Verify changes')
                self.assertEqual(service.answer('task', original['id']), 'Original plan.')

    def test_formatter_comes_from_the_responding_participants(self):
        def investigate(task, model, prompt, cancel):
            if model == MODELS[0]:
                return ''
            return 'Answer.'

        service = self.service(investigate)
        service.configure('task', MODELS, None)
        service.ask('task', 'Question')
        turn = self.completed(service)
        self.assertEqual(turn['answer'], 'Answer.')
        self.assertEqual(turn['master'], MODELS[1])

    def test_empty_replies_and_interrupted_turn(self):
        service = self.service(lambda *args: ' ')
        with self.assertRaises(ConsultationError):
            service.ask('task', 'Question')
        service.configure('task', MODELS, 0)
        for question in (' ', 'a' * 24001, None):
            with self.assertRaises(ConsultationError):
                service.ask('task', question)
        service.ask('task', 'First')
        self.assertEqual(self.completed(service)['error'], 'No model returned a reply.')
        self.disk['task']['turns'][-1]['pending'] = True
        old = self.service(lambda *args: 'Answer.')
        self.assertEqual(old.state('task')['turns'][-1]['error'], 'The consultation was interrupted.')
        old.ask('task', 'Again')
        self.assertEqual(self.completed(old)['answer'], 'Answer.')

    def test_synthesis_failure_preserves_individual_replies(self):
        def answer(task, model, prompt, cancel):
            return '' if 'Write one answer' in prompt else 'An independent reply.'

        service = self.service(answer)
        service.configure('task', MODELS, 0)
        service.ask('task', 'Question')
        turn = self.completed(service)
        self.assertFalse(turn['answer'])
        self.assertEqual(len(turn['replies']), 3)
        self.assertIn('empty reply', turn['error'])
        with self.assertRaises(ConsultationError):
            service.answer('task', turn['id'])

    def test_unavailable_models_report_timeout_and_unexpected_failure(self):
        def investigate(task, model, prompt, cancel):
            if model == MODELS[0]:
                raise TimeoutError('Provider timed out')
            raise RuntimeError('Secret details')

        service = self.service(investigate)
        service.configure('task', MODELS, 0)
        with self.assertLogs('multi_chat_core_lib', level='WARNING'):
            service.ask('task', 'Question')
            turn = self.completed(service)
        self.assertEqual(turn['replies'][0]['error'], 'The agent timed out.')
        self.assertIn('See the server log', turn['replies'][1]['error'])
        self.assertNotIn('Secret details', repr(turn))

    def test_shutdown_cancels_active_work_and_skips_queued_agents(self):
        all_started = threading.Barrier(5)
        models = [{'backend': 'a', 'model': f'a-{index}'} for index in range(5)]

        def investigate(task, model, prompt, cancel):
            all_started.wait(timeout=2)
            cancel.wait(2)
            raise RuntimeError('Cancelled process')

        service = self.service(investigate)
        service.configure('task', models, 0)
        service.ask('task', 'Question')
        all_started.wait(timeout=2)
        service.shutdown()
        turn = self.completed(service)
        self.assertEqual([reply['error'] for reply in turn['replies']], ['Stopped.'] * 5)
        self.assertEqual(turn['error'], 'Consultation stopped.')

    def test_resource_failures_clear_the_active_turn(self):
        service = self.service(lambda *args: 'Answer.')
        service.configure('task', MODELS, 0)
        with patch.object(threading.Thread, 'start', side_effect=RuntimeError('Thread limit')):
            with self.assertRaises(RuntimeError):
                service.ask('task', 'Question')
        self.assertEqual(service.state('task')['turns'][-1]['error'], 'The consultation was interrupted.')
        with patch.object(ThreadPoolExecutor, 'submit', side_effect=RuntimeError('Thread limit')):
            with self.assertLogs('multi_chat_core_lib', level='WARNING'):
                service.ask('task', 'Question')
                self.assertEqual(self.completed(service)['error'], 'The consultation could not complete.')

        def save(task, state):
            if not state['turns'][-1]['pending']:
                raise OSError('Disk full')
            self.disk[task] = copy.deepcopy(state)

        saving = MultiChatService(
            backends=BACKENDS, investigate=lambda *args: 'Reply',
            load=lambda task: copy.deepcopy(self.disk[task]), save=save,
        )
        with self.assertLogs('multi_chat_core_lib', level='WARNING'):
            saving.ask('task', 'Question')
            self.assertEqual(self.completed(saving)['error'], 'The consultation was interrupted.')

    def test_a_large_answer_keeps_recent_context_and_caps_history(self):
        calls = []

        def investigate(task, model, prompt, cancel):
            calls.append(prompt)
            return 'large answer ' + 'a' * 50_000 if len(calls) < 5 else 'Follow-up answer'

        service = self.service(investigate)
        service.configure('task', MODELS, 0)
        service.ask('task', 'Question')
        self.completed(service)
        service.ask('task', 'Question two')
        self.completed(service)
        self.assertIn('[Previous answer shortened.]', calls[4])
        service.ask('task', 'Question three')
        self.completed(service)
        self.assertIn('Question two', calls[8])
        self.assertNotIn('large answer', calls[8])


class SignedOutTests(unittest.TestCase):
    # A signed-out CLI said "failed to respond, see the server log", hiding its
    # own one-line fix (Grok: "Not signed in … run: grok login --device-code").
    def test_a_signed_out_agent_says_so_in_its_own_words(self):
        never = threading.Event()
        grok = RuntimeError('Grok CLI exited with status 1: Not signed in. To authenticate without a browser, run:\n'
                            '  grok login --device-code\n\nAlternatively, set the XAI_API_KEY environment variable.')
        for exc, expected in [
            (grok, 'Not signed in. The agent said: Not signed in. To authenticate without a browser, run: '
                   'grok login --device-code Alternatively, set the XAI_API_KEY environment variable.'),
            (RuntimeError('Codex CLI exited with status 1: You’ve hit your usage limit. Try again at Dec 27th, 2026 12:27 AM.'),
             'The provider reported a usage or rate limit. The agent said: '
             'You’ve hit your usage limit. Try again at Dec 27th, 2026 12:27 AM.'),
            (RuntimeError('Not logged in · Please run /login'),
             'Not signed in. The agent said: Not logged in · Please run /login'),
            (RuntimeError("Grok CLI exited with status 1: Couldn't set model 'grok-4.6': Invalid params: "
                          "\"unknown model id\". Run 'grok models' to see available models."),
             "That model is not available. The agent said: Couldn't set model 'grok-4.6': Invalid params: "
             "\"unknown model id\". Run 'grok models' to see available models."),
            (RuntimeError('Amazon Bedrock CLI reported an error: Bedrock reached the limit of 60 model rounds.'),
             'The agent failed to respond. The agent said: Bedrock reached the limit of 60 model rounds.'),
            (RuntimeError('Codex CLI exited with status 2:   '),
             'The agent failed to respond. See the server log for details.'),
        ]:
            def investigate(task, model, prompt, cancel, exc=exc):
                raise exc

            with self.subTest(exc=str(exc)), self.assertLogs('multi_chat_core_lib', level='WARNING'):
                reply = _ask(investigate, 'task', MODELS[2], 'q', never)
            self.assertEqual(reply['error'], expected)
        long = RuntimeError('not signed in ' + 'x' * 1000)
        with self.assertLogs('multi_chat_core_lib', level='WARNING'):
            reply = _ask(lambda *args: (_ for _ in ()).throw(long), 'task', MODELS[2], 'q', never)
        self.assertLessEqual(len(reply['error']), 450)

    # A usage limit printed two tracebacks per round for a reason the CLI had
    # already said in one line; an unknown failure keeps its traceback.
    def test_a_known_cause_is_one_warning_line_and_an_unknown_one_keeps_its_traceback(self):
        never = threading.Event()
        limit = RuntimeError('Codex CLI exited with status 1: You’ve hit your usage limit. Try again at Dec 27th.')
        with self.assertLogs('multi_chat_core_lib', level='WARNING') as logs:
            _ask(lambda *args: (_ for _ in ()).throw(limit), 'task', MODELS[2], 'q', never)
        self.assertEqual([record.levelname for record in logs.records], ['WARNING'])
        self.assertIsNone(logs.records[0].exc_info)
        self.assertIn('Try again at Dec 27th.', logs.records[0].getMessage())
        with self.assertLogs('multi_chat_core_lib', level='WARNING') as logs:
            _ask(lambda *args: (_ for _ in ()).throw(KeyError('x')), 'task', MODELS[2], 'q', never)
        self.assertEqual([record.levelname for record in logs.records], ['ERROR'])
        self.assertIsNotNone(logs.records[0].exc_info)


class ProgressTests(unittest.TestCase):
    def test_round_progress_records_each_model_state_and_time(self):
        from multi_chat_core_lib.multi_chat_core_lib.progress import PLAIN_STEPS, RoundProgress

        seen = []
        ticks = iter([10, 25, 40, 55])
        progress = RoundProgress(seen.append, clock=lambda: next(ticks))
        progress.plan(PLAIN_STEPS)
        progress.begin(0, MODELS[:2])
        progress.working(0, 0)
        progress.working(0, 1)
        progress.finished(0, 0)
        progress.finished(0, 1, 'The agent timed out.')
        progress.begin(1, MODELS[:1])
        self.assertEqual(len(seen), 7)
        self.assertEqual(seen[0], {'step': 0, 'steps': [{'key': 'answers', 'models': []},
                                                         {'key': 'combined', 'models': []}]})
        answers = seen[5]['steps'][0]['models']
        self.assertEqual(answers[0], {'backend': 'a', 'model': 'a-1', 'state': 'done', 'started_at': 10,
                                      'finished_at': 40, 'error': ''})
        self.assertEqual((answers[1]['state'], answers[1]['started_at'], answers[1]['error']),
                         ('failed', 25, 'The agent timed out.'))
        self.assertEqual(seen[-1]['step'], 1)
        self.assertEqual(seen[-1]['steps'][1]['models'][0]['state'], 'waiting')
        RoundProgress().plan(PLAIN_STEPS)  # Nothing to record to is fine.

    def test_a_running_round_shows_which_models_finished_then_drops_the_progress(self):
        disk = {}
        release = threading.Event()

        def save(task, state):
            disk[task] = copy.deepcopy(state)

        def investigate(task, model, prompt, cancel):
            if model == MODELS[2] and 'Write one answer' not in prompt:
                release.wait(timeout=3)
            return 'Reply.'

        service = MultiChatService(backends=BACKENDS, investigate=investigate,
                                   load=lambda task: copy.deepcopy(disk.get(task)), save=save)
        service.configure('task', MODELS, 0)
        service.ask('task', 'Question')
        deadline = time.monotonic() + 3
        states = []
        while time.monotonic() < deadline:
            models = service.state('task')['turns'][-1].get('progress', {}).get('steps', [{}])[0].get('models', [])
            states = [model['state'] for model in models]
            if states == ['done', 'done', 'working']:
                break
            time.sleep(0.005)
        self.assertEqual(states, ['done', 'done', 'working'])
        release.set()
        deadline = time.monotonic() + 3
        while service.state('task')['running'] and time.monotonic() < deadline:
            time.sleep(0.005)
        turn = service.state('task')['turns'][-1]
        self.assertEqual(turn['answer'], 'Reply.')
        self.assertNotIn('progress', turn)

    def test_a_review_reports_its_three_steps_and_a_failed_save_does_not_stop_it(self):
        saved = []

        def investigate(task, model, prompt, cancel):
            if 'Facilitate an anonymous Delphi round' in prompt:
                return '{"decisions":[{"proposal":"Verify","for":"Safety"}]}'
            if 'Independently assess' in prompt:
                return '{"votes":[{"id":1,"position":"support","reason":"Yes."}]}'
            return 'Plan.'

        disk = {}

        def save(task, state):
            progress = state['turns'] and state['turns'][-1].get('progress')
            if progress:
                saved.append(progress)
                if len(saved) == 2:
                    raise OSError('Disk busy')
            disk[task] = copy.deepcopy(state)

        service = MultiChatService(backends=BACKENDS, investigate=investigate,
                                   load=lambda task: copy.deepcopy(disk.get(task)), save=save)
        service.configure('task', MODELS, 0)
        service.ask('task', 'Plan')
        while service.state('task')['running']:
            time.sleep(0.005)
        first = service.state('task')['turns'][-1]['id']
        saved.clear()
        with self.assertLogs('multi_chat_core_lib', level='WARNING'):
            service.ask('task', None, review_of=first)
            deadline = time.monotonic() + 3
            while service.state('task')['running'] and time.monotonic() < deadline:
                time.sleep(0.005)
        self.assertEqual([step['key'] for step in saved[-1]['steps']], ['agenda', 'votes', 'revision'])
        self.assertEqual(saved[-1]['step'], 2)
        self.assertEqual(len(saved[-1]['steps'][1]['models']), 3)
        self.assertEqual(service.state('task')['turns'][-1]['answer'], 'Plan.')
