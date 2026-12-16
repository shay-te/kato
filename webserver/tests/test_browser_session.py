"""Browser integration with in-memory peers at the two WebSocket boundaries."""

import ast
import json
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from flask import Flask
from simple_websocket import ConnectionClosed
from werkzeug.exceptions import Forbidden

from kato_webserver.browser_routes import register_browser_routes
from kato_webserver.browser_session import BrowserSession
from kato_webserver.browser_input import dispatch_input, google_start_url, read_event, viewport


class Peer(object):
    def __init__(self, *events):
        self.connected = True
        self.pending = list(events)
        self.sent = []

    def send(self, raw):
        self.sent.append(json.loads(raw))

    def receive(self, timeout):
        if not self.pending:
            self.connected = False
            return None
        event = self.pending.pop(0)
        if isinstance(event, Exception):
            raise event
        return json.dumps(event)


_START = dict(url='https://google.com/', width=740, height=500)
_LOCATION = dict(result=dict(entries=[
    dict(id=1, url='about:blank'), dict(id=2, url='https://www.google.com/'),
    dict(id=3, url='https://www.google.com/search?q=test'),
], currentIndex=1))
_FRAME = dict(method='Page.screencastFrame', params=dict(data='YWJj', sessionId=13))


class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        register_browser_routes(self.app)
        self.route = self.app.view_functions['browser_session'].__wrapped__

    def test_guard_requires_loopback_host_peer_and_exact_origin(self):
        with self.app.test_request_context('/'):
            self.assertIsNone(self.app.preprocess_request())
        base = 'https://127.0.0.1:5050'
        for url, origin, peer, allowed in [
            (base, base, '127.0.0.1', True),
            ('http://localhost:5070', 'http://localhost:5070', '::1', True),
            (base, base, '192.0.2.1', False),
            ('http://example.org', 'http://example.org', '127.0.0.1', False),
            (base, '', '127.0.0.1', False),
            (base, 'http://127.0.0.1:5050', '127.0.0.1', False),
        ]:
            with self.subTest(url=url, origin=origin, peer=peer), self.app.test_request_context(
                '/api/browser/session', base_url=url, environ_base={'REMOTE_ADDR': peer},
                headers={'Connection': 'Upgrade', 'Upgrade': 'websocket', 'Origin': origin},
            ):
                if allowed:
                    self.assertIsNone(self.app.preprocess_request())
                else:
                    with self.assertRaises(Forbidden):
                        self.app.preprocess_request()

    def test_only_search_urls_can_launch_a_session(self):
        for bad in ([], None, 'http://localhost/', 'file:///etc', 'https://google.com.example.org/',
                    'https://user@google.com/', 'https://google.com/maps', 'https://google.com:8000/'):
            with self.subTest(url=bad), self.assertRaises(ValueError):
                google_start_url(bad)
        self.assertEqual(google_start_url('http://google.com/search?q=hello+world#top'),
                         'https://www.google.com/search?q=hello+world#top')
        for raw in ('[]', 'bad', None):
            with self.assertRaises(ValueError):
                read_event(raw)

    def test_viewport_and_inputs_are_bounded_and_protocol_commands_are_not_forwarded(self):
        self.assertEqual(viewport(dict(width=99999, height=20)), {
            'width': 2560, 'height': 120, 'mobile': False, 'deviceScaleFactor': 1,
        })
        for bad in (True, float('nan'), '20', None):
            with self.assertRaises(ValueError):
                viewport(dict(width=bad, height=100))
        for bad in ({'method': 'Unknown'}, dict(type='key', key=[]), dict(type='key', key='F1'),
                    dict(type='text', text=None), dict(type='wheel', x=1, y=1)):
            with self.assertRaises(ValueError):
                dispatch_input(None, bad)

    def test_real_route_and_session_translate_frames_and_input(self):
        client = Peer(_START, dict(type='resize', width=820, height=500),
                      dict(type='forward'), dict(type='back'), dict(type='reload'),
                      dict(type='visible', active=False), dict(type='visible', active=True),
                      dict(type='move', x=12.5, y=3), dict(type='down', x=10, y=5),
                      dict(type='up', x=10, y=5), dict(type='text', text='חיפוש'),
                      dict(type='key', key='Enter'), dict(type='key', key='Tab', shift=True),
                      dict(type='selectAll'), dict(type='wheel', x=10, y=8, dx=0, dy=300))
        chrome = Peer(_LOCATION, _FRAME, dict(method='Page.frameNavigated'),
                      dict(method='Page.javascriptDialogOpening'), _FRAME,
                      dict(method='Page.navigatedWithinDocument'), {})
        with patch('kato_webserver.browser_session.local_chrome', return_value=nullcontext(chrome)):
            self.route(client)
        self.assertEqual(client.sent, [
            dict(url='https://www.google.com/', back=False, forward=True), dict(frame='YWJj'),
        ])
        def params(method):
            return [p['params'] for p in chrome.sent if p['method'] == method]
        self.assertEqual(params('Page.navigate'), [dict(url='https://www.google.com/')])
        self.assertEqual(params('Page.navigateToHistoryEntry'), [dict(entryId=3)])
        self.assertEqual(len(params('Page.screencastFrameAck')), 2)
        self.assertEqual(len(params('Page.startScreencast')), 2)
        self.assertEqual(params('Input.insertText'), [dict(text='חיפוש')])
        self.assertEqual([p['type'] for p in params('Input.dispatchMouseEvent')],
                         ['mouseMoved', 'mousePressed', 'mouseReleased', 'mouseWheel'])
        self.assertEqual(params('Input.dispatchKeyEvent')[0]['text'], '\r')
        self.assertEqual(params('Input.dispatchKeyEvent')[2]['modifiers'], 8)

    def test_bad_browser_response_and_missing_or_disconnected_chrome_are_visible(self):
        for failure, message in [
            (FileNotFoundError(), 'Install'), (ConnectionClosed(), 'disconnected'),
            ({'error': {}}, 'could not load'), ({'result': {'errorText': 'network'}}, 'could not load'),
        ]:
            client = Peer(_START, dict(type='visible', active=True))
            with patch('kato_webserver.browser_session.local_chrome', return_value=nullcontext(Peer(failure))):
                self.route(client)
            self.assertIn(message, client.sent[0]['error'])
        closed = Peer(_START)
        with patch('kato_webserver.browser_session.local_chrome', return_value=nullcontext(Peer(ConnectionClosed()))):
            self.route(closed)
        self.assertEqual(closed.sent, [])

    def test_timeout_before_opening_does_not_start_chrome(self):
        with self.assertRaises(ValueError):
            BrowserSession(Peer()).run()

    def test_history_during_page_switch_cannot_disconnect_the_viewport(self):
        inactive = dict(code=-32000, message='Not attached to an active page')
        events = [dict(method='Page.frameNavigated'), dict(id=6, error=inactive),
                  dict(id=7, error=inactive), _FRAME, dict(method='Page.navigatedWithinDocument'),
                  dict(id=9, **_LOCATION)]
        client = Peer(_START, *([dict(type='visible', active=True)] * len(events)))
        chrome = Peer(*events)
        with patch('kato_webserver.browser_session.local_chrome', return_value=nullcontext(chrome)):
            self.route(client)
        self.assertEqual(client.sent[0], dict(frame='YWJj'))
        self.assertEqual(client.sent[1]['url'], 'https://www.google.com/')
        self.assertEqual([c['id'] for c in chrome.sent if c['method'] == 'Page.getNavigationHistory'], [6, 7, 9])

    def test_retries_only_the_first_navigation_without_replaying_any_input(self):
        client = Peer(_START, dict(type='visible', active=True), dict(type='visible', active=True))
        chrome = Peer(dict(id=4, result={'errorText': 'net::ERR_FAILED'}), _LOCATION)
        with patch('kato_webserver.browser_session.local_chrome', return_value=nullcontext(chrome)):
            self.route(client)
        launches = [call for call in chrome.sent if call['method'] == 'Page.navigate']
        self.assertEqual(len(launches), 2)
        self.assertEqual(launches[0]['params'], launches[1]['params'])
        self.assertEqual(client.sent[0]['url'], 'https://www.google.com/')


class BrowserGateTests(unittest.TestCase):
    def test_only_the_browser_service_opens_chrome_or_receives_browser_sessions(self):
        owners = {'local_chrome': 'browser_session.py', 'BrowserSession': 'browser_routes.py',
                  'dispatch_input': 'browser_session.py'}
        violations = []
        for path in (Path(__file__).parents[1] / 'kato_webserver').rglob('*.py'):
            text = path.read_text(encoding='utf-8')
            if not any(name in text for name in owners) and '--remote-debugging-' not in text:
                continue
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.Call):
                    name = getattr(node.func, 'id', getattr(node.func, 'attr', None))
                    if name in owners and path.name != owners[name]:
                        violations.append(f'{path}:{node.lineno}')
                if isinstance(node, ast.Constant) and str(node.value).startswith('--remote-debugging-'):
                    if path.name != 'local_chrome.py':
                        violations.append(f'{path}:{node.lineno}')
        self.assertEqual(violations, [])
