import { refreshCache, REFRESH_TARGET } from './utils/refreshCache.js';
import { uiBuildStore, UI_BUILD_HEADER } from './stores/uiBuildStore.js';

import { AGENT_SESSION_ID } from './constants/sessionFields.js';

// The message a failed response should raise: the server's own ``error`` when
// it sent one, else the bare status line.
async function errorFromResponse(response) {
  try {
    const body = await response.json();
    if (body && body.error) { return String(body.error); }
  } catch (_) { /* fall through with status text */ }
  return `${response.status} ${response.statusText}`;
}

async function fetchJson(url, { timeoutMs = 0 } = {}) {
  // Optional hard timeout: without it a hung endpoint keeps the promise
  // pending forever, and any caller keyed on "have I loaded yet?" (e.g. the
  // publish-state poll behind the git buttons) gets stuck showing a loading
  // state indefinitely instead of surfacing an error and retrying.
  const controller = timeoutMs > 0 && typeof AbortController !== 'undefined'
    ? new AbortController() : null;
  // Its own reason, not the browser's: an abort with none reads "signal is
  // aborted without reason" (WebView2), which tells the operator nothing.
  const timer = controller && typeof window !== 'undefined'
    ? window.setTimeout(
      () => controller.abort(new Error(`no answer within ${Math.round(timeoutMs / 1000)}s`)),
      timeoutMs,
    ) : null;
  try {
    const response = await fetch(url, {
      cache: 'no-store',
      ...(controller ? { signal: controller.signal } : {}),
    });
    // Every read through here doubles as "which UI build is on disk now" —
    // the session list polls every few seconds, so a rebuilt bundle is
    // noticed without a request of its own. Optional chaining because test
    // doubles hand back a bare ``{ ok, json }``.
    uiBuildStore.observe(response.headers?.get?.(UI_BUILD_HEADER));
    if (!response.ok) {
      throw new Error(await errorFromResponse(response));
    }
    return await response.json();
  } finally {
    if (timer) { window.clearTimeout(timer); }
  }
}

// Standard envelope: ``{ ok, status, body }`` on a completed request,
// ``{ ok: false, error }`` when fetch itself throws (network down, etc.).
async function requestEnvelope(url, init) {
  try {
    const response = await fetch(url, init);
    const body = await response.json().catch(() => ({}));
    return { ok: response.ok, status: response.status, body };
  } catch (err) {
    return { ok: false, error: String(err) };
  }
}

// POST/DELETE/etc. helper: adds the JSON content-type header +
// serialized body, then delegates to requestEnvelope.
function postEnvelope(url, jsonBody, method = 'POST') {
  return requestEnvelope(url, {
    method,
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(jsonBody),
  });
}

// Drain a completed response into the "strict" envelope shape:
// ``{ ok: true, body }`` on a 2xx, ``{ ok: false, status, error }``
// on a non-2xx. Shared by ``requestEnvelopeStrict`` and the bespoke
// ``fetchAllAssignedTasks`` (which can't use the wrapper directly —
// it owns the fetch so it can bound it with an AbortController).
async function strictEnvelopeFrom(response) {
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    return { ok: false, status: response.status, error: body.error || response.statusText };
  }
  return { ok: true, body };
}

// "Strict" envelope used by the list/fetch endpoints: ``{ ok: true, body }``
// on success, ``{ ok: false, status, error }`` on a non-2xx response, and
// ``{ ok: false, error }`` when fetch throws.
async function requestEnvelopeStrict(url, init) {
  try {
    const response = await fetch(url, init);
    return strictEnvelopeFrom(response);
  } catch (err) {
    return { ok: false, error: String(err) };
  }
}

export function fetchSessionList(signature = '') {
  return fetchConditionalJson('/api/sessions', signature);
}

// Tokens each task has consumed, read from the agent's own transcripts on the
// host. Returns ``{ tasks: [{ task_id, summary, status, usage, … }], totals,
// … }``. A big first read can take a few seconds, so callers get a hard
// timeout instead of a promise that never settles.
export function fetchUsage() {
  return fetchJson('/api/usage', { timeoutMs: 120000 });
}

// The release notes as Settings point at them: ``{ enabled, path, exists,
// markdown, google: { wanted, document_id, last_synced_at, error } }``.
export function fetchSkills() {
  return fetchJson('/api/skills', { timeoutMs: 30000 });
}

// ``confirmed`` only after the operator accepted the ``reasons`` of a 409.
export function addSkill(url, confirmed = false) {
  return postEnvelope('/api/skills', { url, confirmed });
}

export function updateSkill(name, confirmed = false) {
  return postEnvelope(`/api/skills/${encodeURIComponent(name)}/update`, { confirmed });
}

export function removeSkill(name) {
  return requestEnvelope(`/api/skills/${encodeURIComponent(name)}`, { method: 'DELETE' });
}

export function fetchLidAwake() {
  return fetchJson('/api/lid-awake');
}

export function fetchReleaseNotes() {
  return fetchJson('/api/release-notes', { timeoutMs: 30000 });
}

// "Sync now": copy the release notes into the Google Doc at once. Answers the
// copy's new state, or an error envelope when the copy is off in Settings.
export function syncReleaseNotes() {
  return postEnvelope('/api/release-notes/sync', {});
}

// Every unanswered permission ask across ALL live sessions (not just the
// focused tab's SSE stream) — so the modal can pop no matter which task is
// in view. Returns ``{ pending: [{ task_id, type, request_id, request, … }],
// signature }``.
//
// ``signature``: the one from the answer the caller still holds. An unchanged
// list then comes back as ``{ unchanged: true }`` with no body — the store
// polls every 1.5s, and a waiting Write ask carries the whole file.
export async function fetchPendingPermissions(signature = '') {
  const result = await fetchConditionalJson('/api/permissions/pending', signature);
  if (result.unchanged) { return { unchanged: true }; }
  return { ...result.payload, signature: result.etag };
}

// Backend-owned remembered "Allow always" / "Deny always" decisions —
// the browser holds no copy of its own (kato_core_lib/helpers/
// tool_decision_store.py is the sole source of truth; the server
// auto-resolves a matching pending ask before it's ever surfaced here).
// Returns ``{ decisions: [{tool_name, command_signature, allow}, …] }``.
export function fetchToolDecisions() {
  return requestEnvelope('/api/tool-decisions');
}

export function forgetToolDecision(toolName, commandSignature = '') {
  return postEnvelope('/api/tool-decisions/forget', {
    tool_name: toolName,
    command_signature: commandSignature,
  });
}

export function setToolDecision(toolName, commandSignature, allow) {
  return postEnvelope('/api/tool-decisions/set', {
    tool_name: toolName,
    command_signature: commandSignature,
    allow: !!allow,
  });
}

export function clearToolDecisions() {
  return postEnvelope('/api/tool-decisions/clear', {});
}

export function fetchSafetyState() {
  return fetchJson('/api/safety');
}

// Setup mode — did kato boot unconfigured (``setup_mode``), and is the config
// complete right now (``needs_config`` / ``missing``). Drives the first-run
// wizard gate (see useConfigStatus + SetupModeGate). Evaluated live across
// env > settings.json, so saving in the wizard clears items here
// without a restart.
export function fetchConfigStatus() {
  return fetchJson('/api/config-status');
}

// ``?backend=`` — the agent a request is about (the tab on show): its CLI
// version, its model and effort lists. '' = the configured one.
function forBackend(path, backend) {
  return backend ? `${path}?backend=${encodeURIComponent(backend)}` : path;
}

