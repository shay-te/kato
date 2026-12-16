import assert from 'node:assert/strict';
import test, { afterEach } from 'node:test';

import {
  adoptAgentSession,
  changeTicketState,
  fetchTicketStateChoices,
  fetchBaseFileContent,
  fetchAgentSessions,
  fetchTaskPublishState,
  fetchTaskPullRequestState,
  fetchSessionContextUsage,
  fetchAgentVersion,
  fetchEffortLevels,
  fetchModels,
  fetchPendingPermissions,
  handOverTask,
  proposePlanQueue,
  refreshAgentBackends,
  postChatMessage,
  updateTaskSource,
} from './api.js';
import { AGENT_SESSION_ID } from './constants/sessionFields.js';


function _stubFetch(response) {
  const calls = [];
  globalThis.fetch = function (url, init) {
    calls.push({ url, init });
    return Promise.resolve(response);
  };
  return calls;
}

function _stubFetchResponses(responses) {
  const calls = [];
  globalThis.fetch = function (url, init) {
    calls.push({ url, init });
    const response = responses.shift();
    return Promise.resolve(response);
  };
  return calls;
}

afterEach(function () {
  delete globalThis.fetch;
});


test('fetchAgentSessions hits /api/agent/sessions bare when nothing is scoped', async function () {
  const calls = _stubFetch({
    ok: true,
    json: () => Promise.resolve({ sessions: [] }),
  });
  await fetchAgentSessions('', '');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/agent/sessions');
});

test('fetchAgentSessions URL-encodes the query string', async function () {
  const calls = _stubFetch({
    ok: true,
    json: () => Promise.resolve({ sessions: [] }),
  });
  await fetchAgentSessions('', 'auth flow');
  assert.equal(calls[0].url, '/api/agent/sessions?q=auth+flow');
});

// The backend has to reach the server, or the picker lists Claude's store
// no matter which tab the operator opened it from — which is exactly the
// bug that made adoption Claude-only.
test('fetchAgentSessions scopes the listing to a backend', async function () {
  const calls = _stubFetch({
    ok: true,
    json: () => Promise.resolve({ sessions: [] }),
  });
  await fetchAgentSessions('codex', '');
  assert.equal(calls[0].url, '/api/agent/sessions?backend=codex');
});

test('fetchAgentSessions sends backend and query together', async function () {
  const calls = _stubFetch({
    ok: true,
    json: () => Promise.resolve({ sessions: [] }),
  });
  await fetchAgentSessions('codex', 'auth flow');
  assert.equal(calls[0].url, '/api/agent/sessions?backend=codex&q=auth+flow');
});

test('fetchTaskPublishState resolves the publish-state body from the task route', async function () {
  const calls = _stubFetch({
    ok: true,
    json: () => Promise.resolve({ has_workspace: true, has_pull_request: false }),
  });
  const body = await fetchTaskPublishState('T1');
  assert.deepEqual(body, { has_workspace: true, has_pull_request: false });
  assert.match(calls[0].url, /\/api\/sessions\/T1\/publish-state$/);
});

test('fetchTaskPublishState rejects when the request fails (abort/timeout/network)', async function () {
  // The bounded fetch aborts on timeout → rejects; the caller (useTaskPublish)
  // turns that into the "server isn't responding" state instead of a stuck
  // "loading…" forever.
  globalThis.fetch = function () { return Promise.reject(new Error('aborted')); };
  await assert.rejects(() => fetchTaskPublishState('T1'), /aborted/);
});

test('a request that times out says so, not the browser\'s "aborted without reason"', async function () {
  // A fetch that never answers; the timeout fires at once — as a real fetch
  // does, an already-aborted signal rejects with its reason.
  globalThis.fetch = function (url, init) {
    return new Promise((resolve, reject) => {
      if (init.signal.aborted) { reject(init.signal.reason); return; }
      init.signal.addEventListener('abort', () => reject(init.signal.reason));
    });
  };
  const hadWindow = 'window' in globalThis;
  const previous = globalThis.window;
  globalThis.window = {
    setTimeout: (callback) => { callback(); return 1; },
    clearTimeout: () => {},
  };
  try {
    await assert.rejects(() => fetchTaskPullRequestState('T1'), /^Error: no answer within 8s$/);
  } finally {
    if (hadWindow) { globalThis.window = previous; } else { delete globalThis.window; }
  }
});

