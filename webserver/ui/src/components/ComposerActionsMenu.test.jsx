// The actions palette holds everything that isn't needed on every message.
//
// It exists because a pill-per-setting toolbar cannot survive a narrow chat
// pane: the pills are fixed-width, so they overflowed the composer capsule and
// drew on top of each other. Only the agent mode keeps its own button.
//
// It offers only commands that actually work over kato's stream-json
// connection to the CLI — see constants/claudeCommands.js.

import { describe, test, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

import ComposerActionsMenu from './ComposerActionsMenu.jsx';
import { CLAUDE_COMMANDS } from '../constants/claudeCommands.js';

const MODELS = [{ id: 'opus', label: 'Opus 5' }, { id: 'sonnet', label: 'Sonnet 5' }];
const EFFORTS = ['low', 'high'];

function open(props = {}) {
  const onRun = vi.fn();
  render(<ComposerActionsMenu onRun={onRun} {...props} />);
  fireEvent.click(screen.getByRole('button', { name: /actions/i }));
  return onRun;
}

describe('ComposerActionsMenu', () => {
  test('closed until asked for', () => {
    render(<ComposerActionsMenu onRun={vi.fn()} />);
    expect(screen.queryByRole('menu')).toBeNull();
  });

  test('lists every verified command', () => {
    open();
    for (const entry of CLAUDE_COMMANDS) {
      expect(screen.getByText(entry.command)).toBeInTheDocument();
    }
  });

  test('unsupported chats explain why native review is disabled', () => {
    const onRun = open({ agentBackend: 'grok' });
    const review = screen.getByRole('menuitem', { name: /code-review/i });
    expect(review).toBeDisabled();
    expect(review.getAttribute('data-tooltip')).toMatch(/Claude.*Codex/);
    fireEvent.click(review);
    expect(onRun).not.toHaveBeenCalled();
  });

  test('offers no command the transport rejects', () => {
    // These answer "isn't available in this environment" over stream-json;
    // listing them would read as kato being broken.
    open();
    for (const dead of ['/help', '/model', '/status', '/memory', '/mcp',
                        '/agents', '/rewind', '/config', '/doctor']) {
      expect(screen.queryByText(dead)).toBeNull();
    }
  });

  test('picking a safe command sends it immediately', () => {
    const onRun = open();
    fireEvent.click(screen.getByText('/compact'));
    expect(onRun).toHaveBeenCalledWith('/compact');
    expect(screen.queryByRole('menu')).toBeNull();
  });

  test('/clear needs a second click before it runs', () => {
    const onRun = open();
    fireEvent.click(screen.getByText('/clear'));
    expect(onRun).not.toHaveBeenCalled();
    expect(screen.getByText(/click again to confirm/i)).toBeInTheDocument();
    fireEvent.click(screen.getByText('/clear'));
    expect(onRun).toHaveBeenCalledWith('/clear');
  });

  test('closing the menu disarms a pending /clear confirmation', () => {
    const onRun = open();
    fireEvent.click(screen.getByText('/clear'));
    fireEvent.keyDown(window, { key: 'Escape' });
    fireEvent.click(screen.getByRole('button', { name: /actions/i }));
    expect(screen.queryByText(/click again to confirm/i)).toBeNull();
    fireEvent.click(screen.getByText('/clear'));
    expect(onRun).not.toHaveBeenCalled();
  });

  // ----- model + effort moved off the toolbar and into here -----

  test('the model picker shows the concrete model that will run', () => {
    open({ models: MODELS, selectedModel: 'opus' });
    expect(screen.getByRole('combobox', { name: /select model/i })).toHaveValue('opus');
  });

  // A release pinned by a ``kato:model:<family>:<version>`` tag is not in the
  // catalog (which lists aliases). The <select> used to fall back to showing
  // its FIRST option — a model that would not actually run.
  test('a model the catalog does not list is shown as itself, not as the first option', () => {
    open({ models: MODELS, selectedModel: 'claude-sonnet-5-5' });
    const select = screen.getByRole('combobox', { name: /select model/i });
    expect(select).toHaveValue('claude-sonnet-5-5');
    expect(screen.getByRole('option', { name: 'claude-sonnet-5-5' })).toBeInTheDocument();
  });

  test('a listed model gets no extra option', () => {
    open({ models: MODELS, selectedModel: 'sonnet' });
    expect(screen.getAllByRole('option')).toHaveLength(MODELS.length);
  });

  test('changing the model reports the id', () => {
    const onModelChange = vi.fn();
    open({ models: MODELS, selectedModel: 'opus', onModelChange });
    fireEvent.change(screen.getByRole('combobox', { name: /select model/i }),
                     { target: { value: 'sonnet' } });
    expect(onModelChange).toHaveBeenCalledWith('sonnet');
  });

  test('the effort picker shows the level kato will actually run', () => {
    open({ effortLevels: EFFORTS, selectedEffort: 'high' });
    expect(
      screen.getByRole('combobox', { name: /reasoning effort/i }),
    ).toHaveValue('high');
  });

  test('changing effort reports the level', () => {
    const onEffortChange = vi.fn();
    open({ effortLevels: EFFORTS, selectedEffort: 'high', onEffortChange });
    fireEvent.change(screen.getByRole('combobox', { name: /reasoning effort/i }),
                     { target: { value: 'low' } });
    expect(onEffortChange).toHaveBeenCalledWith('low');
  });

  test('the Model section is omitted when there is nothing to pick', () => {
    open();
    expect(screen.queryByRole('combobox')).toBeNull();
    expect(screen.queryByText('Model')).toBeNull();
  });

  test('disabled while the composer is disabled', () => {
    render(<ComposerActionsMenu onRun={vi.fn()} disabled />);
    expect(screen.getByRole('button', { name: /actions/i })).toBeDisabled();
  });

  test('opening the model dropdown does NOT close the menu', () => {
    // The reported bug: the dismiss listener fired on every pointerdown,
    // including inside the pop-over, so pressing the <select> tore the menu
    // down before an option could be picked — the model was unchangeable.
    open({ models: MODELS, selectedModel: 'opus', onModelChange: vi.fn() });
    const select = screen.getByRole('combobox', { name: /select model/i });
    fireEvent.pointerDown(select);
    expect(screen.getByRole('menu')).toBeInTheDocument();
    expect(select).toBeInTheDocument();
  });

  test('a model can actually be changed after pressing the dropdown', () => {
    const onModelChange = vi.fn();
    open({ models: MODELS, selectedModel: 'opus', onModelChange });
    const select = screen.getByRole('combobox', { name: /select model/i });
    fireEvent.pointerDown(select);
    fireEvent.change(select, { target: { value: 'sonnet' } });
    expect(onModelChange).toHaveBeenCalledWith('sonnet');
  });

  test('the effort dropdown survives the same interaction', () => {
    const onEffortChange = vi.fn();
    open({ effortLevels: EFFORTS, selectedEffort: 'high', onEffortChange });
    const select = screen.getByRole('combobox', { name: /reasoning effort/i });
    fireEvent.pointerDown(select);
    fireEvent.change(select, { target: { value: 'low' } });
    expect(onEffortChange).toHaveBeenCalledWith('low');
    expect(screen.getByRole('menu')).toBeInTheDocument();
  });

  test('clicking outside still closes the menu', () => {
    open({ models: MODELS });
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole('menu')).toBeNull();
  });

  // ----- Remote Control -----
  //
  // Hands this task's live Claude session to claude.ai / the Claude app.
  // The row is absent unless the caller supplies state, which is how the
  // Claude-only gate is expressed (see MessageForm).

  const RC_OFF = { supported: true, enabled: false, live: false, session_url: '' };
  const RC_LIVE = {
    supported: true, enabled: true, live: true,
    session_url: 'https://claude.ai/code/session/abc',
  };

  test('no Remote Control row without state', () => {
    open({ models: MODELS });
    expect(screen.queryByRole('combobox', { name: /remote control/i })).toBeNull();
  });

  test('the toggle shows the current state', () => {
    open({ remoteControl: RC_LIVE });
    expect(
      screen.getByRole('combobox', { name: /remote control/i }),
    ).toHaveValue('on');
  });

  test('turning it on reports a boolean, not a string', () => {
    const onRemoteControlChange = vi.fn();
    open({ remoteControl: RC_OFF, onRemoteControlChange });
    fireEvent.change(screen.getByRole('combobox', { name: /remote control/i }),
                     { target: { value: 'on' } });
    expect(onRemoteControlChange).toHaveBeenCalledWith(true);
  });

  test('turning it off reports false', () => {
    const onRemoteControlChange = vi.fn();
    open({ remoteControl: RC_LIVE, onRemoteControlChange });
    fireEvent.change(screen.getByRole('combobox', { name: /remote control/i }),
                     { target: { value: 'off' } });
    expect(onRemoteControlChange).toHaveBeenCalledWith(false);
  });

  test('a live bridge offers the link to the other device', () => {
    open({ remoteControl: RC_LIVE });
    expect(screen.getByRole('link', { name: /open this session/i }))
      .toHaveAttribute('href', RC_LIVE.session_url);
  });

  test('on-but-not-yet-bridged says so instead of offering a dead link', () => {
    // An idle tab has no subprocess to bridge, so "on" is a promise about the
    // next message — claiming a live session here would be a lie the operator
    // discovers on their phone.
    open({ remoteControl: { ...RC_OFF, enabled: true } });
    expect(screen.getByText(/connects when you send/i)).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /open this session/i })).toBeNull();
  });

  test('a refusal is shown in place of the status line', () => {
    open({ remoteControl: { ...RC_OFF, error: 'not signed in' } });
    expect(screen.getByText('not signed in')).toBeInTheDocument();
  });

  test('the toggle is locked while a change is in flight', () => {
    open({ remoteControl: { ...RC_OFF, busy: true } });
    expect(screen.getByRole('combobox', { name: /remote control/i })).toBeDisabled();
  });

  test('an in-flight change says so instead of showing the old state', () => {
    // Enabling is a network round trip and can take tens of seconds. With the
    // select locked AND the note still reading "stays on this machine", the
    // toggle looked like it had done nothing at all.
    open({ remoteControl: { ...RC_OFF, enabled: true, busy: true } });
    expect(screen.getByText(/connecting/i)).toBeInTheDocument();
    expect(screen.queryByText(/stays on this machine/i)).toBeNull();
  });

  test('an in-flight disable says disconnecting', () => {
    open({ remoteControl: { ...RC_LIVE, enabled: false, busy: true } });
    expect(screen.getByText(/disconnecting/i)).toBeInTheDocument();
  });

  test('pressing the toggle does NOT close the menu', () => {
    open({ remoteControl: RC_OFF, onRemoteControlChange: vi.fn() });
    fireEvent.pointerDown(screen.getByRole('combobox', { name: /remote control/i }));
    expect(screen.getByRole('menu')).toBeInTheDocument();
  });
});


