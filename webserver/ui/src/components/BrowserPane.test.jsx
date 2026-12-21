import { afterEach, expect, test, vi } from 'vitest';
import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { useTaskBrowser } from '../hooks/useTaskBrowser.js';
import { useResizable } from '../hooks/useResizable.js';
import { MAXIMIZED_PANE, _resetMaximizedPanePref, readMaximizedPane } from '../utils/maximizedPanePref.js';
import BrowserPane from './BrowserPane.jsx';
import Layout from './Layout.jsx';
import MaximizePaneButton from './MaximizePaneButton.jsx';

afterEach(() => {
  _resetMaximizedPanePref();
  localStorage.clear();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function Workspace({ task = 'A' }) {
  const browser = useTaskBrowser(task);
  const resize = useResizable({ storageKey: 'test.browser', defaultWidth: 400, minWidth: 300, maxWidth: 800 });
  const top = <button type="button" onClick={browser.toggle}>Browser switch</button>;
  const right = <div id="session-pane"><MaximizePaneButton pane={MAXIMIZED_PANE.CHAT} /></div>;
  const browserPane = <BrowserPane browser={browser} onResizePointerDown={resize.onPointerDown} />;
  return <Layout top={top} center={<div id="center-pane" />} left={<div />} right={right}
    rightWidth={resize.width} browserOpen={browser.visible} browser={browserPane} />;
}

function click(name) {
  fireEvent.click(screen.getByRole('button', { name }));
}

function address() {
  return screen.getByRole('textbox', { name: 'Browser address' });
}

function visit(value) {
  fireEvent.change(address(), { target: { value } });
  click('Go');
}

function openWorkspace() {
  const view = render(<Workspace />);
  click('Browser switch');
  return view;
}

function localSockets() {
  const sockets = [];
  class BrowserSocket {
    static OPEN = 1;
    constructor(url) {
      this.url = url;
      this.events = [];
      this.readyState = 1;
      sockets.push(this);
    }
    send(value) { this.events.push(JSON.parse(value)); }
    receive(message) { act(() => { this.onmessage({ data: JSON.stringify(message) }); }); }
    close() { this.readyState = 3; }
  }
  vi.stubGlobal('WebSocket', BrowserSocket);
  vi.stubGlobal('ResizeObserver', class {
    constructor(callback) { this.resize = callback; }
    observe() { this.resize(); }
    disconnect() {}
  });
  return sockets;
}

test('Google Search never gets a blank iframe and the original address stays available', () => {
  const sockets = localSockets();
  const { container } = openWorkspace();
  visit('localhost:5173');
  visit('google.com');
  expect(sockets[0].url).toMatch(/^ws:.*\/api\/browser\/session$/);
  expect(screen.getByRole('status')).toHaveTextContent('Starting');
  expect(container.querySelector('iframe')).toBeNull();
  expect(screen.getByRole('link', { name: 'Open externally' }).href).toBe('https://google.com/');
  visit('https://www.google.com/search?q=local+preview&hl=en');
  expect(sockets[0].readyState).toBe(3);
  expect(container.querySelector('iframe')).toBeNull();
  expect(screen.getByRole('link', { name: 'Open externally' }).href).toBe(address().value);
  click('Back');
  click('Back');
  expect(screen.getByTitle('Browser preview of localhost:5173')).toBeVisible();
  click('Forward');
  expect(container.querySelector('iframe')).toBeNull();
});

test('a secure Kato page uses its own host and port for the private browser connection', () => {
  const original = window.location.href;
  const sockets = localSockets();
  try {
    jsdom.reconfigure({ url: 'https://127.0.0.1:5050/' });
    openWorkspace();
    visit('google.com');
    expect(sockets[0].url).toBe('wss://127.0.0.1:5050/api/browser/session');
  } finally {
    jsdom.reconfigure({ url: original });
  }
});

test('a Chrome tab receives frames, forwards input and tracks page history until closed', () => {
  const sockets = localSockets();
  openWorkspace();
  visit('google.com');
  const [socket] = sockets;
  socket.onopen();
  expect(socket.events[0].url).toBe('https://google.com/');
  socket.receive({ frame: 'YWJj' });
  const image = screen.getByAltText('Interactive local Chrome session');
  expect(image.src).toBe('data:image/jpeg;base64,YWJj');
  expect(screen.queryByRole('status')).toBeNull();
  const before = socket.events.length;
  fireEvent.keyDown(image, { key: 'F12' });
  fireEvent.keyDown(image, { key: 'r', metaKey: true });
  expect(socket.events).toHaveLength(before);
  fireEvent.keyDown(image, { key: 'ק' });
  fireEvent.keyDown(image, { key: 'Enter' });
  fireEvent.keyDown(image, { key: 'a', metaKey: true });
  fireEvent.paste(image, { clipboardData: { getData: () => 'pasted' } });
  fireEvent.wheel(image, { deltaY: 15 });
  socket.receive({ url: 'https://www.google.com/search?q=preview', back: true, forward: true });
  expect(address().value).toBe('https://www.google.com/search?q=preview');
  click('Back');
  click('Forward');
  click('Reload');
  expect(socket.events.slice(-8).map((event) => event.type)).toEqual([
    'text', 'key', 'selectAll', 'text', 'wheel', 'back', 'forward', 'reload',
  ]);
  expect(socket.events.at(-8).text).toBe('ק');
  click('New browser tab');
  expect(socket.readyState).toBe(1);
  click('Close google.com tab');
  expect(socket.readyState).toBe(3);
});

test('local Chrome failures explain recovery, retry and clear on navigation', () => {
  const sockets = localSockets();
  openWorkspace();
  visit('google.com');
  sockets[0].receive({ error: 'Install Chrome or Chromium' });
  expect(screen.getByRole('status')).toHaveTextContent('Install Chrome');
  click('Reload');
  act(() => { sockets[1].onclose(); });
  expect(screen.getByRole('status')).toHaveTextContent('restart Kato');
  click('Reload');
  sockets[2].onopen();
  act(() => { sockets[2].onclose(); });
  expect(screen.getByRole('status')).toHaveTextContent('disconnected');
  visit('localhost:5173');
  expect(screen.getByTitle('Browser preview of localhost:5173')).toBeVisible();
});

test('a stalled Chrome startup closes the socket and offers recovery', () => {
  vi.useFakeTimers();
  const sockets = localSockets();
  openWorkspace();
  visit('google.com');
  act(() => { vi.advanceTimersByTime(20000); });
  expect(sockets[0].readyState).toBe(3);
  expect(screen.getByRole('status')).toHaveTextContent('too long');
  expect(screen.getByRole('link', { name: 'Open externally' })).toBeVisible();
});

test('ordinary pages and Google embed URLs still use the existing preview', () => {
  openWorkspace();
  for (const url of ['https://google.com.example.org/', 'https://www.google.com/maps/embed?pb=test']) {
    visit(url);
    expect(screen.getByTitle(/Browser preview of/)).toHaveAttribute('src', url);
  }
});

test('multiple live pages, task switching and closing the active tab preserve their neighbours', () => {
  const { container, rerender } = openWorkspace();
  const layout = container.querySelector('#layout');
  const chat = container.querySelector('#session-pane');
  const editor = container.querySelector('#center-pane');
  expect(address()).toHaveFocus();
  expect(screen.getByLabelText('Open externally')).toBeDisabled();
  expect(screen.getByLabelText('Reload')).toBeDisabled();
  visit('localhost:5173/app');
  const page = screen.getByTitle('Browser preview of localhost:5173');
  expect(page).toHaveAttribute('src', 'http://localhost:5173/app');
  expect(page).toHaveAttribute('sandbox', 'allow-forms allow-scripts allow-same-origin');
  expect(page).toHaveAttribute('referrerpolicy', 'no-referrer');
  const external = screen.getByRole('link', { name: 'Open externally' });
  expect(external.href).toBe(page.src);
  expect(external.rel).toBe('noopener noreferrer');
  click('New browser tab');
  expect(page).not.toBeVisible();
  expect(address()).toHaveFocus();
  visit('example.org/docs');
  expect(address().value).toBe('https://example.org/docs');
  click('localhost:5173');
  expect(page).toBeVisible();
  click('Browser switch');
  expect(layout).not.toHaveClass('has-browser');
  click('Browser switch');
  expect(page).toBeVisible();
  rerender(<Workspace task="B" />);
  expect(layout).not.toHaveClass('has-browser');
  click('Browser switch');
  expect(address().value).toBe('');
  visit('[::1]:8000');
  expect(address().value).toBe('http://[::1]:8000/');
  rerender(<Workspace />);
  expect(page).toBeVisible();
  click('Close localhost:5173 tab');
  expect(page).not.toBeInTheDocument();
  expect(address().value).toBe('https://example.org/docs');
  click('Close example.org tab');
  expect(layout).not.toHaveClass('has-browser');
  expect(container.querySelector('#session-pane')).toBe(chat);
  expect(container.querySelector('#center-pane')).toBe(editor);
  rerender(<Workspace task="B" />);
  expect(address().value).toBe('http://[::1]:8000/');
});

test('navigation history is scoped to the tab, reload and repeated addresses refresh the frame', () => {
  openWorkspace();
  visit('127.0.0.1:3000');
  const first = screen.getByTitle('Browser preview of 127.0.0.1:3000');
  click('Reload');
  expect(first).not.toBeInTheDocument();
  click('Go');
  expect(screen.getByLabelText('Back')).toBeDisabled();
  visit('https://second.example/path');
  click('Back');
  expect(address().value).toBe('http://127.0.0.1:3000/');
  click('Forward');
  expect(address().value).toBe('https://second.example/path');
  click('Back');
  visit('third.example');
  expect(screen.getByLabelText('Forward')).toBeDisabled();
  expect(screen.getByLabelText('Forward').dataset.tooltip).toMatch(/after going back/);
});

test('invalid URLs and Kato itself never replace the previous document', () => {
  openWorkspace();
  visit('http://localhost:8080');
  const page = screen.getByTitle('Browser preview of localhost:8080');
  for (const bad of ['', 'a b', 'file:///etc', 'data:text/html,hello', 'javascript:alert(1)', 'javascript:1',
    'https://user:pw@example.org', 'http://:bad', location.href]) {
    visit(bad);
    expect(screen.getByRole('alert')).toBeVisible();
    expect(page).toBeVisible();
  }
  visit('example.org:8080');
  expect(screen.queryByRole('alert')).toBeNull();
  expect(address().value).toBe('https://example.org:8080/');
});

test('resizing and maximizing keep the same page, Escape restores, and the last tab clears fullscreen', () => {
  const { container, rerender } = openWorkspace();
  const layout = container.querySelector('#layout');
  const handle = container.querySelector('#right-pane-resizer');
  fireEvent.mouseDown(handle, { clientX: 600 });
  fireEvent.mouseMove(document, { clientX: 500 });
  fireEvent.mouseUp(document);
  expect(layout.style.getPropertyValue('--right-pane-width')).toBe('500px');
  visit('example.org');
  const page = screen.getByTitle('Browser preview of example.org');
  click('Maximize browser');
  expect(layout).toHaveClass('is-browser-maximized');
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(layout).not.toHaveClass('is-browser-maximized');
  expect(page).toBeVisible();
  click('Maximize chat');
  expect(layout).not.toHaveClass('has-browser');
  click('Browser switch');
  expect(page).toBeVisible();
  click('Maximize browser');
  rerender(<Workspace task="B" />);
  expect(readMaximizedPane()).toBe(MAXIMIZED_PANE.NONE);
  rerender(<Workspace />);
  click('Maximize browser');
  click('Close example.org tab');
  expect(readMaximizedPane()).toBe(MAXIMIZED_PANE.NONE);
  expect(container.querySelector('.browser-pane')).toBeNull();
});

test('reload keeps fullscreen until the active task loads and restores only blank tabs', () => {
  const first = openWorkspace();
  visit('localhost:8080/?token=private-token');
  first.rerender(<Workspace task="B" />);
  click('Browser switch');
  click('New terminal tab');
  click('Maximize browser');
  first.unmount();
  _resetMaximizedPanePref();
  expect(JSON.stringify(localStorage)).not.toContain('private-token');

  const second = render(<Workspace task="" />);
  const layout = second.container.querySelector('#layout');
  second.rerender(<Workspace task="B" />);
  expect(layout).toHaveClass('has-browser', 'is-browser-maximized');
  expect(address()).toHaveValue('');
  expect(screen.queryByText('Terminal 1')).toBeNull();
  click('New browser tab');
  visit('localhost:3000');
  second.rerender(<Workspace />);
  expect(address()).toHaveValue('');
  click('Close Browser tab');
  second.unmount();

  const third = render(<Workspace />);
  expect(third.container.querySelector('#layout')).not.toHaveClass('has-browser');
  third.rerender(<Workspace task="B" />);
  expect(address()).toHaveValue('');
});

test('changing one task preserves the open pane of another window', () => {
  const first = renderHook(() => { return useTaskBrowser('A'); });
  const second = renderHook(() => { return useTaskBrowser('B'); });
  act(() => { first.result.current.toggle(); });
  act(() => { second.result.current.toggle(); });
  act(() => { first.result.current.hide(); });
  const restored = renderHook(() => { return useTaskBrowser('B'); });
  expect([...restored.result.current.tasks.keys()]).toEqual(['B']);
});

test('terminal sessions stay in their task across switches and are removed with the task', () => {
  const { result, rerender } = renderHook((taskId) => { return useTaskBrowser(taskId); }, { initialProps: 'A' });
  act(() => { result.current.addTerminal(); });
  const first = result.current.tabs[0];
  expect(first.taskId).toBe('A');
  act(() => { result.current.hide(); });
  expect(result.current.visible).toBe(false);
  rerender('B');
  expect(result.current.tabs).toHaveLength(0);
  act(() => { result.current.addTerminal(); });
  const second = result.current.tabs[0];
  expect(second.key).not.toBe(first.key);
  expect(second.taskId).toBe('B');
  rerender('A');
  act(() => { result.current.toggle(); });
  expect(result.current.tabs[0]).toBe(first);
  act(() => { result.current.forget(['A']); });
  expect(result.current.tasks.has('A')).toBe(false);
  expect(result.current.tasks.get('B').tabs[0]).toBe(second);
});

test('the terminal tab shows progress immediately and hides it on returning to the browser', () => {
  openWorkspace();
  click('New terminal tab');
  const status = screen.getByRole('status');
  expect(status).toHaveTextContent('Starting shell');
  expect(status.querySelector('[data-icon="spinner"]')).toBeVisible();
  click('Browser');
  expect(screen.queryByRole('status')).toBeNull();
  click('Close Terminal 1 tab');
});

test('only tab creation actions carry a plus and the browser uses the tab globe', () => {
  openWorkspace();
  const icons = (name) => {
    const button = screen.getByRole('button', { name });
    return Array.from(button.querySelectorAll('svg'), (icon) => icon.dataset.icon);
  };
  expect(icons('Browser')).toEqual(['globe']);
  expect(icons('Open local files')).toEqual(['folder-open', 'plus']);
  expect(icons('New terminal tab')).toEqual(['terminal', 'plus']);
  expect(icons('New browser tab')).toEqual([...icons('Browser'), 'plus']);
  expect(icons('Close browser pane')).toEqual(['xmark']);
  expect(icons('Maximize browser')).toEqual(['maximize']);
  click('Maximize browser');
  expect(icons('Restore panes')).toEqual(['restore']);
});
