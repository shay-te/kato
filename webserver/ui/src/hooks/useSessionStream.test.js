// Adversarial regression tests for ``useSessionStream`` reducer bugs
// surfaced by the deep audit:
//
// Bug A: ``ACTION_LIFECYCLE`` transitioning to CLOSED / IDLE / MISSING
//        must reset ``turnInFlight`` to false. Otherwise the
//        WorkingIndicator stays "Claude is thinking…" forever on a
//        subprocess that has actually died, with no way for the
//        operator to recover except a full tab restart.
//
// Bug B: On reconnect (tab remount, SSE re-open), the hook dispatches
//        ``ACTION_HYDRATE`` with the cached state — but currently
//        forces ``lifecycle: CONNECTING`` regardless of what the
//        cache said. If the cache was STREAMING (subprocess alive,
//        mid-turn) the user sees a spurious "Connecting…" banner
//        before any new events arrive. Status should reflect what's
//        actually true; a remount during a live stream should remain
//        STREAMING until proven otherwise.

import assert from 'node:assert/strict';
import test from 'node:test';

import { SESSION_LIFECYCLE, reducer } from './useSessionStream.js';


// ---------------------------------------------------------------------------
// Bug A: turnInFlight stuck on CLOSED / IDLE / MISSING
// ---------------------------------------------------------------------------

function _midTurnState() {
  return {
    events: [],
    lifecycle: SESSION_LIFECYCLE.STREAMING,
    turnInFlight: true,
    pendingPermission: null,
    lastEventAt: Date.now(),
    streamGeneration: 0,
  };
}

test('Bug A: turnInFlight resets to false when lifecycle goes CLOSED', function () {
  const state = _midTurnState();
  const next = reducer(state, { type: 'lifecycle', value: SESSION_LIFECYCLE.CLOSED });
  assert.equal(
    next.turnInFlight, false,
    'WorkingIndicator will stay "Claude is thinking…" on a dead subprocess',
  );
});

test('Bug A: turnInFlight resets to false when lifecycle goes IDLE', function () {
  // Subprocess exited cleanly without a final RESULT event (e.g., timeout
  // from kato's side). The UI must transition out of the "working" state.
  const state = _midTurnState();
  const next = reducer(state, { type: 'lifecycle', value: SESSION_LIFECYCLE.IDLE });
  assert.equal(next.turnInFlight, false);
});

test('Bug A: turnInFlight resets to false when lifecycle goes MISSING', function () {
  // Record disappeared from the server (very rare — manual cleanup,
  // disk wipe). UI must not pretend the tab is still working.
  const state = _midTurnState();
  const next = reducer(state, { type: 'lifecycle', value: SESSION_LIFECYCLE.MISSING });
  assert.equal(next.turnInFlight, false);
});

test('Bug A: pendingPermission also clears on CLOSED (existing contract)', function () {
  // Don't regress the existing behavior in fixing turnInFlight: the
  // permission modal must still vanish when the session closes.
  const state = { ..._midTurnState(), pendingPermission: { request_id: 'r1' } };
  const next = reducer(state, { type: 'lifecycle', value: SESSION_LIFECYCLE.CLOSED });
  assert.equal(next.pendingPermission, null);
});

test('Bug A: lifecycle CONNECTING does NOT touch turnInFlight (reconnect mid-turn)', function () {
  // Negative: only terminal lifecycle states should reset turnInFlight.
  // A reconnect during a turn must NOT pretend the turn ended.
  const state = _midTurnState();
  const next = reducer(state, { type: 'lifecycle', value: SESSION_LIFECYCLE.CONNECTING });
  assert.equal(next.turnInFlight, true);
});

test('Bug A: lifecycle STREAMING does NOT touch turnInFlight', function () {
  // Negative: STREAMING preserves whatever turnInFlight was.
  const state = { ..._midTurnState(), turnInFlight: false };
  const next = reducer(state, { type: 'lifecycle', value: SESSION_LIFECYCLE.STREAMING });
  assert.equal(next.turnInFlight, false);
});


