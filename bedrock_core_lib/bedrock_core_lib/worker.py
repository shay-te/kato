"""Adapt direct Bedrock turns to the shared per-turn event stream."""

import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import sys
from uuid import uuid4

from botocore.exceptions import BotoCoreError, ClientError

from agent_core_lib.agent_core_lib.session import turn_events
from bedrock_core_lib.bedrock_core_lib.runtime import (
    BedrockRuntime, BedrockTurnInterrupted, ToolRoundLimit, WorkspaceTools, runtime_client,
)
from bedrock_core_lib.bedrock_core_lib.session.history import (
    lock_conversation, read_conversation, save_conversation,
)


_RESUME_DETAIL = ' Progress is saved. Send “continue” to resume.'


def _emit(event):
    print(json.dumps(event), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', required=True)
    parser.add_argument('--max-turns', type=int, required=True)
    parser.add_argument('--resume', default='')
    parser.add_argument('--directory', action='append', default=[])
    parser.add_argument('--read-only', action='store_true')
    parser.add_argument('--probe', action='store_true')
    parser.add_argument('--answer-at-limit', action='store_true')
    parser.add_argument('--answer-within', type=float, default=None)
    options = parser.parse_args()
    model = options.model.strip().removeprefix('bedrock/')
    prompt = sys.stdin.read()
    session_id = options.resume or uuid4().hex
    cwd = str(Path.cwd())
    try:
        with nullcontext() if options.probe else lock_conversation(session_id):
            conversation = read_conversation(session_id) if options.resume else {
                'cwd': cwd, 'model': model, 'messages': [],
            }
            original_workspace = Path(conversation['cwd'])
            if not original_workspace.is_absolute() or original_workspace.resolve() != Path(cwd):
                raise ValueError('This Bedrock chat belongs to a different workspace. Open its original workspace to resume.')
            messages = conversation['messages']
            checkpoint = conversation.setdefault('checkpoint', {})
            if conversation['model'] != model:
                checkpoint['reasoning_after'] = len(messages)
                conversation['model'] = model
            messages.append({'role': 'user', 'content': [{'text': prompt}]})
            start = len(messages)
            workspace = None if options.probe else WorkspaceTools(
                cwd, options.directory, read_only=options.read_only,
            )
            _emit(turn_events.turn_started())
            try:
                _, usage = BedrockRuntime(runtime_client()).run(
                    model=model, messages=messages, workspace=workspace,
                    max_turns=1 if options.probe else options.max_turns, emit=_emit,
                    max_output_tokens=16 if options.probe else None,
                    checkpoint=checkpoint, answer_at_limit=options.answer_at_limit,
                    answer_within=options.answer_within,
                )
            except ToolRoundLimit as exc:
                detail = f'{exc}{_RESUME_DETAIL}'
                outcome = {
                    **turn_events.turn_failed(detail),
                    'subtype': 'tool_round_limit', 'is_error': True, 'result': detail,
                }
            except BedrockTurnInterrupted as exc:
                if options.probe and exc.reason == 'max_tokens':
                    # The probe allows 16 tokens. A model that reasons first (Grok 4.7)
                    # spends them thinking and is cut off: it still answered, so the
                    # model ID, region and credentials work.
                    outcome = turn_events.turn_completed()
                elif options.probe or len(messages) == start:
                    raise
                else:
                    outcome = turn_events.turn_failed(f'{exc}{_RESUME_DETAIL}')
            except (BotoCoreError, ClientError) as exc:
                if options.probe or len(messages) == start:
                    raise
                outcome = turn_events.turn_failed(f'{exc}{_RESUME_DETAIL}')
            else:
                outcome = turn_events.turn_completed(usage)
            if not options.probe:
                save_conversation(session_id, conversation)
            _emit(turn_events.session_started(session_id))
            _emit(outcome)
    except Exception as exc:
        _emit(turn_events.turn_failed(str(exc)))


if __name__ == '__main__':
    main()
