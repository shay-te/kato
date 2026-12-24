"""kato's skill library: where the skills live on this computer.

Claude Code's own personal folder (``~/.claude/skills``, moved by its
``CLAUDE_CONFIG_DIR``), so a skill added here works in every kato chat and in
Claude Code itself, and one added there shows here. Which ones came from a
GitHub link is kept in ``~/.kato/added_skills.json`` (``KATO_ADDED_SKILLS_PATH``).
"""

from __future__ import annotations

import os
from pathlib import Path

from agent_skills_core_lib.agent_skills_core_lib import SkillLibrary
from kato_core_lib.helpers.kato_paths_utils import configured_path, kato_home_path


def build_skill_library(*, archive=None) -> SkillLibrary:
    claude = configured_path(os.environ.get('CLAUDE_CONFIG_DIR')) or Path.home() / '.claude'
    return SkillLibrary(
        skills_dir=claude / 'skills',
        plugins_dir=claude / 'plugins',
        record_path=kato_home_path('added_skills.json', env_key='KATO_ADDED_SKILLS_PATH'),
        archive=archive,
    )
