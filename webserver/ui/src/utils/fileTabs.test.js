// Unit tests for the file-tab-strip helper. Pure functions, no React,
// no DOM — matches the pinnedTabs.js test convention (runs on
// node:test, see package.json's test:node script).

import assert from 'node:assert/strict';
import test from 'node:test';

import {
  ACTIVITY_STRIP_ID,
  NEW_TASK_STRIP_ID,
  STRIP_TAB_KIND,
  closeTab,
  loopStripId,
  pickTabView,
  planQueueTab,
  planTab,
  taskDefinitionTab,
  isViewTab,
  TAB_VIEW,
  findTab,
  patchTab,
  placeOpenedTab,
  sortPinnedFirst,
  stripNeighbour,
  stripOrder,
  tabKeyFor,
  togglePin,
  upsertTab,
} from './fileTabs.js';


function info(overrides = {}) {
  return {
    absolutePath: '/wks/T1/client/src/auth.py',
    relativePath: 'src/auth.py',
    repoId: 'client',
    ...overrides,
  };
}


test('tabKeyFor keys on the absolute path (the identity every opener shares)', () => {
  assert.equal(tabKeyFor(info()), '/wks/T1/client/src/auth.py');
});

test('tabKeyFor ignores repoId/relativePath differences for the same physical file', () => {
  // The file tree opens with {absolutePath, relativePath, repoId}; the chat
  // event-log "reveal" opens the SAME file with only {absolutePath}. Both must
  // yield the SAME key so they focus one tab instead of duplicating it.
  const fromTree = tabKeyFor(info());
  const fromEventLog = tabKeyFor({ absolutePath: '/wks/T1/client/src/auth.py' });
  assert.equal(fromTree, fromEventLog);
});

test('tabKeyFor trims a trailing separator so …/x and …/x/ do not split', () => {
  assert.equal(tabKeyFor({ absolutePath: '/wks/T1/client/x.py/' }), '/wks/T1/client/x.py');
});

test('tabKeyFor falls back to repoId::relativePath only when no absolute path', () => {
  assert.equal(tabKeyFor({ relativePath: 'README.md' }), '::README.md');
});

test('upsertTab appends the first tab and makes it active', () => {
  const { tabs, activeKey } = upsertTab([], null, info({ openRequestId: 1 }), 'T1');
  assert.equal(tabs.length, 1);
  assert.equal(tabs[0].key, '/wks/T1/client/src/auth.py');
  assert.equal(tabs[0].view, 'file');
  assert.equal(tabs[0].taskId, 'T1');
  assert.equal(activeKey, '/wks/T1/client/src/auth.py');
});

test('upsertTab: tree-open then event-log reveal of the same file → ONE tab, not two', () => {
  // #10 regression: the reveal button opens with only {absolutePath}. It used
  // to key differently (::absolutePath) than the tree ({repoId::relativePath})
  // and append a SECOND, degraded tab for one physical file.
  const tree = upsertTab([], null, info({ openRequestId: 1 }), 'T1');
  const revealed = upsertTab(
    tree.tabs, tree.activeKey,
    { absolutePath: '/wks/T1/client/src/auth.py', openRequestId: 2 },
    'T1',
  );
  assert.equal(revealed.tabs.length, 1);
  // ...and the reveal (no repoId/relativePath) must NOT degrade the good tab.
  assert.equal(revealed.tabs[0].repoId, 'client');
  assert.equal(revealed.tabs[0].relativePath, 'src/auth.py');
});

test('upsertTab: event-log reveal first, then tree open UPGRADES the tab', () => {
  // Opened first from the chat log (absolute path only), then from the tree
  // with the full shape — the single tab gains repoId/relativePath.
  const revealed = upsertTab(
    [], null,
    { absolutePath: '/wks/T1/client/src/auth.py', openRequestId: 1 },
    'T1',
  );
  assert.equal(revealed.tabs[0].repoId, '');
  const tree = upsertTab(revealed.tabs, revealed.activeKey, info({ openRequestId: 2 }), 'T1');
  assert.equal(tree.tabs.length, 1);
  assert.equal(tree.tabs[0].repoId, 'client');
  assert.equal(tree.tabs[0].relativePath, 'src/auth.py');
});

