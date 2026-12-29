import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { tooltipPlacement } from '../utils/tooltipModel.js';
import QueuedMessageList from './QueuedMessageList.jsx';
import TabList from './TabList.jsx';
import TooltipLayer from './TooltipLayer.jsx';

beforeEach(() => {
  vi.useFakeTimers();
  render(<TooltipLayer />);
});
afterEach(() => { vi.useRealTimers(); });

function waitForCard() {
  act(() => { vi.advanceTimersByTime(400); });
  return screen.getByRole('tooltip');
}

test('nested native titles use one card, keep the latest text and restore the original description', async () => {
  const { rerender } = render(
    <button data-tooltip="Parent"><span title="Details" aria-describedby="help"><b>One</b><b>Two</b></span></button>,
  );
  const parent = screen.getByRole('button');
  const trigger = screen.getByText('One').parentElement;
  fireEvent.mouseOver(parent);
  fireEvent.mouseOver(screen.getByText('One'));
  expect(trigger).toHaveAttribute('title', '');
  const card = waitForCard();
  expect(trigger).toHaveAttribute('aria-describedby', 'help ' + card.id);
  expect(card).toHaveTextContent('Details');
  fireEvent.mouseOut(screen.getByText('One'), { relatedTarget: screen.getByText('Two') });
  fireEvent.mouseOver(screen.getByText('Two'));
  expect(screen.getByRole('tooltip')).toBe(card);
  await act(async () => {
    rerender(<button data-tooltip="Parent"><span title="Changed" aria-describedby="help">Two</span></button>);
  });
  expect(card).toHaveTextContent('Changed');
  fireEvent.mouseOut(trigger);
  expect(trigger).toHaveAttribute('title', 'Changed');
  expect(trigger).toHaveAttribute('aria-describedby', 'help');
  expect(screen.queryByRole('tooltip')).toBeNull();
});

test('a nested action blocks the file tab title only while active', () => {
  render(<div title="repo/example.md"><button data-tooltip="View the diff">Diff</button></div>);
  const button = screen.getByRole('button');
  fireEvent.mouseOver(button);
  expect(waitForCard()).toHaveTextContent('View the diff');
  expect(button).toHaveAttribute('title', '');
  fireEvent.mouseOut(button);
  expect(button).not.toHaveAttribute('title');
  expect(button.parentElement).toHaveAttribute('title', 'repo/example.md');
});

test('the pointer can cross a toolbar with its own title to scroll a tall tooltip', async () => {
  const { rerender } = render(<div title="Toolbar"><button data-tooltip="Help">Details</button></div>);
  const button = screen.getByRole('button');
  const toolbar = button.parentElement;
  fireEvent.mouseOver(button);
  const card = waitForCard();
  // jsdom has no layout. Supply only the content height for the real placement calculation.
  Object.defineProperty(card, 'scrollHeight', { value: window.innerHeight * 2 });
  await act(async () => {
    rerender(<div title="Toolbar"><button data-tooltip="Long help">Details</button></div>);
  });
  expect(card).toHaveClass('is-scrollable');
  expect(parseFloat(card.style.maxHeight)).toBeLessThan(window.innerHeight);
  fireEvent.mouseOut(button, { relatedTarget: toolbar });
  fireEvent.mouseOver(toolbar);
  fireEvent.mouseOut(toolbar, { relatedTarget: card });
  fireEvent.mouseOver(card);
  fireEvent.scroll(card);
  expect(waitForCard()).toBe(card);
  fireEvent.mouseOut(card, { relatedTarget: toolbar });
  fireEvent.mouseOver(toolbar);
  act(() => { vi.advanceTimersByTime(600); });
  expect(screen.getByRole('tooltip')).toHaveTextContent('Toolbar');
});

test('disabled controls explain why and update without requiring another hover', async () => {
  const { rerender } = render(<button aria-label="Push" disabled data-tooltip="Busy" />);
  const trigger = screen.getByRole('button');
  fireEvent.pointerOver(trigger);
  const card = waitForCard();
  expect(card).toHaveTextContent('Unavailable');
  expect(card).toHaveTextContent('Busy');
  await act(async () => {
    rerender(<button aria-label="Push" data-tooltip="Push — send this task branch" />);
  });
  expect(card).not.toHaveTextContent('Unavailable');
  expect(within(card).getByText('Push')).toBeVisible();
  expect(within(card).getByText('send this task branch')).toBeVisible();
  await act(async () => { rerender(<button aria-label="Push" />); });
  expect(screen.queryByRole('tooltip')).toBeNull();
});

