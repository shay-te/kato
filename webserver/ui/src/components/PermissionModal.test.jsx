// Tests for PermissionModal. PermissionDecisionContainer already
// exercises the auto-allow / auto-deny flow at integration level;
// this file pins the modal's own rendering + button → onDecide
// wiring.

import { describe, test, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

// The plan dialog reads the captured plan (``plan.md``) when the ask itself
// carries none — which is the usual shape of an ExitPlanMode envelope.
vi.mock('../api.js', () => ({
  fetchSessionPlan: vi.fn(async () => ({ exists: false, content: '', mtime: 0 })),
}));

import { fetchSessionPlan } from '../api.js';
import ModalShell from './ModalShell.jsx';
import PermissionModal from './PermissionModal.jsx';


function _raw(overrides = {}) {
  return {
    type: 'control_request',
    request_id: 'req-1',
    request: {
      request_id: 'req-1',
      tool_name: 'Edit',
      input: { command: 'ls -la' },
    },
    ...overrides,
  };
}


describe('PermissionModal — rendering', () => {

  test('renders nothing when raw is null', () => {
    const { container } = render(<PermissionModal raw={null} onDecide={vi.fn()} />);
    expect(container.firstChild).toBeNull();
  });

  test('renders the dialog with role="dialog" and aria-modal', () => {
    render(<PermissionModal raw={_raw()} onDecide={vi.fn()} />);
    const dlg = screen.getByRole('dialog');
    expect(dlg).toBeInTheDocument();
    expect(dlg).toHaveAttribute('aria-modal', 'true');
  });

  test('shows the tool name in the header', () => {
    render(<PermissionModal raw={_raw()} onDecide={vi.fn()} />);
    expect(screen.getByText('Edit')).toBeInTheDocument();
  });

  test('default title when no task_id (focused-task ask)', () => {
    render(<PermissionModal raw={_raw()} onDecide={vi.fn()} />);
    expect(screen.getByText('Approval requested')).toBeInTheDocument();
  });

  test('titles with the task code for a cross-task ask (task_id stamped)', () => {
    render(<PermissionModal raw={_raw({ task_id: 'POJ-2' })} onDecide={vi.fn()} />);
    expect(screen.getByRole('heading')).toHaveTextContent(/POJ-2.*wants permission/);
    // The task code is its own bold element.
    expect(screen.getByText('POJ-2')).toHaveClass('permission-modal-task');
    expect(screen.queryByText('Approval requested')).toBeNull();
  });

  test('taskCode prop titles the focused-task modal (SSE envelope has no task_id)', () => {
    render(<PermissionModal raw={_raw()} onDecide={vi.fn()} taskCode="POJ-1" />);
    expect(screen.getByRole('heading')).toHaveTextContent(/POJ-1.*wants permission/);
    expect(screen.getByText('POJ-1')).toHaveClass('permission-modal-task');
  });

  test('title shows the task summary on the same line as the code', () => {
    render(
      <PermissionModal
        raw={_raw()}
        onDecide={vi.fn()}
        taskCode="POJ-1"
        taskSummary="add library collaborators"
      />,
    );
    const heading = screen.getByRole('heading');
    expect(heading).toHaveTextContent(/POJ-1.*add library collaborators/);
    expect(heading).toHaveTextContent(/wants permission/);
    expect(screen.getByText('add library collaborators')).toHaveClass(
      'permission-modal-title-summary',
    );
  });

  test('renders all three action buttons', () => {
    render(<PermissionModal raw={_raw()} onDecide={vi.fn()} />);
    expect(screen.getByRole('button', { name: /deny/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /allow once/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /allow always/i })).toBeInTheDocument();
  });

  test('renders the tool input fields with labels + values', () => {
    const { container } = render(
      <PermissionModal raw={_raw()} onDecide={vi.fn()} />,
    );
    expect(screen.getByText('command')).toBeInTheDocument();
    // The value renders in a ``.permission-field-value`` div; the raw
    // envelope `<details>` also contains the text but is collapsed.
    const fieldValue = container.querySelector('.permission-field-value');
    expect(fieldValue.textContent).toMatch(/ls -la/);
  });

  test('renders the ExitPlanMode plan field as markdown, not raw text', () => {
    const { container } = render(
      <PermissionModal
        raw={_raw({ request: {
          request_id: 'req-1', tool_name: 'ExitPlanMode',
          input: { plan: '# My Plan\n\n- step one\n- step two' },
        } })}
        onDecide={vi.fn()}
      />,
    );
    // A markdown heading renders as a real <h*> (raw text would not).
    expect(screen.getByRole('heading', { name: /My Plan/i })).toBeInTheDocument();
    // The plan renders inside the plan dialog's own body: two list items, and
    // the raw "# " marker is consumed (not shown as literal text).
    const body = container.querySelector('.exit-plan-body');
    expect(body).toBeInTheDocument();
    expect(body.querySelectorAll('li')).toHaveLength(2);
    expect(body.textContent).not.toContain('# My Plan');
  });

  test('empty / missing tool input shows "(no arguments)"', () => {
    render(<PermissionModal raw={_raw({
      request: { request_id: 'r', tool_name: 'X', input: {} },
    })} onDecide={vi.fn()} />);
    expect(screen.getByText(/no arguments/i)).toBeInTheDocument();
  });

  test('renders the rationale textarea', () => {
    render(<PermissionModal raw={_raw()} onDecide={vi.fn()} />);
    expect(screen.getByPlaceholderText(/rationale/i)).toBeInTheDocument();
  });

  test('out-of-sandbox ask shows the loud h1 warning + names the path', () => {
    const { container } = render(<PermissionModal raw={_raw({
      outside_sandbox: true,
      outside_path: '/etc/passwd',
      request: { request_id: 'req-1', tool_name: 'Edit', input: { file_path: '/etc/passwd' } },
    })} onDecide={vi.fn()} />);
    const warn = container.querySelector('#permission-outside-sandbox');
    expect(warn).toBeInTheDocument();
    // The title is an <h1> and reads in uppercase.
    const h1 = warn.querySelector('h1');
    expect(h1).toBeInTheDocument();
    expect(h1.textContent).toMatch(/OUTSIDE THE TASK FOLDER/);
    expect(warn.textContent).toMatch(/\/etc\/passwd/);
  });

  test('out-of-sandbox ask withholds the "Allow always" button', () => {
    render(<PermissionModal raw={_raw({
      outside_sandbox: true, outside_path: '/etc/x',
      request: { request_id: 'req-1', tool_name: 'Edit', input: { file_path: '/etc/x' } },
    })} onDecide={vi.fn()} />);
    expect(screen.getByRole('button', { name: /deny/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /allow once/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /allow always/i })).toBeNull();
  });

  test('in-sandbox ask shows no warning and keeps "Allow always"', () => {
    const { container } = render(<PermissionModal raw={_raw()} onDecide={vi.fn()} />);
    expect(container.querySelector('#permission-outside-sandbox')).toBeNull();
    expect(screen.getByRole('button', { name: /allow always/i })).toBeInTheDocument();
  });

  test('Action Guard ask shows the risk banner (category + reason)', () => {
    const { container } = render(<PermissionModal raw={_raw({
      action_guard: {
        category: 'credential_read', decision: 'block',
        reason: 'accesses a credential / secret file',
      },
    })} onDecide={vi.fn()} />);
    const banner = container.querySelector('#permission-action-guard');
    expect(banner).toBeInTheDocument();
    expect(banner).toHaveTextContent(/CREDENTIAL READ/i);
    expect(banner).toHaveTextContent(/credential . secret file/i);
  });

  test('high-risk Action Guard category withholds "Allow always"', () => {
    render(<PermissionModal raw={_raw({
      action_guard: { category: 'credential_read', decision: 'block' },
    })} onDecide={vi.fn()} />);
    expect(screen.queryByRole('button', { name: /allow always/i })).toBeNull();
    expect(screen.getByRole('button', { name: /allow once/i })).toBeInTheDocument();
  });

  test('dual-use Action Guard category (ask) keeps "Allow always"', () => {
    render(<PermissionModal raw={_raw({
      action_guard: { category: 'destructive_fs', decision: 'ask' },
    })} onDecide={vi.fn()} />);
    expect(screen.getByRole('button', { name: /allow always/i })).toBeInTheDocument();
  });

  test('object-valued tool input is rendered as JSON string', () => {
    render(<PermissionModal raw={_raw({
      request: {
        request_id: 'r',
        tool_name: 'Edit',
        input: { file: '/tmp/x', changes: { from: 'a', to: 'b' } },
      },
    })} onDecide={vi.fn()} />);
    // Field label "changes" present, value formatted as JSON.
    expect(screen.getByText('changes')).toBeInTheDocument();
  });

  test('an escaping command (backend-flagged outside_sandbox) shows the red warning + withholds Allow always', () => {
    // The backend flags docker/sudo/etc. as outside_sandbox; the modal then
    // reuses the out-of-task treatment (red banner, no remembered scope).
    const { container } = render(<PermissionModal raw={_raw({
      outside_sandbox: true,
      outside_path: 'docker',
      request: { request_id: 'r', tool_name: 'Bash', input: { command: 'docker run x' } },
    })} onDecide={vi.fn()} />);
    expect(container.querySelector('#permission-outside-sandbox')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /allow always/i })).toBeNull();
  });
});


