// Tests for SchemaField's datalist autocomplete — the OpenRouter model field
// pulls its suggestions live from the backend (same {models} shape as the chat
// model picker) instead of hardcoding slugs.

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';

const fetchOpenRouterModels = vi.fn();
const fetchClaudeModels = vi.fn();

vi.mock('../api.js', () => ({
  fetchAllSettings: vi.fn(() => Promise.resolve({ sections: [], values: {} })),
  updateAllSettings: vi.fn(() => Promise.resolve({})),
  fetchOpenRouterModels: (...args) => fetchOpenRouterModels(...args),
  fetchClaudeModels: (...args) => fetchClaudeModels(...args),
}));

import { SchemaField, resetDatalistCacheForTests } from './SchemaSettingsPanel.jsx';
import SchemaFieldsBlock from './settings/SchemaFieldsBlock.jsx';
import { schemaSelectOptions } from './settings/schemaSelectOptions.js';

const OPENROUTER_FIELD = {
  key: 'OPENHANDS_LLM_MODEL',
  type: 'text',
  label: 'Model',
  placeholder: 'openrouter/openai/gpt-4o',
  datalist: 'openrouter',
};

test('fields with the same title share one subsection and save together', () => {
  const fields = [
    { key: 'host', type: 'text', label: 'Host', group: 'Server' },
    { key: 'port', type: 'number', label: 'Port', group: 'Container' },
    { key: 'token', type: 'secret', label: 'API key', group: 'Server' },
  ];
  render(<SchemaFieldsBlock
    fields={fields}
    draft={{}}
    setField={() => {}}
    saveBarProps={{ primaryLabel: 'Save' }}
  />);

  const server = screen.getByRole('region', { name: 'Server' });
  expect(within(server).getByRole('heading', { level: 4, name: 'Server' })).toBeInTheDocument();
  expect(within(server).getByText('Host')).toBeInTheDocument();
  expect(within(server).getByText('API key')).toBeInTheDocument();
  const container = screen.getByRole('region', { name: 'Container' });
  expect(within(container).getByText('Port')).toBeInTheDocument();
  expect(screen.getAllByRole('button', { name: 'Save' })).toHaveLength(1);
});

test('a dependent toggle waits for the saved folder to pass the repository check', () => {
  const folder = { key: 'directory', type: 'text', label: 'Shared skills folder', value: '/saved' };
  const toggle = {
    key: 'push', type: 'bool', label: 'Automatically push skills when a task is done',
    requires_saved_field: folder.key,
  };
  const common = { setField: () => {}, showActions: false };
  const { rerender } = render(<SchemaFieldsBlock
    {...common}
    fields={[folder, { ...toggle, disabled_reason: 'Choose a Git checkout.' }]}
    draft={{ directory: '/saved' }}
  />);
  const checkbox = screen.getByRole('checkbox');
  expect(checkbox).toBeDisabled();
  expect(screen.getByText('Choose a Git checkout.')).toBeInTheDocument();

  rerender(<SchemaFieldsBlock {...common} fields={[folder, toggle]} draft={{ directory: '/draft' }} />);
  expect(checkbox).toBeDisabled();
  expect(screen.getByText(/Save the shared skills folder/)).toBeInTheDocument();

  rerender(<SchemaFieldsBlock {...common} fields={[folder, toggle]} draft={{ directory: '/saved' }} />);
  expect(checkbox).toBeEnabled();
});

