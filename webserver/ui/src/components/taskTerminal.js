import { openLocalSocket } from '../utils/localSocket.js';

const MAX_INPUT_BYTES = 16384;

export function connectTerminal(taskId, terminal, onStatus) {
  const socket = openLocalSocket(`/api/sessions/${encodeURIComponent(taskId)}/terminal`);
  socket.binaryType = 'arraybuffer';
  const encoder = new TextEncoder();
  let starting = true;
  let reason = 'Cannot connect. Open Kato locally and try a new terminal tab.';
  function resize({ cols, rows }) {
    if (socket.readyState === WebSocket.OPEN) { socket.send(`${cols}x${rows}`); }
  }
  socket.onopen = () => {
    reason = 'Shell exited. Open a new terminal tab to start another session.';
    resize(terminal);
  };
  socket.onmessage = ({ data }) => {
    if (typeof data === 'string') { reason = data; return; }
    if (!data.byteLength) { return; }
    terminal.write(new Uint8Array(data));
    if (starting) {
      starting = false;
      onStatus('');
    }
  };
  socket.onerror = () => { reason = 'Terminal disconnected. Open a new tab to reconnect.'; };
  socket.onclose = () => {
    terminal.options.disableStdin = true;
    onStatus(reason);
  };
  const size = terminal.onResize(resize);
  const input = terminal.onData((text) => {
    if (socket.readyState !== WebSocket.OPEN) { return; }
    const bytes = encoder.encode(text);
    for (let i = 0; i < bytes.length; i += MAX_INPUT_BYTES) {
      socket.send(bytes.subarray(i, i + MAX_INPUT_BYTES));
    }
  });
  return () => {
    input.dispose();
    size.dispose();
    socket.onopen = socket.onmessage = socket.onerror = socket.onclose = null;
    socket.close();
  };
}
