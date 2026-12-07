import { render, screen, within } from '@testing-library/react';
import { expect, test } from 'vitest';
import ConsultationTabs from './ConsultationTabs.jsx';

test('the Consultant uses the agent working chip while running', () => {
  const { rerender } = render(<ConsultationTabs configured active running />);
  const tab = screen.getByRole('tab', { name: 'Consultant working' });
  const chip = within(tab).getByText('working');
  expect(chip).toHaveClass('agent-backend-tab-status', 'is-working');
  expect(chip).toHaveAttribute('title', 'Consultant is processing the current turn.');

  rerender(<ConsultationTabs configured active running={false} />);
  expect(screen.getByRole('tab', { name: 'Consultant' })).toBe(tab);
  expect(chip).not.toBeInTheDocument();
});