test('upsertTab clears a stale restoreViewState on an explicit open (one-shot)', () => {
  // #9: task-switch restore stamps restoreViewState:true on every tab; an
  // explicit open/focus is never a restore, so the merge must clear it or it
  // lingers and suppresses DiffPane's scroll-to-comment.
  const restored = [{ ...info(), key: tabKeyFor(info()), restoreViewState: true }];
  const reopened = upsertTab(restored, restored[0].key, info({ openRequestId: 9 }), 'T1');
  assert.equal(reopened.tabs[0].restoreViewState, false);
});

test('upsertTab opening a second, different file APPENDS a new tab — never replaces', () => {
  const first = upsertTab([], null, info({ openRequestId: 1 }), 'T1');
  const second = upsertTab(
    first.tabs, first.activeKey,
    info({ relativePath: 'src/other.py', absolutePath: '/wks/T1/client/src/other.py', openRequestId: 2 }),
    'T1',
  );
  assert.equal(second.tabs.length, 2);
  assert.equal(second.tabs[0].relativePath, 'src/auth.py');
  assert.equal(second.tabs[1].relativePath, 'src/other.py');
  assert.equal(second.activeKey, second.tabs[1].key);
});

test('upsertTab inserts the new tab right after the currently active tab, not always at the end', () => {
  // Open a, b, c — then re-activate a, then open d. d should land
  // between a and b, not at the very end.
  let state = upsertTab([], null, info({ relativePath: 'a.py', absolutePath: '/a.py', openRequestId: 1 }), 'T1');
  state = upsertTab(state.tabs, state.activeKey, info({ relativePath: 'b.py', absolutePath: '/b.py', openRequestId: 2 }), 'T1');
  state = upsertTab(state.tabs, state.activeKey, info({ relativePath: 'c.py', absolutePath: '/c.py', openRequestId: 3 }), 'T1');
  // Re-focus "a" (simulates clicking its tab / re-opening it).
  const aKey = state.tabs[0].key;
  state = upsertTab(state.tabs, aKey, info({ relativePath: 'a.py', absolutePath: '/a.py', openRequestId: 4 }), 'T1');
  // Now open a brand new file "d" while "a" is active.
  state = upsertTab(state.tabs, state.activeKey, info({ relativePath: 'd.py', absolutePath: '/d.py', openRequestId: 5 }), 'T1');
  assert.deepEqual(state.tabs.map((t) => t.relativePath), ['a.py', 'd.py', 'b.py', 'c.py']);
  assert.equal(state.activeKey, state.tabs[1].key);
});

test('upsertTab re-opening an already-open file focuses it WITHOUT moving or duplicating it', () => {
  let state = upsertTab([], null, info({ relativePath: 'a.py', absolutePath: '/a.py', openRequestId: 1 }), 'T1');
  state = upsertTab(state.tabs, state.activeKey, info({ relativePath: 'b.py', absolutePath: '/b.py', openRequestId: 2 }), 'T1');
  // Re-open "a" while "b" is active.
  const beforeCount = state.tabs.length;
  state = upsertTab(state.tabs, state.activeKey, info({ relativePath: 'a.py', absolutePath: '/a.py', openRequestId: 3 }), 'T1');
  assert.equal(state.tabs.length, beforeCount);
  assert.deepEqual(state.tabs.map((t) => t.relativePath), ['a.py', 'b.py']);
  assert.equal(state.activeKey, state.tabs[0].key);
  assert.equal(state.tabs[0].openRequestId, 3);
});

test('upsertTab preserves remembered scroll/cursor state when re-focusing an existing tab', () => {
  let state = upsertTab([], null, info({ openRequestId: 1 }), 'T1');
  state.tabs = patchTab(state.tabs, state.activeKey, { editorViewState: { scrollTop: 500 } });
  // Open a different file, then come back to the first.
  state = upsertTab(state.tabs, state.activeKey, info({ relativePath: 'b.py', absolutePath: '/b.py', openRequestId: 2 }), 'T1');
  state = upsertTab(state.tabs, state.activeKey, info({ openRequestId: 3 }), 'T1');
  const reopened = findTab(state.tabs, tabKeyFor(info()));
  assert.deepEqual(reopened.editorViewState, { scrollTop: 500 });
});

