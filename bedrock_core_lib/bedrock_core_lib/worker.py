"""Adapt direct Bedrock turns to the shared per-turn event stream."""

import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import sys
from uuid import uuid4

from agent_core_lib.agent_core_lib.session import turn_events
from bedrock_core_lib.bedrock_core_lib.runtime import (
    BedrockRuntime, ToolRoundLimit, WorkspaceTools, runtime_client,
)
from bedrock_core_lib.bedrock_core_lib.session.history import (
    lock_conversation, read_conversation, save_conversation,
)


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
    options = parser.parse_args()
    model = options.model.removeprefix('bedrock/')
    prompt = sys.stdin.read()
    session_id = options.resume or uuid4().hex
    cwd = str(Path.cwd())
    try:
        with nullcontext() if options.probe else lock_conversation(session_id):
            conversation = read_conversation(session_id) if options.resume else {
                'cwd': cwd, 'model': model, 'messages': [],
            }
            if (conversation['cwd'], conversation['model']) != (cwd, model):
                raise ValueError('A Bedrock session must resume in its original workspace with its original model')
            messages = conversation['messages']
            messages.append({'role': 'user', 'content': [{'text': prompt}]})
            workspace = WorkspaceTools(cwd, options.directory, read_only=options.read_only)
            _emit(turn_events.turn_started())
            try:
                _, usage = BedrockRuntime(runtime_client()).run(
                    model=model, messages=messages, workspace=workspace,
                    max_turns=options.max_turns, emit=_emit,
                    checkpoint=conversation.setdefault('checkpoint', {}),
                )
            except ToolRoundLimit as exc:
                detail = str(exc)
                if not options.probe:
                    save_conversation(session_id, conversation)
                    _emit(turn_events.session_started(session_id))
                    detail += ' Progress is saved. Send “continue” to resume.'
                _emit({
                    **turn_events.turn_failed(detail),
                    'subtype': 'tool_round_limit', 'is_error': True, 'result': detail,
                })
                return
            if not options.probe:
                save_conversation(session_id, conversation)
            _emit(turn_events.session_started(session_id))
            _emit(turn_events.turn_completed(usage))
    except Exception as exc:
        _emit(turn_events.turn_failed(str(exc)))


if __name__ == '__main__':
    main()
