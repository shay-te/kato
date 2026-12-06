// What kato could not reach, on the screen until it answers again.
import { describe, expect, test, vi } from 'vitest';
import { useState } from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import ConnectionProblemsBanner, { connectionProblemTitle } from './ConnectionProblemsBanner.jsx';

const JIRA = { key: 'tracker', label: 'Jira', kind: 'tracker', error: 'HTTP 401 Unauthorized\nthe token was refused', failures: 3 };
const BITBUCKET = { key: 'git:bitbucket', label: 'Bitbucket', kind: 'git_host', error: 'timed out', failures: 1 };
const CLAUDE = { key: 'agent:claude', label: 'Claude Code', kind: 'settings', error: 'not on PATH', failures: 1 };

describe('ConnectionProblemsBanner', () => {
  test('nothing failing, nothing shown', () => {
    for (const problems of [[], undefined, null]) {
      const { container, unmount } = render(<ConnectionProblemsBanner problems={problems} onOpenSettings={vi.fn()} />);
      expect(container).toBeEmptyDOMElement();
      unmount();
    }
  });

  test('each service says what failed, in its own words, and opens its settings tab', () => {
    const onOpenSettings = vi.fn();
    render(<ConnectionProblemsBanner problems={[JIRA, BITBUCKET]} onOpenSettings={onOpenSettings} />);
    const banners = screen.getAllByRole('alert');
    expect(banners).toHaveLength(2);
    expect(banners[0]).toHaveTextContent("Kato can't reach Jira (3 tries in a row)");
    expect(banners[0].querySelector('pre').textContent).toBe('HTTP 401 Unauthorized\nthe token was refused');
    expect(banners[1]).toHaveTextContent("Kato can't reach Bitbucket");
    const buttons = screen.getAllByRole('button', { name: 'Check the settings' });
    fireEvent.click(buttons[0]);
    fireEvent.click(buttons[1]);
    expect(onOpenSettings.mock.calls).toEqual([['task-provider'], ['git-provider']]);
  });

  test('a kind with no settings tab still offers dismissal', () => {
    render(<ConnectionProblemsBanner problems={[{ ...JIRA, kind: 'other' }]} onOpenSettings={vi.fn()} />);
    expect(screen.queryByRole('button', { name: 'Check the settings' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Dismiss Jira connection warning' })).toBeInTheDocument();
    expect(connectionProblemTitle({})).toBe("Kato can't reach a service");
  });

  test('dismisses Claude independently across retries and shows a new outage after recovery', () => {
    const { rerender } = render(<ConnectionProblemsBanner problems={[CLAUDE, JIRA]} />);
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss Claude Code connection warning' }));
    expect(screen.queryByText(/can't reach Claude Code/)).not.toBeInTheDocument();
    expect(screen.getByText(/can't reach Jira/)).toBeInTheDocument();

    rerender(<ConnectionProblemsBanner problems={[{ ...CLAUDE, failures: 2, error: 'new error' }, JIRA]} />);
    expect(screen.queryByText(/can't reach Claude Code/)).not.toBeInTheDocument();

    rerender(<ConnectionProblemsBanner problems={[JIRA]} />);
    rerender(<ConnectionProblemsBanner problems={[CLAUDE, JIRA]} />);
    expect(screen.getByText("Kato can't reach Claude Code")).toBeInTheDocument();
  });

  test('a startup failure is the same banner: repositories and the agent open their settings', () => {
    const onOpenSettings = vi.fn();
    render(<ConnectionProblemsBanner
      problems={[
        { key: 'repositories', label: 'your repositories', kind: 'repositories', error: 'no such folder', failures: 1 },
        CLAUDE,
      ]}
      onOpenSettings={onOpenSettings}
    />);
    expect(screen.getAllByRole('alert')[0]).toHaveTextContent("Kato can't reach your repositories");
    for (const button of screen.getAllByRole('button', { name: 'Check the settings' })) { fireEvent.click(button); }
    expect(onOpenSettings.mock.calls).toEqual([['repositories'], ['']]);
  });

  test('refreshes Claude and clears its warning when the shared status recovers', async () => {
    const check = vi.fn()
      .mockResolvedValueOnce({ ok: true, body: { ok: false } })
      .mockResolvedValueOnce({ ok: true, body: { ok: true } });

    function BannerHarness() {
      const [problems, setProblems] = useState([CLAUDE, JIRA]);
      const refresh = async () => {
        const result = await check();
        if (result.body.ok) { setProblems([JIRA]); }
        return result;
      };
      return <ConnectionProblemsBanner problems={problems} onRefreshAgent={refresh} />;
    }

    render(<BannerHarness />);
    const button = screen.getByRole('button', { name: 'Refresh Claude Code connection' });
    await waitFor(() => {
      expect(check).toHaveBeenCalledTimes(1);
      expect(button).toBeEnabled();
    });
    fireEvent.click(button);
    await waitFor(() => expect(button).not.toBeInTheDocument());
    expect(check).toHaveBeenCalledTimes(2);
    expect(screen.getByText(/can't reach Jira/)).toBeInTheDocument();
  });
});