test('upsertTab toggling view (file <-> diff) updates the SAME tab in place', () => {
  let state = upsertTab([], null, info({ openRequestId: 1 }), 'T1');
  state = upsertTab(state.tabs, state.activeKey, info({ view: 'diff', openRequestId: 2 }), 'T1');
  assert.equal(state.tabs.length, 1);
  assert.equal(state.tabs[0].view, 'diff');
});

test('closeTab removes a non-active tab and leaves the active tab unchanged', () => {
  let state = upsertTab([], null, info({ relativePath: 'a.py', absolutePath: '/a.py', openRequestId: 1 }), 'T1');
  state = upsertTab(state.tabs, state.activeKey, info({ relativePath: 'b.py', absolutePath: '/b.py', openRequestId: 2 }), 'T1');
  const aKey = state.tabs[0].key;
  const result = closeTab(state.tabs, state.activeKey, aKey);
  assert.equal(result.tabs.length, 1);
  assert.equal(result.tabs[0].relativePath, 'b.py');
  assert.equal(result.activeKey, state.activeKey);
});

test('closeTab on the active tab activates its left neighbor', () => {
  let state = upsertTab([], null, info({ relativePath: 'a.py', absolutePath: '/a.py', openRequestId: 1 }), 'T1');
  state = upsertTab(state.tabs, state.activeKey, info({ relativePath: 'b.py', absolutePath: '/b.py', openRequestId: 2 }), 'T1');
  state = upsertTab(state.tabs, state.activeKey, info({ relativePath: 'c.py', absolutePath: '/c.py', openRequestId: 3 }), 'T1');
  // "c" is active (last opened). Close it.
  const cKey = state.tabs[2].key;
  const result = closeTab(state.tabs, cKey, cKey);
  assert.deepEqual(result.tabs.map((t) => t.relativePath), ['a.py', 'b.py']);
  assert.equal(result.activeKey, result.tabs[1].key); // "b", c's left neighbor
});

test('closeTab on the leftmost active tab activates the new first tab', () => {
  let state = upsertTab([], null, info({ relativePath: 'a.py', absolutePath: '/a.py', openRequestId: 1 }), 'T1');
  state = upsertTab(state.tabs, state.activeKey, info({ relativePath: 'b.py', absolutePath: '/b.py', openRequestId: 2 }), 'T1');
  const aKey = state.tabs[0].key;
  const result = closeTab(state.tabs, aKey, aKey);
  assert.deepEqual(result.tabs.map((t) => t.relativePath), ['b.py']);
  assert.equal(result.activeKey, result.tabs[0].key);
});

test('closeTab on the last remaining tab yields an empty list and null activeKey', () => {
  const state = upsertTab([], null, info({ openRequestId: 1 }), 'T1');
  const result = closeTab(state.tabs, state.activeKey, state.tabs[0].key);
  assert.deepEqual(result.tabs, []);
  assert.equal(result.activeKey, null);
});

test('closeTab with an unknown key is a no-op', () => {
  const state = upsertTab([], null, info({ openRequestId: 1 }), 'T1');
  const result = closeTab(state.tabs, state.activeKey, 'does-not-exist');
  assert.equal(result.tabs, state.tabs);
  assert.equal(result.activeKey, state.activeKey);
});

// The strip also holds review-loop tabs and the "New task" draft's tab.
const ids = (order) => order.map((entry) => entry.id);
const file = (key, after = '') => ({ key, after });

test('the strip is one row: files, then each loop and the draft, each with the files opened from it', () => {
  const tabs = [file('a'), file('x', 'loop:T1'), file('b'), file('y', 'new-task'), file('z', 'loop:T2')];
  assert.deepEqual(ids(stripOrder(tabs, { loopTaskIds: ['T1', 'T2'], newTaskOpen: true })),
    ['a', 'b', 'loop:T1', 'x', 'loop:T2', 'z', 'new-task', 'y']);
  const loop = stripOrder(tabs, { loopTaskIds: ['T1'] }).find((entry) => entry.id === 'loop:T1');
  assert.deepEqual(loop, { kind: STRIP_TAB_KIND.REVIEW_LOOP, id: loopStripId('T1'), taskId: 'T1' });
  assert.deepEqual(stripOrder([], { newTaskOpen: true }), [{ kind: STRIP_TAB_KIND.NEW_TASK, id: NEW_TASK_STRIP_ID }]);
});

