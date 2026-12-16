"""Read one tool's text on demand without replaying the entire log to every tab."""
from flask import Flask, jsonify

from agent_core_lib.agent_core_lib.session.index_utils import text_from_content
from agent_core_lib.agent_core_lib.session.turn_events import output_tail
from claude_core_lib.claude_core_lib.session.history import (
    load_history_events,
    message_blocks,
    resolve_agent_session_id,
)


class ChatToolOutput(object):
    """Find a tool result in the active task's live events or saved transcript."""

    def __init__(self, sessions, workspaces):
        self.sessions = sessions
        self.workspaces = workspaces

    def read(self, task_id: str, tool_id: str) -> dict | None:
        session = self.sessions.get_session(task_id)
        if session is not None:
            live = self._result((event.raw for event in reversed(session.recent_events())), tool_id)
            if live is not None:
                return live
        session_id = resolve_agent_session_id(self.sessions, self.workspaces, task_id)
        if not session_id:
            return None
        events = load_history_events(session_id, tool_use_id=tool_id)
        return self._result(reversed(events), tool_id)

    @staticmethod
    def _result(events, tool_id):
        for raw in events:
            if raw.get('type') != 'user':
                continue
            for block in message_blocks(raw, 'tool_result'):
                if block.get('tool_use_id') == tool_id:
                    text = text_from_content(block.get('content'), types=('text',), separator='\n')
                    return output_tail(text)
        return None


def register_chat_output_routes(app: Flask) -> None:
    @app.get('/api/sessions/<task_id>/tool-output/<tool_id>')
    def chat_tool_output(task_id, tool_id):
        reader = ChatToolOutput(app.config['SESSION_MANAGER'], app.config.get('WORKSPACE_MANAGER'))
        result = reader.read(task_id, tool_id)
        if result is None:
            return jsonify({'error': 'This tool output is no longer available in the active chat.'}), 404
        return jsonify(result), 200, {'Cache-Control': 'no-store'}