test('fetchTaskPublishState short-circuits an empty taskId without a request', async function () {
  const calls = _stubFetch({ ok: true, json: () => Promise.resolve({}) });
  const body = await fetchTaskPublishState('');
  assert.equal(body.has_workspace, false);
  assert.equal(calls.length, 0);
});

test('fetchTaskPullRequestState resolves PR state from its own task route', async function () {
  const calls = _stubFetch({
    ok: true,
    json: () => Promise.resolve({ has_pull_request: true, pull_request_urls: ['u'] }),
  });
  const body = await fetchTaskPullRequestState('T1');
  assert.deepEqual(body, { has_pull_request: true, pull_request_urls: ['u'] });
  // SEPARATE endpoint from publish-state so a slow provider can't freeze
  // the git buttons.
  assert.match(calls[0].url, /\/api\/sessions\/T1\/pull-request-state$/);
});

test('fetchTaskPullRequestState short-circuits an empty taskId without a request', async function () {
  const calls = _stubFetch({ ok: true, json: () => Promise.resolve({}) });
  const body = await fetchTaskPullRequestState('');
  assert.equal(body.has_pull_request, false);
  assert.deepEqual(body.pull_request_urls, []);
  assert.equal(calls.length, 0);
});

test('fetchAgentSessions throws when the response is not ok', async function () {
  _stubFetch({
    ok: false,
    status: 500,
    statusText: 'Server Error',
    json: () => Promise.resolve({ error: 'storage corrupt' }),
  });
  await assert.rejects(
    () => fetchAgentSessions('', ''),
    /storage corrupt/,
  );
});

test('fetchBaseFileContent falls back to the current file when base route 404s', async function () {
  const calls = _stubFetchResponses([
    {
      ok: false,
      status: 404,
      statusText: 'NOT FOUND',
      json: () => Promise.resolve({ error: 'file not found at base' }),
    },
    {
      ok: true,
      status: 200,
      json: () => Promise.resolve({ content: 'current text', binary: false }),
    },
  ]);
  const result = await fetchBaseFileContent('TASK-1', {
    repoId: 'client',
    repoCwd: '/workspace/client',
    path: 'src/app.js',
  });
  assert.equal(result.content, 'current text');
  assert.equal(
    calls[0].url,
    '/api/sessions/TASK-1/base-file?path=src%2Fapp.js&repo=client',
  );
  assert.equal(
    calls[1].url,
    '/api/sessions/TASK-1/file?path=%2Fworkspace%2Fclient%2Fsrc%2Fapp.js',
  );
});

test('fetchBaseFileContent keeps the base-file error when fallback is unavailable', async function () {
  _stubFetch({
    ok: false,
    status: 404,
    statusText: 'NOT FOUND',
    json: () => Promise.resolve({ error: 'file not found at base' }),
  });
  await assert.rejects(
    () => fetchBaseFileContent('TASK-1', { repoId: 'client', path: 'src/app.js' }),
    /file not found at base/,
  );
});

test('adoptAgentSession posts the session id as JSON', async function () {
  const calls = _stubFetch({
    ok: true,
    status: 200,
    json: () => Promise.resolve({ task_id: 'PROJ-1', [AGENT_SESSION_ID]: 'sess-1' }),
  });
  const result = await adoptAgentSession('PROJ-1', 'sess-1');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/sessions/PROJ-1/adopt-agent-session');
  assert.equal(calls[0].init.method, 'POST');
  assert.equal(calls[0].init.headers['content-type'], 'application/json');
  assert.deepEqual(
    JSON.parse(calls[0].init.body),
    { [AGENT_SESSION_ID]: 'sess-1', agent_backend: '' },
  );
  assert.equal(result.ok, true);
  assert.equal(result.body[AGENT_SESSION_ID], 'sess-1');
});

// An id only resolves in the CLI that issued it, so the backend has to be
// part of the request: without it the server pins a Codex thread onto a
// record still reading ``claude``, and the resume comes back blank.
test('adoptAgentSession sends the backend the session belongs to', async function () {
  const calls = _stubFetch({
    ok: true,
    status: 200,
    json: () => Promise.resolve({ task_id: 'PROJ-1' }),
  });
  await adoptAgentSession('PROJ-1', 'thread-9', 'codex');
  assert.deepEqual(
    JSON.parse(calls[0].init.body),
    { [AGENT_SESSION_ID]: 'thread-9', agent_backend: 'codex' },
  );
});