describe('PermissionModal — onDecide dispatch', () => {

  test('Deny click fires onDecide with allow=false, remember=false', () => {
    const onDecide = vi.fn();
    render(<PermissionModal raw={_raw()} onDecide={onDecide} />);
    fireEvent.click(screen.getByRole('button', { name: /deny/i }));

    expect(onDecide).toHaveBeenCalledTimes(1);
    const arg = onDecide.mock.calls[0][0];
    expect(arg.allow).toBe(false);
    expect(arg.remember).toBe(false);
    expect(arg.requestId).toBe('req-1');
    expect(arg.toolName).toBe('Edit');
  });

  test('Allow once → allow=true, remember=false', () => {
    const onDecide = vi.fn();
    render(<PermissionModal raw={_raw()} onDecide={onDecide} />);
    fireEvent.click(screen.getByRole('button', { name: /allow once/i }));

    expect(onDecide.mock.calls[0][0]).toMatchObject({
      allow: true, remember: false, requestId: 'req-1', toolName: 'Edit',
    });
  });

  test('Allow always → allow=true, remember=true', () => {
    const onDecide = vi.fn();
    render(<PermissionModal raw={_raw()} onDecide={onDecide} />);
    fireEvent.click(screen.getByRole('button', { name: /allow always/i }));

    expect(onDecide.mock.calls[0][0]).toMatchObject({
      allow: true, remember: true, requestId: 'req-1', toolName: 'Edit',
    });
  });

  test('rationale text is forwarded with Deny', () => {
    const onDecide = vi.fn();
    render(<PermissionModal raw={_raw()} onDecide={onDecide} />);
    fireEvent.change(screen.getByPlaceholderText(/rationale/i), {
      target: { value: 'too risky' },
    });
    fireEvent.click(screen.getByRole('button', { name: /deny/i }));

    expect(onDecide.mock.calls[0][0].rationale).toBe('too risky');
  });

  test('rationale resets when requestId changes', () => {
    const onDecide = vi.fn();
    const { rerender } = render(
      <PermissionModal raw={_raw({ request_id: 'r1' })} onDecide={onDecide} />,
    );
    fireEvent.change(screen.getByPlaceholderText(/rationale/i), {
      target: { value: 'thinking…' },
    });

    // A new permission with a different id arrives — the old
    // rationale should NOT carry over (it was for the previous tool).
    rerender(
      <PermissionModal
        raw={_raw({ request_id: 'r2', request: { request_id: 'r2', tool_name: 'X', input: {} } })}
        onDecide={onDecide}
      />,
    );
    expect(screen.getByPlaceholderText(/rationale/i)).toHaveValue('');
  });
});