// A per-task model override used to be invisible: the menu rendered "pinned
// to a gated tier" and "on your configured default" identically, so the only
// way to know was to remember picking it. One task ran ~18h on a gated model
// unnoticed and the spend surfaced days later on the usage page.
describe('ComposerActionsMenu — non-default model', () => {
  const DEFAULTED = [
    { id: 'opus', label: 'Opus 5.5', default: true },
    { id: 'fable', label: 'Fable 5.1' },
  ];

  test('a non-default model is called out in the row', () => {
    open({ models: DEFAULTED, selectedModel: 'fable', modelIsNonDefault: true });
    expect(screen.getByText(/not your default/i)).toBeInTheDocument();
  });

  test('the configured default says nothing at all', () => {
    // Flagging the default too would train the operator to ignore the flag.
    open({ models: DEFAULTED, selectedModel: 'opus' });
    expect(screen.queryByText(/not your default/i)).toBeNull();
  });

  test('the marker shows on the CLOSED trigger', () => {
    // The whole failure was having to already suspect something to go
    // looking, so marking it only inside the popover fixes nothing.
    const { container } = render(
      <ComposerActionsMenu onRun={vi.fn()} models={DEFAULTED} modelIsNonDefault />,
    );
    expect(container.querySelector('.composer-actions-trigger-dot')).not.toBeNull();
  });

  test('no dot on the trigger when the default is what runs', () => {
    const { container } = render(
      <ComposerActionsMenu onRun={vi.fn()} models={DEFAULTED} />,
    );
    expect(container.querySelector('.composer-actions-trigger-dot')).toBeNull();
  });

  test('the trigger tooltip names the problem', () => {
    render(
      <ComposerActionsMenu onRun={vi.fn()} models={DEFAULTED} modelIsNonDefault />,
    );
    const trigger = screen.getByRole('button', { name: /actions/i });
    expect(trigger.getAttribute('data-tooltip')).toMatch(/NOT your default/);
  });

  test('flagging does not block the pick — the select still works', () => {
    // Deliberately choosing another model is legitimate; this is a label,
    // not a lock.
    const onModelChange = vi.fn();
    open({
      models: DEFAULTED,
      selectedModel: 'fable',
      modelIsNonDefault: true,
      onModelChange,
    });
    fireEvent.change(
      screen.getByRole('combobox', { name: /select model/i }),
      { target: { value: 'opus' } },
    );
    expect(onModelChange).toHaveBeenCalledWith('opus');
  });
});

