"""Validate decisions and count independent Delphi ballots."""

import json
import re
from collections import Counter

_JSON_FENCE = re.compile(r'\s*```(?:json)?\s*(.*?)\s*```\s*', re.DOTALL | re.IGNORECASE)
_POSITIONS = ('support', 'oppose', 'insufficient')
_LABELS = {'consensus': 'Consensus', 'majority': 'Majority support', 'unresolved': 'Unresolved'}


def _entries(text, key):
    fence = _JSON_FENCE.fullmatch(text)
    try:
        payload = json.loads(fence.group(1) if fence else text)
    except ValueError:
        return []
    items = payload.get(key) if isinstance(payload, dict) else None
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _text(value):
    return value.strip() if isinstance(value, str) else ''


def decisions_from(text):
    decisions = []
    for item in _entries(text, 'decisions'):
        proposal = _text(item.get('proposal'))
        if proposal:
            decisions.append({
                'id': len(decisions) + 1, 'proposal': proposal,
                'for': _text(item.get('for')), 'against': _text(item.get('against')),
            })
    return decisions


def anonymous_feedback(source):
    prior = source.get('decisions')
    if not prior:
        return {'opinions': sorted(reply['text'] for reply in source['replies'] if reply['text'])}
    feedback = []
    for decision in prior:
        distinct = sorted({(vote['position'], vote['reason']) for vote in decision['reasons']})
        feedback.append({
            'proposal': decision['proposal'], 'for': decision['for'], 'against': decision['against'],
            'arguments': [{'position': position, 'reason': reason} for position, reason in distinct],
        })
    return {'previous_decisions': feedback}


def _ballot(reply):
    votes = {}
    for item in _entries(reply['text'], 'votes'):
        decision_id = item.get('id')
        position, reason = item.get('position'), _text(item.get('reason'))
        if type(decision_id) is int:
            valid = position in _POSITIONS and reason and decision_id not in votes
            votes[decision_id] = (position, reason) if valid else None
    return votes


def tally(decisions, replies):
    """Use the whole panel as the denominator, including missing ballots."""
    ballots = [_ballot(reply) for reply in replies]
    total = len(ballots)
    results = []
    for decision in decisions:
        votes = [vote for ballot in ballots if (vote := ballot.get(decision['id'])) is not None]
        counts = Counter(position for position, _ in votes)
        if total and counts['support'] == total:
            status = 'consensus'
        elif counts['support'] * 2 > total:
            status = 'majority'
        else:
            status = 'unresolved'
        results.append({
            **decision, 'status': status, **{key: counts[key] for key in _POSITIONS},
            'missing': total - len(votes),
            'reasons': [{'position': position, 'reason': reason} for position, reason in sorted(votes)],
        })
    return results


def plan_with_decisions(answer, decisions):
    if not decisions:
        return answer
    lines = ['## Delphi decisions']
    for decision in decisions:
        lines.append(
            f"- **{_LABELS[decision['status']]}** — {decision['proposal']} "
            f"({decision['support']} support, {decision['oppose']} oppose, "
            f"{decision['insufficient']} insufficient evidence, {decision['missing']} missing)."
        )
        for vote in decision['reasons']:
            if vote['position'] != 'support':
                lines.append(f"  - {vote['reason']}")
    report = '\n'.join(lines)
    before, marker, progress = answer.rpartition('\n## Progress\n')
    if marker:
        return f'{before.rstrip()}\n\n{report}\n{marker}{progress}'
    return f'{answer}\n\n{report}'
