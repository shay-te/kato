"""Translate pane events into a limited set of Chrome input commands."""

import json
import math
from urllib.parse import urlsplit, urlunsplit


def read_event(raw):
    value = json.loads(raw or 'null')
    if not isinstance(value, dict):
        raise ValueError('Expected a browser event')
    return value


def google_start_url(address):
    if not isinstance(address, str):
        raise ValueError('Expected a Google Search URL')
    url = urlsplit(address)
    if (url.scheme not in ('http', 'https') or url.netloc not in ('google.com', 'www.google.com')
            or url.path not in ('/', '/search', '/webhp')):
        raise ValueError('Expected a Google Search URL')
    return urlunsplit(('https', 'www.google.com', url.path, url.query, url.fragment))


def _number(value, low, high):
    if type(value) not in (int, float) or (type(value) is float and not math.isfinite(value)):
        raise ValueError('Expected a finite number')
    return min(high, max(low, int(value)))


def viewport(event):
    return dict(width=_number(event.get('width'), 240, 2560),
                height=_number(event.get('height'), 120, 1600), deviceScaleFactor=1, mobile=False)


_KEYS = {'Enter': 13, 'Tab': 9, 'Escape': 27, 'Backspace': 8, 'Delete': 46, 'Home': 36,
         'End': 35, 'ArrowLeft': 37, 'ArrowUp': 38, 'ArrowRight': 39, 'ArrowDown': 40,
         'PageUp': 33, 'PageDown': 34}


def dispatch_input(send, event):
    kind = event.get('type')
    if kind in ('down', 'up', 'move', 'wheel'):
        point = dict(x=_number(event.get('x'), 0, 2560), y=_number(event.get('y'), 0, 1600))
        if kind == 'wheel':
            send('Input.dispatchMouseEvent', type='mouseWheel', **point,
                 deltaX=_number(event.get('dx'), -4000, 4000), deltaY=_number(event.get('dy'), -4000, 4000))
        elif kind == 'move':
            send('Input.dispatchMouseEvent', type='mouseMoved', **point)
        else:
            action = 'mousePressed' if kind == 'down' else 'mouseReleased'
            send('Input.dispatchMouseEvent', type=action, **point, button='left', clickCount=1)
    elif kind == 'text' and isinstance(event.get('text'), str):
        send('Input.insertText', text=event['text'])
    elif kind == 'key' and isinstance(event.get('key'), str) and event['key'] in _KEYS:
        key = event['key']
        params = dict(key=key, code=key, windowsVirtualKeyCode=_KEYS[key], modifiers=8 if event.get('shift') else 0)
        send('Input.dispatchKeyEvent', type='keyDown', **params, text='\r' if key == 'Enter' else '')
        send('Input.dispatchKeyEvent', type='keyUp', **params)
    elif kind == 'selectAll':
        send('Input.dispatchKeyEvent', type='rawKeyDown', key='a', commands=['selectAll'])
    else:
        raise ValueError('Invalid browser input')
