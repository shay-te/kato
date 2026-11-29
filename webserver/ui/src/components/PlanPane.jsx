import Icon from './Icon.jsx';
import MarkdownContent from './MarkdownContent.jsx';
import { planQueueView } from './planQueue/planQueueViewStore.js';

// The agent's plan (``<workspace>/plan.md``), as a TAB among the task's files
// ("UNA-1 Plan", ``planTab`` in utils/fileTabs.js). Presentational: App owns
// the plan poll + content (it also needs the content's ``mtime`` to decide when
// to open this tab by itself), so this component just renders the markdown for
// review. Opened by "View plan" and when the agent presents a fresh plan via
// ExitPlanMode.
//
// It used to cover the whole centre column, tab strip and all, with a ✕ and a
// maximize toggle of its own ("show plan as normal tab"). Now the tab's ✕
// closes it and the strip's toggle maximizes it, like any file.

export const SPLIT_PLAN_TOOLTIP = 'Split this plan into small tasks that run as a queue — each waits for the ones it '
  + 'depends on to be merged.';

// Split plan is never hidden (AGENTS.md → "Never hide a button"): with nothing
// to split it is off, and says why.
export function splitPlanBlockedReason({ text, taskId, loaded }) {
  if (!taskId) { return 'Split plan — not available: this plan belongs to no task.'; }
  if (!loaded) { return 'Split plan — not available yet: kato is still reading the plan.'; }
  if (!text) { return 'Split plan — not available: there is no plan yet. Once the agent presents one, it can be split here.'; }
  return '';
}

// ``loaded`` false: not read yet (a tab restored by a reload) — an empty body,
// never a flash of "No plan yet".
export default function PlanPane({ content, taskId = '', loaded = true }) {
  const text = String(content || '').trim();
  const splitBlocked = splitPlanBlockedReason({ text, taskId, loaded });
  let body = null;
  if (loaded && text) {
    body = <div className="plan-pane-markdown"><MarkdownContent>{text}</MarkdownContent></div>;
  } else if (loaded) {
    body = (
      <div className="plan-pane-empty">
        <p>No plan yet.</p>
        <p className="plan-pane-empty-hint">
          When the agent presents a plan in plan mode, it appears here for review.
        </p>
      </div>
    );
  }
  return (
    <section id="plan-pane" aria-label={taskId ? `Plan of ${taskId}` : 'Plan'}>
      <header className="plan-pane-header">
        <span className="plan-pane-title">Plan</span>
        <span className="plan-pane-pill">review</span>
        <button
          type="button"
          className="plan-pane-split tooltip-end"
          onClick={() => planQueueView.open(taskId, 'Split plan')}
          disabled={splitBlocked !== ''}
          data-tooltip={splitBlocked || SPLIT_PLAN_TOOLTIP}
        >
          <Icon name="board" /> Split plan
        </button>
      </header>
      <div className="plan-pane-body">{body}</div>
    </section>
  );
}