test('adoptAgentSession returns ok=false without calling fetch when task_id is empty', async function () {
  const calls = _stubFetch({
    ok: true,
    json: () => Promise.resolve({}),
  });
  const result = await adoptAgentSession('', 'sess-1');
  assert.equal(result.ok, false);
  assert.equal(calls.length, 0);
});

test('adoptAgentSession returns ok=false without calling fetch when session id is empty', async function () {
  const calls = _stubFetch({
    ok: true,
    json: () => Promise.resolve({}),
  });
  const result = await adoptAgentSession('PROJ-1', '');
  assert.equal(result.ok, false);
  assert.equal(calls.length, 0);
});

test('adoptAgentSession surfaces backend error body when status is non-2xx', async function () {
  _stubFetch({
    ok: false,
    status: 409,
    json: () => Promise.resolve({ error: 'live session running' }),
  });
  const result = await adoptAgentSession('PROJ-1', 'sess-1');
  assert.equal(result.ok, false);
  assert.equal(result.status, 409);
  assert.equal(result.body.error, 'live session running');
});

test('adoptAgentSession URL-encodes the task id', async function () {
  const calls = _stubFetch({
    ok: true,
    status: 200,
    json: () => Promise.resolve({}),
  });
  await adoptAgentSession('PROJ/1', 'sess-1');
  assert.equal(calls[0].url, '/api/sessions/PROJ%2F1/adopt-agent-session');
});


test('postChatMessage sends text and images JSON to /messages', async function () {
  const calls = _stubFetch({
    ok: true,
    status: 200,
    json: () => Promise.resolve({ status: 'delivered', image_count: 1 }),
  });
  const result = await postChatMessage('PROJ-1', 'look at this', [
    { media_type: 'image/png', data: 'AAAA' },
  ]);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/sessions/PROJ-1/messages');
  assert.equal(calls[0].init.method, 'POST');
  const body = JSON.parse(calls[0].init.body);
  assert.equal(body.text, 'look at this');
  assert.equal(body.images.length, 1);
  assert.equal(body.images[0].media_type, 'image/png');
  assert.equal(result.ok, true);
});

test('postChatMessage with no images sends an empty images array', async function () {
  const calls = _stubFetch({
    ok: true,
    status: 200,
    json: () => Promise.resolve({}),
  });
  await postChatMessage('PROJ-1', 'hi');
  const body = JSON.parse(calls[0].init.body);
  assert.deepEqual(body.images, []);
});

test('postChatMessage surfaces backend errors', async function () {
  _stubFetch({
    ok: false,
    status: 400,
    statusText: 'Bad Request',
    json: () => Promise.resolve({ error: 'text or images is required' }),
  });
  const result = await postChatMessage('PROJ-1', '', []);
  assert.equal(result.ok, false);
  assert.equal(result.status, 400);
  assert.match(result.error, /required/);
});

test('postChatMessage refuses without a task id', async function () {
  const calls = _stubFetch({ ok: true, json: () => Promise.resolve({}) });
  const result = await postChatMessage('', 'hi', []);
  assert.equal(result.ok, false);
  assert.equal(calls.length, 0);
});


// The composer's context meter used to read its four numbers off
// GET /api/sessions/<id> and discard the rest of the payload — including
// ``recent_events``, which is the WHOLE session transcript rather than a
// bounded tail, with each event's full CLI stream-json ``raw``. It refreshes
// at every turn boundary, so the cost grew with the conversation and peaked
// exactly when the operator was waiting on the next turn.

test('fetchSessionContextUsage hits the dedicated route, not the session record', async () => {
  const calls = _stubFetch({
    ok: true,
    json: () => Promise.resolve({
      used_tokens: 10, limit_tokens: 100, model: 'opus', baseline_tokens: 2,
    }),
  });

  const usage = await fetchSessionContextUsage('T1');

  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/sessions/T1/context-usage');
  assert.equal(usage.used_tokens, 10);
});

