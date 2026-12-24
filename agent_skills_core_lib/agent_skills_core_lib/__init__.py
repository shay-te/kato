"""Agent skills on this computer: list them, and add, update and remove ones that
live in a GitHub repository, from the link to the skill's page.

A skill is a folder with a ``SKILL.md``. Only text and files are copied; nothing
that comes with a skill is ever run here.
"""

from agent_skills_core_lib.agent_skills_core_lib.errors import ConfirmationNeeded, SkillError
from agent_skills_core_lib.agent_skills_core_lib.github_archive import GitHubArchive
from agent_skills_core_lib.agent_skills_core_lib.github_link import GitHubLink, parse_github_link
from agent_skills_core_lib.agent_skills_core_lib.library import SkillLibrary

__all__ = [
    'ConfirmationNeeded', 'GitHubArchive', 'GitHubLink', 'SkillError', 'SkillLibrary', 'parse_github_link',
]