describe('SchemaField — datalist autocomplete', () => {
  beforeEach(() => {
    fetchOpenRouterModels.mockReset();
    fetchClaudeModels.mockReset();
    resetDatalistCacheForTests();
  });

  test('a datalist field fetches live options and renders them as <option>s', async () => {
    fetchOpenRouterModels.mockResolvedValue([
      { id: 'openrouter/openai/gpt-4o', label: 'OpenAI: GPT-4o' },
      { id: 'openrouter/anthropic/claude-opus-4.8', label: 'Anthropic: Claude Opus 4.8' },
    ]);
    const { container } = render(
      <SchemaField field={OPENROUTER_FIELD} value="" onChange={() => {}} />,
    );
    // Input is wired to the datalist for browser-native autocomplete.
    const input = container.querySelector('input');
    expect(input.getAttribute('list')).toBe('datalist-OPENHANDS_LLM_MODEL');
    expect(input.getAttribute('placeholder')).toBe('openrouter/openai/gpt-4o');
    // Options arrive asynchronously from the live catalogue.
    await waitFor(() => {
      const options = container.querySelectorAll('datalist option');
      expect(options.length).toBe(2);
    });
    const values = [...container.querySelectorAll('datalist option')].map((o) => o.value);
    expect(values).toContain('openrouter/openai/gpt-4o');
    expect(fetchOpenRouterModels).toHaveBeenCalled();
  });

  // Report: "he works on an older model, Sonnet 4.6 — he types it and kato says
  // there is no such model". The model field is a dropdown of every supported
  // model, the older ones included, with "Other" for anything else.
  const CLAUDE_MODELS = [
    { id: 'sonnet', label: 'Sonnet 5.5 — always the newest Sonnet', group: 'newest' },
    { id: 'claude-sonnet-5-5', label: 'Sonnet 5.5', group: 'version' },
    { id: 'claude-sonnet-4-6', label: 'Sonnet 4.6', group: 'version' },
  ];
  const MODEL_FIELD = {
    key: 'KATO_CLAUDE_MODEL', type: 'text', label: 'Model override', picker: 'claude',
    placeholder: 'claude-sonnet-4-6', empty_label: "Not set — Claude Code's own default",
  };

  test('the Claude model field is a dropdown of every model, grouped, older versions included', async () => {
    fetchClaudeModels.mockResolvedValue(CLAUDE_MODELS);
    const onChange = vi.fn();
    const { container } = render(<SchemaField field={MODEL_FIELD} value="" onChange={onChange} />);
    const select = await waitFor(() => {
      const found = container.querySelector('select');
      expect(found.querySelectorAll('optgroup').length).toBe(2);
      return found;
    });
    expect([...select.querySelectorAll('optgroup')].map((group) => group.label))
      .toEqual(['Always the newest', 'Specific versions']);
    expect([...select.options].map((option) => option.textContent)).toEqual([
      "Not set — Claude Code's own default",
      'Sonnet 5.5 — always the newest Sonnet', 'Sonnet 5.5', 'Sonnet 4.6',
      'Other — type a model id…',
    ]);
    expect(container.querySelector('datalist')).toBeNull();
    fireEvent.change(select, { target: { value: 'claude-sonnet-4-6' } });
    expect(onChange).toHaveBeenLastCalledWith('claude-sonnet-4-6');
    expect(fetchOpenRouterModels).not.toHaveBeenCalled();
  });

  test('"Other" opens a box for any model id, and a saved one not on the list shows there', async () => {
    fetchClaudeModels.mockResolvedValue(CLAUDE_MODELS);
    const onChange = vi.fn();
    const { container, rerender } = render(<SchemaField field={MODEL_FIELD} value="" onChange={onChange} />);
    await waitFor(() => expect(container.querySelectorAll('optgroup').length).toBe(2));
    expect(screen.queryByRole('textbox')).toBeNull();
    fireEvent.change(container.querySelector('select'), { target: { value: '__other__' } });
    // Picking "Other" only opens the box: it never saves the menu's own marker.
    expect(onChange).not.toHaveBeenCalled();
    const box = screen.getByRole('textbox', { name: 'Model override: a model id' });
    fireEvent.change(box, { target: { value: 'claude-opus-4-1' } });
    expect(onChange).toHaveBeenLastCalledWith('claude-opus-4-1');
    // A saved value the list does not hold: "Other", with it in the box.
    rerender(<SchemaField field={MODEL_FIELD} value="sonnet 4.6" onChange={onChange} />);
    expect(container.querySelector('select').value).toBe('__other__');
    expect(screen.getByRole('textbox')).toHaveValue('sonnet 4.6');
  });

  test('before the list arrives a saved model is shown as it is, never as "Other"', () => {
    fetchClaudeModels.mockReturnValue(new Promise(() => {}));  // never answers
    const { container } = render(<SchemaField field={MODEL_FIELD} value="claude-sonnet-4-6" onChange={() => {}} />);
    expect(container.querySelector('select').value).toBe('claude-sonnet-4-6');
    expect(screen.queryByRole('textbox')).toBeNull();
  });

  test('a field WITHOUT datalist renders no <datalist> and never fetches', () => {
    const { container } = render(
      <SchemaField
        field={{ key: 'OPENHANDS_LLM_API_KEY', type: 'text', label: 'Key' }}
        value=""
        onChange={() => {}}
      />,
    );
    expect(container.querySelector('datalist')).toBeNull();
    expect(container.querySelector('input').getAttribute('list')).toBeNull();
    expect(fetchOpenRouterModels).not.toHaveBeenCalled();
  });

  test('a failed catalogue fetch leaves the field usable (empty datalist)', async () => {
    fetchOpenRouterModels.mockResolvedValue([]);
    const { container } = render(
      <SchemaField field={OPENROUTER_FIELD} value="" onChange={() => {}} />,
    );
    await waitFor(() => expect(fetchOpenRouterModels).toHaveBeenCalled());
    expect(container.querySelectorAll('datalist option').length).toBe(0);
    // Still a normal text input — operator can type a slug by hand.
    expect(container.querySelector('input')).not.toBeNull();
  });
});

