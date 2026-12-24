// Tests for App.jsx — the composition root. App itself is mostly
// wiring; we mock every hook + child component so we can probe its
// own logic (activeTaskId state, handleForgetTask, modal toggle)
// without dragging in the full transitive tree.
//
// Component-level integration of children is covered by each
// child's own test file; this file pins App's own glue.

import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen, fireEvent, waitFor, within } from '@testing-library/react';

vi.mock('./api.js', () => ({
  forgetTaskWorkspace: vi.fn().mockResolvedValue({ ok: true }),
  // Asked when a tab's ✕ is pressed, before the delete dialog. Clean by
  // default: nothing unpushed, so the delete dialog opens straight away.
  fetchTaskUnpushedWork: vi.fn().mockResolvedValue({ repositories: [], unchecked: [] }),
  triggerScan: vi.fn().mockResolvedValue({ ok: true }),
  // Scan now waits for the scan to finish before it reloads; "no scan loop"
  // ends that wait at once (it was missing: an unhandled rejection).
  fetchScanStatus: vi.fn().mockResolvedValue({ available: false }),
  // usePlanWatch polls this on mount; stub it so the mock doesn't
  // reject (unhandled-rejection noise Vitest flags).
  fetchSessionPlan: vi.fn().mockResolvedValue(
    { exists: false, content: '', mtime: 0 },
  ),
  // App now mounts <SettingsDrawer>, whose default-tab panel
  // (RepositoriesSettingsPanel) calls fetchSettings on mount even
  // while the drawer is closed. Stub every read the drawer panels
  // fire so the mock doesn't reject (unhandled-rejection noise that
  // Vitest flags as a possible false-positive source).
  fetchSettings: vi.fn().mockResolvedValue({ ok: true, body: {} }),
  updateSettings: vi.fn().mockResolvedValue({ ok: true, body: {} }),
  // The first-run setup gate polls this on mount (useConfigStatus).
  // "configured" keeps the gate hidden in every existing App test.
  // Claude Code's sign-in, asked by the main screen's banner.
  fetchQuickStartChecks: vi.fn().mockResolvedValue({ agent: { installed: true, logged_in: true }, git: {} }),
  fetchConfigStatus: vi.fn().mockResolvedValue(
    { setup_mode: false, needs_config: false, missing: [] },
  ),
  recheckConnections: vi.fn(),
  fetchAllSettings: vi.fn().mockResolvedValue(
    { ok: true, body: { sections: [] } },
  ),
  updateAllSettings: vi.fn().mockResolvedValue({ ok: true, body: {} }),
  // The OpenRouter settings field's live model autocomplete (SchemaField).
  fetchOpenRouterModels: vi.fn().mockResolvedValue([]),
  fetchTaskProviders: vi.fn().mockResolvedValue({ ok: true, body: {} }),
  updateTaskProvider: vi.fn().mockResolvedValue({ ok: true, body: {} }),
  fetchGitProviders: vi.fn().mockResolvedValue({ ok: true, body: {} }),
  updateGitProvider: vi.fn().mockResolvedValue({ ok: true, body: {} }),
  // AgentVersionBanner re-attaches to any in-flight CLI upgrade on mount, so
  // the progress read fires even when nothing is upgrading.
  fetchAgentUpgradeStatus: vi.fn().mockResolvedValue(
    { state: 'idle', percent: 0, lines: [] },
  ),
  upgradeAgentCli: vi.fn().mockResolvedValue({ ok: true, body: {} }),
  // The "New task" pane's reads and its one write.
  fetchInventoryRepositories: vi.fn().mockResolvedValue(
    { ok: true, body: { repositories: [{ id: 'api' }] } },
  ),
  fetchModels: vi.fn().mockResolvedValue({ models: [{ id: 'opus', label: 'Opus', default: true }] }),
  fetchEffortLevels: vi.fn().mockResolvedValue({ levels: ['high'], default: 'high' }),
  createLocalTask: vi.fn().mockResolvedValue({ ok: true, status: 202, body: { task_id: 'LOCAL-1' } }),
}));

vi.mock('./hooks/useSessions.js', () => ({
  useSessions: vi.fn(() => ({ sessions: [], refresh: vi.fn() })),
}));
vi.mock('./hooks/useTaskAttention.js', () => ({
  useTaskAttention: vi.fn(() => ({
    taskIds: new Set(),
    mark: vi.fn(),
    clear: vi.fn(),
  })),
}));
vi.mock('./hooks/useSafetyState.js', () => ({
  useSafetyState: vi.fn(() => null),
}));
vi.mock('./hooks/useAgentVersion.js', () => ({
  useAgentVersion: vi.fn(() => null),
  refreshAgentVersion: vi.fn(),
}));
vi.mock('./hooks/useCatalogRefresh.js', async (importOriginal) => ({
  ...(await importOriginal()),
  refreshCatalogs: vi.fn(),
}));
vi.mock('./hooks/useStatusFeed.js', () => ({
  useStatusFeed: vi.fn(() => ({
    latest: null, history: [], stale: false, connected: false,
  })),
}));
vi.mock('./hooks/useNotifications.js', () => ({
  useNotifications: vi.fn(() => ({
    supported: false,
    enabled: false,
    permission: 'default',
    toggle: vi.fn(),
    notify: vi.fn(),
    kindPrefs: {},
    setKindEnabled: vi.fn(),
  })),
}));
vi.mock('./hooks/useNotificationRouting.js', () => ({
  useNotificationRouting: vi.fn(() => ({
    onStatusEntry: vi.fn(),
    onSessionEvent: vi.fn(),
  })),
}));
vi.mock('./hooks/useResizable.js', () => ({
  useResizable: vi.fn(() => ({
    width: 380,
    onPointerDown: vi.fn(),
  })),
}));
vi.mock('./hooks/useSessionStream.js', async (importOriginal) => ({
  // Partial mock: only the stream hook itself needs stubbing. The module
  // also exports SESSION_LIFECYCLE, which utils/agentStatus.js reads to
  // derive the status dot — the task palette pulls that in, so a blanket
  // stub left it undefined and the whole App suite failed to import.
  ...(await importOriginal()),
  clearTaskStreamCache: vi.fn(),
}));

