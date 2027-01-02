"""Where the agent libraries are, for the gates that scan source trees.

They live in their own repository (``agent-core-lib``), linked into this one.
``rglob`` / ``glob`` from this repository's root do not reliably reach it, so a
gate that must cover those libraries asks here.
"""
from __future__ import annotations

from pathlib import Path

AGENT_LIBS_DIR = 'agent-core-lib'


def core_lib_dirs(root: Path) -> list[Path]:
    """Every ``*_core_lib`` folder: this repository's and the agent libraries'."""
    return [*root.glob('*_core_lib'), *(root / AGENT_LIBS_DIR).glob('*_core_lib')]


def python_files(root: Path) -> list[Path]:
    """Every Python file under ``root``, the agent libraries included."""
    return sorted({*root.rglob('*.py'), *(root / AGENT_LIBS_DIR).rglob('*.py')})
