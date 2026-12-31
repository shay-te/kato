import { afterEach, expect, test, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import EventLog from './EventLog.jsx';
import MarkdownContent from './MarkdownContent.jsx';
import { observeBackgroundEvent } from '../utils/backgroundJobs.js';

afterEach(() => { vi.unstubAllGlobals(); });

const call = {
  type: 'assistant', uuid: 'msg', message: { content: [
    { type: 'tool_use', name: 'Bash', id: 'tool-A', input: { command: 'npm test' } },
  ] },
};
const done = {
  type: 'user', message: { content: [{ type: 'tool_result', tool_use_id: 'tool-A' }] },
};

function chat(events, options = {}) {
  const entries = events.map((raw) => { return { source: 'server', raw }; });
  return <EventLog entries={entries} taskId="T 1" {...options} />;
}

test('a Claude tool result replaces running state in the same expanded bubble as plain text', async () => {
  const view = render(chat([call], { turnInFlight: true }));
  fireEvent.click(screen.getByText('Output · Running'));
  await screen.findByText('Waiting for output…');
  const failed = {
    type: 'user', message: { content: [
      { type: 'tool_result', tool_use_id: 'other', content: 'other result' },
      { type: 'tool_result', tool_use_id: 'tool-A', is_error: true, content: [
        { type: 'text', text: '<script>failure</script>' },
        { type: 'image', source: { data: 'secret' } },
      ] },
    ] },
  };
  view.rerender(chat([call, failed]));
  expect(screen.getByText('Output · Failed')).toBeTruthy();
  expect(screen.getByText('<script>failure</script>')).toBeTruthy();
  expect(view.container.querySelector('script,iframe')).toBeNull();
  expect(view.container.textContent).not.toMatch(/secret|other result/);
});

test('replayed output is fetched only on expansion and can be retried', async () => {
  const calls = [];
  vi.stubGlobal('fetch', async (url) => {
    calls.push(url);
    if (calls.length === 1) { return Response.json({ error: 'Offline' }, { status: 502 }); }
    return Response.json({ output: 'replayed log' });
  });
  render(chat([call, done]));
  expect(calls).toEqual([]);
  const summary = screen.getByText('Output · Completed');
  fireEvent.click(summary);
  await screen.findByText(/Offline/);
  fireEvent.click(summary);
  await waitFor(() => { expect(screen.queryByText(/Offline/)).toBeNull(); });
  fireEvent.click(summary);
  await screen.findByText('replayed log');
  expect(calls).toEqual(Array(2).fill('/api/sessions/T%201/tool-output/tool-A'));
});

test('an expanded background command shares live output with the agent map and keeps its last tail', async () => {
  const started = {
    type: 'system', subtype: 'task_started', tool_use_id: 'tool-A', task_id: 'bg1',
    is_backgrounded: true, task_type: 'local_bash', session_id: 'chat',
  };
  const backgroundJobs = observeBackgroundEvent(null, started);
  const calls = [];
  vi.stubGlobal('fetch', async (url) => {
    calls.push(url);
    return Response.json({ output: 'watching' });
  });
  const view = render(chat([call, started, done], { backgroundJobs }));
  expect(calls).toEqual([]);
  fireEvent.click(screen.getByText('Output · Running'));
  await screen.findByText('watching');
  expect(calls).toEqual(['/api/sessions/T%201/background-jobs/bg1/output?agent_session_id=chat']);
  const ended = { ...started, subtype: 'task_notification', status: 'stopped', summary: 'Stopped watch' };
  view.rerender(chat([call, started, done, ended]));
  expect(screen.getByText('Output · Stopped')).toBeTruthy();
  expect(screen.getByText('watching')).toBeTruthy();
  fireEvent(document, new Event('visibilitychange'));
  expect(calls).toHaveLength(1);
});

test('Codex updates one command in place and reports the final exit code', async () => {
  const item = { type: 'command_execution', id: 'item_1', command: 'npm run build' };
  const first = { type: 'item.started', item };
  const update = { type: 'item.updated', item: { ...item, aggregated_output: 'compiling' } };
  const last = { type: 'item.completed', item: { ...item, aggregated_output: 'error', exit_code: 2 } };
  const view = render(chat([first]));
  fireEvent.click(screen.getByText('Output · Running'));
  await waitFor(() => { expect(view.container.querySelector('pre')).toBeTruthy(); });
  view.rerender(chat([first, update]));
  expect(screen.getByText('compiling')).toBeTruthy();
  view.rerender(chat([first, update, last]));
  expect(screen.getByText('Output · Failed · exit 2')).toBeTruthy();
  expect(screen.getByText('error')).toBeTruthy();
  expect(screen.getAllByText('$ npm run build')).toHaveLength(1);
});

const source = '<h1>Build report</h1><script>document.body.dataset.loaded = 1</script>';
function reply(html) {
  return { type: 'assistant', message: { content: [{ type: 'text', text: '```html\n' + html + '\n```' }] } };
}

test('a fenced visual is inline, script execution needs a click and a new document resets consent', () => {
  const view = render(chat([reply(source)]));
  const frame = screen.getByTitle('HTML preview');
  expect(frame.getAttribute('sandbox')).toBe('');
  expect(frame.srcdoc).toContain("default-src 'none'");
  expect(frame.srcdoc).toContain("script-src 'none'");
  expect(frame.srcdoc).toContain(source);
  expect(frame.referrerPolicy || frame.getAttribute('referrerpolicy')).toBe('no-referrer');
  fireEvent.click(screen.getByText('Source'));
  expect(screen.queryByTitle('HTML preview')).toBeNull();
  expect(screen.getByText(source)).toBeTruthy();
  fireEvent.click(screen.getByText('Run JavaScript'));
  const live = screen.getByTitle('HTML preview');
  expect(live.getAttribute('sandbox')).toBe('allow-scripts');
  expect(live.srcdoc).toContain("script-src 'unsafe-inline'");
  view.rerender(chat([reply(source + '<p>changed</p>')]));
  expect(screen.getByTitle('HTML preview').getAttribute('sandbox')).toBe('');
  fireEvent.click(screen.getByText('Run JavaScript'));
  fireEvent.click(screen.getByText('Stop JavaScript'));
  expect(screen.getByTitle('HTML preview').getAttribute('sandbox')).toBe('');
});

test('non-chat markdown stays code, Codex SVG previews stay static, and script controls explain why', () => {
  const text = '```svg\n<svg></svg>\n```';
  const view = render(<MarkdownContent>{text}</MarkdownContent>);
  expect(screen.queryByTitle('HTML preview')).toBeNull();
  view.rerender(chat([{ type: 'item.completed', item: { type: 'agent_message', text } }]));
  expect(screen.getByTitle('HTML preview').srcdoc).toContain('<svg>');
  const run = screen.getByText('Run JavaScript');
  expect(run.disabled).toBe(true);
  expect(run.dataset.tooltip).toContain('no inline scripts');
  fireEvent.click(screen.getByText('Source'));
  fireEvent.click(screen.getByText('Preview'));
  expect(screen.getByTitle('HTML preview')).toBeTruthy();
});

test.each([
  ['ExitPlanMode', 'Keep planning — do not start implementing yet.', 'Planning continues', false],
  ['ExitPlanMode', [{ type: 'text', text: 'Keep planning — do not start implementing yet.' }], 'Planning continues', false],
  ['ExitPlanMode', 'Connection lost', 'Failed', true],
  ['Bash', 'Keep planning — do not start implementing yet.', 'Failed', true],
])('%s displays %j as %s', (name, content, status, failed) => {
  const request = { type: 'tool_use', name, id: 'plan', input: {} };
  const result = { type: 'tool_result', tool_use_id: 'plan', is_error: true, content };
  render(chat([
    { type: 'assistant', message: { content: [request] } },
    { type: 'user', message: { content: [result] } },
  ]));
  const summary = screen.getByText(`Output · ${status}`);
  expect(summary.closest('details').classList.contains('failed')).toBe(failed);
});