// Stub child components so render is fast and predictable.
vi.mock('./components/SessionDetail.jsx', () => ({
  default: ({ session, onForgetTask, onOpenPlan, onToggleBrowser }) => (
    <div data-testid="session-detail">
      session={session ? session.task_id : 'none'}
      <button type="button" onClick={onToggleBrowser}>toggle-browser</button>
      {session && onOpenPlan && (
        <button type="button" onClick={() => onOpenPlan()}>view-plan</button>
      )}
      {session && onForgetTask && (
        <button type="button" onClick={() => onForgetTask(session.task_id)}>
          handed-over-delete-here
        </button>
      )}
    </div>
  ),
}));
vi.mock('./components/TabList.jsx', () => ({
  default: ({ sessions, activeTaskId, onSelect, onForget, onNewTask, onScanNow, handle, footer }) => (
    <div data-testid="tab-list">
      {handle}
      <span>active={activeTaskId || 'none'}</span>
      <button type="button" onClick={onNewTask}>new-task</button>
      <button type="button" onClick={onScanNow}>scan-now</button>
      {sessions.map((s) => (
        <button key={s.task_id} onClick={() => onSelect(s.task_id)}>
          {s.task_id}
        </button>
      ))}
      {sessions.map((s) => (
        <button
          key={`forget-${s.task_id}`}
          onClick={() => onForget(s.task_id)}
        >
          forget-{s.task_id}
        </button>
      ))}
      {footer}
    </div>
  ),
}));
vi.mock('./components/AdoptTaskModal.jsx', () => ({
  default: ({ isOpen, onClose }) => (
    isOpen ? (
      <div data-testid="adopt-task-modal">
        <button onClick={onClose}>close-modal</button>
      </div>
    ) : null
  ),
}));
// The app's chrome lives in the tasks rail (there is no app bar).
vi.mock('./components/MenuHandle.jsx', () => ({
  default: () => <div data-testid="app-handle" />,
}));
vi.mock('./components/MenuFooter.jsx', () => ({
  default: ({ onStatusClick, statusActive }) => (
    <div data-testid="app-footer">
      <button type="button" onClick={onStatusClick} aria-pressed={statusActive ? 'true' : 'false'}>
        status-line
      </button>
    </div>
  ),
}));
vi.mock('./components/Layout.jsx', () => ({
  default: ({ top, left, center, right, filesCollapsed, browser, browserOpen }) => (
    <div>
      <div data-testid="layout-top">{top}</div>
      <div data-testid="layout-left" data-collapsed={filesCollapsed}>{left}</div>
      <div data-testid="layout-center">{center}</div>
      <div data-testid="layout-right">{right}</div>
      <div data-testid="layout-browser" hidden={!browserOpen}>{browser}</div>
    </div>
  ),
}));
vi.mock('./components/RightPane.jsx', () => ({
  default: ({ activeTaskId, onOpenFile }) => (
    <div data-testid="right-pane">
      {activeTaskId ? (
        <>
          <button
            type="button"
            onClick={() => onOpenFile({
              absolutePath: `/ws/${activeTaskId}/repo/src/${activeTaskId}.js`,
              relativePath: `src/${activeTaskId}.js`,
              repoId: 'repo',
            })}
          >
            open-file-{activeTaskId}
          </button>
          {/* Second, distinct file for the same task — lets multi-tab
              tests open two files without needing a second task. */}
          <button
            type="button"
            onClick={() => onOpenFile({
              absolutePath: `/ws/${activeTaskId}/repo/src/other-${activeTaskId}.js`,
              relativePath: `src/other-${activeTaskId}.js`,
              repoId: 'repo',
            })}
          >
            open-other-file-{activeTaskId}
          </button>
          <button
            type="button"
            onClick={() => onOpenFile({
              absolutePath: `/ws/${activeTaskId}/repo/README.md`,
              relativePath: 'README.md',
              repoId: 'repo',
            })}
          >
            open-readme-{activeTaskId}
          </button>
        </>
      ) : null}
    </div>
  ),
}));
vi.mock('./components/EditorPane.jsx', () => ({
  default: ({ openFile, onViewStateChange }) => (
    <div data-testid="editor-pane">
      file={openFile?.relativePath || 'none'}
      position={openFile?.editorViewState?.line || 'none'}
      <button
        type="button"
        onClick={() => onViewStateChange({ editorViewState: { line: 44 } })}
      >
        save-editor-position
      </button>
    </div>
  ),
}));
vi.mock('./components/DiffPane.jsx', () => ({
  default: ({ openFile, onViewStateChange }) => (
    <div data-testid="diff-pane">
      diff={openFile?.relativePath || 'none'}
      scroll={openFile?.diffScrollTop || 'none'}
      <button
        type="button"
        onClick={() => onViewStateChange({ diffScrollTop: 777 })}
      >
        save-diff-scroll
      </button>
    </div>
  ),
}));
vi.mock('./components/reviewLoop/ReviewLoopPane.jsx', () => ({
  default: ({ session }) => <div data-testid="review-loop-pane">loop={session?.task_id}</div>,
}));
vi.mock('./components/OrchestratorActivityFeed.jsx', () => ({
  default: ({ onClose }) => (
    <div data-testid="orchestrator-feed">
      <button type="button" onClick={onClose}>hide-activity</button>
    </div>
  ),
}));
vi.mock('./components/SafetyBanner.jsx', () => ({
  default: () => null,
}));
vi.mock('./components/ToastContainer.jsx', () => ({
  default: () => null,
}));

import { useSessions } from './hooks/useSessions.js';
import { useResizable } from './hooks/useResizable.js';
import {
  createLocalTask, fetchConfigStatus, fetchSessionPlan, fetchTaskUnpushedWork, forgetTaskWorkspace, recheckConnections,
} from './api.js';
import { _resetNewTaskDraft } from './components/newTask/newTaskDraftStore.js';
import { _resetLastActiveTask } from './utils/lastActiveTask.js';
import { _resetRememberedFileTabs, rememberedFileTabTaskIds } from './utils/rememberedFileTabs.js';
import { forgottenTasks } from './stores/forgottenTaskStore.js';
import App from './App.jsx';


beforeEach(() => {
  forgetTaskWorkspace.mockClear();
  fetchTaskUnpushedWork.mockReset();
  fetchTaskUnpushedWork.mockResolvedValue({ repositories: [], unchecked: [] });
  useResizable.mockClear();
  useSessions.mockReturnValue({
    sessions: [],
    refresh: vi.fn(),
  });
  // App now restores the last-viewed task from localStorage, which
  // otherwise leaks between cases: one test selecting a tab would make
  // an unrelated later test start on that tab instead of on nothing.
  // BOTH halves are needed — the preference store caches at module level,
  // so clearing storage alone leaves the old value being served.
  try { localStorage.clear(); } catch (_) { /* jsdom */ }
  _resetLastActiveTask();
  _resetRememberedFileTabs();
  _resetNewTaskDraft();
});


describe('App — render shell', () => {

  test('rechecks Claude and rereads connection health after a quota warning', async () => {
    fetchConfigStatus.mockResolvedValueOnce({
      setup_mode: false,
      connection_problems: [{
        key: 'agent:claude', kind: 'settings', label: 'Claude Code', error: 'Weekly limit reached',
      }],
    });
    recheckConnections.mockResolvedValueOnce({ ok: true, body: { ok: true } });
    render(<App />);
    await waitFor(() => expect(recheckConnections).toHaveBeenCalledWith({ agentOnly: true }));
    await waitFor(() => expect(screen.queryByText('Weekly limit reached')).not.toBeInTheDocument());
  });

  test('Scan now is the one refresh: it scans, and re-checks the agent CLI and the model lists', async () => {
    const { triggerScan } = await import('./api.js');
    const { refreshAgentVersion } = await import('./hooks/useAgentVersion.js');
    const { refreshCatalogs } = await import('./hooks/useCatalogRefresh.js');
    triggerScan.mockClear();
    refreshAgentVersion.mockClear();
    refreshCatalogs.mockClear();
    render(<App />);
    fireEvent.click(screen.getByText('scan-now'));
    await waitFor(() => expect(triggerScan).toHaveBeenCalledTimes(1));
    expect(refreshAgentVersion).toHaveBeenCalledTimes(1);
    expect(refreshCatalogs).toHaveBeenCalledTimes(1);
    const { fetchScanStatus } = await import('./api.js');
    await waitFor(() => expect(fetchScanStatus).toHaveBeenCalled());
  });

  test('mounts without crashing', () => {
    render(<App />);
    expect(screen.getByTestId('app-handle')).toBeInTheDocument();
    expect(screen.getByTestId('app-footer')).toBeInTheDocument();
    expect(screen.getByTestId('tab-list')).toBeInTheDocument();
    expect(screen.getByTestId('session-detail')).toBeInTheDocument();
  });

  test('no active task initially', () => {
    render(<App />);
    expect(screen.getByText('active=none')).toBeInTheDocument();
  });

  test('SessionDetail receives null session when no active task', () => {
    render(<App />);
    expect(screen.getByTestId('session-detail').textContent)
      .toContain('session=none');
  });

  test('chat pane max is capped so the centre pane keeps its minimum width', () => {
    // Viewport-aware: the chat can't be dragged so wide that the centre
    // file/diff pane drops below CENTER_PANE_MIN_WIDTH (360) — the left tree
    // collapses instead. At a 1200px viewport the chat tops out at 1200−360.
    const original = window.innerWidth;
    Object.defineProperty(window, 'innerWidth', {
      value: 1200, configurable: true, writable: true,
    });
    try {
      render(<App />);
      expect(useResizable).toHaveBeenCalledWith(
        expect.objectContaining({
          storageKey: 'kato.rightPaneWidth',
          maxWidth: 840,
        }),
      );
    } finally {
      Object.defineProperty(window, 'innerWidth', {
        value: original, configurable: true, writable: true,
      });
    }
  });

  test('the files tree can be dragged down to 140px', () => {
    // It stopped at 220px ("allow me to shrink the width of the file trees even more").
    render(<App />);
    expect(useResizable).toHaveBeenCalledWith(
      expect.objectContaining({ storageKey: 'kato.leftPaneWidth', minWidth: 140 }),
    );
  });

  test('passes the Files snap state to Layout and leaves chat resizing independent', () => {
    useResizable.mockImplementation(({ storageKey }) => ({
      width: 380, onPointerDown: vi.fn(), collapsed: storageKey === 'kato.leftPaneWidth',
    }));
    try {
      render(<App />);
      const [filesResize] = useResizable.mock.calls.find(([options]) => options.storageKey === 'kato.leftPaneWidth');
      const [chatResize] = useResizable.mock.calls.find(([options]) => options.storageKey === 'kato.rightPaneWidth');
      expect(filesResize.snapDistance).toBeGreaterThan(0);
      expect(chatResize.snapDistance).toBeUndefined();
      expect(screen.getByTestId('layout-left')).toHaveAttribute('data-collapsed', 'true');
    } finally {
      useResizable.mockImplementation(() => ({ width: 380, onPointerDown: vi.fn() }));
    }
  });
});


