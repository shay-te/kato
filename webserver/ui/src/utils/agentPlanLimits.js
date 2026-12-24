// What a model the Consultant could not use has left of its plan, and when to
// try again — from GET /api/agents/<backend>/plan-limits. Only Codex records
// numbers; the others answer with a note saying where to look.
import { formatRelativeTime } from './relativeTime.js';

const USAGE_LIMIT_ERROR = 'The provider reported a usage or rate limit';

export function isUsageLimitError(error) {
  return typeof error === 'string' && error.startsWith(USAGE_LIMIT_ERROR);
}

export function windowLabel(minutes) {
  if (minutes === 10080) { return 'Weekly limit'; }
  if (minutes === 1440) { return 'Daily limit'; }
  if (minutes > 0 && minutes % 60 === 0) { return `${minutes / 60}-hour limit`; }
  return `${minutes}-minute limit`;
}

export function formatResetTime(epochSeconds) {
  return new Date(epochSeconds * 1000).toLocaleString(undefined, {
    weekday: 'short', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
  });
}

function percent(value) {
  return `${Math.round(Math.min(100, Math.max(0, value)))}%`;
}

// One row per window (with how much is used, for a bar), then credits and plan.
export function planLimitRows(limits, { now = Date.now() / 1000, formatTime = formatResetTime } = {}) {
  if (!limits || !Array.isArray(limits.windows)) { return []; }
  const rows = limits.windows.map((window) => {
    const used = Math.min(100, Math.max(0, window.used_percent));
    const resets = window.resets_at <= now ? 'reset since then' : `resets ${formatTime(window.resets_at)}`;
    return {
      label: windowLabel(window.minutes),
      used,
      detail: `${percent(used)} used · ${resets}`,
    };
  });
  const credits = limits.credits;
  if (credits) {
    rows.push({ label: 'Credits', detail: credits.unlimited ? 'Unlimited' : `${credits.balance} left` });
  }
  if (limits.plan) {
    rows.push({ label: 'Plan', detail: `${limits.plan.charAt(0).toUpperCase()}${limits.plan.slice(1)}` });
  }
  return rows;
}

export function planLimitsAge(limits, { now = Date.now() / 1000 } = {}) {
  return Number.isFinite(limits?.as_of) ? `As of its last run, ${formatRelativeTime(now - limits.as_of)}.` : '';
}

// The latest reset among the windows used up: before it, nothing runs.
export function tryAgainText(limits, { now = Date.now() / 1000, formatTime = formatResetTime } = {}) {
  const used = (limits?.windows || []).filter((window) => window.used_percent >= 100 && window.resets_at > now);
  if (used.length === 0) { return ''; }
  const latest = Math.max(...used.map((window) => window.resets_at));
  return `Try again after ${formatTime(latest)}.`;
}
