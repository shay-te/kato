// The toolbar and board share the same summary list and polling lifecycle.

import { fetchPlanQueues } from '../../api.js';
import { createPoller } from '../../stores/createPoller.js';
import { createPubSub } from '../../stores/pubsub.js';

let request = { taskId: '', label: '', seq: 0 };
const opens = createPubSub(() => request);

export const planQueueView = {
  // ``label`` is the tab's name ("Split plan" / "Plan board").
  open(taskId, label = '') {
    request = { taskId: String(taskId || ''), label: String(label || ''), seq: request.seq + 1 };
    opens.emit();
  },
  // Fires once on subscribe with the current request (seq 0 = none yet).
  subscribe: opens.subscribe,
};

let plans = null;
let pending = null;
let revision = 0;
const readers = new Map();
const summaries = createPubSub(() => plans);

function refreshSummaries() {
  if (pending) { return pending; }
  pending = Promise.resolve().then(async () => {
    try {
      while (readers.size) {
        const requestedRevision = revision;
        try {
          const body = await fetchPlanQueues();
          const nextPlans = body?.plans ?? null;
          if (requestedRevision === revision && (nextPlans === null || Array.isArray(nextPlans))) {
            plans = nextPlans;
            summaries.emit();
          }
        } catch (_) { /* Keep the last summary when the server is unavailable. */ }
        if (requestedRevision === revision) { break; }
      }
    } finally {
      pending = null;
    }
  });
  return pending;
}

const SUMMARY_POLL_MS = 15000;
const poller = createPoller(refreshSummaries, SUMMARY_POLL_MS);

export function subscribePlanSummaries(taskId, listener) {
  readers.set(taskId, (readers.get(taskId) ?? 0) + 1);
  const unsubscribe = summaries.subscribe(listener);
  if (!poller.running) {
    refreshSummaries();
    poller.start();
  }
  return () => {
    unsubscribe();
    const count = readers.get(taskId);
    if (count === 1) { readers.delete(taskId); }
    else { readers.set(taskId, count - 1); }
    if (!readers.size) {
      poller.stop();
      plans = null;
      revision += 1;
    }
  };
}

export function invalidatePlanSummary(taskId) {
  if (!readers.has(taskId)) { return; }
  revision += 1;
  refreshSummaries();
}