describe('PermissionModal — keyboard shortcuts', () => {

  test('a modal on top of the ask owns the keyboard', () => {
    const onDecide = vi.fn();
    render(
      <>
        <PermissionModal raw={_raw()} onDecide={onDecide} />
        <ModalShell ariaLabel="Picker" title="Picker" onClose={() => {}}>x</ModalShell>
      </>,
    );
    fireEvent.keyDown(document.body, { key: 'Escape' });
    fireEvent.keyDown(document.body, { key: 'Enter' });
    expect(onDecide).not.toHaveBeenCalled();
  });

  test('Escape → Deny (allow=false, remember=false)', () => {
    const onDecide = vi.fn();
    render(<PermissionModal raw={_raw()} onDecide={onDecide} />);
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(onDecide).toHaveBeenCalledTimes(1);
    expect(onDecide.mock.calls[0][0]).toMatchObject({
      allow: false, remember: false, requestId: 'req-1', toolName: 'Edit',
    });
  });

  test('Enter → Allow once (allow=true, remember=false)', () => {
    const onDecide = vi.fn();
    render(<PermissionModal raw={_raw()} onDecide={onDecide} />);
    fireEvent.keyDown(document.body, { key: 'Enter' });
    expect(onDecide.mock.calls[0][0]).toMatchObject({ allow: true, remember: false });
  });

  test('Shift+Enter → Allow always (allow=true, remember=true)', () => {
    const onDecide = vi.fn();
    render(<PermissionModal raw={_raw()} onDecide={onDecide} />);
    fireEvent.keyDown(document.body, { key: 'Enter', shiftKey: true });
    expect(onDecide.mock.calls[0][0]).toMatchObject({ allow: true, remember: true });
  });

  test('Enter INSIDE the rationale textarea does not decide (stays a newline)', () => {
    const onDecide = vi.fn();
    render(<PermissionModal raw={_raw()} onDecide={onDecide} />);
    fireEvent.keyDown(screen.getByPlaceholderText(/rationale/i), { key: 'Enter' });
    expect(onDecide).not.toHaveBeenCalled();
  });

  test('Escape forwards the typed rationale with the Deny', () => {
    const onDecide = vi.fn();
    render(<PermissionModal raw={_raw()} onDecide={onDecide} />);
    fireEvent.change(screen.getByPlaceholderText(/rationale/i), {
      target: { value: 'nope' },
    });
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(onDecide.mock.calls[0][0]).toMatchObject({ allow: false, rationale: 'nope' });
  });

  test('Shift+Enter falls back to Allow once when the remembered scope is withheld', () => {
    // A high-risk Action Guard category withholds "Allow always"; Shift+Enter
    // must not silently persist a grant that isn't even offered as a button.
    const onDecide = vi.fn();
    render(
      <PermissionModal
        raw={_raw({ action_guard: { category: 'credential_read' } })}
        onDecide={onDecide}
      />,
    );
    expect(screen.queryByRole('button', { name: /allow always/i })).toBeNull();
    fireEvent.keyDown(document.body, { key: 'Enter', shiftKey: true });
    expect(onDecide.mock.calls[0][0]).toMatchObject({ allow: true, remember: false });
  });

  test('no shortcut listener for the AskUserQuestion form (Enter does nothing)', () => {
    const onDecide = vi.fn();
    render(
      <PermissionModal
        raw={_raw({
          request: {
            request_id: 'q1', tool_name: 'AskUserQuestion',
            input: { questions: [{ question: 'Which?', options: [{ label: 'A' }] }] },
          },
        })}
        onDecide={onDecide}
      />,
    );
    fireEvent.keyDown(document.body, { key: 'Enter' });
    expect(onDecide).not.toHaveBeenCalled();
  });
});