describe('App — tab selection', () => {

  test('clicking a tab updates activeTaskId state', () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }, { task_id: 'T2' }],
      refresh: vi.fn(),
    });
    render(<App />);
    expect(screen.getByText('active=none')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    expect(screen.getByText('active=T1')).toBeInTheDocument();
  });

  test('selecting a task feeds its session record into SessionDetail', () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }, { task_id: 'T2' }],
      refresh: vi.fn(),
    });
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T2' }));
    expect(screen.getByTestId('session-detail').textContent)
      .toContain('session=T2');
  });

  test('opening a file restores the editor, and removing the task releases its preview', () => {
    const sessions = [{ task_id: 'T1' }, { task_id: 'T2' }];
    useSessions.mockReturnValue({ sessions, refresh: vi.fn(), loaded: true });
    const { rerender } = render(<App />);
    fireEvent.click(screen.getByText('T1'));
    const pane = screen.getByTestId('layout-browser');
    const toggle = screen.getByText('toggle-browser');
    fireEvent.click(toggle);
    const address = screen.getByLabelText('Browser address');
    expect(address).toBeVisible();
    fireEvent.click(screen.getByText('open-file-T1'));
    expect(pane).not.toBeVisible();
    fireEvent.click(toggle);
    expect(address).toBeVisible();
    fireEvent.click(screen.getByText('T2'));
    expect(pane).not.toBeVisible();
    useSessions.mockReturnValue({ sessions: sessions.slice(1), refresh: vi.fn(), loaded: true });
    rerender(<App />);
    expect(address).not.toBeInTheDocument();
  });

  test('switching tasks restores each task last opened file view', () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }, { task_id: 'T2' }],
      refresh: vi.fn(),
    });
    render(<App />);

    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    expect(screen.getByTestId('editor-pane').textContent)
      .toContain('file=src/T1.js');

    fireEvent.click(screen.getByRole('button', { name: 'T2' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T2' }));
    expect(screen.getByTestId('editor-pane').textContent)
      .toContain('file=src/T2.js');

    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    expect(screen.getByTestId('editor-pane').textContent)
      .toContain('file=src/T1.js');
  });

  test('switching tasks restores the saved editor view state', () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }, { task_id: 'T2' }],
      refresh: vi.fn(),
    });
    render(<App />);

    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'save-editor-position' }));
    fireEvent.click(screen.getByRole('button', { name: 'T2' }));
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));

    expect(screen.getByTestId('editor-pane').textContent)
      .toContain('position=44');
  });
});


describe('App — file tab strip (VS Code-style multi-file tabs)', () => {
  test('opening a second file APPENDS a new tab — does not replace the first', () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }],
      refresh: vi.fn(),
    });
    render(<App />);

    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-other-file-T1' }));

    // Both tabs exist in the strip...
    expect(screen.getByLabelText('repo/src/T1.js')).toBeTruthy();
    expect(screen.getByLabelText('repo/src/other-T1.js')).toBeTruthy();
    // ...and the most-recently-opened one is the active editor content.
    expect(screen.getByTestId('editor-pane').textContent)
      .toContain('file=src/other-T1.js');
  });

  test('clicking an inactive tab switches the centre pane to that file', () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }],
      refresh: vi.fn(),
    });
    render(<App />);

    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-other-file-T1' }));
    expect(screen.getByTestId('editor-pane').textContent)
      .toContain('file=src/other-T1.js');

    fireEvent.click(screen.getByLabelText('repo/src/T1.js'));
    expect(screen.getByTestId('editor-pane').textContent)
      .toContain('file=src/T1.js');
  });

  test('re-opening an already-open file focuses its tab instead of duplicating it', () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }],
      refresh: vi.fn(),
    });
    render(<App />);

    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-other-file-T1' }));
    // Re-open the FIRST file — must focus it, not add a third tab.
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));

    expect(screen.getAllByLabelText('repo/src/T1.js')).toHaveLength(1);
    expect(screen.getByTestId('editor-pane').textContent)
      .toContain('file=src/T1.js');
  });

  test('closing the active tab falls back to its left neighbor', () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }],
      refresh: vi.fn(),
    });
    render(<App />);

    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-other-file-T1' }));
    // "other-T1.js" is active; close it.
    fireEvent.click(screen.getByRole('button', { name: /Close other-T1\.js/i }));

    expect(screen.queryByLabelText('repo/src/other-T1.js')).toBeNull();
    expect(screen.getByLabelText('repo/src/T1.js')).toBeTruthy();
    expect(screen.getByTestId('editor-pane').textContent)
      .toContain('file=src/T1.js');
  });

  test('closing every tab returns the centre pane to the empty state', () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }],
      refresh: vi.fn(),
    });
    render(<App />);

    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByRole('button', { name: /Close T1\.js/i }));

    expect(screen.queryByLabelText('repo/src/T1.js')).toBeNull();
    expect(screen.getByTestId('editor-pane').textContent).toContain('file=none');
  });

  test('switching tasks restores the FULL set of open tabs, not just one', () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }, { task_id: 'T2' }],
      refresh: vi.fn(),
    });
    render(<App />);

    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-other-file-T1' }));

    fireEvent.click(screen.getByRole('button', { name: 'T2' }));
    expect(screen.queryByLabelText('repo/src/T1.js')).toBeNull();
    expect(screen.queryByLabelText('repo/src/other-T1.js')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    expect(screen.getByLabelText('repo/src/T1.js')).toBeTruthy();
    expect(screen.getByLabelText('repo/src/other-T1.js')).toBeTruthy();
    // The tab that was active when we left ("other-T1.js") is still active.
    expect(screen.getByTestId('editor-pane').textContent)
      .toContain('file=src/other-T1.js');
  });

  test('each open tab keeps its OWN remembered scroll/cursor position', () => {
    // Regression: a naive per-task (not per-tab) remembered-view-state
    // map would let tab B's scroll position bleed into tab A's, or
    // overwrite it, the moment you switch between them.
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }],
      refresh: vi.fn(),
    });
    render(<App />);

    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'save-editor-position' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-other-file-T1' }));
    // The second file has no saved position of its own yet.
    expect(screen.getByTestId('editor-pane').textContent).toContain('position=none');

    // Switch back to the first tab — its position must still be there.
    fireEvent.click(screen.getByLabelText('repo/src/T1.js'));
    expect(screen.getByTestId('editor-pane').textContent).toContain('position=44');
  });
});


// The centre strip's tabs, as the operator reads them (a loop tab has no
// title, only its label), and what the review loop pane shows.
const tabName = (tab) => tab.dataset.tooltip || tab.getAttribute('aria-label') || '';
const stripTitles = () => [...document.querySelectorAll('.file-tab')].map(tabName);
const activeTabTitles = () => [...document.querySelectorAll('.file-tab.active')].map(tabName);
const loopShown = () => screen.queryByTestId('review-loop-pane')?.textContent || '';
// Review loop tabs open, the way a reload restores them from the browser.
function withLoopTabsOpen(tabs, active = tabs[0]) {
  localStorage.setItem('kato.reviewLoopTabs.v1', JSON.stringify({ tabs, active }));
}
const storedLoopTabs = () => JSON.parse(localStorage.getItem('kato.reviewLoopTabs.v1') || '{}').tabs;