test('the orchestrator activity is a tab like the others: after the loops, before the draft', () => {
  const tabs = [file('a'), file('x', 'activity')];
  assert.deepEqual(ids(stripOrder(tabs, { loopTaskIds: ['T1'], activityOpen: true, newTaskOpen: true })),
    ['a', 'loop:T1', ACTIVITY_STRIP_ID, 'x', 'new-task']);
  assert.deepEqual(stripOrder([], { activityOpen: true }), [{ kind: STRIP_TAB_KIND.ACTIVITY, id: ACTIVITY_STRIP_ID }]);
  // Closed, the files opened from it rejoin the first group.
  assert.deepEqual(ids(stripOrder(tabs)), ['a', 'x']);
});

test('a file whose loop (or draft) tab has closed rejoins the first files, in list order', () => {
  const tabs = [file('x', 'loop:T1'), file('a'), file('y', 'new-task')];
  assert.deepEqual(ids(stripOrder(tabs)), ['x', 'a', 'y']);
  assert.deepEqual(ids(stripOrder(null)), []);
});

test('closing the tab on show shows its left neighbour, else the right — any kind', () => {
  const order = stripOrder([file('a'), file('x', 'loop:T1'), file('y', 'loop:T1')], { loopTaskIds: ['T1'], newTaskOpen: true });
  // a, loop:T1, x, y, new-task
  assert.equal(stripNeighbour(order, 'x', ['x']).id, 'loop:T1');
  assert.equal(stripNeighbour(order, 'y', ['y']).id, 'x');
  assert.equal(stripNeighbour(order, 'a', ['a']).id, 'loop:T1');
  // Every file closing at once: the nearest tab left standing.
  assert.equal(stripNeighbour(order, 'y', ['a', 'x', 'y']).id, 'loop:T1');
  assert.equal(stripNeighbour(stripOrder([file('a')]), 'a', ['a']), null);
  assert.equal(stripNeighbour(order, 'nope', ['nope']), null);
});

test('a file opened from a loop becomes the first file after that loop', () => {
  const tabs = [file('a'), file('x', 'loop:T1'), file('n')];
  const placed = placeOpenedTab(tabs, 'n', { stripId: 'loop:T1' });
  assert.deepEqual(placed.map((tab) => [tab.key, tab.after]),
    [['a', ''], ['n', 'loop:T1'], ['x', 'loop:T1']]);
  assert.deepEqual(ids(stripOrder(placed, { loopTaskIds: ['T1'] })), ['a', 'loop:T1', 'n', 'x']);
  // Nothing after that loop yet: it goes last in the list, after the loop on screen.
  assert.deepEqual(placeOpenedTab([file('n'), file('a')], 'n', { stripId: 'new-task' })
    .map((tab) => tab.key), ['a', 'n']);
});

test('a file opened from a file stays where upsertTab put it, in that file\'s group', () => {
  const tabs = [file('x', 'loop:T1'), file('n')];
  assert.deepEqual(placeOpenedTab(tabs, 'n', { after: 'loop:T1' }).map((tab) => [tab.key, tab.after]),
    [['x', 'loop:T1'], ['n', 'loop:T1']]);
  assert.deepEqual(placeOpenedTab(tabs, 'n').map((tab) => tab.after), ['loop:T1', '']);
  assert.equal(placeOpenedTab(tabs, 'missing'), tabs);
  assert.deepEqual(placeOpenedTab(null, 'n'), []);
});

test('a pinned tab follows no other tab', () => {
  const pinned = togglePin([file('a'), file('x', 'loop:T1')], 'x');
  assert.deepEqual(pinned.map((tab) => [tab.key, tab.pinned, tab.after]),
    [['x', true, ''], ['a', undefined, '']]);
});