describe('PermissionModal — AskUserQuestion', () => {
  function _askRaw() {
    return _raw({
      request_id: 'q1',
      request: {
        request_id: 'q1',
        tool_name: 'AskUserQuestion',
        input: {
          questions: [{
            question: 'How should the columns appear?',
            header: 'Column layout',
            multiSelect: false,
            options: [
              { label: 'Single Matchmaker column', description: 'Cleanest.' },
              { label: 'Separate Promiser + Executer', description: 'Two cols.' },
            ],
          }],
        },
      },
    });
  }

  test('renders the answer form (options + Send answer), not the allow/deny buttons', () => {
    render(<PermissionModal raw={_askRaw()} onDecide={vi.fn()} />);
    expect(screen.getByText('Single Matchmaker column')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /send answer/i })).toBeInTheDocument();
    // The normal permission affordances are NOT shown for a question.
    expect(screen.queryByRole('button', { name: /allow once/i })).toBeNull();
    expect(screen.queryByRole('button', { name: /allow always/i })).toBeNull();
  });

  test('sending an answer replies with the selection as the message (deny channel)', () => {
    const onDecide = vi.fn();
    render(<PermissionModal raw={_askRaw()} onDecide={onDecide} />);
    fireEvent.click(screen.getByText('Separate Promiser + Executer'));
    fireEvent.click(screen.getByRole('button', { name: /send answer/i }));
    expect(onDecide).toHaveBeenCalledTimes(1);
    const arg = onDecide.mock.calls[0][0];
    expect(arg.allow).toBe(false);
    expect(arg.requestId).toBe('q1');
    expect(arg.rationale).toContain('Separate Promiser + Executer');
  });

  test('is backend-agnostic: a non-AskUserQuestion tool with the questions shape still renders the form', () => {
    // Detection is by SHAPE, not name — so a different backend emitting the
    // same questions payload renders the answer form, not an allow/deny grant.
    const raw = _raw({
      request_id: 'q2',
      request: {
        request_id: 'q2',
        tool_name: 'SomeOtherBackendQuestionTool',
        input: {
          questions: [{
            question: 'Pick a region',
            options: [
              { label: 'us-east', description: 'Virginia' },
              { label: 'eu-west', description: 'Ireland' },
            ],
          }],
        },
      },
    });
    render(<PermissionModal raw={raw} onDecide={vi.fn()} />);
    expect(screen.getByText('us-east')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /send answer/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /allow once/i })).toBeNull();
  });
});


