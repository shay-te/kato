// Update source for ONE repository: "I need to verify a small client change,
// but it pulls the backend too, which I don't want — Docker is building from it".
import TooltipLayer from './TooltipLayer.jsx';
import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

vi.mock('../api.js', () => ({ updateTaskSource: vi.fn(), stopTaskSourceUpdate: vi.fn() }));

import { stopTaskSourceUpdate, updateTaskSource } from '../api.js';
import { gitActionStore } from '../stores/gitActionStore.js';
import { toastStore } from '../stores/toastStore.js';
import RepoUpdateSourceButton from './RepoUpdateSourceButton.jsx';

beforeEach(() => {
  updateTaskSource.mockReset();
  stopTaskSourceUpdate.mockReset();
  gitActionStore._reset();
});

describe('RepoUpdateSourceButton', () => {
  test('updates only its repository and reports it, without folding the repo', async () => {
    updateTaskSource.mockResolvedValue({ ok: true, body: {
      updated: true, pushed: { pushed_repositories: ['ob-love-admin-client'] },
      updated_repositories: ['ob-love-admin-client'],
    } });
    const pushed = vi.spyOn(toastStore, 'push');
    const toggled = vi.fn();
    render(
      <header onClick={toggled}>
        <RepoUpdateSourceButton taskId="UNA-1" repoId="ob-love-admin-client" heading="ob-love-admin-client" />
      </header>,
    );
    const button = screen.getByRole('button', { name: 'Update the ob-love-admin-client source only' });
    fireEvent.click(button);

    expect(updateTaskSource).toHaveBeenCalledWith('UNA-1', 'ob-love-admin-client');
    expect(toggled).not.toHaveBeenCalled();
    await waitFor(() => expect(pushed).toHaveBeenCalledWith(expect.objectContaining({
      title: 'Source updated',
      message: expect.stringContaining('source updated for 1 repo(s): ob-love-admin-client'),
      durationMs: 0,  // sticky, like the header's
    })));
  });

  test('renders the tooltip outside the sticky repository header and dismisses it on scroll', async () => {
    render(
      <div data-testid="files-scrollport">
        <header>
          <RepoUpdateSourceButton taskId="UNA-1" repoId="api" heading="api" />
        </header>
      </div>,
    );
    const button = screen.getByRole('button', { name: 'Update the api source only' });
    render(<TooltipLayer />);
    await userEvent.setup().hover(button);
    const tooltip = await screen.findByRole('tooltip');
    expect(tooltip).toHaveTextContent('Update source — only api');
    expect(tooltip.parentElement).toBe(document.body);

    fireEvent.scroll(screen.getByTestId('files-scrollport'));
    expect(screen.queryByRole('tooltip')).toBeNull();
  });

  test('shows the tooltip on keyboard focus and dismisses it on blur', async () => {
    render(<RepoUpdateSourceButton taskId="UNA-1" repoId="api" heading="api" />);
    const user = userEvent.setup();
    render(<TooltipLayer />);
    await user.tab();
    expect(await screen.findByRole('tooltip')).toHaveTextContent('Update source — only api');
    await user.tab();
    expect(screen.queryByRole('tooltip')).toBeNull();
  });

  test('stops the active update and waits for the server to report what finished', async () => {
    let finish;
    updateTaskSource.mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
    stopTaskSourceUpdate.mockResolvedValue({ ok: true, body: { stopping: true } });
    const pushed = vi.spyOn(toastStore, 'push');
    render(<RepoUpdateSourceButton taskId="UNA-1" repoId="api" heading="api" />);
    fireEvent.click(screen.getByRole('button', { name: 'Update the api source only' }));
    fireEvent.click(screen.getByRole('button', { name: 'Stop source update' }));
    expect(stopTaskSourceUpdate).toHaveBeenCalledWith('UNA-1');
    expect(await screen.findByRole('button', { name: 'Stopping source update…' })).toBeDisabled();
    finish({ ok: true, body: { cancelled: true, updated_repositories: ['api'] } });
    await screen.findByRole('button', { name: 'Update the api source only' });
    expect(pushed).toHaveBeenCalledWith(expect.objectContaining({
      title: 'Source update stopped',
      message: expect.stringContaining('api'),
    }));
  });
});
