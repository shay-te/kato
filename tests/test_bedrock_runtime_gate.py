"""Only the Bedrock transport's runtime may invoke Converse."""

import ast
from inspect import signature
from pathlib import Path
import tempfile
import unittest

from omegaconf import OmegaConf

from agent_backend_core_lib.agent_backend_core_lib.client.agent_client_factory import (
    AgentClientFactory, resolve_platform,
)
from agent_backend_core_lib.agent_backend_core_lib.client.session_manager_factory import (
    session_manager_class,
)
from agent_provider_contracts.agent_provider_contracts.agent_provider import AgentProvider
from agent_provider_contracts.agent_provider_contracts.agent_session import AgentSession
from bedrock_core_lib.bedrock_core_lib.cli_client import BedrockCliClient
from grok_core_lib.grok_core_lib.cli_client import GrokCliClient


class BedrockRuntimeGateTests(unittest.TestCase):
    def test_converse_calls_live_in_the_runtime(self):
        violations = []
        repo = Path(__file__).resolve().parents[1]
        packages = (*repo.glob('*_core_lib'), repo / 'webserver' / 'kato_webserver')
        for package in packages:
            for path in package.rglob('*.py'):
                relative = path.relative_to(repo)
                if 'tests' in relative.parts or relative.as_posix() == (
                    'bedrock_core_lib/bedrock_core_lib/session/context.py'
                ):
                    continue
                for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                            and node.func.attr in {'converse', 'converse_stream'}):
                        violations.append(f'{relative}:{node.lineno}')
        self.assertEqual(violations, [], 'Route Converse through ConverseContext')