describe('App — a markdown tab keeps its preview / source pick', () => {
  test('switching to another tab and back keeps the pick', () => {
    // The toggle set the state but not the ref the next tab switch reads, so
    // switching away and back undid the operator's pick.
    useSessions.mockReturnValue({ sessions: [{ task_id: 'T1' }], refresh: vi.fn() });
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-readme-T1' }));
    const toggle = () => document.querySelector('.file-tab-view-toggle').getAttribute('aria-label');
    const before = toggle();
    fireEvent.click(document.querySelector('.file-tab-view-toggle'));
    const picked = toggle();
    expect(picked).not.toBe(before);
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByLabelText('repo/README.md'));
    expect(toggle()).toBe(picked);
  });
});


describe('App — the open files come back after a reload', () => {
  // "I open a file, reload the page, the file is not opened; I need to look
  // for it again." A reload = the page's memory gone, the browser's storage kept.
  function reloadApp(unmount) {
    unmount();
    _resetRememberedFileTabs();
    _resetLastActiveTask();
    return render(<App />);
  }

  test('the restored task remembers the right pane until it is hidden or the task is removed', () => {
    const sessions = [{ task_id: 'T1' }, { task_id: 'T2' }];
    useSessions.mockReturnValue({ sessions, refresh: vi.fn(), loaded: true });
    const first = render(<App />);
    fireEvent.click(screen.getByText('T1'));
    fireEvent.click(screen.getByText('toggle-browser'));
    const second = reloadApp(first.unmount);
    expect(screen.getByTestId('layout-browser')).toBeVisible();
    fireEvent.click(screen.getByText('T2'));
    expect(screen.getByTestId('layout-browser')).not.toBeVisible();
    fireEvent.click(screen.getByText('T1'));
    fireEvent.click(screen.getByLabelText('Close browser pane'));
    const third = reloadApp(second.unmount);
    expect(screen.getByTestId('layout-browser')).not.toBeVisible();
    fireEvent.click(screen.getByText('toggle-browser'));
    useSessions.mockReturnValue({ sessions: sessions.slice(1), refresh: vi.fn(), loaded: true });
    const fourth = reloadApp(third.unmount);
    useSessions.mockReturnValue({ sessions, refresh: vi.fn(), loaded: true });
    reloadApp(fourth.unmount);
    fireEvent.click(screen.getByText('T1'));
    expect(screen.getByTestId('layout-browser')).not.toBeVisible();
  });

  test('the files the task had open, and the one on show, reopen', () => {
    useSessions.mockReturnValue({ sessions: [{ task_id: 'T1' }], refresh: vi.fn() });
    const { unmount } = render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-readme-T1' }));
    expect(stripTitles()).toEqual(['repo/src/T1.js', 'repo/README.md']);

    reloadApp(unmount);

    expect(stripTitles()).toEqual(['repo/src/T1.js', 'repo/README.md']);
    expect(activeTabTitles()).toEqual(['repo/README.md']);
  });

  test('a task deleted in the meantime (gone from kato\'s list) leaves nothing remembered', () => {
    useSessions.mockReturnValue({ sessions: [{ task_id: 'T1' }, { task_id: 'T2' }], refresh: vi.fn(), loaded: true });
    const { unmount } = render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T2' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T2' }));
    expect(rememberedFileTabTaskIds()).toContain('T2');
    useSessions.mockReturnValue({ sessions: [{ task_id: 'T1' }], refresh: vi.fn(), loaded: true });
    reloadApp(unmount);
    expect(rememberedFileTabTaskIds()).not.toContain('T2');
  });
});


describe('App — file, loop and draft tabs are one row of tabs', () => {
  // A review loop's tab open and on show.
  const withLoopTabOpen = (taskId) => withLoopTabsOpen([taskId]);
  const close = (name) => fireEvent.click(screen.getByRole('button', { name: new RegExp(`Close ${name}`) }));

  beforeEach(() => {
    useSessions.mockReturnValue({ sessions: [{ task_id: 'T1' }], refresh: vi.fn() });
  });

  function renderOnTask() {
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
  }

  test('a file opened while the loop tab shows opens right AFTER it, as a browser tab does', () => {
    // THE REPORT: "how come file tab open before the loop review (left to
    // it) and not right to it".
    withLoopTabOpen('T1');
    renderOnTask();
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    expect(stripTitles()).toEqual(['Review loop — T1', 'repo/src/T1.js']);
    // A file opened from that file goes right after it, still after the loop.
    fireEvent.click(screen.getByRole('button', { name: 'open-other-file-T1' }));
    expect(stripTitles()).toEqual(['Review loop — T1', 'repo/src/T1.js', 'repo/src/other-T1.js']);
  });

  test('with a file before the loop, a file opened from the loop still opens after it', () => {
    withLoopTabOpen('T1');
    renderOnTask();
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    // Pinned, T1.js moves to the front, before the loop.
    fireEvent.contextMenu(screen.getByLabelText('repo/src/T1.js'));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Pin tab' }));
    expect(stripTitles()).toEqual(['repo/src/T1.js', 'Review loop — T1']);
    fireEvent.click(screen.getByLabelText('Review loop — T1'));
    fireEvent.click(screen.getByRole('button', { name: 'open-other-file-T1' }));
    expect(stripTitles()).toEqual(['repo/src/T1.js', 'Review loop — T1', 'repo/src/other-T1.js']);
    // Closed, its left neighbour — the loop — shows.
    close('other-T1\\.js');
    expect(loopShown()).toBe('loop=T1');
  });

  test('a file opened while the loop tab shows goes back to the loop when closed', () => {
    // THE REPORT: "i keep the review loop tab open. i open a new file. close
    // the file tab. the review loop tab is not selected".
    withLoopTabOpen('T1');
    renderOnTask();
    expect(loopShown()).toBe('loop=T1');
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    expect(loopShown()).toBe('');
    close('T1\\.js');
    expect(activeTabTitles()).toEqual(['Review loop — T1']);
    expect(loopShown()).toBe('loop=T1');
  });

  test('with other files open, it still goes back to the loop it came from', () => {
    withLoopTabOpen('T1');
    renderOnTask();
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByLabelText('Review loop — T1'));
    fireEvent.click(screen.getByRole('button', { name: 'open-other-file-T1' }));
    close('other-T1\\.js');
    expect(activeTabTitles()).toEqual(['Review loop — T1']);
    expect(loopShown()).toBe('loop=T1');
    // The other file is still there, behind the loop.
    fireEvent.click(screen.getByLabelText('repo/src/T1.js'));
    expect(screen.getByTestId('editor-pane').textContent).toContain('file=src/T1.js');
  });

  test('a file reached from another file closes to a file, as it always has', () => {
    withLoopTabOpen('T1');
    renderOnTask();
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-other-file-T1' }));
    close('other-T1\\.js');
    expect(activeTabTitles()).toEqual(['repo/src/T1.js']);
    expect(loopShown()).toBe('');
  });

  test('the last file closed shows the strip\'s next tab, the loop — not an empty view', () => {
    withLoopTabOpen('T1');
    renderOnTask();
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-other-file-T1' }));
    fireEvent.click(screen.getByLabelText('repo/src/T1.js'));   // reached from a file
    close('other-T1\\.js');                                   // not the one on show
    expect(loopShown()).toBe('');
    close('T1\\.js');
    expect(activeTabTitles()).toEqual(['Review loop — T1']);
    expect(loopShown()).toBe('loop=T1');
  });

  test('"Close all" in a file tab\'s menu lands on the loop too', () => {
    withLoopTabOpen('T1');
    renderOnTask();
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-other-file-T1' }));
    fireEvent.contextMenu(screen.getByLabelText('repo/src/T1.js'));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Close all' }));
    expect(loopShown()).toBe('loop=T1');
  });

  test('closing a file that is not on show leaves the loop on show', () => {
    withLoopTabOpen('T1');
    renderOnTask();
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByLabelText('Review loop — T1'));
    close('T1\\.js');
    expect(loopShown()).toBe('loop=T1');
  });

  test('a file opened from the new-task draft goes back to the draft', () => {
    renderOnTask();
    fireEvent.click(screen.getByText('new-task'));
    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Half written' } });
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    expect(document.querySelector('#new-task-pane')).toBeNull();
    close('T1\\.js');
    expect(document.querySelector('#new-task-pane')).not.toBeNull();
    expect(screen.getByLabelText('Title')).toHaveValue('Half written');
  });
});