describe('SchemaField — select labels', () => {
  const MODE_FIELD = {
    key: 'KATO_CLAUDE_DEFAULT_MODE', type: 'select', label: 'Default mode for new tasks',
    options: ['', 'default', 'bypassPermissions'],
    option_labels: { '': 'Edit automatically', default: 'Manual', bypassPermissions: 'Auto' },
  };

  test('a select shows the schema\'s names for its options, its values unchanged', () => {
    const { container } = render(<SchemaField field={MODE_FIELD} value="" onChange={() => {}} />);
    const options = [...container.querySelectorAll('select option')];
    expect(options.map((o) => [o.value, o.textContent])).toEqual([
      ['', 'Edit automatically'], ['default', 'Manual'], ['bypassPermissions', 'Auto'],
    ]);
  });

  test('without names, a value is its own label and empty reads "(default)"', () => {
    const options = schemaSelectOptions({ key: 'unknown', options: ['', 'low', 'constructor'] });
    expect(options.map((option) => option.label)).toEqual(['(default)', 'low', 'constructor']);
  });

  test('the Agent backend shows the three provider logos and saves the raw backend ID', () => {
    const field = {
      key: 'KATO_AGENT_BACKEND', type: 'select', label: 'Agent backend',
      options: ['openhands', 'claude', 'bedrock'],
    };
    const onChange = vi.fn();
    render(<SchemaField field={field} value="claude" onChange={onChange} />);
    const picker = screen.getByRole('button', { name: field.label });
    expect(picker.querySelector('img')).toHaveAttribute('data-icon', 'claude');
    fireEvent.click(picker);
    for (const [label, icon] of [['OpenHands', 'openhands'], ['Claude', 'claude'], ['Amazon Bedrock', 'bedrock']]) {
      const item = screen.getByRole('menuitemradio', { name: label });
      expect(item.querySelector('img')).toHaveAttribute('data-icon', icon);
    }
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Amazon Bedrock' }));
    expect(onChange).toHaveBeenCalledWith('bedrock');
  });

  test.each(['KATO_LOG_LEVEL', 'KATO_WORKFLOW_LOG_LEVEL', 'OPENHANDS_LOG_LEVEL'])('%s shows severity icons in the picker and its menu', (key) => {
    const field = { key, type: 'select', label: 'Log level', options: ['debug', 'info', 'warning', 'error', 'critical'] };
    const onChange = vi.fn();
    render(<SchemaField field={field} value="info" onChange={onChange} />);
    const picker = screen.getByRole('button', { name: field.label });
    expect(picker).toHaveAttribute('data-tone', 'info');
    fireEvent.keyDown(picker, { key: 'ArrowDown' });
    const info = screen.getByRole('menuitemradio', { name: 'Info' });
    const warning = screen.getByRole('menuitemradio', { name: 'Warning' });
    expect(info).toHaveFocus();
    expect(warning).toHaveAttribute('data-tone', 'warning');
    expect(warning.querySelector('[data-icon="warning"]')).toBeInTheDocument();
    expect(screen.getByRole('menuitemradio', { name: 'Critical' })).toHaveAttribute('data-tone', 'error');
    fireEvent.keyDown(info, { key: 'ArrowDown' });
    expect(warning).toHaveFocus();
    fireEvent.click(warning);
    expect(picker).toHaveFocus();
    expect(onChange).toHaveBeenCalledWith('warning');
  });

  test('additional icons preserve the schema order and allowed values', () => {
    const effort = schemaSelectOptions({ key: 'KATO_CODEX_EFFORT', options: ['', 'high'] });
    expect(effort).toEqual([
      { value: '', label: 'Model default', icon: 'gear', tone: undefined },
      { value: 'high', label: 'High', icon: 'arrow-up', tone: 'emphasis' },
    ]);
    expect(schemaSelectOptions({ key: 'OPENHANDS_PULL_POLICY', options: ['never'] })[0].icon).toBe('stop');
    expect(schemaSelectOptions({ key: 'KATO_RELEASE_NOTES_DESTINATION', options: ['file'] })[0].icon).toBe('file');
  });

  test('the default chat field shows the brand icon for the selected agent', () => {
    const field = {
      key: 'KATO_CHAT_AGENT', type: 'select', label: 'Default chat for new tasks',
      options: ['claude', 'codex', 'grok', 'opencode', 'bedrock'],
      option_labels: {
        claude: 'Claude', codex: 'GPT (Codex)', grok: 'Grok',
        opencode: 'OpenCode', bedrock: 'Amazon Bedrock',
      },
    };
    const { container, rerender } = render(<SchemaField field={field} value="codex" onChange={() => {}} />);
    expect(container.querySelector('img[data-icon="gpt"]')).toHaveAttribute('aria-hidden', 'true');
    const picker = screen.getByRole('button', { name: 'Default chat for new tasks' });
    expect(picker).toHaveTextContent('GPT (Codex)');
    fireEvent.click(picker);
    expect(screen.getByRole('menuitemradio', { name: 'GPT (Codex)' })).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByRole('menuitemradio', { name: 'Amazon Bedrock' }).querySelector('img')).toHaveAttribute('data-icon', 'bedrock');
    fireEvent.keyDown(screen.getByRole('menuitemradio', { name: 'GPT (Codex)' }), { key: 'Escape' });
    expect(picker).toHaveFocus();

    for (const agent of ['claude', 'grok', 'opencode', 'bedrock']) {
      rerender(<SchemaField field={field} value={agent} onChange={() => {}} />);
      expect(container.querySelector('img[data-icon]')).toHaveAttribute('data-icon', agent);
    }
  });
});