test('keyboard, pointer, scroll and drag dismissal leave no orphan card', async () => {
  const { unmount } = render(<button data-tooltip="Info" />);
  const button = screen.getByRole('button');
  for (const dismiss of [
    () => fireEvent.keyDown(button, { key: 'Escape' }),
    () => fireEvent.pointerDown(button),
    () => fireEvent.scroll(document),
    () => fireEvent.resize(window),
    () => fireEvent.dragStart(button),
    () => fireEvent.click(button),
    () => fireEvent.blur(window),
  ]) {
    fireEvent.focusIn(button);
    expect(waitForCard()).toHaveTextContent('Info');
    dismiss();
    expect(screen.queryByRole('tooltip')).toBeNull();
    fireEvent.focusOut(button);
  }
  fireEvent.mouseOver(button);
  waitForCard();
  await act(async () => { unmount(); });
  expect(screen.queryByRole('tooltip')).toBeNull();
});

test('an iframe keeps its accessible title and an early exit never flashes a card', () => {
  render(<><button title="Details" /><iframe title="Browser" /></>);
  const frame = screen.getByTitle('Browser');
  const button = screen.getByRole('button');
  fireEvent.mouseOver(button);
  fireEvent.mouseOut(button, { relatedTarget: frame });
  fireEvent.mouseOver(frame);
  act(() => { vi.advanceTimersByTime(400); });
  expect(screen.queryByRole('tooltip')).toBeNull();
  expect(button.title).toBe('Details');
  expect(frame.title).toBe('Browser');
});

test('plan buttons open above toward the inside, toolbar actions align at the end', () => {
  render(<>
    <div className="plan-proposal-actions">
      <button className="plan-proposal-discard">Discard</button>
      <button>Create</button>
    </div>
    <div className="session-header-actions"><button>Push</button></div>
  </>);
  expect(tooltipPlacement(screen.getByText('Discard'))).toEqual({ placement: 'above', align: 'start' });
  expect(tooltipPlacement(screen.getByText('Create'))).toEqual({ placement: 'above', align: 'end' });
  expect(tooltipPlacement(screen.getByText('Push'))).toEqual({ placement: 'below', align: 'end' });
});

test('a shortcut and action icon share the heading without repeating the action', () => {
  render(
    <button data-tooltip="Go to task (Ctrl+Shift+P) — Search open tasks" aria-label="Go to task">
      <svg data-icon="search" />
    </button>,
  );
  fireEvent.focusIn(screen.getByRole('button'));
  const card = waitForCard();
  expect(card.querySelector('kbd')).toHaveTextContent('Ctrl+Shift+P');
  expect(card.querySelector('svg')).toHaveAttribute('data-icon', 'search');
  expect(card.querySelector('strong')).toHaveTextContent(/^Go to task$/);
  expect(card.querySelector('p')).toHaveTextContent(/^Search open tasks$/);
});

test('a short hint stays compact, with literal text and no empty content', () => {
  render(<span data-tooltip="report (Esc)">&lt;path&gt;</span>);
  fireEvent.mouseOver(screen.getByText('<path>'));
  const card = waitForCard();
  expect(card).toHaveClass('is-compact');
  expect(card).toHaveTextContent('report (Esc)');
  expect(card.querySelector('p, kbd, dl')).toBeNull();
});

test('plain action labels give long instructions a heading and preserve non-shortcut parentheses', () => {
  render(<button data-tooltip="Run the tasks in group (A) once the review has finished.">Run plan</button>);
  fireEvent.mouseOver(screen.getByText('Run plan'));
  const card = waitForCard();
  expect(card.querySelector('strong')).toHaveTextContent('Run plan');
  expect(card.querySelector('p')).toHaveTextContent('group (A)');
  expect(card.querySelector('kbd')).toBeNull();
});

test('plain metadata wraps as body text and highlighted facts update while open', async () => {
  const long = 'workspace/'.repeat(10);
  const { rerender } = render(<span data-tooltip={long} data-tip-label="Branch">Folder</span>);
  fireEvent.mouseOver(screen.getByText('Folder'));
  const card = waitForCard();
  expect(card.querySelector('strong, dl')).toBeNull();
  expect(card.querySelector('p')).toHaveTextContent(long);
  await act(async () => {
    rerender(<span data-tooltip={long} data-tip-label="Branch" data-tip-value="main">Folder</span>);
  });
  expect(card.querySelector('dd')).toHaveTextContent('main');
});