describe('App — the agent\'s plan is a tab like the rest', () => {
  // 2026-11-22: "show plan as normal tab" — it covered the whole centre
  // column, strip and all. Everything the centre shows is a tab.
  beforeEach(() => {
    useSessions.mockReturnValue({ sessions: [{ task_id: 'T1' }, { task_id: 'T2' }], refresh: vi.fn() });
    fetchSessionPlan.mockResolvedValue({ exists: true, content: '# The plan', mtime: 5 });
  });
  afterEach(() => {
    fetchSessionPlan.mockResolvedValue({ exists: false, content: '', mtime: 0 });
  });
  const planShown = () => screen.queryByRole('region', { name: 'Plan of T1' });

  test('"View plan" opens it as "T1 Plan" in the strip, after the file on show', async () => {
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'view-plan' }));
    expect(stripTitles()).toEqual(['repo/src/T1.js', 'T1 Plan']);
    expect(activeTabTitles()).toEqual(['T1 Plan']);
    await waitFor(() => expect(planShown()).toHaveTextContent('The plan'));
    // Asked again: the same tab, never a second.
    fireEvent.click(screen.getByLabelText('repo/src/T1.js'));
    fireEvent.click(screen.getByRole('button', { name: 'view-plan' }));
    expect(stripTitles()).toEqual(['repo/src/T1.js', 'T1 Plan']);
    expect(activeTabTitles()).toEqual(['T1 Plan']);
  });

  test('closed with the tab\'s ✕ like a file: the file beside it shows again', async () => {
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'view-plan' }));
    await waitFor(() => expect(planShown()).not.toBeNull());
    const planTabEl = [...document.querySelectorAll('.file-tab')].find((tab) => tabName(tab) === 'T1 Plan');
    fireEvent.click(within(planTabEl).getByRole('button', { name: /close/i }));
    expect(stripTitles()).toEqual(['repo/src/T1.js']);
    expect(planShown()).toBeNull();
    expect(screen.getByTestId('editor-pane').textContent).toContain('file=src/T1.js');
  });

  test('it is the task\'s tab: another task does not show it, coming back does', async () => {
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'view-plan' }));
    fireEvent.click(screen.getByRole('button', { name: 'T2' }));
    expect(stripTitles()).not.toContain('T1 Plan');
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    expect(stripTitles()).toEqual(['T1 Plan']);
  });
});


describe('App — the orchestrator activity is a tab like the rest', () => {
  // 2026-11-16: "it should be a normal tab, like friend of all the rest" — it
  // replaced the whole centre column, strip and all.
  const feedShown = () => !!screen.queryByTestId('orchestrator-feed');
  const openActivity = () => fireEvent.click(screen.getByRole('button', { name: 'status-line' }));

  beforeEach(() => {
    useSessions.mockReturnValue({ sessions: [{ task_id: 'T1' }, { task_id: 'T2' }], refresh: vi.fn() });
  });

  test('the status line opens it as a tab in the strip, beside the others', () => {
    withLoopTabsOpen(['T1']);
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    // Opened while the loop shows, so it sits right after the loop.
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    openActivity();
    expect(stripTitles()).toEqual([
      'Review loop — T1', 'repo/src/T1.js',
      'Orchestrator activity — what kato is doing: scans, task moves, warnings',
    ]);
    expect(activeTabTitles()).toEqual(['Orchestrator activity — what kato is doing: scans, task moves, warnings']);
    expect(feedShown()).toBe(true);
    expect(screen.getByRole('button', { name: 'status-line' })).toHaveAttribute('aria-pressed', 'true');
  });

  test('picking another tab leaves it in the strip; picking it again shows it', () => {
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    openActivity();
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    expect(feedShown()).toBe(false);
    expect(screen.getByTestId('editor-pane').textContent).toContain('file=src/T1.js');
    fireEvent.click(document.querySelector('[data-activity-tab]'));
    expect(feedShown()).toBe(true);
  });

  test('it stays open across a task switch, like a loop tab', () => {
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    openActivity();
    fireEvent.click(screen.getByRole('button', { name: 'T2' }));
    expect(feedShown()).toBe(true);
    expect(document.querySelector('[data-activity-tab]')).not.toBeNull();
  });

  test('its ✕ closes it and the tab beside it shows; the feed\'s hide keeps the tab', () => {
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    openActivity();
    fireEvent.click(screen.getByRole('button', { name: 'hide-activity' }));
    expect(feedShown()).toBe(false);
    expect(document.querySelector('[data-activity-tab]')).not.toBeNull();
    fireEvent.click(document.querySelector('[data-activity-tab]'));
    fireEvent.click(screen.getByRole('button', { name: 'Close the orchestrator activity tab' }));
    expect(document.querySelector('[data-activity-tab]')).toBeNull();
    expect(feedShown()).toBe(false);
    expect(activeTabTitles()).toEqual(['repo/src/T1.js']);
  });
});


describe('App — a task that is gone keeps no tab open', () => {
  // THE REPORT (2026-11-16): "I handed over/deleted a task, but the UI still
  // shows its review loop tab." The loop tabs are App-level, not one of the
  // task's own tabs, so the delete never closed them.
  function listed(ids, extra = {}) {
    useSessions.mockReturnValue({ sessions: ids.map((task_id) => ({ task_id })), refresh: vi.fn(), ...extra });
  }
  async function deleteTask(taskId) {
    fireEvent.click(screen.getByRole('button', { name: `forget-${taskId}` }));
    await waitFor(() => expect(document.getElementById('forget-task-confirm')).toBeInTheDocument());
    fireEvent.click(document.getElementById('forget-task-confirm'));
    await waitFor(() => expect(forgetTaskWorkspace).toHaveBeenCalledWith(taskId, { markDone: false }));
  }

  test('deleting a task closes its review loop tab, and the one on show moves to its neighbour', async () => {
    listed(['T1', 'T2']);
    withLoopTabsOpen(['T1', 'T2'], 'T1');
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T2' }));
    expect(stripTitles()).toEqual(['Review loop — T1', 'Review loop — T2']);
    await deleteTask('T1');
    await waitFor(() => expect(stripTitles()).toEqual(['Review loop — T2']));
    expect(loopShown()).toBe('loop=T2');
    expect(storedLoopTabs()).toEqual(['T2']);   // a reload does not bring it back
  });

  test('handed over with "also delete it from my tasks": its files, plan and loop tabs all close', async () => {
    listed(['T1', 'T2']);
    withLoopTabsOpen(['T1']);
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    expect(stripTitles()).toEqual(['Review loop — T1', 'repo/src/T1.js']);
    fireEvent.click(screen.getByRole('button', { name: 'handed-over-delete-here' }));
    await waitFor(() => expect(stripTitles()).toEqual([]));
    expect(storedLoopTabs()).toEqual([]);
  });

  test('the sub-tasks its plan took with it lose their tabs too — not one that stayed', async () => {
    listed(['T1', 'T2', 'T3']);
    withLoopTabsOpen(['T2', 'T3']);
    forgetTaskWorkspace.mockResolvedValueOnce({
      ok: true,
      body: { sub_tasks: [{ task_id: 'T2', forgotten: true }, { task_id: 'T3', forgotten: false, error: 'locked' }] },
    });
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    await deleteTask('T1');
    await waitFor(() => expect(stripTitles()).toEqual(['Review loop — T3']));
  });

  test('a delete that failed keeps the task\'s tabs', async () => {
    listed(['T1']);
    withLoopTabsOpen(['T1']);
    forgetTaskWorkspace.mockResolvedValueOnce({ ok: false, error: 'workspace locked' });
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    await deleteTask('T1');
    expect(stripTitles()).toEqual(['Review loop — T1']);
  });

  test('a sub-task deleted from the plan board (announced) loses its tabs', () => {
    listed(['T1', 'T2']);
    withLoopTabsOpen(['T1', 'T2']);
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    act(() => { forgottenTasks.announce(['T2']); });
    expect(stripTitles()).toEqual(['Review loop — T1']);
  });

  test('a loop tab of a task kato no longer lists closes once the list is in (deleted before this, or elsewhere)', () => {
    listed(['T1'], { loaded: true });
    withLoopTabsOpen(['GONE-1', 'T1'], 'GONE-1');
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    expect(stripTitles()).toEqual(['Review loop — T1']);
    expect(storedLoopTabs()).toEqual(['T1']);
  });

  test('deleted in another window: the task on screen loses its file tabs when the list stops naming it', () => {
    listed(['T1', 'T2'], { loaded: true });
    const { rerender } = render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'open-file-T1' }));
    expect(stripTitles()).toEqual(['repo/src/T1.js']);
    listed(['T2'], { loaded: true });
    rerender(<App />);
    expect(stripTitles()).toEqual([]);
  });

  test('nothing closes before the list is in, or on an empty list (it proves nothing)', () => {
    withLoopTabsOpen(['T1']);
    listed([], { loaded: true });
    const { rerender } = render(<App />);
    expect(storedLoopTabs()).toEqual(['T1']);
    listed(['T2'], { loaded: false });
    rerender(<App />);
    expect(storedLoopTabs()).toEqual(['T1']);
  });
});


