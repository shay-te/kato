// Only Google Search needs a top-level session. Maps embeds keep their own iframe.
export function needsLocalBrowser(address) {
  return ['google.com', 'www.google.com'].includes(address?.host)
    && ['/', '/search', '/webhp'].includes(address.pathname);
}

const CONTROL_KEYS = new Set([
  'Enter', 'Tab', 'Escape', 'Backspace', 'Delete', 'ArrowLeft', 'ArrowUp', 'ArrowRight', 'ArrowDown',
  'Home', 'End', 'PageUp', 'PageDown',
]);

export function browserKey(event) {
  if (event.ctrlKey || event.metaKey) {
    return event.key.toLowerCase() === 'a' ? { type: 'selectAll' } : null;
  }
  if (CONTROL_KEYS.has(event.key)) {
    return { type: 'key', key: event.key, shift: event.shiftKey };
  }
  return [...event.key].length === 1 ? { type: 'text', text: event.key } : null;
}

export function browserPoint(element, event, type) {
  const rect = element.getBoundingClientRect();
  const x = (event.clientX - rect.left) * element.naturalWidth / rect.width;
  const y = (event.clientY - rect.top) * element.naturalHeight / rect.height;
  return { type, x, y };
}

export function openLocalBrowser(image, url, onLocation, onFrame, onError) {
  const endpoint = new URL('/api/browser/session', window.location.href);
  endpoint.protocol = endpoint.protocol === 'https:' ? 'wss:' : 'ws:';
  const socket = new WebSocket(endpoint.href);
  let connected = false;
  let closed = false;
  let visible = true;
  const timeout = window.setTimeout(() => {
    fail('Chrome took too long to respond. Reload or open the page externally.');
  }, 20000);

  function send(event) {
    if (socket.readyState === WebSocket.OPEN) { socket.send(JSON.stringify(event)); }
  }
  function fail(message) {
    if (closed) { return; }
    close();
    onError(message);
  }
  function resize() {
    const width = image.clientWidth;
    const height = image.clientHeight;
    const active = width > 0 && height > 0;
    if (active !== visible) {
      visible = active;
      send({ type: 'visible', active });
    }
    if (active) { send({ type: 'resize', width, height }); }
  }
  function wheel(event) {
    event.preventDefault();
    send({ ...browserPoint(image, event, 'wheel'), dx: event.deltaX, dy: event.deltaY });
  }
  const observer = new ResizeObserver(resize);
  image.addEventListener('wheel', wheel, { passive: false });
  socket.onopen = () => {
    connected = true;
    send({ url, width: image.clientWidth, height: image.clientHeight });
    observer.observe(image);
  };
  socket.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.error) { fail(message.error); return; }
    if (message.frame) {
      window.clearTimeout(timeout);
      image.src = 'data:image/jpeg;base64,' + message.frame;
      onFrame();
    } else if (message.url) {
      onLocation(message);
    }
  };
  socket.onclose = () => {
    fail(connected
      ? 'Local Chrome disconnected. Reload or open the page externally.'
      : 'Could not connect to the browser service. If you just updated Kato, restart Kato and reload this tab.');
  };
  function close() {
    closed = true;
    window.clearTimeout(timeout);
    observer.disconnect();
    image.removeEventListener('wheel', wheel);
    socket.onmessage = null;
    socket.onopen = null;
    socket.close();
  }
  return { send, close };
}