describe('AskUserQuestion — long forms stay usable', () => {
  function _rawFor(questions) {
    return {
      request_id: 'q9',
      request: {
        request_id: 'q9',
        tool_name: 'AskUserQuestion',
        input: { questions },
      },
    };
  }

  test('options live in a scroll region; the action buttons stay outside it (pinned)', () => {
    const questions = Array.from({ length: 6 }, (_, i) => ({
      header: `Q${i}`,
      question: `Question number ${i}?`,
      multiSelect: false,
      options: [
        { label: 'Option A', description: 'first' },
        { label: 'Option B', description: 'second' },
      ],
    }));
    const raw = _rawFor(questions);
    const { container } = render(
      <PermissionModal raw={raw} onDecide={vi.fn()} />,
    );
    const scroll = container.querySelector('.ask-question-scroll');
    expect(scroll).not.toBeNull();
    // Every question block is INSIDE the scroll region…
    expect(scroll.querySelectorAll('.ask-question-block').length).toBe(6);
    // …and the Dismiss / Send answer actions are OUTSIDE it, so they can
    // never be clipped below the 80vh modal card (the "buttons cut off,
    // cannot scroll" bug).
    const actions = container.querySelector('.ask-question .modal-actions');
    expect(actions).not.toBeNull();
    expect(scroll.contains(actions)).toBe(false);
  });
});

describe('PermissionModal — permission-changing tools are never remembered', () => {
  function envelopeFor(toolName) {
    return _raw({ request: { request_id: 'req-1', tool_name: toolName, input: {} } });
  }

  test('ExitPlanMode asks about the PLAN, and never offers to remember it', () => {
    // Leaving plan mode is the whole of plan mode's enforcement, and a
    // remembered grant would be stored under the bare tool name — global
    // across every task, surviving restarts. One click would disarm the lock
    // everywhere, so the plan dialog has no remember affordance at all.
    const onDecide = vi.fn();
    render(<PermissionModal raw={envelopeFor('ExitPlanMode')} onDecide={onDecide} />);
    expect(screen.queryByRole('button', { name: /allow always/i })).toBeNull();
    // ...and it reads as the decision it actually is, not as a tool grant.
    expect(screen.queryByRole('button', { name: /allow once/i })).toBeNull();
    const approve = screen.getByRole('button', { name: /start implementing/i });
    expect(screen.getByRole('button', { name: /keep planning/i })).toBeTruthy();

    fireEvent.click(approve);
    expect(onDecide.mock.calls[0][0]).toMatchObject({ allow: true, remember: false });
  });

  test('"Keep planning" denies and carries the operator feedback back', () => {
    const onDecide = vi.fn();
    render(<PermissionModal raw={envelopeFor('ExitPlanMode')} onDecide={onDecide} />);
    fireEvent.change(
      screen.getByPlaceholderText(/what should change about the plan/i),
      { target: { value: 'split step two' } },
    );
    fireEvent.click(screen.getByRole('button', { name: /keep planning/i }));
    expect(onDecide.mock.calls[0][0]).toMatchObject({
      allow: false, remember: false, rationale: 'split step two',
    });
  });

  // The envelope's ``input`` is usually empty — the CLI leaves the plan in the
  // turn's message. The dialog used to answer that by pointing at the centre
  // pane, which it covers: "there is no way to check his plan". It now shows
  // the plan kato captured into plan.md.
  function planAsk() {
    return _raw({
      task_id: 'POJ-1',
      request: { request_id: 'req-1', tool_name: 'ExitPlanMode', input: {} },
    });
  }

  test('with no plan in the envelope it shows the one kato captured', async () => {
    fetchSessionPlan.mockResolvedValue({
      exists: true, content: '## Step one\nDo the thing', mtime: 5,
    });
    render(<PermissionModal raw={planAsk()} onDecide={vi.fn()} />);
    expect(await screen.findByText('Step one')).toBeInTheDocument();
    expect(screen.queryByText(/\(no arguments\)/)).toBeNull();
    expect(fetchSessionPlan).toHaveBeenCalledWith('POJ-1');
  });

  test('before the plan lands it says so, and where it will be', async () => {
    fetchSessionPlan.mockResolvedValue({ exists: false, content: '', mtime: 0 });
    render(<PermissionModal raw={planAsk()} onDecide={vi.fn()} />);
    await waitFor(() => expect(fetchSessionPlan).toHaveBeenCalled());
    expect(screen.getByText(/sent no plan text/i)).toBeInTheDocument();
    expect(screen.getByText(/plan\.md/)).toBeInTheDocument();
    expect(screen.queryByText(/\(no arguments\)/)).toBeNull();
  });

  test('Stop is offered on the plan dialog and reports the ask it ends', () => {
    // "Keep planning" is the agent carrying ON. Stopping it was impossible
    // from the one surface on screen.
    const onStop = vi.fn();
    render(<PermissionModal raw={planAsk()} onDecide={vi.fn()} onStop={onStop} />);
    fireEvent.click(screen.getByRole('button', { name: /^stop$/i }));
    expect(onStop).toHaveBeenCalledWith(expect.objectContaining({
      requestId: 'req-1', toolName: 'ExitPlanMode',
    }));
  });

  test('no Stop button when nothing can stop the agent', () => {
    render(<PermissionModal raw={planAsk()} onDecide={vi.fn()} />);
    expect(screen.queryByRole('button', { name: /^stop$/i })).toBeNull();
  });

  test('an ordinary tool still offers "Allow always"', () => {
    render(<PermissionModal raw={envelopeFor('Read')} onDecide={vi.fn()} />);
    expect(screen.getByRole('button', { name: /allow always/i })).toBeTruthy();
  });

  test('no stray keystroke can approve a plan', () => {
    // The plan dialog opts OUT of the global Enter/Esc shortcuts (like the
    // answer form): "start implementing" must come from the button, not from
    // whatever the operator happened to be pressing when the dialog appeared.
    const onDecide = vi.fn();
    render(<PermissionModal raw={envelopeFor('ExitPlanMode')} onDecide={onDecide} />);
    fireEvent.keyDown(window, { key: 'Enter', shiftKey: true });
    fireEvent.keyDown(window, { key: 'Enter' });
    expect(onDecide).not.toHaveBeenCalled();
  });
});

