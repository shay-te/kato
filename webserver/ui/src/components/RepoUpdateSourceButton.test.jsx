// Update source for ONE repository: "I need to verify a small client change,
// but it pulls the backend too, which I don't want — Docker is building from it".
import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

vi.mock('../api.js', () => ({ updateTaskSource: vi.fn() }));

import { updateTaskSource } from '../api.js';
import { gitActionKey, gitActionStore } from '../stores/gitActionStore.js';
import { toastStore } from '../stores/toastStore.js';
import RepoUpdateSourceButton from './RepoUpdateSourceButton.jsx';

beforeEach(() => {
  updateTaskSource.mockReset();
  gitActionStore.setBusy(gitActionKey('UNA-1', 'update-source'), false);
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
    await user.tab();
    expect(await screen.findByRole('tooltip')).toHaveTextContent('Update source — only api');
    await user.tab();
    expect(screen.queryByRole('tooltip')).toBeNull();
  });

  test('shows why another source update is unavailable while the shared slot is busy', async () => {
    gitActionStore.setBusy(gitActionKey('UNA-1', 'update-source'), true);
    render(<RepoUpdateSourceButton taskId="UNA-1" repoId="api" heading="api" />);
    const button = screen.getByRole('button', { name: 'Updating the api source…' });
    expect(button).toBeDisabled();
    await userEvent.setup().hover(button.parentElement);
    expect(await screen.findByRole('tooltip')).toHaveTextContent('Wait for the current source update to finish.');
    fireEvent.click(button);
    expect(updateTaskSource).not.toHaveBeenCalled();
  });
});
