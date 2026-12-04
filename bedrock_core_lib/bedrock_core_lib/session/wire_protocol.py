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


def worker_arguments(*, model, additional_dirs, resume_id, max_turns=DEFAULT_MAX_TURNS, read_only=False, probe=False):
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
    return args