describe('PermissionModal — Enter must not do two things at once', () => {
  function envelope() {
    return _raw({ request: { request_id: 'req-1', tool_name: 'Bash', input: {} } });
  }

  test('Enter while typing in a text field is left alone', () => {
    // The reported bug: the popup appears over a half-written message
    // without moving focus, so the operator's next Enter — meant to send
    // that message — approved a request they had not read AND submitted
    // the draft. Two decisions from one keystroke, neither intended.
    const onDecide = vi.fn();
    render(<PermissionModal raw={envelope()} onDecide={onDecide} />);

    const composer = document.createElement('textarea');
    document.body.appendChild(composer);
    composer.focus();
    composer.dispatchEvent(new KeyboardEvent('keydown', {
      key: 'Enter', bubbles: true, cancelable: true,
    }));

    expect(onDecide).not.toHaveBeenCalled();
    composer.remove();
  });

  test('Escape while typing is left alone too', () => {
    // Escape in a composer usually means "clear/close what I am doing",
    // not "deny the thing I have not read".
    const onDecide = vi.fn();
    render(<PermissionModal raw={envelope()} onDecide={onDecide} />);

    const composer = document.createElement('input');
    document.body.appendChild(composer);
    composer.focus();
    composer.dispatchEvent(new KeyboardEvent('keydown', {
      key: 'Escape', bubbles: true, cancelable: true,
    }));

    expect(onDecide).not.toHaveBeenCalled();
    composer.remove();
  });

  test('Enter outside a text field still approves', () => {
    const onDecide = vi.fn();
    render(<PermissionModal raw={envelope()} onDecide={onDecide} />);
    fireEvent.keyDown(window, { key: 'Enter' });
    expect(onDecide).toHaveBeenCalledWith(
      expect.objectContaining({ allow: true }),
    );
  });

  test('the keydown is stopped so nothing downstream sees it', () => {
    // preventDefault alone only cancels the browser's default action —
    // the same event still reached the composer's own handler and sent
    // the draft. That was the second half of the double-fire.
    render(<PermissionModal raw={envelope()} onDecide={vi.fn()} />);
    const downstream = vi.fn();
    document.body.addEventListener('keydown', downstream);
    const event = new KeyboardEvent('keydown', {
      key: 'Enter', bubbles: true, cancelable: true,
    });
    window.dispatchEvent(event);
    expect(downstream).not.toHaveBeenCalled();
    document.body.removeEventListener('keydown', downstream);
  });
});


// An approval prompt must say WHO is asking. A task can hold a live chat with
// each backend at once, so "wants permission Bash" with no name leaves the
// operator authorising a command without knowing which agent will run it —
// and the out-of-sandbox banner asserted "CLAUDE IS REACHING OUTSIDE THE TASK
// FOLDER" whoever asked.
describe('PermissionModal — names the requesting agent', () => {
  function ask(overrides = {}) {
    return {
      request_id: 'r1', tool_name: 'Bash', task_id: 'UNA-1',
      input: { command: 'ls' },
      ...overrides,
    };
  }

  test('a Codex ask says Codex', () => {
    render(
      <PermissionModal raw={ask({ agent_backend: 'codex' })} onDecide={() => {}} />,
    );
    expect(screen.getByText('Codex')).toBeTruthy();
  });

  test('a Claude ask says Claude', () => {
    render(
      <PermissionModal raw={ask({ agent_backend: 'claude' })} onDecide={() => {}} />,
    );
    expect(screen.getByText('Claude')).toBeTruthy();
  });

  test('an ask with no backend stays neutral rather than guessing', () => {
    // Naming a specific agent on a guess is worse than naming none — the
    // operator is about to authorise a command.
    render(<PermissionModal raw={ask()} onDecide={() => {}} />);
    expect(screen.getByText('The agent')).toBeTruthy();
  });

  test('the out-of-sandbox banner names the same agent', () => {
    render(
      <PermissionModal
        raw={ask({
          agent_backend: 'codex',
          outside_sandbox: true,
          outside_path: '/etc/passwd',
        })}
        onDecide={() => {}}
      />,
    );
    const banner = document.querySelector('.permission-sandbox-warning-title');
    expect(banner.textContent).toContain('CODEX IS REACHING OUTSIDE');
    expect(banner.textContent).not.toContain('CLAUDE');
  });
});