describe('App — forget task (hard-confirm modal gate)', () => {

  // The tab "X" no longer deletes immediately — it opens
  // ForgetTaskModal and the operator must approve.
  const confirmBtn = () => document.getElementById('forget-task-confirm');
  const cancelBtn = () => document.getElementById('forget-task-cancel');
  // The ✕ first asks what the workspace would lose; with nothing unpushed
  // the delete dialog follows as soon as that answer is in.
  const openForget = async (taskId) => {
    fireEvent.click(screen.getByRole('button', { name: `forget-${taskId}` }));
    await waitFor(() => { expect(confirmBtn()).toBeInTheDocument(); });
  };

  test('clicking "forget" opens the modal but does NOT delete yet', async () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }],
      refresh: vi.fn(),
    });

    render(<App />);
    await openForget('T1');

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(confirmBtn()).toBeInTheDocument();
    expect(forgetTaskWorkspace).not.toHaveBeenCalled();
  });

  test('Cancel aborts — nothing is deleted and the modal closes', async () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }],
      refresh: vi.fn(),
    });

    render(<App />);
    await openForget('T1');
    fireEvent.click(cancelBtn());

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(forgetTaskWorkspace).not.toHaveBeenCalled();
  });

  test('approving the modal calls forgetTaskWorkspace + refreshes', async () => {
    const refresh = vi.fn();
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }],
      refresh,
    });

    render(<App />);
    await openForget('T1');
    fireEvent.click(confirmBtn());

    await waitFor(() => {
      expect(forgetTaskWorkspace).toHaveBeenCalledWith('T1', { markDone: false });
    });
    await waitFor(() => { expect(refresh).toHaveBeenCalled(); });
  });

  // The dialog's "this task is done" checkbox must reach the API call —
  // it is the only path that closes the ticket on the tracker.
  test('checking "task is done" forwards markDone to the API', async () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }],
      refresh: vi.fn(),
    });

    render(<App />);
    await openForget('T1');
    fireEvent.click(document.getElementById('forget-task-done'));
    fireEvent.click(confirmBtn());

    await waitFor(() => {
      expect(forgetTaskWorkspace).toHaveBeenCalledWith('T1', { markDone: true });
    });
  });

  test('approving forget of the ACTIVE task clears activeTaskId', async () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }],
      refresh: vi.fn(),
    });

    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    expect(screen.getByText('active=T1')).toBeInTheDocument();
    await openForget('T1');
    fireEvent.click(confirmBtn());
    await waitFor(() => {
      expect(screen.getByText('active=none')).toBeInTheDocument();
    });
  });

  // Hand over's "also delete it from my tasks" is the tab's own delete: the
  // picker's checkbox was the confirmation, so no second dialog, and the
  // ticket is NOT moved to done — it is the teammate's now.
  test('a hand-over that deletes the task here runs the tab\'s own delete, without its dialog', async () => {
    const refresh = vi.fn();
    useSessions.mockReturnValue({ sessions: [{ task_id: 'T1' }], refresh });
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    fireEvent.click(screen.getByRole('button', { name: 'handed-over-delete-here' }));
    await waitFor(() => {
      expect(forgetTaskWorkspace).toHaveBeenCalledWith('T1', { markDone: false });
    });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await waitFor(() => { expect(screen.getByText('active=none')).toBeInTheDocument(); });
    expect(refresh).toHaveBeenCalled();
  });

  test('approving forget of a NON-active task leaves activeTaskId intact', async () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }, { task_id: 'T2' }],
      refresh: vi.fn(),
    });

    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    expect(screen.getByText('active=T1')).toBeInTheDocument();
    await openForget('T2');
    fireEvent.click(confirmBtn());
    await waitFor(() => {
      expect(forgetTaskWorkspace).toHaveBeenCalledWith('T2', { markDone: false });
    });
    expect(screen.getByText('active=T1')).toBeInTheDocument();
  });
});


describe('App — warns about unpushed work BEFORE the delete dialog', () => {
  const UNPUSHED = {
    repositories: [{ repository_id: 'backend', changed_files: 2, unpushed_commits: 3 }],
    unchecked: [],
  };
  const warning = () => document.getElementById('unpushed-work-modal');
  const deleteDialog = () => document.getElementById('forget-task-modal');

  function renderWithTasks(sessions = [{ task_id: 'T1' }, { task_id: 'T2' }]) {
    useSessions.mockReturnValue({ sessions, refresh: vi.fn() });
    render(<App />);
  }

  test('unpushed work shows the warning first, naming what would be lost', async () => {
    fetchTaskUnpushedWork.mockResolvedValue(UNPUSHED);
    renderWithTasks();
    fireEvent.click(screen.getByRole('button', { name: 'forget-T1' }));

    await waitFor(() => { expect(warning()).toBeInTheDocument(); });
    expect(fetchTaskUnpushedWork).toHaveBeenCalledWith('T1');
    expect(warning()).toHaveTextContent('Work not pushed');
    expect(warning()).toHaveTextContent('backend');
    expect(warning()).toHaveTextContent('3 commits not pushed, 2 files changed and not committed');
    expect(deleteDialog()).toBeNull();
    expect(document.activeElement).toBe(document.getElementById('unpushed-work-cancel'));
  });

  test('Cancel on the warning deletes nothing and opens no delete dialog', async () => {
    fetchTaskUnpushedWork.mockResolvedValue(UNPUSHED);
    renderWithTasks();
    fireEvent.click(screen.getByRole('button', { name: 'forget-T1' }));
    await waitFor(() => { expect(warning()).toBeInTheDocument(); });

    fireEvent.click(document.getElementById('unpushed-work-cancel'));
    await waitFor(() => { expect(warning()).toBeNull(); });
    expect(deleteDialog()).toBeNull();
    expect(forgetTaskWorkspace).not.toHaveBeenCalled();
  });

  test('"Delete anyway" opens the delete dialog, which names the work too', async () => {
    fetchTaskUnpushedWork.mockResolvedValue(UNPUSHED);
    renderWithTasks();
    fireEvent.click(screen.getByRole('button', { name: 'forget-T1' }));
    await waitFor(() => { expect(warning()).toBeInTheDocument(); });

    fireEvent.click(document.getElementById('unpushed-work-continue'));
    await waitFor(() => { expect(deleteDialog()).toBeInTheDocument(); });
    expect(warning()).toBeNull();
    expect(deleteDialog().querySelector('.forget-task-warning'))
      .toHaveTextContent('backend (3 commits not pushed, 2 files changed and not committed)');
    // Still the delete dialog's own confirm that deletes — not the warning.
    expect(forgetTaskWorkspace).not.toHaveBeenCalled();
    fireEvent.click(document.getElementById('forget-task-confirm'));
    await waitFor(() => {
      expect(forgetTaskWorkspace).toHaveBeenCalledWith('T1', { markDone: false });
    });
  });

  test('"Open task" goes to the task instead of deleting it', async () => {
    fetchTaskUnpushedWork.mockResolvedValue(UNPUSHED);
    renderWithTasks();
    fireEvent.click(screen.getByRole('button', { name: 'forget-T2' }));
    await waitFor(() => { expect(warning()).toBeInTheDocument(); });

    fireEvent.click(document.getElementById('unpushed-work-open'));
    await waitFor(() => { expect(screen.getByText('active=T2')).toBeInTheDocument(); });
    expect(warning()).toBeNull();
    expect(deleteDialog()).toBeNull();
    expect(forgetTaskWorkspace).not.toHaveBeenCalled();
  });

  test('nothing unpushed goes straight to the delete dialog, no warning', async () => {
    renderWithTasks();
    fireEvent.click(screen.getByRole('button', { name: 'forget-T1' }));
    await waitFor(() => { expect(deleteDialog()).toBeInTheDocument(); });
    expect(warning()).toBeNull();
    expect(deleteDialog().querySelector('.forget-task-warning')).toBeNull();
  });

  test('a check that fails warns that it could not tell — never "clean"', async () => {
    fetchTaskUnpushedWork.mockRejectedValue(new Error('timed out'));
    renderWithTasks();
    fireEvent.click(screen.getByRole('button', { name: 'forget-T1' }));
    await waitFor(() => { expect(warning()).toBeInTheDocument(); });
    expect(warning()).toHaveTextContent('could not check');
    expect(deleteDialog()).toBeNull();
  });

  test('a repository git could not read warns, and says why', async () => {
    fetchTaskUnpushedWork.mockResolvedValue({
      repositories: [], unchecked: [{ repository_id: 'api', error: 'git did not answer within 15s' }],
    });
    renderWithTasks();
    fireEvent.click(screen.getByRole('button', { name: 'forget-T1' }));
    await waitFor(() => { expect(warning()).toBeInTheDocument(); });
    expect(warning()).toHaveTextContent('api');
    expect(warning()).toHaveTextContent('could not check: git did not answer within 15s');
  });

  test('a slow check shows "Checking…" (with Cancel) instead of nothing', async () => {
    let answer;
    fetchTaskUnpushedWork.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
    renderWithTasks();
    fireEvent.click(screen.getByRole('button', { name: 'forget-T1' }));
    expect(warning()).toBeNull();
    await waitFor(() => {
      expect(warning()).toHaveTextContent('Checking for unpushed work');
    });
    expect(document.getElementById('unpushed-work-continue')).toBeNull();
    await act(async () => { answer({ repositories: [], unchecked: [] }); });
    await waitFor(() => { expect(deleteDialog()).toBeInTheDocument(); });
    expect(warning()).toBeNull();
  });
});