// ---------------------------------------------------------------------------
// Bug B: HYDRATE with cached STREAMING shouldn't be silently overridden
// to CONNECTING. The hook currently does:
//   dispatch({ type: HYDRATE, value: { ...cached, lifecycle: CONNECTING }})
// which means even a cache that says "the session is alive mid-stream"
// becomes "Connecting…" on every remount. This test pins the reducer
// contract: HYDRATE preserves whatever value is passed. The hook fix
// (in useSessionStream's useEffect) will pass the cached lifecycle
// when it's STREAMING.
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Bug: PERMISSION_RESPONSE clears pendingPermission on mismatched/empty id.
// A synthetic or malformed response (request_id='') would wipe a legitimate
// pending modal, leaving the operator without a way to approve.
// ---------------------------------------------------------------------------

test('Bug PERM-1: PERMISSION_RESPONSE with empty id does NOT clear matched pending', function () {
  const stateWithPending = {
    events: [],
    eventKeys: new Set(),
    lifecycle: SESSION_LIFECYCLE.STREAMING,
    turnInFlight: false,
    pendingPermission: { type: 'permission_request', request_id: 'req-A', tool_name: 'Bash' },
    lastEventAt: Date.now(),
    streamGeneration: 0,
  };
  // Unrelated synthetic response with no request_id.
  const next = reducer(stateWithPending, {
    type: 'incoming_event',
    event: { type: 'permission_response', request_id: '' },
    receivedAtEpoch: Date.now(),
  });
  assert.deepEqual(
    next.pendingPermission?.request_id, 'req-A',
    'permission for req-A should still be pending — an empty-id response is not a match',
  );
});

test('Bug PERM-1: PERMISSION_RESPONSE with WRONG id does NOT clear pending', function () {
  const stateWithPending = {
    events: [],
    eventKeys: new Set(),
    lifecycle: SESSION_LIFECYCLE.STREAMING,
    turnInFlight: false,
    pendingPermission: { type: 'permission_request', request_id: 'req-A', tool_name: 'Bash' },
    lastEventAt: Date.now(),
    streamGeneration: 0,
  };
  const next = reducer(stateWithPending, {
    type: 'incoming_event',
    event: { type: 'permission_response', request_id: 'req-B' },
    receivedAtEpoch: Date.now(),
  });
  assert.deepEqual(
    next.pendingPermission?.request_id, 'req-A',
    'mismatched response should not clear the pending of a different request',
  );
});

test('PERMISSION_RESPONSE with MATCHING id clears pending (normal case)', function () {
  const stateWithPending = {
    events: [],
    eventKeys: new Set(),
    lifecycle: SESSION_LIFECYCLE.STREAMING,
    turnInFlight: false,
    pendingPermission: { type: 'permission_request', request_id: 'req-A', tool_name: 'Bash' },
    lastEventAt: Date.now(),
    streamGeneration: 0,
  };
  const next = reducer(stateWithPending, {
    type: 'incoming_event',
    event: { type: 'permission_response', request_id: 'req-A' },
    receivedAtEpoch: Date.now(),
  });
  assert.equal(next.pendingPermission, null);
});


// ---------------------------------------------------------------------------
// Working status must kick in at session start, not lag until the first
// ``assistant`` event. Autonomous task prompts go to Claude's stdin (never
// echoed as ``user``) and partial ``stream_event`` deltas are disabled, so
// ``system/init`` is the earliest wire signal that a turn has begun.
// ---------------------------------------------------------------------------

function _freshState() {
  return {
    events: [],
    eventKeys: new Set(),
    lifecycle: SESSION_LIFECYCLE.STREAMING,
    turnInFlight: false,
    pendingPermission: null,
    lastEventAt: Date.now(),
    streamGeneration: 0,
  };
}

