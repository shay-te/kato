"""Both agent tabs always exist; ``ready`` decides chat vs. setup panel.

Codex used to be hidden behind an env-only flag, so an operator with the
CLI installed had no way to discover kato could use it. Now both backends
always come back from ``/api/agent-backends`` and an unready one opens a
setup panel carrying the transport's OWN install/login text.
"""

from __future__ import annotations

import unittest
import unittest.mock
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from kato_core_lib.helpers import agent_backend_readiness as readiness


def _no_real_login_check(test: unittest.TestCase) -> None:
    """These tests fake the CLI: never ask the machine's real one."""
    stub = patch.object(readiness, '_logged_in', return_value=None)
    stub.start()
    test.addCleanup(stub.stop)


class ProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        readiness.reset_probe_cache()
        self.addCleanup(readiness.reset_probe_cache)
        _no_real_login_check(self)

    def test_a_working_cli_reports_ready(self) -> None:
        with patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.return_value = None
            result = readiness.probe_backend('codex')
        self.assertTrue(result['ready'])
        self.assertEqual(result['error'], '')
        self.assertEqual(result['id'], 'codex')
        self.assertEqual(result['label'], 'Codex')

    def test_a_missing_cli_reports_the_validator_message(self) -> None:
        message = (
            'Codex CLI ("codex") was not found on PATH.\n\n'
            '    npm install -g @openai/codex\n'
        )
        with patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.side_effect = RuntimeError(message)
            result = readiness.probe_backend('codex')
        self.assertFalse(result['ready'])
        # Passed through verbatim — the panel shows the same words the boot
        # validator would, not a second copy that drifts.
        self.assertIn('npm install -g @openai/codex', result['error'])

    def test_an_unexpected_failure_is_reported_not_raised(self) -> None:
        with patch.object(readiness, '_build_probe_client') as build:
            build.side_effect = ImportError('no module')
            result = readiness.probe_backend('codex')
        self.assertFalse(result['ready'])
        self.assertIn('no module', result['error'])

    def test_an_exception_with_no_message_still_yields_an_error(self) -> None:
        with patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.side_effect = RuntimeError('')
            result = readiness.probe_backend('codex')
        self.assertEqual(result['error'], 'RuntimeError')

    def test_an_unknown_backend_is_not_ready(self) -> None:
        result = readiness.probe_backend('nope')
        self.assertFalse(result['ready'])
        self.assertIn('unknown agent backend', result['error'])

    def test_an_installed_claude_says_whether_it_is_signed_in(self) -> None:
        readiness._logged_in.return_value = False
        with patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.return_value = None
            result = readiness.probe_backend('claude', binary='/opt/claude')
        self.assertEqual((result['ready'], result['logged_in']), (True, False))
        readiness._logged_in.assert_called_once_with('claude', '/opt/claude')

    def test_a_cli_that_is_not_installed_is_not_asked(self) -> None:
        with patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.side_effect = RuntimeError('not found')
            result = readiness.probe_backend('claude')
        self.assertIsNone(result['logged_in'])
        readiness._logged_in.assert_not_called()

    def test_the_result_is_cached(self) -> None:
        with patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.return_value = None
            readiness.probe_backend('codex')
            readiness.probe_backend('codex')
            self.assertEqual(build.call_count, 1)

    def test_the_cache_expires(self) -> None:
        clock = iter([0.0, readiness.PROBE_CACHE_SECONDS + 1])
        with patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.return_value = None
            readiness.probe_backend('codex', now=lambda: next(clock))
            readiness.probe_backend('codex', now=lambda: next(clock))
            self.assertEqual(build.call_count, 2)

    def test_reset_forces_a_re_probe(self) -> None:
        with patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.return_value = None
            readiness.probe_backend('codex')
            readiness.reset_probe_cache()
            readiness.probe_backend('codex')
            self.assertEqual(build.call_count, 2)

    def test_concurrent_reads_share_one_probe_and_receive_independent_results(self) -> None:
        started, waiting, release = Event(), Event(), Event()
        probe_calls = []
        original_result = readiness.Future.result

        class Client(object):
            def validate_connection(self):
                probe_calls.append('probe')
                started.set()
                if not release.wait(5):
                    raise TimeoutError('test did not release the probe')

        def observed_result(future):
            waiting.set()
            return original_result(future, timeout=5)

        with patch.object(readiness, '_build_probe_client', return_value=Client()), \
                patch.object(readiness.Future, 'result', observed_result), \
                ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(readiness.probe_backend, 'bedrock')
            try:
                self.assertTrue(started.wait(5))
                second = pool.submit(readiness.probe_backend, 'bedrock')
                self.assertTrue(waiting.wait(5))
            finally:
                release.set()
        result = first.result()
        self.assertEqual(result, second.result())
        self.assertTrue(result['ready'])
        self.assertIsNot(result, second.result())
        self.assertEqual(probe_calls, ['probe'])

    def test_reset_during_probe_keeps_the_fresh_result(self) -> None:
        started, release = Event(), Event()

        class StaleClient(object):
            def validate_connection(self):
                started.set()
                if not release.wait(5):
                    raise TimeoutError('test did not release the probe')
                raise RuntimeError('old credentials')

        class ReadyClient(object):
            def validate_connection(self):
                return None

        with patch.object(readiness, '_build_probe_client', side_effect=[StaleClient(), ReadyClient()]), \
                ThreadPoolExecutor(max_workers=1) as pool:
            stale = pool.submit(readiness.probe_backend, 'bedrock')
            try:
                self.assertTrue(started.wait(5))
                readiness.reset_probe_cache()
                fresh = readiness.probe_backend('bedrock')
            finally:
                release.set()
            self.assertEqual(stale.result(timeout=5)['error'], 'old credentials')
            self.assertTrue(fresh['ready'])
            self.assertEqual(readiness.probe_backend('bedrock'), fresh)

    def test_both_chat_backends_are_always_listed(self) -> None:
        with patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.side_effect = RuntimeError('nope')
            entries = readiness.probe_chat_backends()
        # Not-ready must NOT drop the entry — that is the whole point: a
        # hidden tab is how the backend stays undiscovered.
        self.assertEqual([e['id'] for e in entries], ['claude', 'codex', 'grok', 'opencode'])
        self.assertTrue(all(e['ready'] is False for e in entries))

    def test_a_configured_binary_path_is_used(self) -> None:
        with patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.return_value = None
            readiness.probe_chat_backends({'codex': '/opt/bin/codex'})
        binaries = {
            (c.kwargs.get('binary') if 'binary' in c.kwargs else c.args[1])
            for c in build.call_args_list
        }
        self.assertIn('/opt/bin/codex', binaries)


