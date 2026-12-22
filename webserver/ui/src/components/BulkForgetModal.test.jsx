// Bulk delete: pick several tasks, delete them, watch each one.
//
// Operator report: "I have 10-15 tasks open which I keep in case something
// breaks... when I delete tasks the delete is super slow and it hangs... show
// me some progress of the tasks that are being deleted, to queued to be
// deleted, and what the status of the delete is, just to know you are working
// and I am not deleting the tasks multiple times."

import { describe, test, expect, beforeEach, afterEach, vi } from 'vitest';
import { act, cleanup, render, screen, fireEvent, within } from '@testing-library/react';

import BulkForgetModal from './BulkForgetModal.jsx';
import { DELETE_STATE, deleteQueue } from '../stores/deleteQueueStore.js';

function _sessions(...ids) {
  return ids.map((id) => ({ task_id: id, task_summary: `Summary ${id}` }));
}

function renderModal(extra = {}) {
  const onRun = vi.fn();
  const onClose = vi.fn();
  const utils = render(
    <BulkForgetModal
      sessions={_sessions('UNA-1', 'UNA-2', 'UNA-3')}
      onRun={onRun}
      onClose={onClose}
      {...extra}
    />,
  );
  return { ...utils, onRun, onClose };
}

describe('BulkForgetModal', () => {
  beforeEach(() => { deleteQueue.reset(); });
  afterEach(() => { cleanup(); deleteQueue.reset(); });

  test('nothing is selected until the operator picks', () => {
    renderModal();
    // Destructive action, so it must not arrive pre-armed.
    expect(screen.getByRole('button', { name: /Delete 0 tasks/ })).toBeDisabled();
  });

  test('selecting tasks arms the delete with a count', () => {
    renderModal();
    fireEvent.click(screen.getByLabelText('Select UNA-1'));
    fireEvent.click(screen.getByLabelText('Select UNA-3'));
    const button = screen.getByRole('button', { name: /Delete 2 tasks/ });
    expect(button).not.toBeDisabled();
  });

  test('select-all picks every row, and toggles back off', () => {
    renderModal();
    fireEvent.click(screen.getByLabelText('Select every task'));
    expect(screen.getByRole('button', { name: /Delete 3 tasks/ })).not.toBeDisabled();
    fireEvent.click(screen.getByLabelText('Select every task'));
    expect(screen.getByRole('button', { name: /Delete 0 tasks/ })).toBeDisabled();
  });

  test('confirming hands the selected ids to the runner', () => {
    const { onRun } = renderModal();
    fireEvent.click(screen.getByLabelText('Select UNA-2'));
    fireEvent.click(screen.getByRole('button', { name: /Delete 1 task/ }));
    expect(onRun).toHaveBeenCalledWith(['UNA-2']);
  });

  // ── the progress the operator asked for ────────────────────────────────
  test('each task shows queued, then deleting, then deleted', () => {
    renderModal();
    const row = () => within(screen.getByLabelText('Select UNA-1').closest('label'));

    act(() => { deleteQueue.enqueue(['UNA-1']); });
    expect(row().getByText('queued')).toBeInTheDocument();

    act(() => { deleteQueue.starting('UNA-1'); });
    expect(row().getByText(/deleting/)).toBeInTheDocument();

    act(() => { deleteQueue.succeeded('UNA-1'); });
    expect(row().getByText('deleted')).toBeInTheDocument();
  });

  test('a failed task says so and carries its reason', () => {
    renderModal();
    act(() => { deleteQueue.enqueue(['UNA-1']); });
    act(() => { deleteQueue.failed('UNA-1', 'workspace directory still exists'); });
    const cell = screen.getByText('failed').closest('.bulk-forget-state');
    expect(cell).toHaveAttribute('data-tooltip', 'workspace directory still exists');
  });

  test('while running, the controls lock so a second run cannot start', () => {
    // This is the anti-double-delete guarantee.
    renderModal();
    act(() => { deleteQueue.enqueue(['UNA-1', 'UNA-2']); });
    act(() => { deleteQueue.starting('UNA-1'); });

    expect(screen.getByRole('button', { name: /Deleting/ })).toBeDisabled();
    expect(screen.getByLabelText('Select UNA-2')).toBeDisabled();
    expect(screen.getByLabelText('Select every task')).toBeDisabled();
  });

  test('the footer reports progress while the run is in flight', () => {
    renderModal();
    act(() => { deleteQueue.enqueue(['UNA-1', 'UNA-2']); });
    act(() => { deleteQueue.starting('UNA-1'); });
    act(() => { deleteQueue.succeeded('UNA-1'); });
    expect(screen.getByRole('status')).toHaveTextContent('1 done');
  });

  test('Cancel is blocked mid-run so progress cannot be lost', () => {
    const { onClose } = renderModal();
    act(() => { deleteQueue.enqueue(['UNA-1']); });
    act(() => { deleteQueue.starting('UNA-1'); });
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
    expect(onClose).not.toHaveBeenCalled();
  });

  test('an empty board says so instead of showing a bare list', () => {
    renderModal({ sessions: [] });
    expect(screen.getByText('No tasks to delete.')).toBeInTheDocument();
    expect(screen.getByLabelText('Select every task')).toBeDisabled();
  });
});