test('system/init does NOT flip turnInFlight — a spawn is not a turn', function () {
  // This asserted the opposite, and that WAS the bug. ``init`` fires on every
  // spawn, including the one kato does just because the operator opened the
  // task; nothing follows it, so the flag never cleared and the tab sat on
  // "working" for a task where nothing was running.
  //
  // The window it was protecting — an autonomous turn, whose prompt goes to
  // the CLI's stdin and is never echoed back — is covered by the agent's
  // first ``assistant`` event instead. That is a few seconds later and it is
  // real evidence, where a spawn was only ever a guess.
  const next = reducer(_freshState(), {
    type: 'incoming_event',
    event: { type: 'system', subtype: 'init', session_id: 'b5e62b1c' },
    receivedAtEpoch: Date.now(),
  });
  assert.equal(next.turnInFlight, false);
});

test('system/preflight does NOT flip turnInFlight (still provisioning)', function () {
  const next = reducer(_freshState(), {
    type: 'incoming_event',
    event: { type: 'system', subtype: 'preflight', message: 'cloning 1/3' },
    receivedAtEpoch: Date.now(),
  });
  assert.equal(next.turnInFlight, false);
});

test('a Workflow tool_use keeps the session busy after the turn AND flags it as a workflow', function () {
  // assistant launches a background Workflow → RESULT closes the turn but
  // ``awaitingBackground`` stays true (still busy) and ``backgroundIsWorkflow``
  // marks it as a workflow so the status surfaces read "workflow" (indigo).
  const afterAssistant = reducer(_freshState(), {
    type: 'incoming_event',
    event: {
      type: 'assistant',
      message: { content: [{ type: 'tool_use', name: 'Workflow', input: {} }] },
    },
    receivedAtEpoch: Date.now(),
  });
  const afterResult = reducer(afterAssistant, {
    type: 'incoming_event',
    event: { type: 'result' },
    receivedAtEpoch: Date.now(),
  });
  assert.equal(afterResult.turnInFlight, false);
  assert.equal(afterResult.awaitingBackground, true);
  assert.equal(afterResult.backgroundIsWorkflow, true);
});

test('a Monitor background wait is busy but NOT flagged as a workflow', function () {
  const afterAssistant = reducer(_freshState(), {
    type: 'incoming_event',
    event: {
      type: 'assistant',
      message: { content: [{ type: 'tool_use', name: 'Monitor', input: {} }] },
    },
    receivedAtEpoch: Date.now(),
  });
  const afterResult = reducer(afterAssistant, {
    type: 'incoming_event',
    event: { type: 'result' },
    receivedAtEpoch: Date.now(),
  });
  assert.equal(afterResult.awaitingBackground, true);
  assert.equal(afterResult.backgroundIsWorkflow, false);
});

test('a fresh turn does NOT cancel a background job still running', function () {
  // This asserted the opposite, and that was the bug. Background work
  // outlives the turn that launched it: the operator asks "are you still
  // running?", the agent answers, and that answer is a turn containing no
  // background tool — so the flag was wiped and the tab read ``idle`` with a
  // coverage suite still going.
  //
  // The turn still shows as WORKING while it runs: ``deriveAgentStatus``
  // gives ``turnInFlight`` precedence. This flag only decides what the
  // status falls back to once the turn ends.
  const busy = _afterEvents([_workflowCall('toolu_wf'), { type: 'result' }]);
  const next = _feed(busy, { type: 'assistant', message: { content: [{ type: 'text', text: 'hi' }] } });
  assert.equal(next.turnInFlight, true);
  assert.equal(next.awaitingBackground, true);
  assert.equal(next.backgroundIsWorkflow, true);
});

test('the background job reporting back is what clears the flag', function () {
  // The one signal that the wait is over. Without it the flag could only be
  // cleared by the session ending, leaving a "background" chip standing over
  // work that finished hours ago. An older CLI's text form…
  const busy = _afterEvents([_workflowCall('toolu_wf'), { type: 'result' }]);
  const next = _feed(busy, {
    type: 'user',
    message: { content: '<task-notification>\n<task-id>x</task-id>\n' },
  });
  assert.equal(next.awaitingBackground, false);
  assert.equal(next.backgroundIsWorkflow, false);
  // …and the CLI's own event, naming the job.
  const reported = _feed(busy, {
    type: 'system', subtype: 'task_notification', tool_use_id: 'toolu_wf', status: 'completed',
  });
  assert.equal(reported.awaitingBackground, false);
});