test('fetchSessionContextUsage encodes the task id', async () => {
  const calls = _stubFetch({ ok: true, json: () => Promise.resolve({}) });
  await fetchSessionContextUsage('PROJ/1 2');
  assert.equal(calls[0].url, '/api/sessions/PROJ%2F1%202/context-usage');
});

test('fetchSessionContextUsage makes no request without a task', async () => {
  const calls = _stubFetch({ ok: true, json: () => Promise.resolve({}) });
  assert.equal(await fetchSessionContextUsage(''), null);
  assert.equal(calls.length, 0);
});

test('fetchSessionContextUsage REJECTS on a failed request', async () => {
  // Unchanged contract: useContextUsage catches and keeps the previous
  // reading, because a dropped request is not evidence the window emptied.
  _stubFetch({ ok: false, status: 404, statusText: 'Not Found', json: () => Promise.resolve({}) });
  await assert.rejects(() => fetchSessionContextUsage('T1'));
});


// Refreshing a discovery cache is an ACTION — it spawns a CLI subprocess,
// calls the npm registry or the models API, and for the backend probe clears
// a cache global to the whole server process. It used to ride ``?refresh=1``
// on the GET, where a browser prefetch could fire it. Now: POST first, then
// the plain read.

test('fetchAgentVersion(force) POSTs the refresh, then GETs', async () => {
  const calls = _stubFetch({ ok: true, json: () => Promise.resolve({}) });
  await fetchAgentVersion(true, 'claude');

  assert.equal(calls.length, 2);
  assert.equal(calls[0].url, '/api/refresh');
  assert.equal(calls[0].init.method, 'POST');
  assert.equal(JSON.parse(calls[0].init.body).target, 'agent-version');
  // The read that follows carries no refresh flag at all.
  assert.equal(calls[1].url, '/api/agent-version?backend=claude');
});

test('fetchAgentVersion without force makes ONE plain GET', async () => {
  const calls = _stubFetch({ ok: true, json: () => Promise.resolve({}) });
  await fetchAgentVersion(false, 'claude');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/agent-version?backend=claude');
});

test('fetchModels(force) POSTs the refresh, then GETs', async () => {
  const calls = _stubFetch({ ok: true, json: () => Promise.resolve({}) });
  await fetchModels(true);
  assert.equal(calls.length, 2);
  assert.equal(calls[0].url, '/api/refresh');
  assert.equal(JSON.parse(calls[0].init.body).target, 'models');
  assert.equal(calls[1].url, '/api/models');
});

test('fetchModels without force does not refresh', async () => {
  const calls = _stubFetch({ ok: true, json: () => Promise.resolve({}) });
  await fetchModels();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/models');
});

test('the model and effort lists name the agent tab they are for', async () => {
  // The Codex tab offered Claude's models: the lists always came for the
  // configured agent.
  const calls = _stubFetch({ ok: true, json: () => Promise.resolve({}) });
  await fetchModels(false, 'codex');
  await fetchEffortLevels(false, 'codex');
  await fetchEffortLevels();
  assert.deepEqual(calls.map((call) => call.url), [
    '/api/models?backend=codex', '/api/effort-levels?backend=codex', '/api/effort-levels',
  ]);
});

test('refreshAgentBackends POSTs then re-reads', async () => {
  const calls = _stubFetch({ ok: true, json: () => Promise.resolve({}) });
  await refreshAgentBackends();
  assert.equal(calls.length, 2);
  assert.equal(JSON.parse(calls[0].init.body).target, 'agent-backends');
  assert.equal(calls[1].url, '/api/agent-backends');
});

test('a failed refresh still performs the read', async () => {
  // A refresh that fails leaves the cache warm — slightly stale data beats
  // turning a Refresh button into an error dialog.
  let first = true;
  const calls = [];
  globalThis.fetch = function (url, init) {
    calls.push({ url, init });
    if (first) { first = false; return Promise.reject(new Error('offline')); }
    return Promise.resolve({ ok: true, json: () => Promise.resolve({ models: [] }) });
  };
  const body = await fetchModels(true);
  assert.equal(calls.length, 2);
  assert.deepEqual(body, { models: [] });
});