// --------------------------------------------------------------------------
// Chaos / random-order driver — mash buttons in unpredictable sequences
// and assert App's state-machine invariants hold for ALL of them.
//
// The fixed-sequence tests above pin specific behaviours, but a real
// user rarely follows a script. They open the modal, cancel, open it
// again, switch tabs, forget the active tab, open the modal again, ...
// A test that always clicks in the SAME order can pass forever even
// when the state machine has a "modal stays open if cancelled while
// the tab is being forgotten" bug.
//
// This driver picks a button at random each step (deterministic by
// seed so failures reproduce) and runs N iterations. After each step
// it asserts the invariants below — every property that should hold
// regardless of what the user just clicked.
// --------------------------------------------------------------------------

function makeRng(seed) {
  // xorshift32 — enough randomness, deterministic, no extra deps.
  let state = seed | 0 || 1;
  return () => {
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    return ((state >>> 0) / 0xffffffff);
  };
}

const IMPATIENT_HUMAN_INPUTS = [
  'fix it',
  'whats wrong with you please fix it',
  'do it',
  'this is broken AGAIN',
  'just make it work',
  'ugh another null pointer',
  'help me!!!',
];

// Every button the operator can mash, plus the invariants they
// must preserve. Buttons that aren't present in the current DOM
// are skipped (the driver re-queries before every click).
function chaosActions() {
  return [
    {
      name: 'select-T1',
      run: () => {
        const b = screen.queryByRole('button', { name: 'T1' });
        if (b) fireEvent.click(b);
      },
    },
    {
      name: 'select-T2',
      run: () => {
        const b = screen.queryByRole('button', { name: 'T2' });
        if (b) fireEvent.click(b);
      },
    },
    {
      name: 'open-forget-T1',
      run: () => {
        const b = screen.queryByRole('button', { name: 'forget-T1' });
        if (b) fireEvent.click(b);
      },
    },
    {
      name: 'open-forget-T2',
      run: () => {
        const b = screen.queryByRole('button', { name: 'forget-T2' });
        if (b) fireEvent.click(b);
      },
    },
    {
      name: 'cancel-modal',
      run: () => {
        const b = document.getElementById('forget-task-cancel');
        if (b) fireEvent.click(b);
      },
    },
    {
      name: 'confirm-modal',
      run: () => {
        const b = document.getElementById('forget-task-confirm');
        if (b) fireEvent.click(b);
      },
    },
  ];
}

function activeTaskFromDom() {
  // Read the active=X chip the TabList stub renders.
  const node = Array.from(document.querySelectorAll('span'))
    .find((n) => /^active=/.test(n.textContent || ''));
  return node ? node.textContent.replace(/^active=/, '') : 'none';
}

function modalOpen() {
  return screen.queryByRole('dialog') !== null;
}

describe('App — chaos / random button mashing', () => {

  // Seeds chosen so the suite covers a few different orderings; failure
  // on any one of them surfaces the seed directly so the human can rerun.
  const SEEDS = [11, 137, 4242, 0xdeadbeef];

  SEEDS.forEach((seed) => {
    test(`survives 60 random clicks with seed=${seed}`, async () => {
      const refresh = vi.fn();
      useSessions.mockReturnValue({
        sessions: [
          { task_id: 'T1', summary: IMPATIENT_HUMAN_INPUTS[seed % 7] },
          { task_id: 'T2', summary: 'do it' },
        ],
        refresh,
      });
      render(<App />);
      const actions = chaosActions();
      const rng = makeRng(seed);
      const log = [];

      for (let i = 0; i < 60; i += 1) {
        const action = actions[Math.floor(rng() * actions.length)];
        log.push(action.name);
        action.run();
        // Settle any pending micro-tasks (forgetTaskWorkspace is async).
        // eslint-disable-next-line no-await-in-loop
        await Promise.resolve();

        // Invariants that must hold after EVERY click:
        //   1. App didn't unmount — the rail's footer is still there.
        expect(screen.getByTestId('app-footer')).toBeInTheDocument();
        //   2. Tab list is still rendered.
        expect(screen.getByTestId('tab-list')).toBeInTheDocument();
        //   3. activeTaskId is one of {none, T1, T2} — never a stale
        //      id that no longer exists in the session list.
        const active = activeTaskFromDom();
        expect(['none', 'T1', 'T2']).toContain(active);
        //   4. The modal is either open or closed; if open, BOTH
        //      buttons exist (you can always cancel or confirm).
        if (modalOpen()) {
          expect(document.getElementById('forget-task-confirm'))
            .not.toBeNull();
          expect(document.getElementById('forget-task-cancel'))
            .not.toBeNull();
        }
      }
      // forgetTaskWorkspace was called ONLY for ids that exist in the
      // session list — never for a phantom id. (The fixed-sequence
      // tests above pin the per-call behaviour; this asserts the
      // invariant holds across every shuffled sequence.)
      forgetTaskWorkspace.mock.calls.forEach(([taskId]) => {
        expect(['T1', 'T2']).toContain(taskId);
      });
      // Diagnostic for failures: surface the click trace.
      if (log.length !== 60) {
        // eslint-disable-next-line no-console
        console.warn('chaos seed=' + seed + ' trace:', log.join(','));
      }
    });
  });

  test('mashing buttons with NO sessions never crashes', async () => {
    // Empty session list — every action should be a no-op safely.
    useSessions.mockReturnValue({ sessions: [], refresh: vi.fn() });
    render(<App />);
    const actions = chaosActions();
    const rng = makeRng(99);
    for (let i = 0; i < 40; i += 1) {
      const action = actions[Math.floor(rng() * actions.length)];
      action.run();
      // eslint-disable-next-line no-await-in-loop
      await Promise.resolve();
      expect(screen.getByTestId('app-footer')).toBeInTheDocument();
      expect(activeTaskFromDom()).toBe('none');
    }
    expect(forgetTaskWorkspace).not.toHaveBeenCalled();
  });
});