test('a live descriptive title takes priority over the accessible control name', async () => {
  const { rerender } = render(<span data-tip-title="Project" data-tooltip="Long path" aria-label="Field info" />);
  fireEvent.mouseOver(screen.getByLabelText('Field info'));
  const card = waitForCard();
  expect(card.querySelector('strong')).toHaveTextContent('Project');
  await act(async () => {
    rerender(<span data-tip-title="New project" data-tooltip="Long path" aria-label="Field info" />);
  });
  expect(card.querySelector('strong')).toHaveTextContent('New project');
});

test('diff and editor comment help is limited to the gutter', () => {
  render(<>
    <section className="diff-file"><span className="diff-gutter">42</span><code>source</code></section>
    <div className="monaco-editor"><span className="kato-add-comment-glyph">+</span></div>
  </>);
  fireEvent.mouseOver(screen.getByText('source'));
  act(() => { vi.advanceTimersByTime(400); });
  expect(screen.queryByRole('tooltip')).toBeNull();
  fireEvent.mouseOver(screen.getByText('42'));
  expect(waitForCard()).toHaveTextContent('Right-click');
  fireEvent.mouseOver(screen.getByText('+'));
  expect(waitForCard()).toHaveTextContent('Add comment on this line');
});

test('touch and its compatibility mouseover do not open a hover card', () => {
  render(<button data-tooltip="More details">Info</button>);
  const button = screen.getByRole('button');
  fireEvent.pointerOver(button, { pointerType: 'touch' });
  const event = new MouseEvent('mouseover', { bubbles: true });
  Object.defineProperty(event, 'sourceCapabilities', { value: { firesTouchEvents: true } });
  fireEvent(button, event);
  act(() => { vi.advanceTimersByTime(400); });
  expect(screen.queryByRole('tooltip')).toBeNull();
});

test('moving to an unlabelled element keeps a replacement accessible description intact', () => {
  render(<><button data-tooltip="Read the help">Help</button><span>Outside</span></>);
  const button = screen.getByRole('button');
  fireEvent.mouseOver(button);
  const card = waitForCard();
  card.classList.add('is-scrollable');
  fireEvent.click(card);
  expect(screen.getByRole('tooltip')).toBe(card);
  button.setAttribute('aria-describedby', 'updated-by-control');
  fireEvent.mouseOver(screen.getByText('Outside'));
  expect(screen.queryByRole('tooltip')).toBeNull();
  expect(button).toHaveAttribute('aria-describedby', 'updated-by-control');
});

test('queued Edit explains the move to the composer on hover and focus', () => {
  render(<QueuedMessageList items={[{ id: 'q1', text: 'review' }]} onEdit={vi.fn()} />);
  const edit = screen.getByRole('button', { name: 'Edit queued message' });
  fireEvent.mouseOver(edit.querySelector('svg'));
  expect(waitForCard()).toHaveTextContent('main text box');
  fireEvent.mouseOut(edit);
  fireEvent.focusIn(edit);
  expect(waitForCard()).toHaveTextContent('Send it again');
  fireEvent.keyDown(edit, { key: 'Escape' });
  expect(screen.queryByRole('tooltip')).toBeNull();
});

test('task grouping has one discoverable hint and explains the disabled current destination', () => {
  localStorage.clear();
  render(<TabList sessions={[{ task_id: 'ONE', task_summary: 'Review' }]} />);
  const create = screen.getByRole('button', { name: 'New group' });
  fireEvent.mouseOver(create.querySelector('svg'));
  expect(waitForCard()).toHaveTextContent('Right-click');
  fireEvent.mouseOut(create);
  fireEvent.focusIn(create);
  expect(waitForCard()).toHaveTextContent('Move to');
  fireEvent.click(create);
  fireEvent.change(screen.getByLabelText('Group name'), { target: { value: 'Review' } });
  fireEvent.click(screen.getByRole('button', { name: 'Create' }));
  fireEvent.contextMenu(screen.getByText('ONE'));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Move to' }));
  const current = screen.getByRole('menuitem', { name: 'Ungrouped' });
  expect(current).toBeDisabled();
  fireEvent.mouseOver(current);
  expect(waitForCard()).toHaveTextContent('already in this group');
  fireEvent.keyDown(current, { key: 'Escape' });
  expect(screen.queryByRole('tooltip')).toBeNull();
  localStorage.clear();
});