test('a human message does not clear it', function () {
  const busy = _afterEvents([_workflowCall('toolu_wf'), { type: 'result' }]);
  const next = _feed(busy, { type: 'user', message: { content: 'any update?' } });
  assert.equal(next.awaitingBackground, true);
});

test('a job that reported back inside its own turn does not leave the session busy', function () {
  // UNA-3416: an npm install in the background reported back 25s later in
  // the same turn; the turn ended; the tab read "background" for good.
  const done = _afterEvents([
    { type: 'assistant', message: { content: [
      { type: 'tool_use', id: 'toolu_npm', name: 'Bash', input: { command: 'npm ci', run_in_background: true } },
    ] } },
    { type: 'system', subtype: 'task_started', task_id: 'b1', tool_use_id: 'toolu_npm', is_backgrounded: true },
    { type: 'system', subtype: 'task_notification', task_id: 'b1', tool_use_id: 'toolu_npm', status: 'completed' },
    { type: 'system', subtype: 'background_tasks_changed', tasks: [] },
    { type: 'assistant', message: { content: [{ type: 'text', text: 'done' }] } },
    { type: 'result' },
  ]);
  assert.equal(done.turnInFlight, false);
  assert.equal(done.awaitingBackground, false);
});

function _workflowCall(id) {
  return { type: 'assistant', message: { content: [{ type: 'tool_use', id, name: 'Workflow', input: {} }] } };
}

function _feed(state, event) {
  return reducer(state, { type: 'incoming_event', event, receivedAtEpoch: Date.now() });
}

function _afterEvents(events) {
  return events.reduce(_feed, _freshState());
}

test('a spawn does NOT make the task look busy', function () {
  // ``system/init`` fires on EVERY spawn — including the one kato does just
  // because the operator opened the task (lazy resume). No prompt follows
  // that spawn, so no ``result`` ever arrives to clear the flag: the tab was
  // green in the strip and turned yellow "working" the moment you looked at
  // it, permanently, on a task where nothing was running.
  //
  // Reported three times, most recently: "the task tab show green, moving to
  // it he become yellow working. it's not reflecting the reality."
  const afterInit = reducer(_freshState(), {
    type: 'incoming_event',
    event: { type: 'system', subtype: 'init' },
    receivedAtEpoch: Date.now(),
  });
  assert.equal(afterInit.turnInFlight, false);
});

test('a real turn still reports busy: assistant, then idle on result', function () {
  // What actually marks a turn: the operator sending (``mark_turn_busy``) or
  // the agent speaking. Both are real evidence a turn exists; a spawn is not.
  const afterAssistant = reducer(_freshState(), {
    type: 'incoming_event',
    event: { type: 'assistant', message: { content: [{ type: 'text', text: 'hi' }] } },
    receivedAtEpoch: Date.now(),
  });
  assert.equal(afterAssistant.turnInFlight, true);
  const afterResult = reducer(afterAssistant, {
    type: 'incoming_event',
    event: { type: 'result' },
    receivedAtEpoch: Date.now(),
  });
  assert.equal(afterResult.turnInFlight, false);
});

test('idle-session reconnect settles back to idle: init then result', function () {
  // Backlog replay flows through the same live (incoming_event) path and
  // always ends with the turn's ``result``.
  const afterInit = reducer(_freshState(), {
    type: 'incoming_event',
    event: { type: 'system', subtype: 'init' },
    receivedAtEpoch: Date.now(),
  });
  assert.equal(afterInit.turnInFlight, false);
  const afterResult = reducer(afterInit, {
    type: 'incoming_event',
    event: { type: 'result' },
    receivedAtEpoch: Date.now(),
  });
  assert.equal(afterResult.turnInFlight, false);
});