// Enter on a FOCUSED BUTTON must do what the button says.
//
// The dialog's Enter/Escape shortcuts are bound on ``window`` in the CAPTURE
// phase, so they ran before the focused element got a look in. Tabbing to
// "Deny" and pressing Enter therefore APPROVED the request, and
// ``preventDefault`` suppressed the click the button would have synthesised
// so the deny never happened at all. Space was unaffected (it activates on
// keyup), so the same gesture gave opposite outcomes depending on the key —
// on the one dialog where that is least acceptable.
describe('PermissionModal — keyboard activation of the buttons', () => {
  function renderAsk(onDecide) {
    return render(
      <PermissionModal
        raw={_raw()}
        onDecide={onDecide}
        taskCode="T-1"
        taskSummary=""
      />,
    );
  }

  test('Enter on the focused Deny button DENIES', () => {
    const onDecide = vi.fn();
    renderAsk(onDecide);
    const deny = screen.getByRole('button', { name: /deny/i });
    deny.focus();
    fireEvent.keyDown(deny, { key: 'Enter' });
    fireEvent.click(deny);          // the activation the browser synthesises
    expect(onDecide).toHaveBeenCalled();
    expect(onDecide.mock.calls.every(([d]) => d.allow === false)).toBe(true);
  });

  test('Enter with nothing focused still approves', () => {
    // The shortcut must survive the fix — it is the fast path for the
    // common case.
    const onDecide = vi.fn();
    const { container } = renderAsk(onDecide);
    fireEvent.keyDown(container, { key: 'Enter' });
    expect(onDecide).toHaveBeenCalledWith(
      expect.objectContaining({ allow: true }),
    );
  });

  test('Escape still denies from a focused button', () => {
    // Escape is not a button activation key, so nothing competes for it.
    const onDecide = vi.fn();
    renderAsk(onDecide);
    const allow = screen.getByRole('button', { name: /allow once/i });
    allow.focus();
    fireEvent.keyDown(allow, { key: 'Escape' });
    expect(onDecide).toHaveBeenCalledWith(
      expect.objectContaining({ allow: false }),
    );
  });
});