export async function fetchAgentVersion(force = false, backend = '') {
  // ``force`` re-probes the host CLI server-side (banner/upgrade button reflect
  // a CLI or settings change with no kato restart) — a POST, because probing
  // runs ``<binary> --version`` and calls the npm registry. See refreshCache.
  // ``backend`` scopes the answer to the agent the operator is looking at —
  // each tab has its own CLI and its own "out of date".
  if (force) { await refreshCache(REFRESH_TARGET.AGENT_VERSION); }
  return fetchJson(forBackend('/api/agent-version', backend));
}

export function upgradeAgentCli(backend = '') {
  // STARTS the upgrade and returns immediately; ``body`` is the first progress
  // snapshot. Poll fetchAgentUpgradeStatus for the bar + live output.
  return postEnvelope('/api/agent-version/upgrade', backend ? { backend } : {});
}

// Quick start — the first run that finds what it can and asks only the rest
// (quick_start_routes.py). Installing Claude Code is upgradeAgentCli('claude').
export function fetchQuickStart() {
  return fetchJson('/api/setup/quick-start');
}

export function fetchQuickStartChecks(agent) {
  return fetchJson(`/api/setup/quick-start/checks?agent=${encodeURIComponent(agent || '')}`);
}

// How much of an agent's plan is left and when it resets (Codex), or where to
// look (agents that keep it to themselves).
export function fetchAgentPlanLimits(backend) {
  return fetchJson(`/api/agents/${encodeURIComponent(backend || '')}/plan-limits`);
}

export function saveQuickStart({ agent, folder, create = false }) {
  return postEnvelope('/api/setup/quick-start', { agent, folder, create: create === true });
}

export function startClaudeSignIn() {
  return postEnvelope('/api/setup/claude-sign-in', {});
}

export function fetchClaudeSignIn() {
  return fetchJson('/api/setup/claude-sign-in');
}

export function sendClaudeSignInCode(code) {
  return postEnvelope('/api/setup/claude-sign-in/code', { code });
}

export function cancelClaudeSignIn() {
  return postEnvelope('/api/setup/claude-sign-in/cancel', {});
}

// The computer's own "choose a folder" dialog, opened by kato (folder_dialog_routes.py).
// Waits while the operator chooses: { path } | { cancelled: true }.
export function chooseFolderNatively({ start = '', prompt = '' } = {}) {
  return postEnvelope('/api/fs/choose-folder', { start, prompt });
}

export function openGitInstaller() {
  return postEnvelope('/api/setup/install-git', {});
}

export function fetchAgentUpgradeStatus() {
  // Progress snapshot of the in-flight (or last) upgrade:
  // { state, percent, step, command, lines, ok, message, version_before,
  //   version_after }. The job lives server-side, so this re-attaches after a
  // reload instead of losing a run that's still going.
  return fetchJson('/api/agent-version/upgrade');
}

// Settings drawer — currently exposes ``repository_root_path`` only.
// The shape ``{ ok, body }`` matches what fetchTaskComments returns
// so the drawer doesn't need a special-cased fetch wrapper.
export function fetchSettings() {
  return requestEnvelope('/api/settings');
}

export function updateSettings(payload) {
  return postEnvelope('/api/settings', payload || {});
}


// Task providers — where tickets live + which kato polls
// (KATO_ISSUE_PLATFORM). Has an active selector.
export function fetchTaskProviders() {
  return requestEnvelope('/api/task-providers');
}

export function updateTaskProvider(payload) {
  return postEnvelope('/api/task-providers', payload || {});
}

// Reach the ticket system with the settings saved right now: ``{ ok,
// platform, error }``. kato's own validation query, run by the server.
// kato's one apply-and-recheck (connection_routes.py): after a good test or a
// save, the saved connection settings are put to work (kato restarts with them)
// or kato's own check runs again — the banner follows its outcome.
export function recheckConnections({ agentOnly = false } = {}) {
  return postEnvelope('/api/connections/recheck', agentOnly ? { agent_only: true } : {});
}

// A git host's "Test connection": the form's values, BEFORE Save, asked of
// that host for a few of your repositories there.
export function testGitHostConnection({ provider, fields = {} }) {
  return postEnvelope('/api/git-providers/test', { provider, fields });
}

// No argument: the settings saved right now (the setup wizard). ``{ platform,
// fields }``: what the Settings form holds, tested BEFORE Save.
export function testTrackerConnection({ platform = '', fields = {} } = {}) {
  return postEnvelope('/api/setup/test-tracker-connection', platform ? { platform, fields } : {});
}

// Credentials for `provider` that already exist on this machine (gh/glab
// login, git credential helper, env var) — so the operator can connect
// without minting and pasting an API token. Never returns the token
// itself, only which sources work.
export function fetchCredentialSources(provider) {
  return requestEnvelope(
    `/api/credential-sources?provider=${encodeURIComponent(provider || '')}`,
  );
}

// Git hosts — credentials kato uses to clone / push / open PRs.
// NO active selector (host inferred from repo remote URLs).
export function fetchGitProviders() {
  return requestEnvelope('/api/git-providers');
}

export function updateGitProvider(payload) {
  return postEnvelope('/api/git-providers', payload || {});
}

// Schema-driven "all settings" tabs (General, Claude agent, Sandbox,
// Security scanner, Email & Slack, OpenHands, Docker/infra, AWS).
// One GET returns the whole schema + resolved values; POST writes a
// {KEY: value} map (server-side whitelisted to the schema).
export function fetchAllSettings() {
  return requestEnvelope('/api/all-settings');
}

export function updateAllSettings(updates) {
  return postEnvelope('/api/all-settings', { updates: updates || {} });
}

export function fetchActionGuardAudit(limit = 200) {
  return requestEnvelope(`/api/action-guard/audit?limit=${limit}`);
}

export function fetchAwaitingPushApproval(taskId) {
  if (!taskId) {
    return Promise.resolve({ awaiting_push_approval: false });
  }
  return fetchJson(
    `/api/sessions/${encodeURIComponent(taskId)}/awaiting-push-approval`,
  );
}

export function approveTaskPush(taskId) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return requestEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/approve-push`,
    { method: 'POST' },
  );
}

export function fetchTaskPublishState(taskId) {
  if (!taskId) {
    return Promise.resolve({
      has_workspace: false, has_changes_to_push: false,
    });
  }
  // Bounded: drives the git buttons' enabled state, so it must never hang
  // "loading…" forever — on timeout it rejects and the UI shows the error.
  // Local-only on the backend (no provider call), so this is fast; the PR
  // check is a SEPARATE fetch (fetchTaskPullRequestState).
  return fetchJson(
    `/api/sessions/${encodeURIComponent(taskId)}/publish-state`,
    { timeoutMs: 8000 },
  );
}

// What deleting the task's workspace would lose: ``{repositories: [{
// repository_id, changed_files, unpushed_commits}], unchecked: [{
// repository_id, error}]}``. Asked when the tab's ✕ is pressed, before the
// delete dialog opens. Local git only; the server gives up on a clone at 15s,
// so this waits a little longer. A rejection means "could not check".
export function fetchTaskUnpushedWork(taskId) {
  return fetchJson(
    `/api/sessions/${encodeURIComponent(taskId)}/unpushed-work`,
    { timeoutMs: 20000 },
  );
}

// PR-existence for the task's Pull-request button + "open PR" link. A
// SEPARATE fetch from publish-state so a slow provider (429 retry backoff)
// can never freeze the git buttons — worst case only the PR button/link is
// briefly stale. Bounded; the caller keeps the git buttons usable even if
// this rejects.
export function fetchTaskPullRequestState(taskId) {
  if (!taskId) {
    return Promise.resolve({
      has_pull_request: false, pull_request_urls: [],
    });
  }
  return fetchJson(
    `/api/sessions/${encodeURIComponent(taskId)}/pull-request-state`,
    { timeoutMs: 8000 },
  );
}

// A task's own definition: ``{task_id, summary, description}`` — the title
// and description it was created with (a ticket's, or the New task form's).
export function fetchTaskDefinition(taskId) {
  return requestEnvelope(`/api/sessions/${encodeURIComponent(taskId)}/task-definition`, { cache: 'no-store' });
}

const TICKET_STATE = 'ticket-state';

export function fetchTicketStateChoices(taskId) {
  return fetchJson(`/api/sessions/${encodeURIComponent(taskId)}/${TICKET_STATE}`, { timeoutMs: 10000 });
}

export function changeTicketState(taskId, state) {
  return postSession(taskId, TICKET_STATE, { state });
}

// Content (grep) search across the task's workspace repos. Returns
// { matches: [{repo_id, path, line, text}], truncated, query }.
export function searchTaskWorkspaceContent(taskId, query) {
  const q = String(query || '').trim();
  if (!taskId || !q) {
    return Promise.resolve({ matches: [], truncated: false, query: q });
  }
  return fetchJson(
    `/api/sessions/${encodeURIComponent(taskId)}/search?q=${encodeURIComponent(q)}`,
  );
}

export function pushTask(taskId) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return requestEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/push`,
    { method: 'POST' },
  );
}