test('patchTab merges fields onto the matching tab only', () => {
  let state = upsertTab([], null, info({ relativePath: 'a.py', absolutePath: '/a.py', openRequestId: 1 }), 'T1');
  state = upsertTab(state.tabs, state.activeKey, info({ relativePath: 'b.py', absolutePath: '/b.py', openRequestId: 2 }), 'T1');
  const aKey = state.tabs[0].key;
  const patched = patchTab(state.tabs, aKey, { diffScrollTop: 42 });
  assert.equal(patched[0].diffScrollTop, 42);
  assert.equal(patched[1].diffScrollTop, undefined);
});

test('patchTab on an unknown key returns the same array reference (safe no-op)', () => {
  const state = upsertTab([], null, info({ openRequestId: 1 }), 'T1');
  const result = patchTab(state.tabs, 'nope', { x: 1 });
  assert.equal(result, state.tabs);
});

test('findTab returns null when nothing matches', () => {
  assert.equal(findTab([], 'anything'), null);
  assert.equal(findTab(null, 'anything'), null);
});

// --- ordering: pinned-first + drag reorder --------------------------------

const _t = (key, pinned = false) => ({ key, pinned, relativePath: key });

test('sortPinnedFirst moves pinned tabs to the front', function () {
  const out = sortPinnedFirst([_t('a'), _t('b', true), _t('c'), _t('d', true)]);
  assert.deepEqual(out.map((tab) => tab.key), ['b', 'd', 'a', 'c']);
});

test('sortPinnedFirst is STABLE within each group', function () {
  // Re-sorting on every render must never reshuffle tabs the operator
  // arranged by hand — that would make drag-to-reorder useless.
  const arranged = [_t('p1', true), _t('p2', true), _t('x'), _t('y'), _t('z')];
  assert.deepEqual(sortPinnedFirst(arranged), arranged);
});

test('sortPinnedFirst returns the same array when nothing is pinned', function () {
  const tabs = [_t('a'), _t('b')];
  assert.equal(sortPinnedFirst(tabs), tabs);
});

test('togglePin moves the tab into the pinned block at the front', function () {
  // A pin that left the tab where it was would be a badge, not a pin.
  const out = togglePin([_t('a'), _t('b'), _t('c')], 'b');
  assert.deepEqual(out.map((tab) => tab.key), ['b', 'a', 'c']);
  assert.equal(out[0].pinned, true);
});

test('pinning a second tab sits BESIDE the first, not before it', function () {
  const first = togglePin([_t('a'), _t('b'), _t('c')], 'b');
  const second = togglePin(first, 'c');
  assert.deepEqual(second.map((tab) => tab.key), ['b', 'c', 'a']);
});

test('unpinning drops the tab directly after the pins, not to the far right', function () {
  // Sending a just-unpinned tab to the end of a long strip effectively
  // hides the file the operator was looking at.
  const pinned = [_t('p', true), _t('q', true), _t('a'), _t('b')];
  const out = togglePin(pinned, 'q');
  assert.deepEqual(out.map((tab) => tab.key), ['p', 'q', 'a', 'b']);
  assert.equal(out[1].pinned, false);
});

test('togglePin on an unknown key is a no-op', function () {
  const tabs = [_t('a')];
  assert.equal(togglePin(tabs, 'nope'), tabs);
});


test('upsertTab carries the opener line through to the tab', function () {
  // The content search has always SENT ``line`` with its click; the tab patch
  // dropped it, so the editor opened the right file at the top and the
  // operator's clicked match was somewhere off screen — "it opens the file
  // but won't scroll to the line I clicked".
  const { tabs, activeKey } = upsertTab([], null, {
    absolutePath: '/wk/repo/src/helpers.js',
    relativePath: 'src/helpers.js',
    repoId: 'repo',
    line: 124,
    openRequestId: 7,
  }, 'T-1');
  assert.equal(tabs[0].line, 124);
  assert.equal(tabs[0].openRequestId, 7);
  assert.equal(activeKey, '/wk/repo/src/helpers.js');
});

test('upsertTab normalises a missing or bogus line to 0', function () {
  const none = upsertTab([], null, { absolutePath: '/a.js' }, 'T-1');
  assert.equal(none.tabs[0].line, 0);
  const bogus = upsertTab([], null, { absolutePath: '/b.js', line: 'x' }, 'T-1');
  assert.equal(bogus.tabs[0].line, 0);
  const negative = upsertTab([], null, { absolutePath: '/c.js', line: -3 }, 'T-1');
  assert.equal(negative.tabs[0].line, 0);
});