test('Bug B: HYDRATE preserves the lifecycle value it is given', function () {
  // The reducer itself is correct — it simply replaces state with the
  // hydrated value. The bug is in the *caller* (useEffect). This test
  // documents the reducer contract: pass in what you want, get it back.
  const cached = _midTurnState();
  const next = reducer({}, { type: 'hydrate', value: cached });
  assert.equal(next.lifecycle, SESSION_LIFECYCLE.STREAMING);
  assert.equal(next.turnInFlight, true);
});


// ---------------------------------------------------------------------------
// Bug C: the chat transcript shrinks / blanks on tab switch ("history prompt
// disappears when switching between tasks").
//
// ``appendEntryIfNew`` mutates the ``eventKeys`` Set IN PLACE, and the module
// cache stores reducer state BY REFERENCE — so a cached snapshot's ``events``
// array can lag its (shared, already-advanced) Set when a newer append's state
// object never reached the async cache-write effect before the tab unmounted.
// On switch-back HYDRATE restored that snapshot verbatim, and the phantom keys
// made the server's history re-replay dedupe AWAY the very entries the snapshot
// was missing — so past prompts vanished with nothing to restore them. HYDRATE
// must rebuild eventKeys from the hydrated events so the replay can re-add them.
// ---------------------------------------------------------------------------

function _historyRaw(uuid) {
  return { uuid, type: 'assistant', message: { id: uuid } };
}

function _emptyState() {
  return {
    events: [], eventKeys: new Set(), lifecycle: SESSION_LIFECYCLE.CONNECTING,
    turnInFlight: false, pendingPermission: null, lastEventAt: 0,
  };
}

test('Bug C: HYDRATE rebuilds eventKeys from events so a drifted cache cannot blank the re-replay', function () {
  // Build a real one-entry history snapshot via the reducer, then simulate the
  // shared-Set drift: a later append (h2) mutated the SAME Set in place, but
  // this older cached snapshot's events array only ever held h1.
  const cached = reducer(_emptyState(), { type: 'incoming_history', event: _historyRaw('h1') });
  assert.deepEqual(cached.events.map((e) => e.raw.uuid), ['h1']);
  cached.eventKeys.add('history:u:h2'); // phantom key — events still only h1

  // Switch back → hydrate from the drifted cache.
  let state = reducer(cached, {
    type: 'hydrate',
    value: { ...cached, lifecycle: SESSION_LIFECYCLE.CONNECTING },
  });
  // The server re-replays the FULL history (h1 + h2) on reconnect.
  state = reducer(state, { type: 'incoming_history', event: _historyRaw('h1') });
  state = reducer(state, { type: 'incoming_history', event: _historyRaw('h2') });

  assert.deepEqual(
    state.events.map((e) => e.raw.uuid), ['h1', 'h2'],
    'h2 must be restored by the replay — a phantom cached key must not blank it',
  );
});

test('Bug C: a consistent cached history still dedupes on re-replay (no doubling)', function () {
  // Companion guarantee: when the cache is consistent, re-replaying the same
  // frames must NOT double them.
  let cached = reducer(_emptyState(), { type: 'incoming_history', event: _historyRaw('h1') });
  cached = reducer(cached, { type: 'incoming_history', event: _historyRaw('h2') });

  let state = reducer(cached, {
    type: 'hydrate',
    value: { ...cached, lifecycle: SESSION_LIFECYCLE.CONNECTING },
  });
  state = reducer(state, { type: 'incoming_history', event: _historyRaw('h1') });
  state = reducer(state, { type: 'incoming_history', event: _historyRaw('h2') });

  assert.deepEqual(state.events.map((e) => e.raw.uuid), ['h1', 'h2']);
});

// ---------------------------------------------------------------------------
// Bug: the SAME message rendered twice.
//
// Reported from a long plan: the operator saw two identical CLAUDE bubbles
// back to back. The per-source dedupe keys are namespaced ('server:<epoch>'
// vs 'history:<fingerprint>'), so one logical message arriving BOTH live over
// SSE and again in the JSONL replay produced two keys and appended twice.
// ---------------------------------------------------------------------------