describe('PermissionModal — time-boxed approval', () => {
  function bashRaw(command, extra = {}) {
    return _raw({
      request: {
        request_id: 'req-1', tool_name: 'Bash', input: { command }, ...extra,
      },
    });
  }

  test('docker gets an "Allow for 10 min" button', () => {
    // "Allow once" re-asks on every command, and a task that runs docker in a
    // loop turns that into a stream of interruptions the operator stops
    // reading. This is the middle ground — a window, not a standing grant.
    const onDecide = vi.fn();
    render(<PermissionModal raw={bashRaw('docker compose up -d')} onDecide={onDecide} />);
    const button = screen.getByRole('button', { name: /allow for 10 min/i });
    fireEvent.click(button);
    expect(onDecide.mock.calls[0][0]).toMatchObject({
      allow: true, remember: false, grantMinutes: 10,
    });
  });

  test('the network tools get it too', () => {
    render(
      <PermissionModal
        raw={_raw({ request: { request_id: 'r', tool_name: 'WebFetch', input: {} } })}
        onDecide={vi.fn()}
      />,
    );
    expect(screen.getByRole('button', { name: /allow for 10 min/i })).toBeTruthy();
  });

  test('an ordinary command does NOT get it', () => {
    // Deliberately narrow — this is not a general "stop asking me" switch.
    render(<PermissionModal raw={bashRaw('rm -rf build')} onDecide={vi.fn()} />);
    expect(screen.queryByRole('button', { name: /allow for 10 min/i })).toBeNull();
  });

  test('withheld wherever "Allow always" is withheld', () => {
    // A time-boxed sandbox escape is still a sandbox escape, so this button
    // rides on exactly the same gate as the remembered scope.
    render(
      <PermissionModal
        raw={_raw({
          request: {
            request_id: 'r2', tool_name: 'Bash', input: { command: 'docker ps' },
          },
          outside_sandbox: true,
        })}
        onDecide={vi.fn()}
      />,
    );
    expect(screen.queryByRole('button', { name: /allow for 10 min/i })).toBeNull();
    expect(screen.queryByRole('button', { name: /allow always/i })).toBeNull();
  });

  test('the opt-in restores it for an out-of-workspace docker run', () => {
    // The reported dead end: "still i see only allow once on the docker run".
    // ``docker run -v /host/path:/data`` mounts an absolute host path by
    // nature, so it always trips the out-of-workspace check — which withheld
    // the very button the operator asked for, on the only workload they
    // wanted it for.
    render(
      <PermissionModal
        raw={_raw({
          request: {
            request_id: 'r4', tool_name: 'Bash',
            input: { command: 'docker run -v /Users/me/data:/data img' },
          },
          outside_sandbox: true,
        })}
        onDecide={vi.fn()}
        timedGrantOutsideWorkspace
      />,
    );
    expect(screen.getByRole('button', { name: /allow for 10 min/i })).toBeTruthy();
    // ...and the note is gone, because there is no longer a gap to explain.
    expect(document.getElementById('permission-timed-grant-withheld')).toBeNull();
  });

  test('the opt-in NEVER brings back "Allow always" out of workspace', () => {
    // The line that is not configurable. A persisted, global, restart-
    // surviving grant for something reaching outside the sandbox is a
    // different class of risk from ten in-memory minutes.
    render(
      <PermissionModal
        raw={_raw({
          request: {
            request_id: 'r5', tool_name: 'Bash',
            input: { command: 'docker run -v /Users/me/data:/data img' },
          },
          outside_sandbox: true,
        })}
        onDecide={vi.fn()}
        timedGrantOutsideWorkspace
      />,
    );
    expect(screen.queryByRole('button', { name: /allow always/i })).toBeNull();
  });

  test('the opt-in does not override a high-risk Action Guard category', () => {
    render(
      <PermissionModal
        raw={_raw({
          request: {
            request_id: 'r6', tool_name: 'Bash',
            input: { command: 'docker run img' },
          },
          outside_sandbox: true,
          action_guard: { category: 'sandbox_escape', reason: 'nope' },
        })}
        onDecide={vi.fn()}
        timedGrantOutsideWorkspace
      />,
    );
    expect(screen.queryByRole('button', { name: /allow for 10 min/i })).toBeNull();
  });

  test('the opt-in does not widen WHICH commands are eligible', () => {
    // Still docker/podman + the network tools, opted in or not.
    render(
      <PermissionModal
        raw={_raw({
          request: {
            request_id: 'r7', tool_name: 'Bash', input: { command: 'rm -rf /etc' },
          },
          outside_sandbox: true,
        })}
        onDecide={vi.fn()}
        timedGrantOutsideWorkspace
      />,
    );
    expect(screen.queryByRole('button', { name: /allow for 10 min/i })).toBeNull();
  });

  test('and SAYS why it is withheld, instead of leaving a gap', () => {
    // A ``docker run -v /host/path:/data`` trips the out-of-sandbox check,
    // so both durable scopes are withheld — correctly. But an operator who
    // asked for this button reads its silent absence as "the feature was
    // never built": "the allow for the next 10 minutes is not there!!!".
    render(
      <PermissionModal
        raw={_raw({
          request: {
            request_id: 'r3', tool_name: 'Bash',
            input: { command: 'docker run -v /Users/me/data:/data img' },
          },
          outside_sandbox: true,
          outside_path: '/Users/me/data',
        })}
        onDecide={vi.fn()}
      />,
    );
    const note = document.getElementById('permission-timed-grant-withheld');
    expect(note).toBeTruthy();
    expect(note.textContent).toMatch(/outside the task folder/i);
    expect(note.textContent).toMatch(/10 min/);
  });

  test('no note when the button is actually there', () => {
    // The note explains an ABSENCE. Printing it beside the button would be
    // its own confusion.
    render(<PermissionModal raw={bashRaw('docker compose up')} onDecide={vi.fn()} />);
    expect(screen.getByRole('button', { name: /allow for 10 min/i })).toBeTruthy();
    expect(document.getElementById('permission-timed-grant-withheld')).toBeNull();
  });

  test('no note for a command that was never eligible', () => {
    // "rm -rf build" has no business advertising a 10-minute window.
    render(<PermissionModal raw={bashRaw('rm -rf build')} onDecide={vi.fn()} />);
    expect(document.getElementById('permission-timed-grant-withheld')).toBeNull();
  });
});
