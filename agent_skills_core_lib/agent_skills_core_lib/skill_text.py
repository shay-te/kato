"""Read a SKILL.md: what it says about itself, and what to warn about."""

from __future__ import annotations

import re

import yaml

_HEAD = re.compile(r'\A\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)', re.DOTALL)
_LINE = re.compile(r'^([A-Za-z_-]+):[ \t]*(.*)$')
#: ``!`command` `` in a skill is run by the agent's CLI each time the skill is used.
_COMMAND = re.compile(r'(?<![\w`])!`([^`\n]+)`')
_SCRIPT_ENDINGS = ('.sh', '.bash', '.zsh', '.py', '.js', '.mjs', '.cjs', '.ts', '.rb', '.pl', '.ps1', '.bat', '.cmd')
_SHOWN = 4


def head_of(text: str) -> dict:
    """The fields at the top of a SKILL.md; ``{}`` when it has none."""
    found = _HEAD.match(text)
    if not found:
        return {}
    try:
        fields = yaml.safe_load(found.group(1))
        if isinstance(fields, dict):
            return {str(key): value for key, value in fields.items()}
    except yaml.YAMLError:
        pass
    # ``description: Use when: …`` is not YAML, yet every agent CLI reads it.
    lines = (_LINE.match(line) for line in found.group(1).splitlines())
    return {line.group(1): line.group(2).strip().strip('\'"') for line in lines if line}


def description_of(head: dict) -> str:
    return ' '.join(str(head.get('description') or '').split())


def can_be_typed(head: dict) -> bool:
    return str(head.get('user-invocable', True)).strip().lower() != 'false'


def cautions(text: str, files: dict[str, tuple[bytes, bool]]) -> list[str]:
    """What the skill can do beyond giving the agent instructions, in plain words."""
    head = head_of(text)
    found = []
    commands = list(dict.fromkeys(_COMMAND.findall(text)))
    if commands:
        found.append(f'It runs commands on this computer every time it is used: {_some(commands)}')
    if head.get('hooks'):
        found.append('It has hooks: commands that run by themselves while the skill is in use.')
    allowed = head.get('allowed-tools')
    if allowed:
        tools = allowed if isinstance(allowed, list) else [allowed]
        found.append(f'It asks to use these tools without your approval: {_some([str(tool) for tool in tools])}')
    scripts = sorted(path for path, (_, runs) in files.items() if runs or path.lower().endswith(_SCRIPT_ENDINGS))
    if scripts:
        found.append(f'It comes with scripts the agent may run: {_some(scripts)}')
    return found


def names_used(text: str, names) -> list[str]:
    """Which of ``names`` the text calls: quoted, in backticks, or as ``/name``."""
    return sorted(name for name in names
                  if re.search(rf'(?:["`“]/?|(?<![\w./-])/){re.escape(name)}(?![\w/-])', text))


def _some(items: list[str]) -> str:
    more = len(items) - _SHOWN
    return ', '.join(items[:_SHOWN]) + (f' and {more} more' if more > 0 else '')