class ProbeClientTests(unittest.TestCase):
    """The probe builds a REAL transport client, wired with just the binary."""

    def test_codex_probe_client_is_the_codex_transport(self) -> None:
        client = readiness._build_probe_client('codex', '')
        self.assertEqual(type(client).__name__, 'CodexCliClient')

    def test_claude_probe_client_is_the_claude_transport(self) -> None:
        client = readiness._build_probe_client('claude', '')
        self.assertEqual(type(client).__name__, 'ClaudeCliClient')

    def test_an_unknown_backend_builds_nothing(self) -> None:
        self.assertIsNone(readiness._build_probe_client('openhands', ''))


class BackendsEndpointTests(unittest.TestCase):
    """``/api/agent-backends`` is what draws the chat tabs."""

    def setUp(self) -> None:
        import tempfile
        from kato_webserver.app import create_app, _build_fallback_manager
        readiness.reset_probe_cache()
        self.addCleanup(readiness.reset_probe_cache)
        _no_real_login_check(self)
        self._tmp = tempfile.TemporaryDirectory(prefix='kato-backends-')
        self.addCleanup(self._tmp.cleanup)
        app = create_app(
            session_manager=_build_fallback_manager(self._tmp.name),
            fallback_state_dir=self._tmp.name,
        )
        self.client = app.test_client()

    def _get(self, path='/api/agent-backends'):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def test_both_chat_backends_are_returned(self) -> None:
        with patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.return_value = None
            body = self._get()
        self.assertEqual(
            [e['id'] for e in body['backends']], ['claude', 'codex', 'grok', 'opencode'],
        )

    def test_each_entry_carries_what_the_ui_needs(self) -> None:
        with patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.return_value = None
            body = self._get()
        for entry in body['backends']:
            self.assertEqual(
                set(entry),
                {
                    'id', 'label', 'ready', 'error', 'wired',
                    'chat_available',
                    # Signed in (Claude), or None when it cannot be told.
                    'logged_in',
                    # Whether this backend keeps conversations on THIS
                    # machine, so the UI can hide the adopt control for one
                    # that does not (OpenHands runs sessions server-side, so
                    # its picker could only ever come back empty).
                    'supports_session_adoption',
                },
            )

    def test_an_unready_backend_is_listed_not_dropped(self) -> None:
        def probe(backend, binary):
            client = unittest.mock.Mock()
            if backend == 'codex':
                client.validate_connection.side_effect = RuntimeError('no codex')
            return client
        with patch.object(readiness, '_build_probe_client', probe):
            body = self._get()
        codex = next(e for e in body['backends'] if e['id'] == 'codex')
        self.assertFalse(codex['ready'])
        self.assertFalse(codex['chat_available'])
        self.assertIn('no codex', codex['error'])

    def test_wired_and_ready_are_separate_questions(self) -> None:
        """A ready CLI with no session manager still cannot chat."""
        with patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.return_value = None
            body = self._get()
        codex = next(e for e in body['backends'] if e['id'] == 'codex')
        self.assertTrue(codex['ready'])
        # The fallback manager wires claude only, so codex is ready-but-unwired
        # and chat_available must reflect BOTH.
        self.assertEqual(codex['chat_available'], codex['wired'])

    def test_refresh_forces_a_re_probe(self) -> None:
        # Clearing the probe cache is a POST now. It is process-GLOBAL — one
        # client's refresh invalidates it for every other client — and browsers
        # issue GETs nobody asked for, so it had no business on a read. See
        # webserver/kato_webserver/cache_refresh.py.
        with patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.return_value = None
            self._get()
            first = build.call_count
            self._get()
            self.assertEqual(build.call_count, first, 'second call was not cached')

            self.client.post('/api/refresh', json={'target': 'agent-backends'})
            self._get()
            self.assertGreater(build.call_count, first)

    def test_the_GET_no_longer_forces_a_re_probe(self) -> None:
        with patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.return_value = None
            self._get()
            first = build.call_count
            self._get('/api/agent-backends?refresh=1')
            self.assertEqual(build.call_count, first, 'the GET still re-probed')