test('re-opening the same file at a NEW line updates the line in place', function () {
  // Clicking a second search hit in a file that is already open must move the
  // viewport, not silently keep the first line.
  const first = upsertTab([], null, {
    absolutePath: '/wk/repo/src/helpers.js', line: 124, openRequestId: 1,
  }, 'T-1');
  const second = upsertTab(first.tabs, first.activeKey, {
    absolutePath: '/wk/repo/src/helpers.js', line: 140, openRequestId: 2,
  }, 'T-1');
  assert.equal(second.tabs.length, 1);
  assert.equal(second.tabs[0].line, 140);
  assert.equal(second.tabs[0].openRequestId, 2);
});

// ---- The remembered view -------------------------------------------------
//
// "i move between files. 1 file show diff. entire show entire file.
// switching the files. he forget the last state. what is showing."
//
// ``upsertTab`` forced ``view: 'file'`` whenever an opener did not restate
// it — and the file tree, the content search and the reveal button all open
// without stating one. So coming back to a file dropped it out of diff view.

test('pickTabView: an explicit view always wins', () => {
  assert.equal(pickTabView('diff', { view: 'file' }), 'diff');
  assert.equal(pickTabView('file', { view: 'diff' }), 'file');
});

test('pickTabView: an opener that says nothing inherits the tab', () => {
  assert.equal(pickTabView(undefined, { view: 'diff' }), 'diff');
  assert.equal(pickTabView('', { view: 'diff' }), 'diff');
  assert.equal(pickTabView(null, { view: 'file' }), 'file');
});

test('pickTabView: a brand-new tab defaults to the whole file', () => {
  assert.equal(pickTabView(undefined, null), 'file');
  assert.equal(pickTabView(undefined, {}), 'file');
  // A junk stored value is not trusted either.
  assert.equal(pickTabView(undefined, { view: 'sideways' }), 'file');
});

test('re-opening a diff-view file from the tree KEEPS the diff', () => {
  const info = { absolutePath: '/ws/a.py', relativePath: 'a.py', repoId: 'r' };
  let { tabs, activeKey } = upsertTab([], null, { ...info, view: 'diff' }, 'T1');
  assert.equal(findTab(tabs, activeKey).view, 'diff');

  // The tree opens with no ``view`` — this is what used to reset it.
  ({ tabs, activeKey } = upsertTab(tabs, activeKey, info, 'T1'));
  assert.equal(findTab(tabs, activeKey).view, 'diff');
});

test('the view toggle still flips, because it states the view', () => {
  const info = { absolutePath: '/ws/a.py', relativePath: 'a.py', repoId: 'r' };
  let { tabs, activeKey } = upsertTab([], null, { ...info, view: 'diff' }, 'T1');
  ({ tabs, activeKey } = upsertTab(tabs, activeKey, { ...info, view: 'file' }, 'T1'));
  assert.equal(findTab(tabs, activeKey).view, 'file');
});

test('each file keeps its OWN view across switches', () => {
  const a = { absolutePath: '/ws/a.py', relativePath: 'a.py', repoId: 'r' };
  const b = { absolutePath: '/ws/b.py', relativePath: 'b.py', repoId: 'r' };
  let state = upsertTab([], null, { ...a, view: 'diff' }, 'T1');
  state = upsertTab(state.tabs, state.activeKey, { ...b, view: 'file' }, 'T1');
  // Back to A, stating nothing.
  state = upsertTab(state.tabs, state.activeKey, a, 'T1');
  assert.equal(findTab(state.tabs, tabKeyFor(a)).view, 'diff');
  assert.equal(findTab(state.tabs, tabKeyFor(b)).view, 'file');
});