export function pullTask(taskId) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return requestEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/pull`,
    { method: 'POST' },
  );
}

// Fetch + merge each clone's default branch into the task branch.
// A conflicted merge is a 200 with ``has_conflicts: true`` — the
// caller surfaces it + tells the chat agent to resolve the markers.
export function mergeDefaultBranch(taskId) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return requestEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/merge-default-branch`,
    { method: 'POST' },
  );
}

// ``repositoryId``: only that repository (the Changes tab's per-repo button);
// '' = every repository of the task (the header's button).
export function updateTaskSource(taskId, repositoryId = '') {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  const url = `/api/sessions/${encodeURIComponent(taskId)}/update-source`;
  if (repositoryId) { return postEnvelope(url, { repository_id: repositoryId }); }
  return requestEnvelope(url, { method: 'POST' });
}

export function stopTaskSourceUpdate(taskId) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return requestEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/update-source/stop`,
    { method: 'POST' },
  );
}

// Diff-tab review comments: list / create / resolve / reopen /
// delete + sync from the source git platform.
// Every comment on the task, deliberately UNSCOPED.
//
// One fetch feeds the file-tree badges, the diff-pane threads, the editor
// threads and the chat tint, so narrowing it per-repo would mean four
// surfaces each asking for their own slice. The route still accepts ``?repo``
// (and the store still has ``list_for_repo`` behind it) — there is simply no
// caller for it, and this signature used to carry a ``repoId`` parameter that
// the one call site never passed.
export function fetchTaskComments(taskId) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return requestEnvelopeStrict(
    `/api/sessions/${encodeURIComponent(taskId)}/comments`,
  );
}

export function createTaskComment(taskId, comment) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/comments`,
    comment || {},
  );
}

export function resolveTaskComment(taskId, commentId) {
  if (!taskId || !commentId) { return { ok: false, error: 'no ids' }; }
  return requestEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/comments/${encodeURIComponent(commentId)}/resolve`,
    { method: 'POST' },
  );
}

export function markTaskCommentAddressed(taskId, commentId, addressedSha = '') {
  if (!taskId || !commentId) { return { ok: false, error: 'no ids' }; }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/comments/${encodeURIComponent(commentId)}/addressed`,
    { addressed_sha: addressedSha },
  );
}

export function reopenTaskComment(taskId, commentId) {
  if (!taskId || !commentId) { return { ok: false, error: 'no ids' }; }
  return requestEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/comments/${encodeURIComponent(commentId)}/reopen`,
    { method: 'POST' },
  );
}

export function retryTaskComment(taskId, commentId) {
  // Re-run a FAILED comment-run: the backend re-queues it and dispatches
  // immediately when the agent is idle.
  if (!taskId || !commentId) { return { ok: false, error: 'no ids' }; }
  return requestEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/comments/${encodeURIComponent(commentId)}/retry`,
    { method: 'POST' },
  );
}

export function deleteTaskComment(taskId, commentId) {
  if (!taskId || !commentId) { return { ok: false, error: 'no ids' }; }
  return requestEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/comments/${encodeURIComponent(commentId)}`,
    { method: 'DELETE' },
  );
}

// Edit a queued local comment. ``body`` and ``katoStatus`` are both
// optional — the inline edit UI sends ``{katoStatus: 'editing'}`` when
// the operator opens the editor (so the agent skips the comment), then
// ``{body, katoStatus: 'queued'}`` on save or ``{katoStatus: 'queued'}``
// on cancel.
export function editTaskComment(taskId, commentId, { body, katoStatus } = {}) {
  if (!taskId || !commentId) { return { ok: false, error: 'no ids' }; }
  const payload = {};
  if (typeof body === 'string') { payload.body = body; }
  if (katoStatus) { payload.kato_status = katoStatus; }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/comments/${encodeURIComponent(commentId)}/edit`,
    payload,
  );
}

// Every task assigned to the configured kato user — open, in
// progress, in review, done. Drives the left-panel "+ Add task"
// picker.
//
// We bound the wait with an AbortController. The endpoint
// synchronously calls into YouTrack / Jira; if the ticket platform
// is slow, rate-limited, or down, the modal would otherwise sit
// on "Loading tasks…" indefinitely. After the timeout we surface
// a short, operator-actionable error instead.
export async function fetchAllAssignedTasks({ timeoutMs = 30_000 } = {}) {
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  const timeoutHandle = controller && typeof window !== 'undefined'
    ? window.setTimeout(() => controller.abort(), timeoutMs)
    : null;
  try {
    const response = await fetch(
      '/api/tasks',
      controller ? { signal: controller.signal } : undefined,
    );
    return strictEnvelopeFrom(response);
  } catch (err) {
    if (err && err.name === 'AbortError') {
      return {
        ok: false,
        error: `ticket platform did not respond within ${Math.round(timeoutMs / 1000)}s `
             + '— check kato logs and the YouTrack/Jira connection',
      };
    }
    return { ok: false, error: String(err) };
  } finally {
    if (timeoutHandle !== null) { window.clearTimeout(timeoutHandle); }
  }
}

// Adopt an existing assigned task — provision the workspace + clone
// every repo the task touches. No agent spawn; operator drives that
// from the chat tab once the workspace lands.
export function adoptTask(taskId) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return requestEnvelope(
    `/api/tasks/${encodeURIComponent(taskId)}/adopt`,
    { method: 'POST' },
  );
}

// Create a task in kato itself (no tracker) from the "New task" tab:
// ``{ summary, description, repositories, start_mode, model, effort }``.
// 202 ``{ task_id }`` — the tab exists at once; the clone and the agent's
// first turn follow in the background. 400 / 403 say what to fix.
//
// ``files`` (documents attached while drafting — a spec, a CSV, a PDF) go
// multipart, as ``payload`` (this same body, stringified) plus one
// ``attachments`` field per file: megabytes as base64 JSON would be a third
// larger for no benefit, same reasoning as ``uploadAttachment``. No files
// (the common case) keeps the plain JSON POST unchanged.
export function saveTaskDependencies(taskId, dependsOn) {
  return postEnvelope(`/api/sessions/${encodeURIComponent(taskId)}/dependencies`, { depends_on: dependsOn }, 'PUT');
}

export function createLocalTask(body, files = []) {
  if (!files || files.length === 0) {
    return postEnvelope('/api/local-tasks', body || {});
  }
  const form = new FormData();
  form.append('payload', JSON.stringify(body || {}));
  for (const file of files) {
    form.append('attachments', file, file.name);
  }
  return requestEnvelope('/api/local-tasks', { method: 'POST', body: form });
}

