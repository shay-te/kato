import assert from 'node:assert/strict';
import { test } from 'node:test';
import xterm from '@xterm/xterm';
import { connectTerminal } from './taskTerminal.js';
import { EMPTY_BROWSER, addBrowserTabs, addTerminalTab, browserTabInfo, closeBrowserTab } from './browserTabs.js';

test('multiple terminal tabs keep their task and survive opening a document', () => {
  const first = addTerminalTab(EMPTY_BROWSER, 5, 'A');
  const both = addTerminalTab(first, 6, 'A');
  const withFile = addBrowserTabs(both, 7, [{ name: 'log.txt' }]);
  assert.deepEqual(withFile.tabs.map((tab) => browserTabInfo(tab).label),
    ['Terminal 1', 'Terminal 2', 'log.txt']);
  const closed = closeBrowserTab(withFile, 7);
  assert.equal(closed.activeKey, 6);
  assert.equal(closed.tabs[1].taskId, 'A');
  assert.equal(browserTabInfo(addTerminalTab(EMPTY_BROWSER, 8, 'B').tabs[0]).title, 'Terminal 1 · B');
});

class Server {
  static OPEN = 1;
  constructor(url) {
    this.url = url;
    this.readyState = 0;
    this.frames = [];
    Server.connection = this;
  }
  close() { this.readyState = 3; }
  send(frame) { this.frames.push(frame); }
}

function openTerminal(t) {
  const previous = { window: globalThis.window, WebSocket: globalThis.WebSocket };
  globalThis.window = { location: { href: 'https://localhost:5050/' } };
  globalThis.WebSocket = Server;
  const terminal = new xterm.Terminal();
  const statuses = [];
  const dispose = connectTerminal('A B', terminal, (status) => { statuses.push(status); });
  const peer = Server.connection;
  t.after(() => {
    terminal.dispose();
    Object.assign(globalThis, previous);
  });
  terminal.input('ignored');
  assert.equal(peer.frames.length, 0);
  peer.readyState = Server.OPEN;
  peer.onopen();
  return { terminal, peer, statuses, dispose };
}

test('a real terminal receives output and sends bounded UTF-8 input and size updates', async (t) => {
  const { terminal, peer, statuses, dispose } = openTerminal(t);
  assert.equal(peer.url, 'wss://localhost:5050/api/sessions/A%20B/terminal');
  terminal.resize(98, 34);
  assert.deepEqual(peer.frames, ['80x24', '98x34']);
  const paste = 'שלום世界'.repeat(3000);
  terminal.input(paste);
  assert.ok(peer.frames.slice(2).every((chunk) => chunk.length <= 16384));
  assert.equal(Buffer.concat(peer.frames.slice(2)).toString(), paste);
  peer.onmessage({ data: new TextEncoder().encode('ready').buffer });
  await new Promise((resolve) => { terminal.write('', resolve); });
  assert.equal(terminal.buffer.active.getLine(0).translateToString(true), 'ready');
  peer.onmessage({ data: 'Workspace missing' });
  peer.onclose();
  assert.equal(terminal.options.disableStdin, true);
  assert.deepEqual(statuses, ['', 'Workspace missing']);
  dispose();
  assert.equal(peer.readyState, 3);
  assert.equal(peer.onmessage, null);
});

test('terminal errors and normal shell exits are distinguished without reconnecting', (t) => {
  const { peer, statuses, dispose } = openTerminal(t);
  peer.onclose();
  assert.match(statuses.at(-1), /exited/);
  peer.onerror();
  peer.onclose();
  assert.match(statuses.at(-1), /disconnected/);
  dispose();
});

test('the terminal keeps loading through connection and clears once on first shell output', (t) => {
  const { peer, statuses, dispose } = openTerminal(t);
  assert.deepEqual(statuses, []);
  peer.onmessage({ data: new ArrayBuffer(0) });
  assert.deepEqual(statuses, []);
  const output = new TextEncoder().encode('$ ').buffer;
  peer.onmessage({ data: output });
  assert.deepEqual(statuses, ['']);
  peer.onmessage({ data: output });
  assert.deepEqual(statuses, ['']);
  dispose();
});

test('startup rejection goes straight from loading to the server explanation', (t) => {
  const { peer, statuses, dispose } = openTerminal(t);
  peer.onmessage({ data: 'Workspace missing' });
  peer.onclose();
  assert.deepEqual(statuses, ['Workspace missing']);
  dispose();
});
