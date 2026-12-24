"""Own durable consultation threads and the lifecycle of their turns."""

import logging
from threading import Event, Lock, Thread
from time import time
from uuid import uuid4

from multi_chat_core_lib.multi_chat_core_lib.consultation import ConsultationError, consult, selection
from multi_chat_core_lib.multi_chat_core_lib.delphi import plan_with_decisions
from multi_chat_core_lib.multi_chat_core_lib.progress import RoundProgress

_LOG = logging.getLogger(__name__)


class ConsultationConflict(ConsultationError):
    """The current state prevents the requested operation."""


class MultiChatService(object):
    """Run one active consultation per thread and retain completed replies."""

    def __init__(self, *, backends, investigate, load, save):
        self._backends = frozenset(backends)
        self._investigate = investigate
        self._load = load
        self._save = save
        self._active = {}
        self._lock = Lock()

    def state(self, task_id):
        with self._lock:
            return self._state(task_id)

    def configure(self, task_id, participants, master):
        config = selection(participants, 0 if master is None else master, self._backends)
        with self._lock:
            self._require_idle(task_id)
            state = {**self._state(task_id), **config}
            self._save(task_id, state)
            return state

    def rename(self, task_id, name):
        if not isinstance(name, str):
            raise ConsultationError('Provide a consultation name.')
        with self._lock:
            self._require_idle(task_id)
            state = self._state(task_id)
            if not state['participants']:
                raise ConsultationError('Configure the consultation before naming it.')
            state['name'] = name
            self._save(task_id, state)
            return state

    def ask(self, task_id, question, *, review_of=None):
        if review_of is None and (not isinstance(question, str) or not question.strip() or len(question) > 24_000):
            raise ConsultationError('Enter a question of up to 24,000 characters.')
        with self._lock:
            self._require_idle(task_id)
            state = self._state(task_id)
            if not state['participants']:
                raise ConsultationError('Configure the consultation before asking a question.')
            config = state
            history = state['turns'][:]
            source = None
            if review_of is not None:
                index, source = self._finished_turn(state, review_of)
                question = source['question']
                # The panel set NOW reviews it, not the one that wrote the answer: a model the
                # operator replaced (one the account no longer has) failed every Review again.
                history = history[:index]
            pending = {
                'id': uuid4().hex, 'question': question, 'answer': '', 'asked_at': time(),
                'master': config['participants'][config['master']],
                'replies': [], 'error': '', 'pending': True,
            }
            if source is not None:
                pending['review_of'] = review_of
                pending['decisions'] = []
            state['turns'].append(pending)
            self._save(task_id, state)
            cancel = Event()
            worker = Thread(target=self._complete, args=(task_id, state, config, history, source, cancel), daemon=True)
            self._active[task_id] = cancel
            try:
                worker.start()
            except RuntimeError:
                self._active.pop(task_id)
                raise
            return self._state(task_id)

    def stop(self, task_id):
        with self._lock:
            cancel = self._active.get(task_id)
            if cancel is not None:
                cancel.set()
            return self._state(task_id)

    def shutdown(self):
        with self._lock:
            for cancel in self._active.values():
                cancel.set()

    def answer(self, task_id, turn_id):
        _, turn = self._finished_turn(self.state(task_id), turn_id)
        return plan_with_decisions(turn['answer'], turn.get('decisions', ()))

    @staticmethod
    def _finished_turn(state, turn_id):
        for index, turn in enumerate(state['turns']):
            if turn['id'] == turn_id and turn['answer']:
                return index, turn
        raise ConsultationError('Choose a finished answer.')

    def _require_idle(self, task_id):
        if task_id in self._active:
            raise ConsultationConflict('Wait for the current question to finish or stop it first.')

    def _state(self, task_id):
        state = self._load(task_id) or {'participants': [], 'master': None, 'turns': []}
        active = task_id in self._active
        if state['turns'] and state['turns'][-1]['pending'] and not active:
            state['turns'][-1].update(pending=False, error='The consultation was interrupted.')
        return {**state, 'running': active}

    def _complete(self, task_id, state, config, history, source, cancel):
        turn = state['turns'][-1]

        def record(progress):
            # Each model's state, saved as it changes, so the page polling every few
            # seconds shows which models are still working.
            with self._lock:
                turn['progress'] = progress
                try:
                    self._save(task_id, state)
                except OSError:
                    _LOG.exception('Could not save consultation progress for %s', task_id)

        try:
            result = consult(self._investigate, task_id, config, turn['question'], history, cancel,
                             source=source, progress=RoundProgress(record))
        except Exception:
            _LOG.exception('Could not run consultation for %s', task_id)
            result = {'replies': [], 'answer': '', 'error': 'The consultation could not complete.'}
        with self._lock:
            try:
                if cancel.is_set():
                    result.update(answer='', error='Consultation stopped.')
                turn.update(result, pending=False)
                turn.pop('progress', None)
                self._save(task_id, state)
            except OSError:
                _LOG.exception('Could not save consultation for %s', task_id)
            finally:
                self._active.pop(task_id)