// Recent commits on a repo's task branch (newest first). Drives the
// Files-tab per-repo "view commit" dropdown. ``limit`` is optional
// (server caps it at 200); ``repoId`` is required.
export function fetchRepoCommits(taskId, repoId, { limit = 50 } = {}) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  if (!repoId) { return { ok: false, error: 'no repo id' }; }
  const params = new URLSearchParams({ repo: repoId, limit: String(limit) });
  return requestEnvelopeStrict(
    `/api/sessions/${encodeURIComponent(taskId)}/commits?${params}`,
  );
}

// Unified diff for a single commit on a repo. ``react-diff-view``'s
// parser eats the same shape ``/diff`` returns.
export function fetchRepoCommitDiff(taskId, repoId, sha) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  if (!repoId) { return { ok: false, error: 'no repo id' }; }
  if (!sha) { return { ok: false, error: 'no sha' }; }
  const params = new URLSearchParams({ repo: repoId, sha });
  return requestEnvelopeStrict(
    `/api/sessions/${encodeURIComponent(taskId)}/commit?${params}`,
  );
}


// Add any task repositories missing from the workspace. Pure additive
// — repos already cloned, and repos no longer on the task, stay on
// disk untouched. The Files-tab sync icon calls this when the
// operator's added a ``kato:repo:<name>`` tag in YouTrack and wants
// kato to fetch the new repo without re-running the whole task.
export function syncTaskRepositories(taskId) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return requestEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/sync-repositories`,
    { method: 'POST' },
  );
}

// List every repository in kato's inventory (the chooser source for
// "+ Add repository"). The picker filters out repos already on the
// task UI-side so the same payload can power other chooser UIs.
export async function fetchInventoryRepositories() {
  const result = await requestEnvelopeStrict('/api/repositories');
  // This endpoint's error shape omits ``status`` — strip it back off.
  if (!result.ok) { return { ok: false, error: result.error }; }
  return result;
}

// Tag the task with ``kato:repo:<id>`` for each repository and clone them into
// the workspace together. Atomic from the operator's perspective: one click,
// one toast, both halves done. Answers ``{ repositories, rejected, sync }``.
export function addTaskRepositories(taskId, repositoryIds) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  const ids = (repositoryIds || []).filter(Boolean);
  if (!ids.length) { return { ok: false, error: 'no repository id' }; }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/add-repository`,
    { repository_ids: ids },
  );
}

// Answers ``{ branch, renamed }``, or a refusal with its reason (409) once the
// branch has reached a remote.
export function renameTaskBranch(taskId, branch) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/rename-branch`,
    { branch },
  );
}

// "Hand over": may this task go to someone else ({available, reason}, no
// tracker call), who it can go to, and handing it over.
function handoverUrl(taskId, suffix = '') {
  return `/api/sessions/${encodeURIComponent(taskId)}/handover${suffix}`;
}

export function fetchHandoverAvailability(taskId) {
  return fetchJson(handoverUrl(taskId), { timeoutMs: 10000 });
}

export function fetchHandoverUsers(taskId) {
  return requestEnvelope(handoverUrl(taskId, '/users'), { method: 'GET' });
}

// ``waitForThem: false`` — the picker's "Their kato waits for them", unticked:
// their kato starts on it by itself (kato:wait-editing is taken off, never
// added). Only an explicit false; the server reads it the same way.
export function handOverTask(taskId, handle, name, { waitForThem = true } = {}) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return postEnvelope(handoverUrl(taskId), { handle, name, wait_for_them: waitForThem !== false });
}

export function finishTask(taskId) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return requestEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/finish`,
    { method: 'POST' },
  );
}

export function createTaskPullRequest(taskId) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return requestEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/pull-request`,
    { method: 'POST' },
  );
}

export async function fetchModels(force = false, backend = '') {
  // ``force`` bypasses the server-side discovery cache so a refresh updates the
  // model labels (e.g. after a CLI upgrade) without a kato restart.
  // A forced re-probe is a POST (it spawns a subprocess and calls the models
  // API); the read that follows is still a plain GET. See refreshCache.
  if (force) { await refreshCache(REFRESH_TARGET.MODELS); }
  return fetchJson(forBackend('/api/models', backend));
}

// Live OpenRouter catalogue for the settings model-field autocomplete. Parallels
// fetchModels() (same ``{models}`` shape, ``/api/<x>/models`` route). Best-effort:
// a failed fetch yields an empty list so the field stays usable as free text.
export function fetchOpenRouterModels() {
  return fetchModelSuggestions('/api/openrouter/models');
}

// Every Claude model the settings model fields can suggest: the aliases (the
// newest of each family) and each pinned version kato knows this account has
// (``claude-sonnet-4-6``) — an older plan runs an older model, and typing its
// name was the only way. Free text still works.
export function fetchClaudeModels() {
  return fetchModelSuggestions('/api/claude/models');
}

// A settings field's ``{models: [{id, label}]}`` suggestions; [] when the
// request fails, so the field stays usable as free text.
function fetchModelSuggestions(url) {
  return fetchJson(url)
    .then((data) => (data && Array.isArray(data.models) ? data.models : []))
    .catch(() => []);
}

// Composer draft (in-progress prompt: text + pasted images) persisted
// server-side at <workspace>/.kato-prompts.json — survives refresh, a different
// browser, and task switches. Best-effort: a failed read yields an empty draft.
export function fetchDraft(taskId) {
  if (!taskId) { return Promise.resolve({ text: '', images: [] }); }
  return fetchJson(`/api/sessions/${encodeURIComponent(taskId)}/draft`)
    .catch(() => ({ text: '', images: [] }));
}

export function saveDraft(taskId, draft) {
  if (!taskId) { return Promise.resolve({ ok: false }); }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/draft`,
    draft,
  );
}

// Save a file too large to inline into the prompt. It lands in the task
// workspace and the composer references its PATH, so the agent reads it with
// its own tools instead of receiving a truncated copy in its context.
// Multipart rather than JSON: these are megabytes, and base64 would inflate
// them by a third for no benefit.
export function uploadAttachment(taskId, file) {
  if (!taskId || !file) {
    return Promise.resolve({ ok: false, error: 'no task or file' });
  }
  const form = new FormData();
  form.append('file', file, file.name);
  return fetch(
    `/api/sessions/${encodeURIComponent(taskId)}/attachments`,
    { method: 'POST', body: form },
  )
    .then((response) => response.json())
    .catch((error) => ({ ok: false, error: String(error?.message || error) }));
}

export function fetchSessionModel(taskId) {
  if (!taskId) { return Promise.resolve({ model: '' }); }
  return fetchJson(`/api/sessions/${encodeURIComponent(taskId)}/model`);
}

export function setSessionModel(taskId, modelId) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/model`,
    { model: modelId },
  );
}

export function fetchEffortLevels(_force = false, backend = '') {
  // { levels: [...], default: '' } — levels discovered from the agent CLI.
  return fetchJson(forBackend('/api/effort-levels', backend));
}

export function fetchSessionEffort(taskId) {
  if (!taskId) { return Promise.resolve({ effort: '' }); }
  return fetchJson(`/api/sessions/${encodeURIComponent(taskId)}/effort`);
}

export function setSessionEffort(taskId, effort) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/effort`,
    { effort: effort || '' },
  );
}

// Plan-mode had its own boolean pair here (fetchSessionPlanMode /
// setSessionPlanMode) until Plan became one entry in the composer's modes
// picker. Use ``fetchSessionAgentMode`` / ``setSessionAgentMode`` below and
// compare against ``'plan'`` — one value, one endpoint, no second copy of the
// same state to keep in step.

