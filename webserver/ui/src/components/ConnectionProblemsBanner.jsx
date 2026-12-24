import { useState } from 'react';
import { useBusyAction } from '../hooks/useBusyAction.js';
import { usePolling } from '../hooks/usePolling.js';
import { toast } from '../stores/toastStore.js';

// What kato could not reach on its last try — the ticket system, a git host,
// your repositories, the agent — in the service's own words, until it answers
// again. ONE source: the config status payload's ``connection_problems``
// (connection_health.py, polled with it every 5s; no request of its own), fed
// by kato's startup check, its scans, and the apply-and-recheck Settings calls
// after a good test or a save — so a test, a save and this banner never
// disagree. Never read ``setup_error`` here: that was a second source.
//
// Each problem opens the Settings tab where its connection is set and tested.
export const SETTINGS_TAB_FOR_KIND = Object.freeze({
  tracker: 'task-provider',
  git_host: 'git-provider',
  repositories: 'repositories',
  settings: '',  // Settings, on its first tab
});

const CLAUDE_RECHECK_INTERVAL_MS = 120_000;

export function connectionProblemTitle(problem) {
  const tries = Number(problem?.failures) || 0;
  const label = problem?.label || 'a service';
  return tries > 1 ? `Kato can't reach ${label} (${tries} tries in a row)` : `Kato can't reach ${label}`;
}

export default function ConnectionProblemsBanner({ problems, onOpenSettings, onRefreshAgent }) {
  const list = Array.isArray(problems) ? problems : [];
  const banners = list.map((problem) => {
    return (
      <ConnectionProblem
        key={problem.key} problem={problem} onOpenSettings={onOpenSettings} onRefreshAgent={onRefreshAgent}
      />
    );
  });
  return <>{banners}</>;
}

function ConnectionProblem({ problem, onOpenSettings, onRefreshAgent }) {
  const [dismissed, setDismissed] = useState(false);
  const isClaude = problem.key === 'agent:claude';
  const canRefresh = isClaude && !dismissed && Boolean(onRefreshAgent);
  const [refreshing, refresh] = useBusyAction(onRefreshAgent, { enabled: canRefresh });
  usePolling(refresh, CLAUDE_RECHECK_INTERVAL_MS, [], { enabled: canRefresh });
  if (dismissed) { return null; }

  const { label, kind, note, error } = problem;
  const title = connectionProblemTitle(problem);
  const settingsTab = SETTINGS_TAB_FOR_KIND[kind];
  const openSettings = () => {
    onOpenSettings(settingsTab);
  };
  const dismiss = () => {
    setDismissed(true);
  };
  const settingsButton = settingsTab !== undefined && onOpenSettings && (
    <button type="button" className="primary" onClick={openSettings}>Check the settings</button>
  );
  const noteText = note && <span>{note}</span>;
  const dismissLabel = `Dismiss ${label || 'service'} connection warning`;
  const refreshLabel = refreshing ? 'Checking…' : 'Refresh';
  const refreshTooltip = refreshing ? 'Kato is checking whether Claude can accept requests'
    : canRefresh ? 'Ask Claude Code to check whether it can accept requests'
      : 'The connection check is unavailable';
  const refreshClicked = async () => {
    const result = await refresh();
    if (result && !result.ok) {
      toast.errorFromResult(result, { title: 'Could not refresh Claude Code' });
    }
  };
  const refreshButton = isClaude && (
    <button type="button" className="primary" onClick={refreshClicked} disabled={refreshing || !canRefresh}
      data-tooltip={refreshTooltip} aria-label="Refresh Claude Code connection">
      {refreshLabel}
    </button>
  );
  return (
    <div className="kato-version-banner kato-version-banner--warn connection-problem-banner" role="alert">
      <span className="kato-version-banner__icon" aria-hidden="true">!</span>
      <div className="connection-problem-banner__body">
        <strong>{title}</strong>
        {noteText}
        <pre className="connection-problem-banner__error">{error}</pre>
      </div>
      {refreshButton}
      {settingsButton}
      <button type="button" className="connection-problem-dismiss" onClick={dismiss} aria-label={dismissLabel}>
        Dismiss
      </button>
    </div>
  );
}