test('fetchPendingPermissions returns the list with its signature', async () => {
  const calls = _stubFetch({
    ok: true, status: 200,
    headers: { get: (name) => (name === 'etag' ? '"abc"' : null) },
    json: () => Promise.resolve({ pending: [{ request_id: 'r1' }] }),
  });
  const body = await fetchPendingPermissions();
  assert.deepEqual(body, { pending: [{ request_id: 'r1' }], signature: '"abc"' });
  assert.equal(calls[0].url, '/api/permissions/pending');
  assert.equal(calls[0].init.headers, undefined);
});

test('fetchPendingPermissions sends the signature and reads a 304 as unchanged', async () => {
  const calls = _stubFetch({ ok: false, status: 304, json: () => Promise.reject(new Error('no body')) });
  const body = await fetchPendingPermissions('"abc"');
  assert.deepEqual(body, { unchanged: true });
  assert.equal(calls[0].init.headers['If-None-Match'], '"abc"');
});


test('task status uses the selected session and sends only the configured state', async () => {
  const choices = ['Open', 'To Verify', 'Done'];
  const calls = _stubFetchResponses([
    { ok: true, json: async () => ({ choices }) },
    { ok: true, json: async () => ({ ticket_state: 'To Verify' }) },
    { ok: false, status: 502, json: async () => ({ error: 'Tracker offline' }) },
  ]);
  assert.deepEqual(await fetchTicketStateChoices('ID 1'), { choices });
  assert.equal((await changeTicketState('ID 1', 'To Verify')).body.ticket_state, 'To Verify');
  assert.equal((await changeTicketState('ID 1', 'Done')).error, 'Tracker offline');
  for (const call of calls) { assert.equal(call.url, '/api/sessions/ID%201/ticket-state'); }
  assert.equal(calls[1].init.method, 'POST');
  assert.deepEqual(JSON.parse(calls[1].init.body), { state: 'To Verify' });
});

test('handOverTask: their kato waits for them unless the call says false', async () => {
  const calls = _stubFetch({ ok: true, status: 200, json: async () => ({ status: 'handed_over' }) });
  await handOverTask('UNA-1', 'jane', 'Jane Doe');
  await handOverTask('UNA-1', 'jane', 'Jane Doe', { waitForThem: false });
  await handOverTask('UNA-1', 'jane', 'Jane Doe', { waitForThem: undefined });
  assert.equal(calls[0].url, '/api/sessions/UNA-1/handover');
  assert.deepEqual(JSON.parse(calls[0].init.body), { handle: 'jane', name: 'Jane Doe', wait_for_them: true });
  assert.equal(JSON.parse(calls[1].init.body).wait_for_them, false);
  assert.equal(JSON.parse(calls[2].init.body).wait_for_them, true);
  assert.deepEqual(await handOverTask('', 'jane'), { ok: false, error: 'no task id' });
});

test('proposePlanQueue: split instructions go only with a split of plan.md', async () => {
  const calls = _stubFetch({ ok: true, status: 202, json: async () => ({ plan_id: 'p1' }) });
  await proposePlanQueue('UNA-1', { splitInstructions: '  At most 3 tasks.\n' });
  await proposePlanQueue('UNA-1', { splitInstructions: '   ' });
  await proposePlanQueue('UNA-1', { splitFolder: 'tasks', splitInstructions: 'merge them' });
  await proposePlanQueue('UNA-1');
  assert.equal(calls[0].url, '/api/sessions/UNA-1/plan-queue');
  assert.deepEqual(JSON.parse(calls[0].init.body), { split_instructions: 'At most 3 tasks.' });
  assert.deepEqual(JSON.parse(calls[1].init.body), {});
  assert.deepEqual(JSON.parse(calls[2].init.body), { split_folder: 'tasks' });  // kept as written
  assert.deepEqual(JSON.parse(calls[3].init.body), {});
});

test('updateTaskSource: one repository goes in the body; none means every one', async () => {
  const calls = _stubFetch({ ok: true, status: 200, json: async () => ({ updated: true }) });
  await updateTaskSource('UNA-1', 'ob-love-admin-client');
  await updateTaskSource('UNA-1');
  assert.equal(calls[0].url, '/api/sessions/UNA-1/update-source');
  assert.equal(calls[0].init.method, 'POST');
  assert.deepEqual(JSON.parse(calls[0].init.body), { repository_id: 'ob-love-admin-client' });
  assert.equal(calls[1].init.method, 'POST');
  assert.equal(calls[1].init.body, undefined);  // the header's button: the whole task
});