function backgroundJobEndpoint(job, action) {
  const query = new URLSearchParams({ [AGENT_SESSION_ID]: job.sessionId });
  return `background-jobs/${encodeURIComponent(job.taskId)}/${action}?${query}`;
}

export function fetchToolOutput(taskId, toolId) {
  return fetchJson(`/api/sessions/${encodeURIComponent(taskId)}/tool-output/${encodeURIComponent(toolId)}`,
    { timeoutMs: 8000 });
}

export function fetchBackgroundOutput(taskId, job) {
  const endpoint = backgroundJobEndpoint(job, 'output');
  return fetchJson(`/api/sessions/${encodeURIComponent(taskId)}/${endpoint}`, { timeoutMs: 8000 });
}

export function stopBackgroundJob(taskId, job) {
  return postSession(taskId, backgroundJobEndpoint(job, 'stop'));
}

// Context-window usage for a task's live session:
// ``{ used_tokens, limit_tokens, model }``. Zeros mean "unknown" (no live
// session yet, or a model kato can't size) — the meter renders that as
// unknown rather than as 0% used.
export function fetchSessionContextUsage(taskId) {
  if (!taskId) { return Promise.resolve(null); }
  // A dedicated route, not ``/api/sessions/<id>`` with the rest thrown away.
  // That record carries ``recent_events`` — the WHOLE session transcript, not
  // a bounded tail — and this fires on mount, on task switch and at every turn
  // boundary, so the meter's four numbers were costing the entire conversation
  // exactly when it was longest.
  // Rejects on a failed request, exactly as before — useContextUsage catches
  // and keeps the previous reading, because a dropped request is not evidence
  // the context window emptied.
  return fetchJson(`/api/sessions/${encodeURIComponent(taskId)}/context-usage`)
    .then((payload) => payload || null);
}

// The task's agent MODE — the literal ``--permission-mode`` kato spawns the
// session with ('' = kato's configured default). Plan is one of the modes,
// so this supersedes the plan-mode pair above for the composer's picker.
// Persisted per task server-side (survives restart) and applied on the next
// (re)spawn, which RESUMES the same Claude session.
// Remote Control — hand this task's live Claude session to claude.ai / the
// Claude app so the conversation can be picked up on another device.
// ``{ supported, enabled, live, session_url, connect_url }``: ``enabled`` is
// the operator's persisted preference, ``live`` whether a running subprocess
// is bridged right now. They differ legitimately — an idle tab has no
// subprocess, so nothing is bridged until the next message respawns it.
export function fetchSessionRemoteControl(taskId) {
  if (!taskId) {
    return Promise.resolve({ supported: false, enabled: false, live: false });
  }
  return fetchJson(`/api/sessions/${encodeURIComponent(taskId)}/remote-control`);
}

export function setSessionRemoteControl(taskId, enabled) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/remote-control`,
    { enabled: !!enabled },
  );
}

export function fetchSessionAgentMode(taskId) {
  if (!taskId) { return Promise.resolve({ mode: '' }); }
  return fetchJson(`/api/sessions/${encodeURIComponent(taskId)}/agent-mode`);
}

export function setSessionAgentMode(taskId, mode) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/agent-mode`,
    { mode: String(mode ?? '') },
  );
}

