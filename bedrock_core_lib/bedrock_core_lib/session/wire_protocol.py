"""Build worker invocations for the shared per-turn transport."""

from pathlib import Path
import sys


def validate_worker_mode(*, docker_mode_on, bypass_permissions=False):
    if docker_mode_on or bypass_permissions:
        raise RuntimeError('Amazon Bedrock does not support Docker or permission bypass')


DEFAULT_MAX_TURNS = 60

_WORKER_MODULE = 'bedrock_core_lib.bedrock_core_lib.worker'
_WORKER_BOOTSTRAP = (
    'import runpy, sys; '
    'sys.path.insert(0, sys.argv.pop(1)); '
    'runpy.run_module(sys.argv.pop(1), run_name="__main__", alter_sys=True)'
)


def answer_deadline(timeout_seconds):
    """Seconds of reading before a one-shot must start its answer.

    The final request re-reads the whole conversation and the model may reason
    first, so it is given a quarter of the time, between one and three minutes.
    """
    if not timeout_seconds:
        return None
    reserve = min(max(timeout_seconds / 4, 60), 180)
    return max(timeout_seconds - reserve, timeout_seconds / 2)


def worker_arguments(*, model, additional_dirs, resume_id, max_turns=DEFAULT_MAX_TURNS, read_only=False, probe=False,
                     answer_at_limit=False, answer_within=None):
    # Resolve imports from the running transport, even with an older editable install.
    # Isolated mode also keeps the task checkout off the worker's Python import path.
    code_root = str(Path(__file__).resolve().parents[3])
    args = [
        sys.executable, '-I', '-c', _WORKER_BOOTSTRAP, code_root, _WORKER_MODULE,
        '--model', model, '--max-turns', str(max_turns),
    ]
    if resume_id:
        args.extend(['--resume', resume_id])
    for directory in additional_dirs:
        args.extend(['--directory', str(directory)])
    if read_only:
        args.append('--read-only')
    if probe:
        args.append('--probe')
    if answer_at_limit:
        args.append('--answer-at-limit')
    if answer_within is not None:
        args.extend(['--answer-within', str(answer_within)])
    return args