function freshState() {
  // Same shape the hook starts from; the reducer has no init case.
  return {
    events: [],
    eventKeys: new Set(),
    lifecycle: SESSION_LIFECYCLE.CONNECTING,
    turnInFlight: false,
    pendingPermission: null,
    lastEventAt: 0,
    streamGeneration: 0,
  };
}

function assistant(messageId, text) {
  return { type: 'assistant', message: { id: messageId, content: [{ type: 'text', text }] } };
}

test('the same assistant message from BOTH the live stream and history renders once', function () {
  let state = freshState();
  state = reducer(state, {
    type: 'incoming_event', event: assistant('msg_1', 'the plan'), receivedAtEpoch: 100,
  });
  state = reducer(state, {
    type: 'incoming_history', event: assistant('msg_1', 'the plan'), receivedAtEpoch: 99,
  });

  assert.equal(state.events.length, 1,
    'the same message was appended twice — the operator sees the whole answer duplicated');
});

test('history first, then the live replay, also renders once', function () {
  // Order matters: a reopened chat replays history BEFORE the SSE backlog.
  let state = freshState();
  state = reducer(state, {
    type: 'incoming_history', event: assistant('msg_1', 'the plan'), receivedAtEpoch: 99,
  });
  state = reducer(state, {
    type: 'incoming_event', event: assistant('msg_1', 'the plan'), receivedAtEpoch: 100,
  });

  assert.equal(state.events.length, 1);
});

test('DISTINCT messages are still both kept', function () {
  let state = freshState();
  state = reducer(state, {
    type: 'incoming_event', event: assistant('msg_1', 'first'), receivedAtEpoch: 100,
  });
  state = reducer(state, {
    type: 'incoming_event', event: assistant('msg_2', 'second'), receivedAtEpoch: 101,
  });

  assert.equal(state.events.length, 2);
});

test('events with NO strong identity are not deduped across sources', function () {
  // The weak type+subtype fallback is shared by genuinely distinct events —
  // a respawned CLI emits another ``system init`` for the same session.
  // Dropping the second would freeze the transcript.
  let state = freshState();
  const init = { type: 'system', subtype: 'init' };
  state = reducer(state, { type: 'incoming_event', event: init, receivedAtEpoch: 100 });
  state = reducer(state, { type: 'incoming_event', event: init, receivedAtEpoch: 200 });

  assert.equal(state.events.length, 2);
});

test('a tool result carried by both sources renders once', function () {
  let state = freshState();
  const toolEvent = { type: 'user', tool_use_id: 'toolu_9' };
  state = reducer(state, { type: 'incoming_event', event: toolEvent, receivedAtEpoch: 100 });
  state = reducer(state, { type: 'incoming_history', event: toolEvent, receivedAtEpoch: 99 });

  assert.equal(state.events.length, 1);
});

test('the agent map keeps live metadata through the turn, clears it on close and ignores history', () => {
  const event = {
    type: 'system', subtype: 'task_started', session_id: 'session', task_id: 'build',
    task_type: 'local_bash', description: 'Watch files', is_backgrounded: true,
  };
  const history = reducer(_freshState(), { type: 'incoming_history', event, receivedAtEpoch: 80 });
  assert.equal(history.backgroundJobs?.jobs.build, undefined);
  const live = reducer(_freshState(), { type: 'incoming_event', event, receivedAtEpoch: 100 });
  const result = reducer(live, { type: 'incoming_event', event: { type: 'result' } });
  const job = result.backgroundJobs.jobs.build;
  assert.equal(job.title, 'Watch files');
  assert.equal(job.sessionId, 'session');
  assert.equal(job.startedAt, 100);
  const end = reducer(result, { type: 'lifecycle', value: SESSION_LIFECYCLE.CLOSED });
  assert.equal(end.backgroundJobs.jobs.build, undefined);
});