// Drop the ``kato:wait-planning`` hold without leaving kato for the tracker.
// The server removes the TAG and then clears the hold — clearing only the
// local record would re-hold the task on the next scan.
export function releasePlanningHold(taskId) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/planning-hold/release`, {},
  );
}

// The agent's captured plan (``<workspace>/plan.md``), written whenever
// the agent presents a plan via ExitPlanMode while in plan mode. Returns
// ``{ exists, content, mtime }``; ``mtime`` lets the caller detect a NEW
// plan (auto-open the centre pane only on a strictly-newer plan, never on
// every poll). Always resolves — empty payload for no plan / no task.
// ``knownMtime``: the timestamp of the plan the caller already holds. The plan
// is polled every five seconds but only changes when the agent presents a new
// one, so a match comes back as ``{unchanged: true}`` with no content — up to
// 33 KB a tick of text the pane already had.
export function fetchSessionPlan(taskId, { knownMtime = 0 } = {}) {
  if (!taskId) { return Promise.resolve({ exists: false, content: '', mtime: 0 }); }
  const query = knownMtime
    ? `?known_mtime=${encodeURIComponent(String(knownMtime))}`
    : '';
  return fetchJson(`/api/sessions/${encodeURIComponent(taskId)}/plan${query}`)
    .catch(() => ({ exists: false, content: '', mtime: 0 }));
}

// The task's review loop. Where it is right now rides the 5-second session
// list (``session.review_loop``); these serve the view: the whole loop with
// every round, start / stop, and one round's saved text (``kind`` is
// ``diff`` | ``review`` | ``prompt``).
function reviewLoopUrl(taskId, suffix = '') {
  return `/api/sessions/${encodeURIComponent(taskId)}/review-loop${suffix}`;
}

export function fetchReviewLoop(taskId) {
  if (!taskId) { return Promise.resolve({ ok: false, error: 'no task id' }); }
  return requestEnvelopeStrict(reviewLoopUrl(taskId));
}

// ``maxRounds``: how many reviews at most; omitted, kato's default applies.
// ``stages``: ``{ self_check, verify_tests, confirm_clean, extra_sweep }`` —
// any left out take the server's default. ``model``: the model the reviews run
// on; '' = the reviewer's default (``fetchReviewLoopDefaultModel``).
export function startReviewLoop(taskId, { maxRounds = 0, stages = {}, model = '' } = {}) {
  if (!taskId) { return Promise.resolve({ ok: false, error: 'no task id' }); }
  const body = maxRounds ? { ...stages, max_rounds: maxRounds } : { ...stages };
  if (model) { body.model = model; }
  return postEnvelope(reviewLoopUrl(taskId), body);
}

// ``{ model, label }`` — what a review runs on when the operator picks none.
export function fetchReviewLoopDefaultModel() {
  return fetchJson('/api/review-loop/default-model');
}

// Pick the task's latest loop up where it was cut off (stopped, failed,
// interrupted, stuck) — with its own rounds, stages and model, so nothing is
// sent. What it will do is the summary's ``resume``.
export function resumeReviewLoop(taskId) {
  if (!taskId) { return Promise.resolve({ ok: false, error: 'no task id' }); }
  return postEnvelope(reviewLoopUrl(taskId, '/resume'), {});
}

export function stopReviewLoop(taskId) {
  if (!taskId) { return Promise.resolve({ ok: false, error: 'no task id' }); }
  return requestEnvelope(reviewLoopUrl(taskId, '/stop'), { method: 'POST' });
}

export function fetchReviewLoopArtifact(taskId, loopId, round, kind) {
  if (!taskId || !loopId) { return Promise.resolve({ ok: false, error: 'no loop' }); }
  return requestEnvelopeStrict(reviewLoopUrl(
    taskId,
    `/${encodeURIComponent(loopId)}/rounds/${Number(round)}/${encodeURIComponent(kind)}`,
  ));
}

// ----- plan queue: an approved plan split into tasks, run as a queue -----

function planQueueUrl(planId, suffix = '') {
  return `/api/plan-queues/${encodeURIComponent(planId)}${suffix}`;
}

// ``{ plans: [{ plan_id, source_task_id, status, counts, … }] }``.
export function fetchPlanQueues() {
  return fetchJson('/api/plan-queues');
}

export function fetchPlanQueue(planId) {
  return fetchJson(planQueueUrl(planId));
}

function taskPlanQueueUrl(taskId, suffix = '') {
  return `/api/sessions/${encodeURIComponent(taskId)}/plan-queue${suffix}`;
}

// Ask an agent to split the task's plan.md — or, with ``splitFolder``, to take
// the split the operator already wrote as files in that folder of the task
// (202 with the new plan).
// ``splitInstructions``: how the operator wants plan.md split, in their own
// words (a split written as files is kept as written, so never with one).
export function proposePlanQueue(taskId, { model = '', splitFolder = '', splitInstructions = '' } = {}) {
  const body = {};
  if (model) { body.model = model; }
  if (splitFolder) { body.split_folder = splitFolder; }
  const instructions = String(splitInstructions || '').trim();
  if (instructions && !splitFolder) { body.split_instructions = instructions; }
  return postEnvelope(taskPlanQueueUrl(taskId), body);
}

// ``{ folders: [{ path, files, context }] }`` — the task folder's folders that
// hold a split written as files.
export function fetchPlanQueueSplitFolders(taskId) {
  return fetchJson(taskPlanQueueUrl(taskId, '/split-folders'));
}

export function revisePlanQueue(planId, feedback) {
  return postEnvelope(planQueueUrl(planId, '/revise'), { feedback });
}

export function retryPlanQueueProposal(planId) {
  return postEnvelope(planQueueUrl(planId, '/retry-proposal'), {});
}

// ``repositories``: ones the operator added for the plan's tasks (e.g. a shared
// library every task builds on) — allowed from now on, beside the task's own.
// ``how``: ``{model, effort}`` the plan's tasks run on — only the keys given are
// sent; one left out keeps what the plan has. Each step may carry its own
// ``model`` ('' = the plan's).
export function editPlanQueueSteps(planId, steps, repositories = [], how = {}) {
  const changed = Object.fromEntries(['model', 'effort']
    .filter((key) => typeof how[key] === 'string').map((key) => [key, how[key]]));
  return postEnvelope(planQueueUrl(planId, '/steps'), { steps, repositories, ...changed }, 'PUT');
}

// ``shared`` true puts the steps on the tracker as sub-tasks of the plan's
// ticket; false keeps them kato's own tasks. Always stated — creating tickets is
// the operator's explicit choice, never a default. ``planFirst``: each task
// opens in Plan mode and codes only once its plan is approved. ``model`` /
// ``effort``: what the tasks run on ('' = the configured default).
export function approvePlanQueue(planId, {
  run = false, shared = false, planFirst = false, model = '', effort = '',
} = {}) {
  return postEnvelope(planQueueUrl(planId, '/approve'), {
    run, shared, start_mode: planFirst ? 'plan' : 'implement', model, effort,
  });
}

export function takeOverPlanQueue(planId) {
  return postEnvelope(planQueueUrl(planId, '/take-over'), {});
}

// Reread this plan's steps and driver record now instead of waiting out
// their caches and backoff — the board's Sync button.
export function syncPlanQueue(planId) {
  return postEnvelope(planQueueUrl(planId, '/sync'), {});
}

// The task's plan as published on the tracker (the task is its ticket or one
// of its sub-tasks) — followed here, read-only, until taken over.
export function fetchSharedPlanQueue(taskId) {
  return fetchJson(taskPlanQueueUrl(taskId, '/shared'));
}

// ``action``: 'run' | 'pause' | 'stop'.
export function controlPlanQueue(planId, action) {
  return postEnvelope(planQueueUrl(planId, `/${action}`), {});
}

export function discardPlanQueue(planId) {
  return postEnvelope(planQueueUrl(planId), {}, 'DELETE');
}

// ``action``: 'plan' (start it in Plan mode) | 'start' (implement right
// away) | 'satisfy' | 'retry' | 'cancel' | 'check'.
// Shut kato down: the agents working now (they continue on the next start),
// then the stop itself — the same graceful path as Ctrl+C.
export function fetchShutdownPreview() {
  return fetchJson('/api/shutdown');
}

export function shutdownKato() {
  return postEnvelope('/api/shutdown', {});
}

// The Docker containers a task's agent started in its folder: listed, and
// stopped or removed ('stop' | 'remove') from the task's header.
export function fetchTaskContainers(taskId) {
  return fetchJson(`/api/sessions/${encodeURIComponent(taskId)}/containers`);
}

export function taskContainersAction(taskId, action) {
  return postEnvelope(`/api/sessions/${encodeURIComponent(taskId)}/containers/${action}`, {});
}

// Count a tracker state as done from now on (Settings → General → States
// that mean done): a plan card stuck in it moves on the next check.
export function addPlanDoneState(state) {
  return postEnvelope('/api/plan-queues/done-states', { state });
}

export function planQueueStepAction(planId, stepId, action) {
  return postEnvelope(planQueueUrl(planId, `/steps/${encodeURIComponent(stepId)}/${action}`), {});
}

// A plan sub-task's question, put to the chat its plan was split in.
// ``{ parent, question: { status, answer, error, … } | null }`` — ``parent``
// '' for a task that is no plan's sub-task.
function planQuestionUrl(taskId) {
  return `/api/sessions/${encodeURIComponent(taskId)}/plan-question`;
}

export function fetchPlanQuestion(taskId) {
  return fetchJson(planQuestionUrl(taskId));
}

// ``questions``: the agent's AskUserQuestion questions, as they came.
export function askPlanQuestion(taskId, questions) {
  return postEnvelope(planQuestionUrl(taskId), { questions });
}

export function cancelPlanQuestion(taskId) {
  return postEnvelope(planQuestionUrl(taskId), {}, 'DELETE');
}

export function triggerScan() {
  return requestEnvelope('/api/scan/trigger', { method: 'POST' });
}

// The pinned model (+ label) the chat offers to retry on when the API's
// safeguards flag a turn. Empty ``model`` means no offer is configured.
export function fetchSafeguardFallback() {
  return fetchJson('/api/safeguard-fallback').catch(() => ({ model: '', label: '' }));
}

// Retry a safeguard-flagged turn on the fallback model: pins it for the task
// and respawns + resends the flagged message (the last user turn) server-side.
export function retryOnFallbackModel(taskId) {
  if (!taskId) { return Promise.resolve({ ok: false, error: 'no task id' }); }
  return requestEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/retry-on-fallback`,
    { method: 'POST' },
  );
}

// Is a scan running right now? ``triggerScan`` only ASKS for one — the scan
// itself runs on kato's scan-loop thread — so this is the only way to know
// when it is actually over. Degrades to "not scanning, not available" on any
// error so a caller polling it can stop rather than spin forever.
export function fetchScanStatus() {
  return fetchJson('/api/scan/status', { timeoutMs: 10000 })
    .catch(() => ({ scanning: false, available: false }));
}

