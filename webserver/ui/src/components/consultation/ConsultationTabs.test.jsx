import { render, screen, within } from '@testing-library/react';
import { expect, test } from 'vitest';
import ConsultationTabs from './ConsultationTabs.jsx';

test('the Consultant uses the agent working chip while running', () => {
  const { rerender } = render(<ConsultationTabs configured active running />);
  const tab = screen.getByRole('tab', { name: 'Consultant working' });
  const chip = within(tab).getByText('working');
  expect(chip).toHaveClass('agent-backend-tab-status', 'is-working');
  expect(chip).toHaveAttribute('data-tooltip', 'Consultant is processing the current turn.');

  rerender(<ConsultationTabs configured active running={false} />);
  expect(screen.getByRole('tab', { name: 'Consultant' })).toBe(tab);
  expect(chip).not.toBeInTheDocument();
});

test('the plus says it changes the models once the Consultant exists', () => {
  const { rerender } = render(<ConsultationTabs configured={false} />);
  expect(screen.getByRole('button', { name: 'Set up Multi Chat Consultant' })).toBeEnabled();
  rerender(<ConsultationTabs configured setupReason="Stop it first." />);
  const button = screen.getByRole('button', { name: "Change the Consultant's models" });
  expect(button).toBeDisabled();
  expect(button).toHaveAttribute('data-tooltip', 'Stop it first.');
});