class ConfiguredBinaryTests(unittest.TestCase):
    """A caller that names no binary gets the CONFIGURED one, not a bare name.

    ``probe_chat_backends`` used to read ONLY its ``binaries`` argument, fed
    from ``app.config['AGENT_BINARIES']`` — a key nothing outside a test ever
    set. Every probe therefore ran ``which('claude')``, so a host whose
    ``KATO_CLAUDE_BINARY`` pointed at an absolute path (the documented fix for
    a CLI that is not on kato's PATH — an installer that appends to the shell
    rc cannot reach an already-running kato) still opened the setup panel
    saying "Claude isn't set up on this host" with the CLI installed, working,
    and correctly configured.
    """

    def setUp(self) -> None:
        readiness.reset_probe_cache()
        self.addCleanup(readiness.reset_probe_cache)

    @staticmethod
    def _configured(backend, env=None):
        return f'/opt/bin/{backend}'

    def _probed_binaries(self, build) -> dict:
        return {call.args[0]: call.args[1] for call in build.call_args_list}

    def test_an_unnamed_backend_falls_back_to_the_configured_binary(self) -> None:
        with patch(
            'kato_core_lib.helpers.agent_version_utils.binary_for_backend',
            side_effect=self._configured,
        ), patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.return_value = None
            readiness.probe_chat_backends({})
        probed = self._probed_binaries(build)
        self.assertEqual(probed['claude'], '/opt/bin/claude')
        self.assertEqual(probed['codex'], '/opt/bin/codex')

    def test_an_explicit_binary_still_wins(self) -> None:
        with patch(
            'kato_core_lib.helpers.agent_version_utils.binary_for_backend',
            side_effect=self._configured,
        ), patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.return_value = None
            readiness.probe_chat_backends({'claude': '/explicit/claude'})
        probed = self._probed_binaries(build)
        self.assertEqual(probed['claude'], '/explicit/claude')
        # The unnamed one still resolves.
        self.assertEqual(probed['codex'], '/opt/bin/codex')

    def test_a_resolver_that_blows_up_degrades_instead_of_raising(self) -> None:
        with patch(
            'kato_core_lib.helpers.agent_version_utils.binary_for_backend',
            side_effect=RuntimeError('settings.json unreadable'),
        ), patch.object(readiness, '_build_probe_client') as build:
            build.return_value.validate_connection.return_value = None
            results = readiness.probe_chat_backends({})
        self.assertTrue(all(row['ready'] for row in results))


if __name__ == '__main__':
    unittest.main()


class LoginQuestionTests(unittest.TestCase):
    def test_only_claude_is_asked_and_with_its_configured_binary(self) -> None:
        self.assertIsNone(readiness._logged_in('codex', 'codex'))
        with patch(
            'claude_core_lib.claude_core_lib.helpers.auth_status.claude_login_status',
            return_value={'logged_in': True, 'method': 'claude.ai'},
        ) as status:
            self.assertTrue(readiness._logged_in('claude', '/opt/claude'))
            self.assertTrue(readiness._logged_in('claude', ''))
        self.assertEqual([c.args[0] for c in status.call_args_list], ['/opt/claude', 'claude'])

