"""Build worker invocations for the shared per-turn transport."""

import sys


def validate_worker_mode(*, docker_mode_on, bypass_permissions):
    if docker_mode_on or bypass_permissions:
        raise RuntimeError('Amazon Bedrock does not support Docker or permission bypass')


def worker_arguments(*, model, additional_dirs, resume_id, max_turns=25, read_only=False, probe=False):
    args = [sys.executable, '-m', 'bedrock_core_lib.bedrock_core_lib.worker', '--model', model, '--max-turns', str(max_turns)]
    if resume_id:
        args.extend(['--resume', resume_id])
    for directory in additional_dirs:
        args.extend(['--directory', str(directory)])
    if read_only:
        args.append('--read-only')
    if probe:
        args.append('--probe')
    return args