// Installed skills (the chat's own init event) run as ``/<skill> …`` over
// kato's transport; the menu used to offer only its fixed commands.
describe('ComposerActionsMenu skills', () => {
  const SKILLS = ['code-review', 'deep-research', 'figma:figma-spec', 'figma:figma-use', 'simplify', 'run', 'loop', 'verify'];

  test('a picked skill fills the composer instead of sending', () => {
    const onPickSkill = vi.fn();
    const onRun = open({ skills: SKILLS, onPickSkill });
    expect(screen.getByText('Skills · 7')).toBeInTheDocument();
    // /code-review is already a command above: not listed twice.
    expect(screen.getAllByText('/code-review')).toHaveLength(1);
    fireEvent.click(screen.getByText('/simplify'));
    expect(onPickSkill).toHaveBeenCalledWith('/simplify');
    expect(onRun).not.toHaveBeenCalled();
    expect(screen.queryByRole('menu')).toBeNull();
  });

  test('many skills get a search box that narrows the list', () => {
    open({ skills: SKILLS, onPickSkill: vi.fn() });
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search skills' }), { target: { value: 'fig use' } });
    expect(screen.getByText('/figma:figma-use')).toBeInTheDocument();
    expect(screen.queryByText('/figma:figma-spec')).toBeNull();
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search skills' }), { target: { value: 'zzz' } });
    expect(screen.getByText('No skill matches “zzz”.')).toBeInTheDocument();
  });

  test('says why there are none: not started, none installed, another agent', () => {
    open({ skills: null });
    expect(screen.getByText('Skills show here once Claude has started in this chat.')).toBeInTheDocument();
  });

  test('none installed says where a skill goes', () => {
    open({ skills: [] });
    expect(screen.getByText(/No skills installed/)).toBeInTheDocument();
  });

  test('a Codex chat says skills are Claude\'s', () => {
    open({ agentBackend: 'codex', skills: SKILLS });
    expect(screen.getByText(/Skills run in Claude chats/)).toBeInTheDocument();
    expect(screen.queryByText('/simplify')).toBeNull();
  });
});