describe('App — task palette', () => {
  // Ctrl+SHIFT+P. Not Ctrl+P: RightPane binds Ctrl/Cmd+P to focus the
  // workspace FILE filter, so the palette on that key double-bound it. And
  // not Ctrl+Shift+F any more — that is the workspace content search now,
  // seeded with whatever the operator has highlighted.
  function openPalette() {
    window.dispatchEvent(new KeyboardEvent('keydown', {
      key: 'p', ctrlKey: true, shiftKey: true, bubbles: true, cancelable: true,
    }));
  }

  test('Ctrl+Shift+P opens a searchable list of the open tasks', () => {
    useSessions.mockReturnValue({
      sessions: [
        { task_id: 'UNA-2818', task_summary: 'elastic search variables' },
        { task_id: 'ABC-7', task_summary: 'payments rewrite' },
      ],
      refresh: vi.fn(),
    });
    render(<App />);
    expect(screen.queryByRole('combobox', { name: /search tasks/i })).toBeNull();

    act(() => { openPalette(); });
    expect(screen.getByRole('combobox', { name: /search tasks/i })).toBeTruthy();
    expect(screen.getAllByRole('option')).toHaveLength(2);
  });

  test('choosing a task from the palette opens its tab', () => {
    // The whole point: the palette is navigation into the EXISTING strip,
    // not a second surface for task state to live in.
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }, { task_id: 'T2' }],
      refresh: vi.fn(),
    });
    render(<App />);
    expect(screen.getByText('active=none')).toBeInTheDocument();

    act(() => { openPalette(); });
    const search = screen.getByRole('combobox', { name: /search tasks/i });
    fireEvent.change(search, { target: { value: 'T2' } });
    fireEvent.keyDown(search, { key: 'Enter' });

    expect(screen.getByText('active=T2')).toBeInTheDocument();
    // ...and the palette gets out of the way.
    expect(screen.queryByRole('combobox', { name: /search tasks/i })).toBeNull();
  });

  test('Escape closes the palette without changing the active task', () => {
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }, { task_id: 'T2' }],
      refresh: vi.fn(),
    });
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T1' }));

    act(() => { openPalette(); });
    fireEvent.keyDown(
      screen.getByRole('combobox', { name: /search tasks/i }), { key: 'Escape' },
    );
    expect(screen.queryByRole('combobox', { name: /search tasks/i })).toBeNull();
    expect(screen.getByText('active=T1')).toBeInTheDocument();
  });
});

describe('App — the last-viewed task is restored', () => {
  async function pref() {
    return import('./utils/lastActiveTask.js');
  }

  test('reopening lands on the task you were last on', async () => {
    // Before this, a refresh dropped the selection and the operator had to
    // find their task in the strip again every single time.
    const { writeLastActiveTask, _resetLastActiveTask } = await pref();
    _resetLastActiveTask();
    writeLastActiveTask('T2');
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }, { task_id: 'T2' }],
      refresh: vi.fn(),
    });
    render(<App />);
    expect(screen.getByText('active=T2')).toBeInTheDocument();
    _resetLastActiveTask();
  });

  test('a remembered task that no longer exists is not restored', async () => {
    // Finished or forgotten from another window — restoring it would open
    // a tab for something that is gone.
    const { writeLastActiveTask, _resetLastActiveTask } = await pref();
    _resetLastActiveTask();
    writeLastActiveTask('GONE-9');
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }],
      refresh: vi.fn(),
    });
    render(<App />);
    expect(screen.getByText('active=none')).toBeInTheDocument();
    _resetLastActiveTask();
  });

  test('nothing remembered leaves the strip unselected', async () => {
    const { _resetLastActiveTask } = await pref();
    _resetLastActiveTask();
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }],
      refresh: vi.fn(),
    });
    render(<App />);
    expect(screen.getByText('active=none')).toBeInTheDocument();
  });

  test('clicking a tab records it for next time', async () => {
    const { readLastActiveTask, _resetLastActiveTask } = await pref();
    _resetLastActiveTask();
    useSessions.mockReturnValue({
      sessions: [{ task_id: 'T1' }, { task_id: 'T2' }],
      refresh: vi.fn(),
    });
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'T2' }));
    expect(readLastActiveTask()).toBe('T2');
    _resetLastActiveTask();
  });

  test('a later poll does not yank the operator back to the remembered tab', async () => {
    // ``sessions`` re-renders on every status poll. A restore keyed on
    // that would fight the operator every few seconds.
    const { writeLastActiveTask, _resetLastActiveTask } = await pref();
    _resetLastActiveTask();
    writeLastActiveTask('T2');
    const sessions = [{ task_id: 'T1' }, { task_id: 'T2' }];
    useSessions.mockReturnValue({ sessions, refresh: vi.fn() });
    const { rerender } = render(<App />);
    expect(screen.getByText('active=T2')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'T1' }));
    expect(screen.getByText('active=T1')).toBeInTheDocument();

    // Poll delivers a fresh array for the same sessions.
    useSessions.mockReturnValue({ sessions: [...sessions], refresh: vi.fn() });
    rerender(<App />);
    expect(screen.getByText('active=T1')).toBeInTheDocument();
    _resetLastActiveTask();
  });
});


describe('App — the "New task" draft in the centre strip', () => {
  test('the button opens the draft in the centre, with its tab in the strip', () => {
    render(<App />);
    expect(document.querySelector('#new-task-pane')).toBeNull();
    fireEvent.click(screen.getByText('new-task'));
    expect(document.querySelector('#new-task-pane')).not.toBeNull();
    expect(document.querySelector('.file-tab.is-new-task.active')).not.toBeNull();
    expect(screen.getByRole('radio', { name: /^Plan/ })).toBeChecked();
  });

  test('a file takes the centre back; the draft tab stays and returns to the draft', () => {
    useSessions.mockReturnValue({ sessions: [{ task_id: 'T1', status: 'active' }], refresh: vi.fn() });
    render(<App />);
    fireEvent.click(screen.getByText('T1'));
    fireEvent.click(screen.getByText('new-task'));
    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Half written' } });
    fireEvent.click(screen.getByText('open-file-T1'));
    expect(document.querySelector('#new-task-pane')).toBeNull();
    expect(screen.getByTestId('editor-pane').textContent).toContain('src/T1.js');
    const draftTab = document.querySelector('.file-tab.is-new-task');
    expect(draftTab).not.toHaveClass('active');
    fireEvent.click(screen.getByText('Half written'));
    expect(screen.getByLabelText('Title')).toHaveValue('Half written');
  });

  test('the ✕ in the pane hides the draft; its tab brings it back', () => {
    render(<App />);
    fireEvent.click(screen.getByText('new-task'));
    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Kept' } });
    fireEvent.click(screen.getByRole('button', { name: 'Hide the new task' }));
    expect(document.querySelector('#new-task-pane')).toBeNull();
    fireEvent.click(screen.getByText('Kept'));
    expect(screen.getByLabelText('Title')).toHaveValue('Kept');
  });

  test('closing the tab of an empty draft removes it', () => {
    render(<App />);
    fireEvent.click(screen.getByText('new-task'));
    fireEvent.click(screen.getByRole('button', { name: 'Close the new task' }));
    expect(document.querySelector('.file-tab.is-new-task')).toBeNull();
    expect(document.querySelector('#new-task-pane')).toBeNull();
  });

  test('Create switches to the new task and the draft is gone', async () => {
    const refresh = vi.fn().mockResolvedValue(undefined);
    useSessions.mockReturnValue({ sessions: [{ task_id: 'LOCAL-1', status: 'provisioning' }], refresh });
    render(<App />);
    fireEvent.click(screen.getByText('new-task'));
    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Add retry' } });
    fireEvent.click(await screen.findByRole('checkbox', { name: /api/ }));
    await screen.findByRole('option', { name: 'Opus' });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /Create/ })); });
    await waitFor(() => expect(screen.getByText('active=LOCAL-1')).toBeInTheDocument());
    // Second argument: the attached files (none here) — New task takes
    // attachments since the pane learned to hand documents over at creation.
    expect(createLocalTask).toHaveBeenCalledWith(expect.objectContaining({
      summary: 'Add retry', repositories: ['api'], start_mode: 'plan', model: 'opus', effort: 'high',
    }), []);
    expect(refresh).toHaveBeenCalled();
    expect(document.querySelector('.file-tab.is-new-task')).toBeNull();
    expect(screen.getByTestId('session-detail').textContent).toContain('LOCAL-1');
  });
});