test('the remembered scroll/fold state survives a plain re-open', () => {
  // Monaco's saved view state carries the folded regions — "what rows
  // exposed" — so clobbering it would lose the expansion too.
  const info = { absolutePath: '/ws/a.py', relativePath: 'a.py', repoId: 'r' };
  let { tabs, activeKey } = upsertTab([], null, { ...info, view: 'diff' }, 'T1');
  tabs = patchTab(tabs, activeKey, {
    editorViewState: { folded: [4, 9] }, diffScrollTop: 820,
  });
  ({ tabs, activeKey } = upsertTab(tabs, activeKey, info, 'T1'));
  const tab = findTab(tabs, activeKey);
  assert.deepEqual(tab.editorViewState, { folded: [4, 9] });
  assert.equal(tab.diffScrollTop, 820);
});



test('the plan board opens as one tab per task, and keeps its view', () => {
  const info = planQueueTab('UNA-1', 'Plan board');
  assert.deepEqual(info, { absolutePath: 'plan-queue:UNA-1', relativePath: 'UNA-1 Plan board', view: TAB_VIEW.PLAN_QUEUE });
  assert.equal(planQueueTab('UNA-1').relativePath, 'UNA-1 Split plan');  // the task, in the tab's name
  assert.equal(planQueueTab('UNA-1', '').relativePath, 'UNA-1 Split plan');
  // Re-opened by an opener that names no view, it stays the board.
  assert.equal(pickTabView(undefined, { view: TAB_VIEW.PLAN_QUEUE }), TAB_VIEW.PLAN_QUEUE);
  assert.equal(pickTabView(TAB_VIEW.PLAN_QUEUE, { view: 'file' }), TAB_VIEW.PLAN_QUEUE);
  assert.equal(pickTabView('nonsense', { view: 'nonsense' }), 'file');
  const { tabs, activeKey } = upsertTab([], null, { ...info, openRequestId: 1 }, 'UNA-1');
  assert.equal(activeKey, 'plan-queue:UNA-1');
  assert.equal(isViewTab(tabs[0]), true);
  assert.equal(isViewTab({ view: 'diff' }), false);
  assert.equal(isViewTab(null), false);
});


test('the task\'s own definition opens as one tab per task, a view, not a file', () => {
  const info = taskDefinitionTab('LOCAL-3');
  assert.deepEqual(info, { absolutePath: 'task:LOCAL-3', relativePath: 'LOCAL-3 Task', view: TAB_VIEW.TASK });
  const { tabs, activeKey } = upsertTab([], null, { ...info, openRequestId: 1 }, 'LOCAL-3');
  assert.equal(activeKey, 'task:LOCAL-3');
  assert.equal(isViewTab(tabs[0]), true);  // nothing to load, diff or reveal in the tree
  assert.equal(pickTabView(undefined, { view: TAB_VIEW.TASK }), TAB_VIEW.TASK);
});


test('the agent\'s plan opens as one tab per task, "UNA-1 Plan", a view, not a file', () => {
  // It used to cover the whole centre column, strip and all ("show plan as
  // normal tab"): everything the centre shows is a tab.
  const info = planTab('LOCAL-5');
  assert.deepEqual(info, { absolutePath: 'plan:LOCAL-5', relativePath: 'LOCAL-5 Plan', view: TAB_VIEW.PLAN });
  const first = upsertTab([], null, { ...info, openRequestId: 1 }, 'LOCAL-5');
  assert.equal(first.activeKey, 'plan:LOCAL-5');
  assert.equal(isViewTab(first.tabs[0]), true);
  // Opened again (a newer plan) it is the same tab, focused — never a second.
  const file = { absolutePath: '/w/LOCAL-5/core-lib/a.py', relativePath: 'a.py', repoId: 'core-lib' };
  const withFile = upsertTab(first.tabs, first.activeKey, { ...file, openRequestId: 2 }, 'LOCAL-5');
  const again = upsertTab(withFile.tabs, withFile.activeKey, { ...info, openRequestId: 3 }, 'LOCAL-5');
  assert.equal(again.tabs.length, 2);
  assert.equal(again.activeKey, 'plan:LOCAL-5');
  assert.equal(pickTabView(undefined, { view: TAB_VIEW.PLAN }), TAB_VIEW.PLAN);
  // A file named like the plan is still a file: the plan's key is no path.
  assert.notEqual(tabKeyFor(info), tabKeyFor({ absolutePath: '/w/LOCAL-5/plan.md' }));
});