// Delete kato's local copy of a task (clone + session record).
// ``markDone`` is the dialog's "this task is done" checkbox: the server
// moves the TICKET to the tracker's done column FIRST and refuses to
// delete anything if that move fails, so a failed close never costs the
// operator the workspace.
export function forgetTaskWorkspace(taskId, { markDone = false } = {}) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  const query = markDone ? '?done=1' : '';
  return requestEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/workspace${query}`,
    { method: 'DELETE' },
  );
}

// Set by the server on a tree served from its cache (file_tree_cache.py), so
// the caller knows to follow up with a fresh build.
const TREE_CACHE_HEADER = 'X-Tree-Cache';

// A GET whose answer the caller may already be holding.
//
// ``signature`` is the ETag of what is on screen. The tree and the diff are
// both re-read every few seconds while a task is open and are almost always
// byte-identical — the agent edits a few files, it does not reshape the
// repository — so the server confirms them with an empty 304 instead of
// re-sending. Measured on one 27-repository task: 1.4 MB of tree and 4.3 MB of
// diff per poll, neither sent nor parsed.
//
// Returns ``{unchanged}`` for a 304, else ``{payload, etag, headers}``.
async function fetchConditionalJson(url, signature = '') {
  const response = await fetch(url, {
    cache: 'no-store',
    ...(signature ? { headers: { 'If-None-Match': signature } } : {}),
  });
  uiBuildStore.observe(response.headers?.get?.(UI_BUILD_HEADER));
  if (response.status === 304) {
    return { unchanged: true, etag: signature };
  }
  if (!response.ok) {
    throw new Error(await errorFromResponse(response));
  }
  return {
    payload: await response.json(),
    // Absent if something between here and the server strips it; the caller
    // then falls back to comparing the payload itself.
    // Optional chaining as in ``fetchJson``: test doubles hand back a bare
    // ``{ ok, json }``.
    etag: response.headers?.get?.('etag') || '',
    headers: response.headers,
  };
}

// The task's file tree.
//
// ``cached``: take the tree the server last built, immediately — for a first
// load with nothing on screen. The default builds it fresh.
//
// Returns ``{unchanged}`` or ``{payload, etag, cacheHit}``.
export async function fetchFileTree(taskId, { cached = false, signature = '' } = {}) {
  const query = cached ? '?cached=1' : '';
  const result = await fetchConditionalJson(
    `/api/sessions/${encodeURIComponent(taskId)}/files${query}`, signature,
  );
  if (result.unchanged) { return { ...result, cacheHit: false }; }
  return {
    payload: result.payload,
    etag: result.etag,
    cacheHit: !!result.headers.get(TREE_CACHE_HEADER),
  };
}

// Re-test push access for a read-only repo (the tree's "try again"). The
// envelope body carries ``{repo_id, read_only}`` — read_only flips false once
// kato can push (permission granted), and the caller reloads the tree.
export function recheckRepositoryPush(taskId, repoId) {
  if (!taskId || !repoId) { return Promise.resolve({ ok: false, error: 'missing id' }); }
  return requestEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}`
    + `/repositories/${encodeURIComponent(repoId)}/recheck-push`,
    { method: 'POST' },
  );
}

/**
 * Load a single tracked file's contents from the task workspace.
 * Server-side guards: path-traversal, 1MB cap, binary detection.
 * Returns ``{ ok, body }`` where body has either ``content`` (text),
 * ``binary: true`` (NUL bytes seen), ``too_large: true``, or (when
 * ``knownMtime`` is passed AND still matches the file's current mtime
 * on disk) ``unchanged: true`` with no ``content`` — the caller already
 * has it cached under that same mtime. ``knownMtime`` is always
 * VERIFIED against the server's own stat() on every call, never
 * trusted as-is — a background branch sync, merge, or a direct edit
 * outside kato can change the file with no SSE event the client would
 * ever see, so only the server confirming the mtime still matches
 * makes it safe to reuse cached content.
 */
// URL for an image as it was at the diff base (a change's "before").
export function baseFileRawUrl(taskId, repoId, path, version = '') {
  if (!taskId || !path) { return ''; }
  const query = new URLSearchParams({ repo: repoId || '', path });
  if (version) { query.set('v', version); }
  return `/api/sessions/${encodeURIComponent(taskId)}/base-file/raw?${query}`;
}

// URL for a workspace file's BYTES — images, SVG, PDFs. Used as an ``<img>``
// src rather than fetched: the browser streams it and caches it per URL, and
// there is nothing for JS to do with the bytes.
//
// ``v`` busts that cache on a workspace bump, so an icon the agent just
// rewrote does not keep showing its old pixels.
export function fileRawUrl(taskId, absolutePath, version = '') {
  if (!taskId || !absolutePath) { return ''; }
  let url = `/api/sessions/${encodeURIComponent(taskId)}/file/raw`
    + `?path=${encodeURIComponent(absolutePath)}`;
  if (version) { url += `&v=${encodeURIComponent(version)}`; }
  return url;
}

export function fetchFileContent(taskId, absolutePath, knownMtime = '') {
  let url = `/api/sessions/${encodeURIComponent(taskId)}/file`
    + `?path=${encodeURIComponent(absolutePath)}`;
  if (knownMtime) {
    url += `&known_mtime=${encodeURIComponent(knownMtime)}`;
  }
  return fetchJson(url);
}

export async function fetchBaseFileContent(
  taskId,
  { repoId = '', repoCwd = '', path = '' } = {},
) {
  const query = new URLSearchParams();
  query.set('path', path);
  if (repoId) { query.set('repo', repoId); }
  const url = `/api/sessions/${encodeURIComponent(taskId)}/base-file`;
  const response = await fetch(`${url}?${query.toString()}`, { cache: 'no-store' });
  if (response.ok) { return response.json(); }
  const body = await response.json().catch(() => ({}));
  if (response.status === 404 && repoCwd && path && path !== '/dev/null') {
    const absolutePath = path.startsWith('/')
      ? path
      : `${repoCwd.replace(/\/+$/, '')}/${path}`;
    return fetchFileContent(taskId, absolutePath);
  }
  throw new Error(body.error || `${response.status} ${response.statusText}`);
}

// The whole task's diff, one entry per repo. No scoping parameter: this is
// the Changes tab's view and it is deliberately task-wide. (There used to be a
// ``repoId`` option here that built ``?repo_id=`` — a name the server has
// never read — from a call site that never passed it. The real per-repo scope
// is ``?repo``, used by fetchFullFileDiff below.)
// ``signature`` is the ETag of the changeset already on screen — the heaviest
// polled payload in the app, so a 304 here is the single biggest saving.
// Returns ``{unchanged}`` or ``{payload, etag}``.
export function fetchDiff(taskId, { signature = '' } = {}) {
  return fetchConditionalJson(
    `/api/sessions/${encodeURIComponent(taskId)}/diff`, signature,
  );
}

// Sessions the operator could adopt, for the backend whose tab they are in.
// Was `/api/claude/sessions` — a route that named one backend in its path and
// so could only ever offer Claude's, leaving a Codex operator with no way to
// hand over a conversation they had already started in the CLI.
export function fetchAgentSessions(agentBackend = '', query = '') {
  const params = new URLSearchParams();
  if (agentBackend) { params.set('backend', agentBackend); }
  if (query) { params.set('q', query); }
  const qs = params.toString();
  return fetchJson(`/api/agent/sessions${qs ? `?${qs}` : ''}`);
}

// ``agentBackend`` says whose session this id is. It matters: an id is only
// resolvable by the CLI that issued it, so adopting without it can pin a
// Codex thread onto a record still pointing at Claude, which then resumes
// into a blank conversation.
export function adoptAgentSession(taskId, agentSessionId, agentBackend = '') {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  if (!agentSessionId) {
    return { ok: false, error: 'no agent session id' };
  }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/adopt-agent-session`,
    { [AGENT_SESSION_ID]: agentSessionId, agent_backend: agentBackend },
  );
}

// The task's chats — the active conversation plus the detached ones the
// operator can navigate back to (chats menu in the session header).
export function fetchTaskChats(taskId, agentBackend = '') {
  // Each backend tab lists only ITS own chats — a Claude tab must never
  // offer a Codex thread it cannot resume. Empty means "this task's current
  // chat", which is what a record predating per-backend chats holds.
  const query = agentBackend
    ? `?agent_backend=${encodeURIComponent(agentBackend)}`
    : '';
  return fetchJson(
    `/api/sessions/${encodeURIComponent(taskId)}/chats${query}`,
  );
}

// Name a chat. An empty name CLEARS it, and the list falls back to the
// first-user-message preview — so rename and un-rename are one call.
export function renameTaskChat(taskId, chatId, name) {
  if (!taskId || !chatId) { return { ok: false, error: 'no chat' }; }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}`
    + `/chats/${encodeURIComponent(chatId)}/name`,
    { name: String(name ?? '') },
  );
}