class BedrockIntegrationTests(unittest.TestCase):
    def test_agent_provider_signatures_match_grok(self):
        for name in (*vars(AgentProvider), 'investigate', '__init__'):
            if name.startswith('_') and name != '__init__':
                continue
            grok_method = getattr(GrokCliClient, name)
            bedrock_method = getattr(BedrockCliClient, name)
            with self.subTest(name=name):
                self.assertEqual(signature(bedrock_method), signature(grok_method))

    def test_factory_and_sessions_use_the_shared_contract(self):
        platform = resolve_platform('bedrock')
        config = OmegaConf.create({'bedrock': {'model': 'test-model'}})
        client = AgentClientFactory(max_retries=1, testing=True).build(platform, config)
        self.assertIsInstance(client, AgentProvider)
        self.assertEqual(client.model, 'test-model')
        with tempfile.TemporaryDirectory() as root:
            manager = session_manager_class(platform)(state_dir=root)
            session = manager.start_session(task_id='T-1', cwd=root, model=client.model)
            self.addCleanup(manager.shutdown)
            self.assertIsInstance(session, AgentSession)
            self.assertIs(manager.get_session('T-1'), session)
            manager.terminate_session('T-1')
            self.assertIsNone(manager.get_session('T-1'))

    def test_enabled_bedrock_tab_is_listed_with_either_ticket_backend(self):
        import logging
        import os
        from unittest.mock import patch

        from kato_core_lib.helpers.agent_backend_readiness import reset_probe_cache
        from kato_core_lib.kato_core_lib import KatoCoreLib
        from webserver.kato_webserver.app import create_app

        instance = KatoCoreLib.__new__(KatoCoreLib)
        instance.logger = logging.getLogger(__name__)
        self.addCleanup(reset_probe_cache)
        for backend in ('claude', 'openhands'):
            for enabled in (False, True):
                with self.subTest(backend=backend, enabled=enabled), tempfile.TemporaryDirectory() as root:
                    cfg = OmegaConf.create({
                        'claude': {'binary': 'claude'},
                        'bedrock': {'enabled': enabled, 'model': ''},
                    })
                    with patch('kato_core_lib.kato_core_lib.kato_session_state_dir', return_value=root):
                        router = instance._build_session_manager(cfg, backend)
                    if backend == 'openhands' and enabled:
                        self.assertEqual(router.available_backends(), ['bedrock'])
                        self.assertEqual(router.default_backend, 'bedrock')
                    reset_probe_cache()
                    with patch.dict(os.environ, {'KATO_BEDROCK_MODEL': ''}):
                        app = create_app(session_manager=router)
                        response = app.test_client().get('/api/agent-backends')
                    rows = {row['id']: row for row in response.get_json()['backends']}
                    self.assertEqual('bedrock' in rows, enabled)
                    if enabled:
                        self.assertTrue(rows['bedrock']['wired'])
                        self.assertFalse(rows['bedrock']['chat_available'])
                        self.assertIn('model ID', rows['bedrock']['error'])

    def test_mode_switch_stops_the_running_bedrock_session(self):
        from flask import Flask

        from webserver.kato_webserver.app import _stop_live_session_on_restriction_change

        with tempfile.TemporaryDirectory() as workspace:
            manager = session_manager_class('bedrock')(state_dir=workspace)
            app = Flask(__name__)
            app.config['SESSION_MANAGER'] = manager
            chat = manager.start_session(
                task_id='T-1', cwd=workspace, model='test-model', permission_mode='acceptEdits',
            )
            self.addCleanup(manager.shutdown)
            self.assertFalse(_stop_live_session_on_restriction_change(app, 'T-1', 'acceptEdits'))
            self.assertTrue(_stop_live_session_on_restriction_change(app, 'T-1', 'default'))
            self.assertFalse(chat.is_alive)

    def test_startup_does_not_require_openhands_settings(self):
        from kato_core_lib.validate_env import collect_config_errors

        settings = {
            'KATO_AGENT_BACKEND': 'bedrock',
            'KATO_BEDROCK_MODEL': 'example.model',
            'KATO_ISSUE_PLATFORM': 'local',
            'REPOSITORY_ROOT_PATH': '.',
        }
        self.assertEqual(collect_config_errors(mode='all', env=settings), [])
        del settings['KATO_BEDROCK_MODEL']
        errors = collect_config_errors(mode='all', env=settings)
        self.assertTrue(any('KATO_BEDROCK_MODEL' in error for error in errors))
        self.assertFalse(any('OPENHANDS' in error for error in errors))

    def test_bedrock_investigation_and_auto_chat_use_runtime_from_a_workspace(self):
        import json
        import os
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from time import monotonic
        from unittest.mock import patch

        requests = []

        class Endpoint(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append((self.path, body))
                response = json.dumps({
                    'output': {'message': {'role': 'assistant', 'content': [{'text': 'Reviewed'}]}},
                    'stopReason': 'end_turn',
                    'usage': {'inputTokens': 2, 'outputTokens': 1, 'totalTokens': 3},
                    'metrics': {'latencyMs': 1},
                }).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(response)))
                self.end_headers()
                self.wfile.write(response)

        try:
            server = ThreadingHTTPServer(('127.0.0.1', 0), Endpoint)
        except PermissionError:
            self.skipTest('Sandbox does not allow local HTTP test servers')
        with server, tempfile.TemporaryDirectory() as workspace:
            runner = Thread(target=server.serve_forever, daemon=True)
            runner.start()
            try:
                with patch.dict(os.environ, {
                    'AWS_ACCESS_KEY_ID': 'test',
                    'AWS_SECRET_ACCESS_KEY': 'test',
                    'AWS_BEARER_TOKEN_BEDROCK': '',
                    'AWS_REGION': 'us-east-1',
                    'AWS_ENDPOINT_URL_BEDROCK_RUNTIME': f'http://127.0.0.1:{server.server_port}',
                    'BEDROCK_SESSIONS_ROOT': workspace,
                }):
                    client = BedrockCliClient(model='example.model')
                    text = client.investigate('Review the workspace', cwd=workspace)
                    client.validate_connection()
                    manager = session_manager_class('bedrock')(state_dir=workspace)
                    try:
                        chat = manager.start_session(
                            task_id='T-1', cwd=workspace, model=client.model,
                            permission_mode='bypassPermissions', initial_prompt='First message',
                        )
                        for next_message in ('Follow up', ''):
                            deadline = monotonic() + 10
                            while monotonic() < deadline:
                                event = chat.poll_event(timeout=0.2)
                                if event and event.is_terminal:
                                    self.assertEqual(event.event_type, 'turn.completed')
                                    break
                            else:
                                self.fail('Bedrock chat did not finish a turn')
                            if next_message:
                                chat.send_user_message(next_message)
                        self.assertTrue(chat.agent_session_id)
                    finally:
                        manager.shutdown()
            finally:
                server.shutdown()
                runner.join()
        self.assertEqual(text, 'Reviewed')
        route, request = requests[0]
        self.assertEqual(route, '/model/example.model/converse')
        self.assertEqual(request['messages'][0]['content'], [{'text': 'Review the workspace'}])
        self.assertEqual(
            {tool['toolSpec']['name'] for tool in request['toolConfig']['tools']},
            {'read_file', 'list_directory', 'search_file'},
        )
        self.assertEqual(len(requests), 4)
        first_chat_request = requests[2][1]
        self.assertEqual(
            {tool['toolSpec']['name'] for tool in first_chat_request['toolConfig']['tools']},
            {'read_file', 'list_directory', 'search_file', 'write_file', 'replace_text'},
        )
        self.assertEqual([message['role'] for message in requests[-1][1]['messages']],
                         ['user', 'assistant', 'user'])
        self.assertEqual(requests[-1][1]['messages'][-1]['content'], [{'text': 'Follow up'}])