// ── "on the delete task dialog also filter by the task status from youtrack"
describe('BulkForgetModal — the ticket status filter', () => {
  const tracked = [
    { task_id: 'UNA-1', task_summary: 'one', ticket_state: 'Done', plan_parent: 'UNA-2' },
    { task_id: 'UNA-2', task_summary: 'two', ticket_state: 'In Progress' },
    { task_id: 'UNA-3', task_summary: 'three', ticket_state: 'Done' },
    { task_id: 'LOCAL-4', task_summary: 'four', ticket_state: '' },
  ];
  const filter = () => screen.getByLabelText('Show the tasks in one status');
  const pick = (state) => fireEvent.change(filter(), { target: { value: state } });
  const shownIds = () => screen.queryAllByLabelText(/^Select (?!every)/)
    .map((box) => box.getAttribute('aria-label').replace('Select ', ''));

  beforeEach(() => { deleteQueue.reset(); });
  afterEach(() => { cleanup(); deleteQueue.reset(); });

  test('no dropdown while no task has a known status', () => {
    renderModal();
    expect(screen.queryByLabelText('Show the tasks in one status')).toBeNull();
  });

  test('it starts at All and offers each status with its count', () => {
    renderModal({ sessions: tracked });
    expect(filter()).toHaveValue('');
    expect(Array.from(filter().options).map((option) => option.textContent)).toEqual([
      'All (4)', 'Done (2)', 'In Progress (1)', 'No status (1)',
    ]);
    expect(shownIds()).toEqual(['UNA-1', 'UNA-2', 'UNA-3', 'LOCAL-4']);
  });

  test('picking a status shows only its tasks, and says how many of all', () => {
    renderModal({ sessions: tracked });
    pick('Done');
    expect(shownIds()).toEqual(['UNA-1', 'UNA-3']);
    expect(screen.getByText('Showing 2 of 4')).toBeInTheDocument();
    pick('(no status)');
    expect(shownIds()).toEqual(['LOCAL-4']);
  });

  test('each row shows its ticket status', () => {
    renderModal({ sessions: tracked });
    const row = within(screen.getByLabelText('Select UNA-2').closest('label'));
    expect(row.getByText('In Progress')).toHaveClass('bulk-forget-ticket-state');
    const local = screen.getByLabelText('Select LOCAL-4').closest('label');
    expect(local.querySelector('.bulk-forget-ticket-state')).toBeNull();
  });

  test('select-all takes only the shown tasks, and only they are deleted', () => {
    const { onRun } = renderModal({ sessions: tracked });
    pick('Done');
    fireEvent.click(screen.getByLabelText('Select every task'));
    fireEvent.click(screen.getByRole('button', { name: /Delete 2 tasks/ }));
    expect(onRun).toHaveBeenCalledWith(['UNA-1', 'UNA-3']);
  });

  test('a task ticked and then hidden by the filter is neither counted nor deleted', () => {
    const { onRun } = renderModal({ sessions: tracked });
    fireEvent.click(screen.getByLabelText('Select UNA-2'));
    fireEvent.click(screen.getByLabelText('Select UNA-1'));
    pick('Done');
    expect(screen.getByText('1 selected')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Delete 1 task/ }));
    expect(onRun).toHaveBeenCalledWith(['UNA-1']);
    // Back to All, the earlier tick is still there.
    pick('');
    expect(screen.getByLabelText('Select UNA-2')).toBeChecked();
  });

  test('select-all off clears only the shown tasks', () => {
    renderModal({ sessions: tracked });
    fireEvent.click(screen.getByLabelText('Select UNA-2'));
    pick('Done');
    fireEvent.click(screen.getByLabelText('Select every task'));
    fireEvent.click(screen.getByLabelText('Select every task'));
    expect(screen.getByRole('button', { name: /Delete 0 tasks/ })).toBeDisabled();
    pick('');
    expect(screen.getByLabelText('Select UNA-2')).toBeChecked();
  });

  test('a status left with no tasks says so, and stays picked', () => {
    const view = renderModal({ sessions: tracked });
    pick('In Progress');
    view.rerender(
      <BulkForgetModal
        sessions={tracked.filter((s) => s.task_id !== 'UNA-2')}
        onRun={view.onRun}
        onClose={view.onClose}
      />,
    );
    expect(screen.getByText('No tasks in “In Progress”.')).toBeInTheDocument();
    expect(filter()).toHaveValue('In Progress');
  });

  test('the filter locks while a delete runs', () => {
    renderModal({ sessions: tracked });
    act(() => { deleteQueue.enqueue(['UNA-1']); });
    act(() => { deleteQueue.starting('UNA-1'); });
    expect(filter()).toBeDisabled();
  });
});