// Empty ``agentSessionId`` starts a FRESH chat (next message spawns a
// brand-new Claude session); a non-empty id switches back to one of the
// task's previous chats.
export function startTaskChat(taskId, agentSessionId = '', agentBackend = '') {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/chats`,
    // ``agentBackend`` applies to a FRESH chat only — switching back to an
    // existing one resumes through the CLI that created it.
    { [AGENT_SESSION_ID]: agentSessionId, agent_backend: agentBackend },
  );
}

// Start a fresh chat that opens with the current chat's handoff summary — the
// second step of the context meter's "New chat from a summary", sent once the
// agent's summary turn has ended. ``body`` carries ``summary`` and the
// ``opening_message`` to send into the new chat; a 409 means nothing changed.
export function startChatFromHandoff(taskId) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/chats/handoff`, {},
  );
}

// Liveness of EVERY backend's chat for one task — both subprocesses can run
// at once, so one chip could only ever describe the tab in front of you.
export function fetchTaskAgentStatus(taskId) {
  if (!taskId) { return Promise.resolve({ backends: [] }); }
  return fetchJson(`/api/sessions/${encodeURIComponent(taskId)}/agent-status`);
}

// Every chat backend with its readiness — both tabs always come back; the
// ``ready`` flag decides whether a tab opens a chat or a setup panel. Empty
// on any failure so the pane falls back to the backend it is already on.
export function fetchAgentBackends() {
  return fetchJson('/api/agent-backends');
}

export function consultationRequest(taskId, { method = 'GET', body, plan = false } = {}) {
  const resource = `/api/sessions/${encodeURIComponent(taskId)}/consultation`;
  const url = plan ? `${resource}/plan` : resource;
  return body === undefined ? requestEnvelope(url, { method }) : postEnvelope(url, body, method);
}

// Drop the server's memoised readiness probe so the NEXT fetch re-runs it.
// Backs the setup panel's "Check again" — an operator who just installed the
// CLI must not be told to wait out a cache they cannot see.
export async function refreshAgentBackends() {
  // The probe cache is process-GLOBAL, so clearing it is a POST. See
  // refreshCache.
  await refreshCache(REFRESH_TARGET.AGENT_BACKENDS);
  return fetchJson('/api/agent-backends');
}

// Switch which agent this task's chat pane is talking to. The outgoing
// conversation is parked, not ended — switching back finds it intact.
export function switchTaskBackend(taskId, agentBackend) {
  if (!taskId) { return { ok: false, error: 'no task id' }; }
  return postEnvelope(
    `/api/sessions/${encodeURIComponent(taskId)}/backend`,
    { agent_backend: agentBackend },
  );
}

// Send a chat message with optional image attachments. The endpoint
// accepts the same shape as ``postSession(taskId, 'messages', {text})``
// but with an extra ``images`` array of ``{media_type, data}``
// entries. Kept separate from ``postSession`` so the call site reads
// "this is the message-with-attachments path" without having to
// know the body shape.
export async function postChatMessage(
  taskId, text, images = [], agentBackend = '',
) {
  if (!taskId) { return { ok: false, status: 0, error: 'no active task' }; }
  try {
    const response = await fetch(
      `/api/sessions/${encodeURIComponent(taskId)}/messages`,
      {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        // The TAB this was typed into. The server re-points the record to
        // it before spawning, so a session poll that has not caught up can
        // never send a Claude-tab message through the Codex CLI.
        body: JSON.stringify(
          agentBackend
            ? { text, images, agent_backend: agentBackend }
            : { text, images },
        ),
      },
    );
    let resultBody = null;
    try { resultBody = await response.json(); } catch (_) { /* ignore */ }
    if (!response.ok) {
      return {
        ok: false,
        status: response.status,
        error: (resultBody && resultBody.error) || response.statusText,
        chatHistoryGone: resultBody?.chat_history_gone === true,
      };
    }
    return { ok: true, status: response.status, body: resultBody };
  } catch (err) {
    return { ok: false, status: 0, error: String(err) };
  }
}

export async function postSession(taskId, endpoint, body) {
  if (!taskId) {
    return { ok: false, status: 0, error: 'no active task' };
  }
  const init = { method: 'POST' };
  if (body !== undefined) {
    init.headers = { 'content-type': 'application/json' };
    init.body = JSON.stringify(body);
  }
  try {
    const response = await fetch(
      `/api/sessions/${encodeURIComponent(taskId)}/${endpoint}`,
      init,
    );
    if (!response.ok) {
      return {
        ok: false,
        status: response.status,
        error: await safeReadError(response),
      };
    }
    let resultBody = null;
    try {
      resultBody = await response.json();
    } catch (_) { /* not all endpoints return json; that's fine */ }
    return { ok: true, status: response.status, body: resultBody };
  } catch (err) {
    return { ok: false, status: 0, error: String(err) };
  }
}

async function safeReadError(response) {
  try {
    const body = await response.json();
    return body.error || JSON.stringify(body);
  } catch (_) {
    return `${response.status} ${response.statusText}`;
  }
}

// One file's diff with the oversized-diff elision turned OFF.
//
// The server caps a single file's diff (line/byte limits) so a huge minified
// bundle can't freeze the pane. That cap had no escape hatch, so a 2330-line
// change was simply unviewable — the notice pointed at the editor pane, which
// shows the file's CURRENT contents, not what changed. ``?full=<path>`` opts
// exactly one file out; it is deliberately per-path so a big changeset can't
// undo the protection wholesale.
export async function fetchFullFileDiff(taskId, { repoId = '', path = '' } = {}) {
  const query = new URLSearchParams();
  query.set('full', path);
  if (repoId) { query.set('repo', repoId); }
  const url = `/api/sessions/${encodeURIComponent(taskId)}/diff`;
  const response = await fetch(`${url}?${query.toString()}`, { cache: 'no-store' });
  if (!response.ok) { throw new Error(`diff request failed (${response.status})`); }
  const payload = await response.json();
  // The server scopes on ``?repo`` now, so the response holds the one repo we
  // asked for. It used to ignore the parameter and return every repo's diff —
  // recomputed from scratch — for this to pick one out of with a find() and
  // throw the rest away.
  const diffs = Array.isArray(payload?.diffs) ? payload.diffs : [];
  return String((diffs[0] || payload || {}).diff || '');
}

// Discard uncommitted changes to ONE file in a task clone (Files-tree
// right-click → Discard changes). Operator-driven: kato runs the git call
// itself rather than asking the agent, so it works with no session running
// and costs no turn.
//
// Named for the effect, not for a git subcommand — "revert" would read as
// ``git revert`` (a NEW commit undoing an old one), which is a different
// operation. The server runs ``git restore``.
//
// Resolves to the usual envelope; on success ``discarded`` is the list of
// paths that actually had something to throw away, so the caller can tell
// "discarded" from "there was nothing to discard".
export function discardWorkspaceFileChanges(taskId, { repoId = '', path = '' } = {}) {
  return postSession(taskId, 'files/discard-changes', { repo_id: repoId, path });
}

// Where an image pasted into a task's chat is drawn from, by the transcript
// record that holds it and its place among that record's images (the chat's
// replay drops the bytes). A URL for an ``<img>``, not a request: same-origin,
// so the CSRF guard lets it through.
export function chatImageUrl(taskId, recordId, index) {
  const query = new URLSearchParams({ record: String(recordId || ''), index: String(index || 0) });
  return `/api/sessions/${encodeURIComponent(taskId)}/chat-image?${query}`;
}
