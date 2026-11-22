// Tests for PlanPane — the centre-pane view that renders the agent's
// captured plan.md as markdown for review.

import { describe, test, expect } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

import PlanPane from './PlanPane.jsx';
import { planQueueView } from './planQueue/planQueueViewStore.js';

describe('PlanPane', () => {
  test('renders the plan markdown', () => {
    const { container } = render(
      <PlanPane content={'# My Plan\n\n1. First step\n2. Second step'} />,
    );
    expect(container.querySelector('h1')).toHaveTextContent('My Plan');
    expect(container.querySelector('ol')).toBeTruthy();
    expect(screen.getByText('First step')).toBeTruthy();
  });

  test('shows the header with title and pill', () => {
    const { container } = render(<PlanPane content={'see below'} />);
    expect(container.querySelector('.plan-pane-title')).toHaveTextContent('Plan');
    expect(container.querySelector('.plan-pane-pill')).toHaveTextContent('review');
  });

  test('shows an empty state when there is no plan', () => {
    render(<PlanPane content={''} />);
    expect(screen.getByText('No plan yet.')).toBeTruthy();
  });

  test('treats whitespace-only content as empty', () => {
    render(<PlanPane content={'   \n  '} />);
    expect(screen.getByText('No plan yet.')).toBeTruthy();
  });
});


test('a tab now: no close or maximize of its own — the strip has both', () => {
  // It used to cover the centre column, strip and all, so it carried a ✕ and
  // a maximize toggle ("show plan as normal tab").
  render(<PlanPane content="# hi" taskId="UNA-1" />);
  expect(screen.queryByRole('button', { name: /close plan/i })).toBeNull();
  expect(screen.queryByRole('button', { name: /maximize file view|restore panes/i })).toBeNull();
  expect(screen.getByRole('region', { name: 'Plan of UNA-1' })).toBeInTheDocument();
});

test('a plan can be split into a queue of small tasks from here', () => {
  const seen = [];
  const unsubscribe = planQueueView.subscribe((request) => seen.push(request.taskId));
  render(<PlanPane content="# hi" taskId="UNA-1" />);
  fireEvent.click(screen.getByRole('button', { name: /split plan/i }));
  unsubscribe();
  expect(seen.at(-1)).toBe('UNA-1');
});

test('nothing to split without a plan, or without the task it belongs to', () => {
  const { rerender } = render(<PlanPane content="" taskId="UNA-1" />);
  expect(screen.queryByRole('button', { name: /split plan/i })).toBeNull();
  rerender(<PlanPane content="# hi" />);
  expect(screen.queryByRole('button', { name: /split plan/i })).toBeNull();
});

test('a tab restored by a reload shows nothing until its plan is read — no "No plan yet" flash', () => {
  const { rerender } = render(<PlanPane content="" loaded={false} taskId="UNA-1" />);
  expect(screen.queryByText('No plan yet.')).toBeNull();
  rerender(<PlanPane content="# Steps" loaded taskId="UNA-1" />);
  expect(screen.getByRole('heading', { name: 'Steps' })).toBeInTheDocument();
});
