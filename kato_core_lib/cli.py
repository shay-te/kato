"""``kato`` — the single operator entry point (replaces the Makefile).

Every former ``make <target>`` is now ``kato <subcommand>``::

    kato up                      # start kato locally (settings.json + run main)
    kato bootstrap               # one-time setup (venv + deps + UI bundle)
    kato doctor [--mode all|agent|openhands]
    kato test                    # run every test root (scripts/run_all_tests.py)
    kato build-agent-server      # build the agent-server image
    kato sandbox build|login|verify
    kato compose-docker          # the containerized OpenHands compose flow
    kato lid-awake setup|remove|status  # keep running with the lid closed
    kato history                 # the most recent task activity

``./kato`` (and ``kato.exe`` on Windows) runs this same CLI, before a
virtualenv exists too: it imports nothing outside the standard library.

Subcommands delegate to the same cross-platform Python implementations
the Makefile used (``scripts/*.py`` + ``kato_core_lib`` modules), so
behaviour is identical and — because ``kato`` is a console script —
Windows operators get the one command from ``pip install -e .`` with no
``make`` and no ``python scripts\\...`` to remember.
"""

from __future__ import annotations

import sys
from pathlib import Path

# The agent libraries are their own repository inside this one. This file must
# work on a bare Python (``./kato bootstrap`` runs it before anything is
# installed), so it finds them itself.
sys.path.append(str(Path(__file__).resolve().parents[1] / 'agent-core-lib'))

from agent_core_lib.data.agent_backend import AgentBackend
from utils_core_lib.process_utils import run_leaving_ctrl_c_to_child
import argparse
import os
import subprocess


# kato_core_lib/cli.py -> repo root is two parents up. Matches
# scripts/_script_utils.REPO_ROOT so delegated scripts resolve the
# same tree whether invoked via ``kato`` or directly.
REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / 'scripts'


def _venv_python() -> str:
    """Prefer the project venv (the Makefile used ``$(VENV_PYTHON)`` for
    package-context targets); fall back to the current interpreter."""
    if os.name == 'nt':
        candidate = REPO_ROOT / '.venv' / 'Scripts' / 'python.exe'
    else:
        candidate = REPO_ROOT / '.venv' / 'bin' / 'python'
    return str(candidate) if candidate.exists() else sys.executable


def _run(cmd: list[str]) -> int:
    # NOT ``subprocess.call``. On Ctrl+C that waits 0.25s and SIGKILLs the
    # child — and the child (kato itself, behind ``run_local.py``) was given
    # the same Ctrl+C by the terminal and is busy shutting down. That race is
    # why Ctrl+C on ``kato up`` either killed kato mid-shutdown or left it
    # running behind the prompt, out of reach of a second Ctrl+C.
    return run_leaving_ctrl_c_to_child(cmd, cwd=str(REPO_ROOT))


def _script(name: str, *args: str) -> int:
    """Run ``scripts/<name>`` with the current interpreter — these
    scripts intentionally bootstrap their own venv handling."""
    return _run([sys.executable, str(SCRIPTS / name), *args])


def cmd_up(_args: argparse.Namespace) -> int:
    return _script('run_local.py')


def cmd_bootstrap(_args: argparse.Namespace) -> int:
    return _script('bootstrap.py')


def cmd_doctor(args: argparse.Namespace) -> int:
    return _run([_venv_python(), '-m', 'kato_core_lib.validate_env',
                 '--mode', args.mode])


def cmd_test(_args: argparse.Namespace) -> int:
    # Every test root, each lib's own included — ``discover -s tests``
    # alone missed every core-lib's suite.
    return _run([_venv_python(), str(SCRIPTS / 'run_all_tests.py')])


def cmd_history(_args: argparse.Namespace) -> int:
    return _run([_venv_python(), str(SCRIPTS / 'audit_log_query.py')])


def cmd_build_agent_server(_args: argparse.Namespace) -> int:
    tag = os.environ.get('KATO_AGENT_SERVER_IMAGE_TAG', '1.12.0-python')
    return _run(['docker', 'build', '-t', f'kato-agent-server:{tag}',
                 str(REPO_ROOT / 'docker' / 'agent-server')])


_SANDBOX_MANAGER = 'sandbox_core_lib.manager'


def cmd_sandbox(args: argparse.Namespace) -> int:
    py = _venv_python()
    if args.action == 'build':
        return _run([py, '-c',
                     f'from {_SANDBOX_MANAGER} import build_image; '
                     'build_image()'])
    if args.action == 'verify':
        return _run([py, '-m', 'sandbox_core_lib.verify'])
    # login: seed the persistent kato-claude-config volume.
    return _run([py, '-c',
                 f'from {_SANDBOX_MANAGER} import ensure_image, '
                 'login_command, stamp_auth_volume_manifest; '
                 'import subprocess, sys; ensure_image(); '
                 'rc = subprocess.call(login_command()); '
                 'stamp_auth_volume_manifest() if rc == 0 else None; '
                 'sys.exit(rc)'])


