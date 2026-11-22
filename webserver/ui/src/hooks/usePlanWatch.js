import { useRef, useState } from 'react';
import { fetchSessionPlan } from '../api.js';
import { usePolling } from './usePolling.js';

// Poll the active task's plan (``<workspace>/plan.md``) so the centre
// pane can auto-open it for review when the agent presents a NEW plan.
//
// Auto-open rule (respects "no UI shift while reading"): fire
// ``onFreshPlan`` ONLY when the plan's ``captured_mtime`` advances past the
// value first observed for that task this session. The first observation just
// records a baseline — so switching to a task that ALREADY has a plan does
// NOT yank the centre pane; only a plan produced while you watch does.
//
// ``captured_mtime``, not ``mtime``: the agent ticks the plan's progress
// checklist in the same file as it finishes each milestone, which moves
// ``mtime`` every time. Those edits refresh the content (an open pane shows
// the new ticks) but never open the pane — only a NEW plan from kato does.
//
// Returns ``{ content, available, loaded }`` for the plan tab + a manual
// "View plan" affordance. ``onFreshPlan`` is read through a ref so an
// inline callback never restarts the poll.
const PLAN_POLL_MS = 5_000;

export function usePlanWatch(taskId, onFreshPlan) {
  const [plan, setPlan] = useState({ taskId: '', content: '', exists: false });
  // Per-task baseline mtime: ``{ [taskId]: mtime }``. ``undefined`` = not
  // yet observed this session.
  const seenRef = useRef({});
  // Per-task mtime of the plan CONTENT currently held, so the next poll can
  // ask "still this one?" instead of downloading it again. Distinct from
  // ``seenRef``, which is the auto-open baseline and only ever advances on a
  // genuinely fresh plan.
  const heldRef = useRef({});
  const onFreshRef = useRef(onFreshPlan);
  onFreshRef.current = onFreshPlan;

  usePolling(async () => {
    // Offer the timestamp of the plan we already hold: an unchanged plan comes
    // back with no content (and is not even read off disk), instead of
    // re-sending text the pane is already showing every five seconds.
    const res = await fetchSessionPlan(taskId, {
      knownMtime: heldRef.current[taskId] || 0,
    });
    const mtime = Number(res?.mtime || 0);
    if (res?.unchanged) {
      // Same plan we hold — keep it, and do not re-run the auto-open rule
      // (nothing advanced, so there is nothing fresh to open).
      return;
    }
    heldRef.current[taskId] = mtime;
    const content = String(res?.content || '');
    const exists = !!res?.exists;
    // Same text, new timestamp: keep the object, or a plan file rewritten to
    // the same words re-renders the whole screen on every tick.
    setPlan((held) => (
      held.taskId === taskId && held.content === content && held.exists === exists
        ? held
        : { taskId, content, exists }
    ));
    const captured = Number(res?.captured_mtime || mtime);
    const prev = seenRef.current[taskId];
    if (prev === undefined) {
      // First look at this task — baseline only, never auto-open.
      seenRef.current[taskId] = captured;
      return;
    }
    if (exists && captured > prev) {
      seenRef.current[taskId] = captured;
      if (typeof onFreshRef.current === 'function') {
        onFreshRef.current(taskId);
      }
    }
  }, PLAN_POLL_MS, [taskId], { enabled: !!taskId });

  const matches = plan.taskId === taskId;
  return {
    content: matches ? plan.content : '',
    available: matches && plan.exists,
    // Read at least once for this task. Until then the plan tab shows nothing
    // rather than "No plan yet" — a reload restores the tab before its plan
    // comes back.
    loaded: matches,
  };
}
