import { describe, expect, test } from 'vitest';
import { render, screen } from '@testing-library/react';
import ModalShell from './ModalShell.jsx';

describe('ModalShell', () => {
  test('draws on the body, out of the column that opened it', () => {
    render(
      <div data-testid="column">
        <ModalShell ariaLabel="Picker" title="Picker" onClose={() => {}}>x</ModalShell>
      </div>,
    );
    expect(screen.getByRole('dialog').parentElement).toBe(document.body);
    expect(screen.getByTestId('column')).toBeEmptyDOMElement();
  });
});
