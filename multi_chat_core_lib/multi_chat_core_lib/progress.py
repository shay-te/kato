"""Where a running consultation round is: its steps and each model's state.

A round is two steps (every model answers, then one writes the combined answer)
or, for a review, three (list the decisions, every model votes, revise). Each
model in a step is waiting, working, done or failed, with when it started and
finished, so a page can show which models are still running.
"""

from threading import Lock
from time import time

PLAIN_STEPS = ('answers', 'combined')
REVIEW_STEPS = ('agenda', 'votes', 'revision')


class RoundProgress(object):
    """Records each change and hands the whole picture to ``record``."""

    def __init__(self, record=None, clock=time):
        self._record = record
        self._clock = clock
        self._lock = Lock()
        self._steps = []
        self._current = 0

    def plan(self, keys):
        with self._lock:
            self._steps = [{'key': key, 'models': []} for key in keys]
            self._current = 0
        self._emit()

    def begin(self, step, models):
        with self._lock:
            self._current = step
            self._steps[step]['models'] = [
                {'backend': model['backend'], 'model': model['model'], 'state': 'waiting',
                 'started_at': None, 'finished_at': None, 'error': ''}
                for model in models
            ]
        self._emit()

    def working(self, step, index):
        self._update(step, index, state='working', started_at=self._clock())

    def finished(self, step, index, error=''):
        self._update(step, index, state='failed' if error else 'done',
                     finished_at=self._clock(), error=error)

    def snapshot(self):
        with self._lock:
            return {
                'step': self._current,
                'steps': [{'key': step['key'], 'models': [dict(m) for m in step['models']]}
                          for step in self._steps],
            }

    def _update(self, step, index, **changes):
        with self._lock:
            self._steps[step]['models'][index].update(changes)
        self._emit()

    def _emit(self):
        if self._record is not None:
            self._record(self.snapshot())