def cmd_compose_docker(_args: argparse.Namespace) -> int:
    """Port of the Makefile's ``compose-up-docker`` shell pipeline:
    load ~/.kato/settings.json (shell env wins), fingerprint the
    source, pick compose profiles from the backend/testing flags,
    ``up --build -d``, then ``docker attach`` the kato container."""
    from kato_core_lib.helpers.kato_settings_store_utils import read_kato_settings
    env = os.environ.copy()
    for key, value in read_kato_settings().items():
        env.setdefault(key, value)
    fingerprint = subprocess.run(
        [sys.executable, '-m',
         'kato_core_lib.helpers.runtime_identity_utils', '--root', '.'],
        cwd=str(REPO_ROOT), capture_output=True, text=True, check=False,
    ).stdout.strip()
    env['KATO_SOURCE_FINGERPRINT'] = fingerprint

    profiles: list[str] = []
    if not AgentBackend.is_a(
        env.get('KATO_AGENT_BACKEND', AgentBackend.OPENHANDS.value),
        AgentBackend.CLAUDE,
    ):
        profiles += ['--profile', 'openhands']
    if (env.get('OPENHANDS_SKIP_TESTING', 'false') != 'true'
            and env.get('OPENHANDS_TESTING_CONTAINER_ENABLED', 'false') == 'true'):
        profiles += ['--profile', 'testing']

    up = subprocess.call(
        ['docker', 'compose', *profiles, 'up', '--build', '-d'],
        cwd=str(REPO_ROOT), env=env,
    )
    if up != 0:
        return up
    result = subprocess.run(
        ['docker', 'compose', *profiles, 'ps', '-q', 'kato'],
        cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, check=False,
    )
    container_id = result.stdout.strip()
    if not container_id:
        print('unable to determine kato container id', file=sys.stderr)
        return 1
    return subprocess.call(['docker', 'attach', container_id],
                           cwd=str(REPO_ROOT), env=env)


def cmd_lid_awake(args: argparse.Namespace) -> int:
    # Runs in this process, not from the repo root like the other subcommands,
    # so a lib newer than the last ``pip install -e .`` has to be reachable too.
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from kato_core_lib.data_layers.service.lid_awake.identity import lid_awake_support

    support = lid_awake_support()
    if not support.supported:
        print('Keeping kato running with the lid closed does not work on this computer yet.')
        return 1
    if args.action == 'status':
        ready = support.guard_ready()
        print('Lid-closed setup: ' + ('installed.' if ready else 'not installed.'))
        return 0 if ready else 1
    if args.action == 'remove':
        code = support.remove_guard()
        if code == 0:
            print('Removed. Normal sleep is back on.')
        return code
    code = support.install_guard()
    if code != 0:
        print('Setup failed, so nothing changed for kato.')
        return code
    if not support.guard_ready():
        print('Setup ran, but the crash guard is not active.')
        return 1
    print('Done. Now turn on Settings → "Keep running with the lid closed".')
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='kato',
        description='Kato operator CLI — the single entry point '
                    '(replaces the Makefile).',
    )
    sub = parser.add_subparsers(dest='command', required=True)

    sub.add_parser('up', help='start kato locally (settings.json + run main)').set_defaults(func=cmd_up)
    sub.add_parser('bootstrap', help='one-time setup (venv + deps + UI bundle)').set_defaults(func=cmd_bootstrap)

    doctor = sub.add_parser('doctor', help='validate the environment')
    doctor.add_argument('--mode', choices=['all', 'agent', 'openhands'],
                        default='all')
    doctor.set_defaults(func=cmd_doctor)

    sub.add_parser('test', help='run every test suite (kato and each core-lib)').set_defaults(func=cmd_test)
    sub.add_parser('build-agent-server',
                   help='build the agent-server Docker image').set_defaults(func=cmd_build_agent_server)

    sandbox = sub.add_parser('sandbox', help='hardened Claude sandbox image')
    sandbox.add_argument('action', choices=['build', 'login', 'verify'])
    sandbox.set_defaults(func=cmd_sandbox)

    sub.add_parser('compose-docker',
                   help='containerized OpenHands docker-compose flow').set_defaults(func=cmd_compose_docker)

    lid_awake = sub.add_parser('lid-awake', help='keep running with the lid closed')
    lid_awake.add_argument('action', choices=['setup', 'remove', 'status'])
    lid_awake.set_defaults(func=cmd_lid_awake)

    sub.add_parser('history', help='the most recent task activity').set_defaults(func=cmd_history)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    raise SystemExit(main())
