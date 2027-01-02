import { describe, test, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

vi.mock('../../hooks/useSchemaSectionDraft.js', () => ({
  useSchemaSectionDraft: () => ({
    loading: false,
    error: '',
    settingsFilePath: '',
    draft: {},
    setField: () => {},
    saveBarProps: {},
    section: {
      label: 'Claude agent',
      description: '',
      fields: [
        { key: 'MODEL', type: 'text', label: 'Default model' },
        { key: 'TURNS', type: 'number', label: 'Max turns', advanced: true },
      ],
    },
  }),
}));

import SchemaSettingsPanel from '../SchemaSettingsPanel.jsx';

describe('a settings page with advanced fields', () => {
  test('opens on General and keeps the advanced fields under Advanced', () => {
    render(<SchemaSettingsPanel sectionId="claude_agent" />);
    expect(screen.getByText('Default model')).toBeInTheDocument();
    expect(screen.queryByText('Max turns')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Advanced' }));
    expect(screen.getByText('Max turns')).toBeInTheDocument();
    expect(screen.queryByText('Default model')).not.toBeInTheDocument();
  });

  test('a search hit on an advanced field opens Advanced', () => {
    render(<SchemaSettingsPanel sectionId="claude_agent" highlightKey="TURNS" />);
    expect(screen.getByText('Max turns')).toBeInTheDocument();
  });
});
