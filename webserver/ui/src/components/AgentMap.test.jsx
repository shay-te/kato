import { afterEach, expect, test, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { observeBackgroundEvent } from '../utils/backgroundJobs.js';
import AgentMap from './AgentMap.jsx';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const props = {
  taskId: 'T 1', taskSummary: 'Build the UI', agentName: 'Claude',
  models: [{ id: 's', label: 'Sonnet' }], usage: { used_tokens: 179000, model: 's' },
};

function running() {
  return observeBackgroundEvent(null, {
    type: 'system', subtype: 'task_started', session_id: 'chat+1', is_backgrounded: true,
    task_type: 'local_bash', description: 'Watch files', task_id: 'b1',
  }, Date.now() / 1000 - 81);
}

function click(name) {
  fireEvent.click(screen.getByRole('button', { name }));
}

test('only the selected job is polled and stopped, then its completion returns to the map', async () => {
  const calls = [];
  vi.stubGlobal('fetch', async (url, init) => {
    calls.push([url, init.method || 'GET']);
    const body = init.method ? { ok: true } : { output: '<log> ready', total_bytes: 4096, truncated: true };
    return Response.json(body);
  });
  const jobs = observeBackgroundEvent(running(), {
    type: 'system', subtype: 'task_started', task_id: 'other', description: 'Lint', is_backgrounded: true,
  });
  const { rerender } = render(<AgentMap {...props} backgroundJobs={jobs} />);
  expect(screen.getByRole('button', { name: /Agent map/ })).toHaveTextContent('2');
  click(/Agent map · 2 background tasks/);
  expect(screen.getByText('Sonnet · 179k tokens in context')).toBeTruthy();
  expect(screen.getByText(/shell · 1m 2\ds/)).toBeTruthy();
  expect(calls).toEqual([]);
  click(/Watch files/);
  expect(await screen.findByText('<log> ready')).toBeTruthy();
  expect(screen.getByText(/end of 4 KB/)).toBeTruthy();
  click('Stop');
  await screen.findByText('Stopping…');
  expect(calls).toEqual([
    ['/api/sessions/T%201/background-jobs/b1/output?agent_session_id=chat%2B1', 'GET'],
    ['/api/sessions/T%201/background-jobs/b1/stop?agent_session_id=chat%2B1', 'POST'],
  ]);
  const remaining = observeBackgroundEvent(jobs, {
    type: 'system', subtype: 'task_updated', task_id: 'b1', patch: { status: 'killed' },
  });
  rerender(<AgentMap {...props} backgroundJobs={remaining} />);
  expect(screen.getByText('Lint')).toBeTruthy();
  expect(screen.getByText(/1 background task ·/)).toBeTruthy();
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();
});

test('no controller is invoked before an agent reports a task ID', () => {
  const jobs = observeBackgroundEvent(null, { type: 'assistant', message: { content: [
    { type: 'tool_use', name: 'Monitor', id: 'call', input: { description: 'Monitor logs' } },
  ] } });
  render(<AgentMap {...props} backgroundJobs={jobs} />);
  click(/Agent map/);
  expect(screen.getByText('Starting · monitor')).toBeVisible();
  click(/Monitor logs/);
  const button = screen.getByRole('button', { name: 'Stop' });
  expect(button.disabled).toBe(true);
  expect(button.dataset.tooltip).toContain('task ID');
  click('Back to agent map');
  expect(screen.getByText('Build the UI')).toBeTruthy();
});

test('output recovers after a failed read, stops polling while collapsed and shows stop errors', async () => {
  let reads = 0;
  vi.stubGlobal('fetch', async (url, init) => {
    if (init.method) { return Response.json({ error: 'Stop refused' }, { status: 502 }); }
    reads += 1;
    if (reads === 1) { throw new Error('Offline'); }
    return Response.json({ output: 'Logs resumed' });
  });
  render(<AgentMap {...props} backgroundJobs={running()} />);
  click(/Agent map/);
  click(/Watch files/);
  await screen.findByText('Offline');
  fireEvent(document, new Event('visibilitychange'));
  await screen.findByText('Logs resumed');
  const summary = screen.getByText('Output');
  fireEvent.click(summary);
  await waitFor(() => { expect(summary.parentElement.open).toBe(false); });
  fireEvent(summary.parentElement, new Event('toggle'));
  fireEvent(document, new Event('visibilitychange'));
  expect(reads).toBe(2);
  click('Stop');
  expect((await screen.findByRole('alert')).textContent).toContain('Stop refused');
  expect(screen.getByRole('button', { name: 'Stop' }).disabled).toBe(false);
});

test('other backends keep the map and explain missing activity', () => {
  render(<AgentMap {...props} agentName="Codex" />);
  click(/Agent map/);
  expect(screen.getByText(/unavailable for Codex/)).toBeTruthy();
});

test('a stop acknowledgement alone keeps the task visible and allows a retry', async () => {
  vi.useFakeTimers();
  let stops = 0;
  vi.stubGlobal('fetch', async (url, init) => {
    if (init.method === 'POST') { stops += 1; }
    return Response.json({ ok: true, output: 'still working' });
  });
  render(<AgentMap {...props} backgroundJobs={running()} />);
  click(/Agent map/);
  click(/Watch files/);
  await act(async () => { click('Stop'); });
  expect(screen.getByRole('button', { name: 'Stopping…' }).disabled).toBe(true);
  await act(async () => { await vi.advanceTimersByTimeAsync(9000); });
  expect(screen.getByRole('alert').textContent).toContain('has not confirmed');
  await act(async () => { click('Stop'); });
  expect(stops).toBe(2);
});

test('a background agent reports its latest progress without polling a shell log', () => {
  const fetch = vi.fn();
  vi.stubGlobal('fetch', fetch);
  const started = observeBackgroundEvent(null, {
    type: 'system', subtype: 'task_started', task_type: 'local_agent', task_id: 'agent1',
    description: 'Read project docs', is_backgrounded: true,
  });
  const jobs = observeBackgroundEvent(started, {
    type: 'system', subtype: 'task_progress', task_id: 'agent1', description: 'Reading README.md',
  });
  render(<AgentMap {...props} backgroundJobs={jobs} />);
  click(/Agent map/);
  const row = screen.getByRole('button', { name: /Read project docs/ });
  expect(row).toHaveTextContent('Running · subagent');
  expect(row).toHaveTextContent('Reading README.md');
  click(/Read project docs/);
  expect(screen.getByText('Reading README.md')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Stop' }).disabled).toBe(false);
  expect(fetch).not.toHaveBeenCalled();
});