describe('SchemaField — textarea', () => {
  const TEXT_FIELD = {
    key: 'KATO_STANDING_INSTRUCTIONS', type: 'textarea', label: 'Standing instructions',
    max_length: 4000, placeholder: 'e.g. Answer in English.',
  };

  test('a textarea field is a multi-line box, capped, with a live count', () => {
    const onChange = vi.fn();
    const { container } = render(
      <SchemaField field={TEXT_FIELD} value={'one\ntwo'} onChange={onChange} />,
    );
    expect(container.querySelector('input')).toBeNull();
    const box = container.querySelector('textarea');
    expect(box.value).toBe('one\ntwo');
    expect(box.getAttribute('maxlength')).toBe('4000');
    expect(box.getAttribute('placeholder')).toBe('e.g. Answer in English.');
    expect(screen.getByText('7 / 4,000 characters')).toBeInTheDocument();
    fireEvent.change(box, { target: { value: 'one\ntwo\nthree' } });
    expect(onChange).toHaveBeenCalledWith('one\ntwo\nthree');
  });

  test('without a cap there is no count', () => {
    const { container } = render(
      <SchemaField field={{ ...TEXT_FIELD, max_length: undefined }} value="x" onChange={() => {}} />,
    );
    expect(container.querySelector('textarea').hasAttribute('maxlength')).toBe(false);
    expect(screen.queryByText(/characters$/)).toBeNull();
  });
});
