"""Relay a local browser's viewport and user input, never its control socket."""

import json
import logging

from kato_webserver.browser_input import dispatch_input, google_start_url, read_event, viewport
from kato_webserver.local_chrome import local_chrome

_LOG = logging.getLogger(__name__)


class BrowserSession(object):
    """Serve a single browser tab until its client disconnects."""

    def __init__(self, socket):
        self._socket = socket
        self._sequence = 0
        self._history = {}
        self._history_requests = {}
        self._casting = False

    def run(self):
        start = read_event(self._socket.receive(timeout=10))
        self._start_url = google_start_url(start.get('url'))
        size = viewport(start)
        with local_chrome() as self._chrome:
            self._send('Page.enable')
            self._send('Page.setDownloadBehavior', behavior='deny')
            self._send('Emulation.setDeviceMetricsOverride', **size)
            self._first_navigation = self._send('Page.navigate', url=self._start_url)
            self._cast(True)
            while self._socket.connected:
                event = self._socket.receive(timeout=0)
                if event is not None:
                    self._handle_input(read_event(event))
                packet = self._chrome.receive(timeout=0.015)
                if packet is not None:
                    self._handle_chrome(json.loads(packet))

    def _send(self, method, **params):
        self._sequence += 1
        self._chrome.send(json.dumps(dict(id=self._sequence, method=method, params=params)))
        return self._sequence

    def _cast(self, active):
        if active == self._casting:
            return
        self._casting = active
        if active:
            self._send('Page.startScreencast', format='jpeg', quality=85)
        else:
            self._send('Page.stopScreencast')

    def _handle_input(self, event):
        kind = event.get('type')
        if kind == 'resize':
            self._send('Emulation.setDeviceMetricsOverride', **viewport(event))
        elif kind == 'visible':
            self._cast(event.get('active') is True)
        elif kind in ('back', 'forward'):
            if kind in self._history:
                self._send('Page.navigateToHistoryEntry', entryId=self._history[kind])
        elif kind == 'reload':
            self._send('Page.reload')
        else:
            dispatch_input(self._send, event)

    def _handle_chrome(self, packet):
        method = packet.get('method')
        params = packet.get('params', {})
        result = packet.get('result', {})
        retry_history = self._history_requests.pop(packet.get('id'), None)
        if method == 'Page.screencastFrame':
            self._send('Page.screencastFrameAck', sessionId=params['sessionId'])
            if self._casting:
                self._socket.send(json.dumps({'frame': params['data']}))
        elif method in ('Page.frameNavigated', 'Page.navigatedWithinDocument'):
            self._request_history(retry=True)
        elif 'entries' in result:
            self._report_history(result['entries'], result['currentIndex'])
        elif method == 'Page.javascriptDialogOpening':
            self._send('Page.handleJavaScriptDialog', accept=False)
        elif 'errorText' in result or 'error' in packet:
            code = packet.get('error', {}).get('code', result.get('errorText'))
            if retry_history is not None:
                # Chrome can temporarily detach the page during navigation.
                _LOG.warning('Chrome history unavailable (%s), retry=%s', code, retry_history)
                if retry_history:
                    self._request_history(retry=False)
            elif packet.get('id') == self._first_navigation:
                _LOG.warning('Chrome failed to load the initial page (%s), retrying once', code)
                self._send('Page.navigate', url=self._start_url)
            else:
                raise RuntimeError(f"Chrome command {packet.get('id')} failed ({code})")

    def _request_history(self, *, retry):
        self._history_requests[self._send('Page.getNavigationHistory')] = retry

    def _report_history(self, entries, index):
        self._history.clear()
        for kind, offset in (('back', -1), ('forward', 1)):
            target = index + offset
            if 0 <= target < len(entries) and entries[target]['url'].startswith(('http://', 'https://')):
                self._history[kind] = entries[target]['id']
        self._socket.send(json.dumps({
            'url': entries[index]['url'], 'back': 'back' in self._history, 'forward': 'forward' in self._history,
        }))
