import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  formatFinishResult,
  formatHandoverResult,
  handoverLanded,
  KEPT_HERE_LINE,
  formatMergeResult,
  formatMergeConflicts,
  formatPullResult,
  formatPushResult,
  formatPushSummary,
  formatRequestFailure,
  formatUpdateSourceResult,
  formatApprovePushResult,
  formatCreatePullRequestResult,
  mergeButtonLabel,
  mergeButtonTitle,
  mergeConflictInstruction,
} from './sessionHeaderFormatters.js';


test('a plan sub-task\'s merge button names its main task\'s branch, never master', () => {
  const title = mergeButtonTitle('UNA-1', 'Claude');
  assert.match(title, /^Merge UNA-1 — the branch of the task this one was split from — into this task branch/);
  assert.match(title, /master\/main until UNA-1 is on the remote/);
  assert.match(title, /Claude is told/);
  assert.equal(mergeButtonLabel('UNA-1'), 'Merge UNA-1');
});

test('any other task\'s merge button merges the default branch', () => {
  for (const none of ['', '  ', undefined, null]) {
    assert.match(mergeButtonTitle(none, 'Codex'), /^Merge the default branch \(master\/main\) into this task branch\. /);
    assert.equal(mergeButtonLabel(none), 'Merge default branch');
  }
});


test('formatMergeResult lists each merged repo with its commit count + branch', () => {
  const out = formatMergeResult({
    ok: true,
    body: {
      merged_repositories: [
        { repository_id: 'pii-core-lib', commits_merged: 3, default_branch: 'master' },
        { repository_id: 'task-core-lib', commits_merged: 1, default_branch: 'master' },
      ],
      skipped_repositories: [],
      failed_repositories: [],
    },
  });
  assert.equal(out.title, 'Default branch merged');
  assert.equal(out.kind, 'success');
  assert.match(out.message, /✓ pii-core-lib: merged 3 commit\(s\) from master/);
  assert.match(out.message, /✓ task-core-lib: merged 1 commit\(s\) from master/);
});

test('formatMergeResult includes the task id in the title when given', () => {
  // Regression: same class of bug as formatFinishResult/formatPushResult —
  // the merge toast named the repo but never the task.
  const out = formatMergeResult({
    ok: true,
    body: {
      merged_repositories: [
        { repository_id: 'ob-love-admin-client', commits_merged: 32, default_branch: 'master' },
      ],
      skipped_repositories: [],
      failed_repositories: [],
    },
  }, 'UNA-2536');
  assert.equal(out.title, 'Default branch merged (UNA-2536)');
});

test('formatMergeResult: nothing to merge LISTS the already-up-to-date repos', () => {
  const out = formatMergeResult({
    ok: true,
    body: {
      merged_repositories: [],
      skipped_repositories: [
        { repository_id: 'core-lib', reason: 'already_up_to_date' },
        { repository_id: 'llm-core-lib', reason: 'already_up_to_date' },
      ],
      failed_repositories: [],
    },
  });
  assert.equal(out.title, 'Nothing to merge');
  assert.equal(out.kind, 'info');
  assert.match(out.message, /• core-lib: already up to date/);
  assert.match(out.message, /• llm-core-lib: already up to date/);
});

test('formatMergeResult: a failure with no merges is an error toast', () => {
  const out = formatMergeResult({
    ok: true,
    body: {
      merged_repositories: [],
      skipped_repositories: [],
      failed_repositories: [{ repository_id: 'pay-core-lib', error: 'fetch refused' }],
    },
  });
  assert.equal(out.title, 'Merge failed');
  assert.equal(out.kind, 'error');
  assert.match(out.message, /✗ pay-core-lib: fetch refused/);
});

test('formatMergeResult: a partial run is red and NAMES the ratio', () => {
  const out = formatMergeResult({
    ok: true,
    body: {
      merged_repositories: [{ repository_id: 'a', commits_merged: 2, default_branch: 'main' }],
      skipped_repositories: [{ repository_id: 'b', reason: 'already_up_to_date' }],
      failed_repositories: [{ repository_id: 'c', error: 'boom' }],
    },
  });
  // "(partial)" never said HOW partial, and amber let a bad repo read as a
  // footnote. The count is the number the operator is deciding on.
  assert.equal(out.title, '1 of 3 repositories needs attention');
  assert.equal(out.kind, 'error');
  assert.match(out.message, /✓ a: merged 2 commit\(s\) from main/);
  assert.match(out.message, /• b: already up to date/);
  assert.match(out.message, /✗ c: boom/);
  // The failure comes FIRST — on a 25-repo task it used to be buried in
  // source order among the "already up to date" lines.
  assert.ok(
    out.message.indexOf('✗ c: boom') < out.message.indexOf('✓ a:'),
    'problem lines lead the report',
  );
});

test('formatMergeResult: 24 fine + 1 blocked reads as 1 of 25, problem first', () => {
  // The reported case, verbatim. Twenty-four repos already carried master
  // and one had an unusable clone. It rendered as "Merge blocked" — which
  // reads as a wholesale refusal — in amber, for six seconds, with the one
  // ⚠ line somewhere in the middle. The operator clicked Merge master five
  // times before working out what had happened.
  const out = formatMergeResult({
    ok: true,
    body: {
      merged_repositories: [],
      skipped_repositories: [
        ...Array.from({ length: 24 }, (_, i) => ({
          repository_id: `repo-${i}`, reason: 'already_up_to_date',
        })),
        {
          repository_id: 'event-core-lib',
          reason: 'incomplete_clone',
          detail: 'the workspace clone for event-core-lib never finished '
            + 'downloading, and re-cloning it failed: no remote_url configured',
        },
      ],
      failed_repositories: [],
    },
  }, 'UNA-2742');

  assert.equal(out.title, '1 of 25 repositories needs attention (UNA-2742)');
  assert.equal(out.kind, 'error');
  // First line, not the fourteenth.
  assert.match(out.message.split('\n')[0], /^⚠ event-core-lib: /);
  // The 24 that were fine are still listed — the operator sees what was
  // checked, they just aren't what leads.
  assert.match(out.message, /• repo-0: already up to date/);
});

test('formatMergeResult surfaces a request failure', () => {
  const out = formatMergeResult({ ok: false, error: 'network' });
  assert.equal(out.kind, 'error');
  assert.match(out.message, /network/);
});

// ``/push`` returns the FLAT ``push_task`` payload: ``pushed`` is a
// boolean and the repo lists live at the top level of ``body`` (NOT
// nested under ``pushed`` like the finish toast). These tests pin that
// real shape — the previous nested-shape tests were the reason the
// "Pushed · push: no action" bug shipped (the backend never produced
// the shape the test asserted).

test('formatPushResult names pushed repos, the branch, and marks success', () => {
  const out = formatPushResult({
    ok: true,
    body: {
      pushed: true,
      branch: 'UNA-1',
      pushed_repositories: ['client', 'backend'],
      skipped_repositories: [],
      failed_repositories: [],
    },
  }, 'UNA-1');
  assert.equal(out.title, 'Pushed (UNA-1)');
  assert.equal(out.kind, 'success');
  assert.match(out.message, /pushed 2 repo\(s\) to branch UNA-1: client, backend/);
});

test('formatPushResult: nothing pushed reads "Nothing to push", not a misleading "Pushed"', () => {
  const out = formatPushResult({
    ok: true,
    body: {
      pushed: false,
      branch: 'UNA-2742',
      pushed_repositories: [],
      skipped_repositories: [{ repository_id: 'admin-backend', reason: 'nothing to push' }],
      failed_repositories: [],
    },
  }, 'UNA-2742');
  assert.equal(out.title, 'Nothing to push (UNA-2742)');
  assert.equal(out.kind, 'info');
  assert.match(out.message, /admin-backend: nothing to push/);
  assert.doesNotMatch(out.message, /no action/);
});

test('formatPushResult: all-failed push is an error toast that lists the repos', () => {
  const out = formatPushResult({
    ok: true,
    body: {
      pushed: false,
      branch: 'UNA-2742',
      pushed_repositories: [],
      skipped_repositories: [],
      failed_repositories: [{ repository_id: 'kafka-connect-elasticsearch', error: '403 no push access' }],
    },
  }, 'UNA-2742');
  assert.equal(out.title, 'Push failed (UNA-2742)');
  assert.equal(out.kind, 'error');
  assert.match(out.message, /✗ kafka-connect-elasticsearch: 403 no push access/);
});

test('formatPushResult: partial (some pushed, some failed) downgrades to a warning', () => {
  const out = formatPushResult({
    ok: true,
    body: {
      pushed: true,
      branch: 'UNA-9',
      pushed_repositories: ['client'],
      skipped_repositories: [],
      failed_repositories: [{ repository_id: 'lib', error: 'denied' }],
    },
  }, 'UNA-9');
  assert.equal(out.title, 'Pushed (UNA-9)');
  assert.equal(out.kind, 'warning');
  assert.match(out.message, /pushed 1 repo\(s\) to branch UNA-9: client/);
  assert.match(out.message, /✗ lib: denied/);
});

test('formatPushResult falls back to a generic title without a task id', () => {
  const out = formatPushResult({
    ok: true,
    body: { pushed: false, pushed_repositories: [], skipped_repositories: [], failed_repositories: [] },
  });
  assert.equal(out.title, 'Nothing to push');
  assert.match(out.message, /already in sync/);
});

test('formatPushResult surfaces a request failure', () => {
  const out = formatPushResult({ ok: false, error: 'boom' }, 'UNA-1');
  assert.equal(out.kind, 'error');
  assert.equal(typeof out.title, 'string');
  assert.equal(out.title.length > 0, true);
});

// Three previously-duplicated formatters now share building blocks
// here. The tests pin the bullet shape + classification rules so
// the next button to land can rely on them.

test('formatRequestFailure surfaces error string with the caller-supplied title', () => {
  const out = formatRequestFailure(
    { ok: false, error: 'connect timeout' },
    'Pull failed',
  );
  assert.equal(out.title, 'Pull failed');
  assert.equal(out.kind, 'error');
  assert.match(out.message, /connect timeout/);
});

test('formatRequestFailure falls back to body.error and finally to "unknown error"', () => {
  const withBodyError = formatRequestFailure(
    { ok: false, body: { error: 'rate limited' } },
    'X failed',
  );
  assert.match(withBodyError.message, /rate limited/);
  const noClue = formatRequestFailure({ ok: false }, 'X failed');
  assert.equal(noClue.message, 'unknown error');
});

test('formatPushSummary uses count_only mode for the update-source toast', () => {
  const out = formatPushSummary(
    { pushed_repositories: ['a', 'b'] },
    { pushedSummary: 'count_only' },
  );
  assert.equal(out, '✓ pushed 2 repo(s) to remote');
});

test('formatPushSummary uses with_ids mode for the finish toast', () => {
  const out = formatPushSummary(
    { pushed_repositories: ['client', 'server'] },
    { pushedSummary: 'with_ids' },
  );
  assert.equal(out, '✓ pushed 2 repo(s): client, server');
});

test('formatPushSummary surfaces failures with a "; "-joined detail string', () => {
  const out = formatPushSummary({
    failed_repositories: [
      { repository_id: 'a', error: 'auth' },
      { repository_id: 'b', error: 'net' },
    ],
  });
  assert.equal(out, '✗ push failed: a: auth; b: net');
});

test('formatPushSummary names each skipped repo and its real reason', () => {
  // It used to collapse every skip to "already in sync (N repo(s))" —
  // the one line that reads as "kato pushed my work" even when a clone
  // was still on master with nothing committed to the task branch.
  const out = formatPushSummary({
    pushed_repositories: [],
    skipped_repositories: [
      { repository_id: 'lib', reason: "clone is on 'master', not the task branch 'UNA-9'" },
      { repository_id: 'api', reason: 'nothing to push — clean tree' },
    ],
    failed_repositories: [],
  });
  assert.match(out, /lib: clone is on 'master'/);
  assert.match(out, /api: nothing to push/);
  assert.equal(out.split('\n').length, 2);
});

test('formatPushResult reports repos folded in from the task tags', () => {
  const out = formatPushResult({
    ok: true,
    body: {
      pushed: true,
      branch: 'UNA-9',
      synced_repositories: ['assessment-core-lib'],
      pushed_repositories: ['assessment-core-lib'],
      skipped_repositories: [],
      failed_repositories: [],
    },
  }, 'UNA-9');
  assert.match(out.message, /added from the task's tags: assessment-core-lib/);
  assert.match(out.message, /pushed 1 repo\(s\) to branch UNA-9/);
});

test('formatPushSummary returns null when nothing happened', () => {
  assert.equal(formatPushSummary({}), null);
});

test('formatPullResult: success path lists per-repo commit counts and titles "Pulled"', () => {
  const out = formatPullResult({
    ok: true,
    body: {
      pulled_repositories: [
        { repository_id: 'client', commits_pulled: 3 },
        { repository_id: 'server', commits_pulled: 1 },
      ],
      skipped_repositories: [],
      failed_repositories: [],
    },
  });
  assert.equal(out.title, 'Pulled');
  assert.equal(out.kind, 'success');
  assert.match(out.message, /✓ client: pulled 3 commit\(s\)/);
  assert.match(out.message, /✓ server: pulled 1 commit\(s\)/);
});

test('formatPullResult: dirty-tree skip is a warning bullet, not a failure', () => {
  const out = formatPullResult({
    ok: true,
    body: {
      pulled_repositories: [],
      skipped_repositories: [{
        repository_id: 'client',
        reason: 'dirty_working_tree',
        detail: 'has uncommitted edits',
      }],
      failed_repositories: [],
    },
  });
  assert.equal(out.kind, 'warning');
  assert.match(out.message, /⚠ client: has uncommitted edits/);
});

test('formatPullResult: already-in-sync renders as "nothing to pull"', () => {
  const out = formatPullResult({
    ok: true,
    body: {
      pulled_repositories: [],
      skipped_repositories: [{ repository_id: 'client', reason: 'already_in_sync' }],
      failed_repositories: [],
    },
  });
  assert.match(out.message, /• client: nothing to pull/);
});

test('formatPullResult: any failure with no successes is an error toast', () => {
  const out = formatPullResult({
    ok: true,
    body: {
      pulled_repositories: [],
      skipped_repositories: [],
      failed_repositories: [{ repository_id: 'client', error: 'fetch refused' }],
    },
  });
  assert.equal(out.kind, 'error');
  assert.equal(out.title, 'Pull failed');
  assert.match(out.message, /✗ client: fetch refused/);
});

test('formatPullResult: a failure filed as a skip is never green', () => {
  // What an older kato sent for a fast-forward git refused: the toast read
  // it as a green "Nothing to pull" over a list of git errors.
  const out = formatPullResult({
    ok: true,
    body: {
      pulled_repositories: [],
      skipped_repositories: [
        { repository_id: 'client', reason: 'pull_failed', detail: 'fatal: Not possible to fast-forward' },
        { repository_id: 'server', reason: 'already_in_sync' },
      ],
      failed_repositories: [],
    },
  });
  assert.notEqual(out.kind, 'success');
  assert.equal(out.title, 'Not pulled');
  assert.match(out.message, /• client: fatal: Not possible to fast-forward/);
});

test('formatPullResult: only "nothing to do" skips leave it green', () => {
  const out = formatPullResult({
    ok: true,
    body: {
      skipped_repositories: [
        { repository_id: 'client', reason: 'already_in_sync' },
        { repository_id: 'server', reason: 'remote_branch_missing' },
      ],
    },
  });
  assert.equal(out.kind, 'success');
  assert.equal(out.title, 'Nothing to pull');
});

test('formatPullResult: a plan main task\'s merge says a merge commit was made', () => {
  const out = formatPullResult({
    ok: true,
    body: { pulled_repositories: [{ repository_id: 'client', commits_pulled: 9, merged: true }] },
  });
  assert.equal(out.kind, 'success');
  assert.equal(out.title, 'Pulled');
  assert.match(out.message, /✓ client: merged 9 commit\(s\) from origin — a merge commit was made here; Push sends it/);
});

test('formatPullResult: a merge left with conflicts is a warning naming the repo', () => {
  const body = {
    pulled_repositories: [{ repository_id: 'server', commits_pulled: 1 }],
    conflicted_repositories: [{ repository_id: 'client', conflicted_files: ['a.py', 'b.py'], branch: 'UNA-1' }],
  };
  const asked = formatPullResult({ ok: true, body }, { chatDelivered: true });
  assert.equal(asked.kind, 'warning');
  assert.equal(asked.title, 'Pulled with conflicts to resolve');
  assert.match(asked.message, /⚠ client: merged with 2 conflicted files — the agent was asked to resolve them, then Push/);
  const notAsked = formatPullResult({ ok: true, body });
  assert.match(notAsked.message, /⚠ client: merged with 2 conflicted files — resolve them, then Push/);
});

test('mergeConflictInstruction names what was merged and every conflicted file', () => {
  const text = mergeConflictInstruction(
    [{ repository_id: 'client', conflicted_files: ['a.py'] }, { repository_id: 'server', conflicted_files: ['b.py'] }],
    'origin/UNA-1',
  );
  assert.match(text, /^I merged origin\/UNA-1 into this task branch and there are merge conflicts\./);
  assert.match(text, /do NOT try git commands/);
  assert.match(text, /\n- client: a\.py\n- server: b\.py$/);
});

test('formatPullResult: partial success (some pulled + some failed) downgrades to warning', () => {
  const out = formatPullResult({
    ok: true,
    body: {
      pulled_repositories: [{ repository_id: 'client', commits_pulled: 2 }],
      skipped_repositories: [],
      failed_repositories: [{ repository_id: 'server', error: 'fetch refused' }],
    },
  });
  assert.equal(out.kind, 'warning');
  assert.equal(out.title, 'Pull partially completed');
});

test('formatPullResult: empty workspace shows the friendly placeholder', () => {
  const out = formatPullResult({ ok: true, body: {} });
  assert.match(out.message, /no repositories in workspace/);
});

test('formatUpdateSourceResult: pushed-and-updated shows both lines', () => {
  const out = formatUpdateSourceResult({
    ok: true,
    body: {
      updated: true,
      pushed: { pushed_repositories: ['client'] },
      updated_repositories: ['client'],
    },
  });
  assert.equal(out.title, 'Source updated');
  assert.match(out.message, /✓ pushed 1 repo\(s\) to remote/);
  assert.match(out.message, /✓ source updated for 1 repo\(s\): client/);
});

test('formatUpdateSourceResult: per-repo warnings get the right marker', () => {
  const out = formatUpdateSourceResult({
    ok: true,
    body: {
      updated: true,
      pushed: {},
      updated_repositories: ['client'],
      warnings: [
        { warning: 'stash reapplied with conflicts', stash_conflict: true },
        { warning: 'note something else', stash_conflict: false },
      ],
    },
  });
  assert.match(out.message, /⚠ stash reapplied with conflicts/);
  assert.match(out.message, /• note something else/);
});

test('formatFinishResult: full happy path includes push, PR, and move-to-review lines', () => {
  const out = formatFinishResult({
    ok: true,
    body: {
      finished: true,
      pushed: { pushed_repositories: ['client'] },
      pull_request: {
        created_pull_requests: [{ url: 'https://example/pr/1' }],
      },
      moved_to_review: true,
    },
  });
  assert.equal(out.title, 'Done — task finalised');
  assert.match(out.message, /✓ pushed 1 repo\(s\): client/);
  assert.match(out.message, /✓ opened 1 pull request\(s\): https:\/\/example\/pr\/1/);
  assert.match(out.message, /✓ ticket moved to In Review/);
});

test('formatFinishResult: a plan sub-task goes to Done and waits for its merge', () => {
  const out = formatFinishResult({
    ok: true,
    body: { finished: true, pushed: { pushed_repositories: ['client'] }, pull_request: {}, moved_to_done: true },
  });
  assert.match(out.message, /✓ ticket moved to Done — its plan counts it done once its pull request is merged/);
  assert.doesNotMatch(out.message, /In Review/);
  assert.equal(out.kind, 'success');
});

test('formatFinishResult: says whether the team was told in Slack', () => {
  const done = (slack) => formatFinishResult({
    ok: true,
    body: { finished: true, pushed: { pushed_repositories: ['client'] }, pull_request: {}, moved_to_review: true, slack },
  }, 'UNA-1');
  assert.match(done({ status: 'posted', error: '' }).message, /✓ ticket moved to In Review\n✓ posted to Slack$/);
  assert.equal(done({ status: 'posted', error: '' }).kind, 'success');
  assert.match(
    done({ status: 'already_posted', error: '' }).message,
    /✓ already posted to Slack, nothing committed since$/,
  );
  // An "already posted" for another reason says that reason, not "nothing committed".
  assert.match(
    done({ status: 'already_posted', error: 'the post is still being sent' }).message,
    /✓ already posted to Slack \(the post is still being sent\)$/,
  );
  // Posted again because something was committed since the last post.
  const again = done({ status: 'posted_again', error: '' });
  assert.match(again.message, /✓ posted to Slack again: it changed since the last post$/);
  assert.equal(again.kind, 'success');
  assert.doesNotMatch(done({ status: 'not_set_up', error: '' }).message, /Slack/);
  assert.doesNotMatch(done(null).message, /Slack/);
  const failed = done({ status: 'failed', error: 'the Slack webhook is not valid any more' });
  // A post that did not happen is a problem: first, and the toast is amber (sticky).
  assert.match(failed.message, /^⚠ not posted to Slack: the Slack webhook is not valid any more\n/);
  assert.equal(failed.kind, 'warning');
  assert.equal(failed.title, 'Done — task finalised (UNA-1)');  // the work itself landed
  assert.match(done({ status: 'failed' }).message, /not posted to Slack: see the kato log/);
});

test('formatFinishResult: title includes task id when supplied', () => {
  // The toast title used to be just "Done — task finalised" — when an
  // operator had several tabs mid-flow it was easy to lose track of
  // which task the toast was for. Passing ``taskId`` interpolates it
  // into the title.
  const out = formatFinishResult(
    {
      ok: true,
      body: {
        finished: true,
        pushed: { pushed_repositories: ['client'] },
        pull_request: { skipped_existing: ['client'] },
        moved_to_review: true,
      },
    },
    'UNA-2536',
  );
  assert.equal(out.title, 'Done — task finalised (UNA-2536)');
});

test('formatFinishResult: omitting task id keeps the bare title', () => {
  const out = formatFinishResult({
    ok: true,
    body: {
      finished: true,
      pushed: { pushed_repositories: [] },
      pull_request: {},
      moved_to_review: true,
    },
  });
  assert.equal(out.title, 'Done — task finalised');
});

test('formatFinishResult: missing move-to-review surfaces the reason', () => {
  const out = formatFinishResult({
    ok: true,
    body: {
      finished: false,
      pushed: { pushed_repositories: [] },
      pull_request: { skipped_existing: ['client'] },
      moved_to_review: false,
      move_error: 'state field locked',
    },
  });
  assert.equal(out.title, 'Done — partial completion');
  assert.match(out.message, /✗ ticket did NOT move to In Review: state field locked/);
});

test('formatFinishResult: pushed but no pull request — amber, and the ticket stays where it is', () => {
  // KAN-1: the change went up, its pull request could not be opened, so the
  // ticket must not read "moved to In Review" under "PR failed".
  const out = formatFinishResult({
    ok: true,
    body: {
      finished: false,
      pushed: { pushed_repositories: ['shop-be'] },
      pull_request: {
        failed_repositories: [{
          repository_id: 'shop-be',
          error: 'missing pull request API token for repository shop-be; add a GitHub token in Settings → Git provider → GitHub',
        }],
      },
      moved_to_review: false,
      move_error: 'no pull request for shop-be — fix that and press Done again',
    },
  }, 'KAN-1');
  assert.equal(out.title, 'Done — partial completion (KAN-1)');
  assert.equal(out.kind, 'warning');
  assert.match(out.message, /Settings → Git provider → GitHub/);
  assert.match(out.message, /✗ ticket did NOT move to In Review: no pull request for shop-be — fix that and press Done again/);
  assert.doesNotMatch(out.message, /✓ ticket moved/);
});



test('formatMergeResult: a blocked repo shows its real reason, not "already up to date"', () => {
    const out = formatMergeResult({
      ok: true,
      body: {
        merged_repositories: [],
        skipped_repositories: [{
          repository_id: 'backend',
          reason: 'wrong_branch_checked_out',
          detail: "workspace is on 'master', expected 'feat/x' — checkout first",
        }],
        failed_repositories: [],
      },
    });
    // Nothing at all worked here, so the wholesale verdict is honest.
    assert.equal(out.title, 'Merge blocked');
    assert.equal(out.kind, 'error');
    assert.ok(out.message.includes("workspace is on 'master'"));
    assert.ok(!out.message.includes('already up to date'));
  });

test('formatMergeResult: genuinely up-to-date repos keep the calm info toast', () => {
    const out = formatMergeResult({
      ok: true,
      body: {
        merged_repositories: [],
        skipped_repositories: [
          { repository_id: 'client', reason: 'already_up_to_date', detail: '' },
        ],
        failed_repositories: [],
      },
    });
    assert.equal(out.title, 'Nothing to merge');
    assert.equal(out.kind, 'info');
    assert.ok(out.message.includes('client: already up to date'));
  });

test('formatMergeResult: a merge that first saved uncommitted work says so', () => {
    const out = formatMergeResult({
      ok: true,
      body: {
        merged_repositories: [{
          repository_id: 'backend', commits_merged: 3,
          default_branch: 'master', wip_committed: true,
        }],
        skipped_repositories: [],
        failed_repositories: [],
      },
    });
    assert.equal(out.title, 'Default branch merged');
    assert.ok(out.message.includes('merged 3 commit(s) from master'));
    assert.ok(out.message.includes('WIP commit'));
  });

test('formatMergeConflicts NAMES each conflicted repository with its file count', () => {
  const out = formatMergeConflicts([
    { repository_id: 'ob-love-admin-backend', default_branch: 'master',
      conflicted_files: ['a.py', 'b.py', 'c.py'] },
    { repository_id: 'ob-love-admin-client', default_branch: 'master',
      conflicted_files: ['x.js'] },
  ], { chatDelivered: true });

  assert.equal(out.kind, 'warning');
  assert.equal(out.title, 'Merged master — conflicts to resolve');
  // Each repo is named, with correct singular/plural counts.
  assert.ok(out.message.includes('ob-love-admin-backend: 3 conflicted files'));
  assert.ok(out.message.includes('ob-love-admin-client: 1 conflicted file'));
  assert.ok(out.message.includes('Asked Claude in the chat'));
});

test('formatMergeConflicts falls back gracefully when repos differ / chat unreachable', () => {
  const out = formatMergeConflicts([
    { repository_id: 'backend', default_branch: 'master', conflicted_files: ['a'] },
    { repository_id: 'client', default_branch: 'main', conflicted_files: ['b'] },
  ], { chatDelivered: false });

  // Mixed default branches → generic branch phrasing in the title.
  assert.equal(out.title, 'Merged the default branch — conflicts to resolve');
  assert.ok(out.message.includes('backend: 1 conflicted file'));
  assert.ok(out.message.includes('client: 1 conflicted file'));
  assert.ok(out.message.includes("Couldn't reach the chat"));
});

test('formatMergeConflicts includes the task id in the title when given', () => {
  // Regression: this toast (like every other global/backgrounded-task
  // toast) named the repo but never the task — in a multi-task operator
  // session there was no way to tell which tab's merge just conflicted.
  const out = formatMergeConflicts(
    [{ repository_id: 'ob-love-admin-backend', default_branch: 'master',
       conflicted_files: ['a.py', 'b.py', 'c.py'] }],
    { chatDelivered: true, taskId: 'UNA-2536' },
  );
  assert.equal(out.title, 'Merged master — conflicts to resolve (UNA-2536)');
});

test('formatMergeConflicts omits the task-id suffix when no taskId is given', () => {
  const out = formatMergeConflicts(
    [{ repository_id: 'backend', default_branch: 'master', conflicted_files: ['a'] }],
    { chatDelivered: true },
  );
  assert.equal(out.title, 'Merged master — conflicts to resolve');
});

test('a blocked branch switch is flagged with the warning marker', () => {
  // ``blocked`` means git refused and NOTHING changed — the operator has
  // to look. A bullet would read as routine.
  const out = formatUpdateSourceResult({
    ok: true,
    body: {
      updated: false,
      pushed: {},
      updated_repositories: [],
      warnings: [
        { warning: 'local changes would be overwritten', blocked: true },
      ],
    },
  });
  assert.match(out.message, /⚠ local changes would be overwritten/);
});

test('the pre-upgrade stash_conflict shape is still flagged', () => {
  // An in-flight response from a kato that has not restarted yet must not
  // be silently downgraded to a bullet.
  const out = formatUpdateSourceResult({
    ok: true,
    body: {
      updated: true,
      pushed: {},
      updated_repositories: [],
      warnings: [{ warning: 'old shape', stash_conflict: true }],
    },
  });
  assert.match(out.message, /⚠ old shape/);
});

test('a carried-changes note is routine, not a warning', () => {
  const out = formatUpdateSourceResult({
    ok: true,
    body: {
      updated: true,
      pushed: {},
      updated_repositories: ['client'],
      warnings: [{ warning: 'changes carried across untouched', blocked: false }],
    },
  });
  assert.match(out.message, /• changes carried across untouched/);
});


// ── Approve push ───────────────────────────────────────────────────────────
// The button that had no toast at all: "i clicked on push button. no
// indication or message when push is done."

test('formatApprovePushResult: a completed publish names the PRs and the ticket move', () => {
  const out = formatApprovePushResult({
    ok: true,
    body: {
      approved: true,
      result: {
        status: 'ready_for_review',
        pull_requests: [{ repository_id: 'client', url: 'https://host/pr/1' }],
        failed_repositories: [],
      },
    },
  }, 'UNA-2742');
  assert.equal(out.kind, 'success');
  assert.equal(out.title, 'Pushed (UNA-2742)');
  assert.match(out.message, /https:\/\/host\/pr\/1/);
  assert.match(out.message, /ticket moved to In Review/);
});

test('formatApprovePushResult: no commits is NOT reported as a push', () => {
  // The quiet false success. The publish returns 200 and the button
  // disappears, so silence read as "pushed" — when in fact nothing left the
  // machine and the ticket did not move.
  const out = formatApprovePushResult({
    ok: true,
    body: { approved: true, result: { status: 'no_changes', pull_requests: [] } },
  }, 'UNA-1');
  assert.equal(out.kind, 'warning');
  assert.equal(out.title, 'Nothing was pushed (UNA-1)');
  assert.match(out.message, /no commits/);
});

test('formatApprovePushResult: a partial publish is red and lists the failures first', () => {
  const out = formatApprovePushResult({
    ok: true,
    body: {
      approved: true,
      result: {
        status: 'partial_failure',
        pull_requests: [{ repository_id: 'ok-repo', url: 'u' }],
        failed_repositories: [{ repository_id: 'bad-repo', error: 'auth 401' }],
      },
    },
  });
  assert.equal(out.kind, 'error');
  assert.match(out.message.split('\n')[0], /^✗ bad-repo: auth 401/);
});

test('formatApprovePushResult: a lost pending publish explains the restart', () => {
  // Pending approvals live in memory; a kato restart drops them and this
  // 404s. The work is safe — say so and name the way through, instead of
  // handing over the bare server string.
  const out = formatApprovePushResult({
    ok: false, status: 404, body: { error: 'no pending publish for this task' },
  }, 'UNA-9');
  assert.equal(out.kind, 'error');
  assert.equal(out.title, 'Nothing left to approve (UNA-9)');
  assert.match(out.message, /restarted/);
  assert.match(out.message, /safe in the workspace/);
  assert.match(out.message, /Push button/);
});

test('formatApprovePushResult: a publish with no result is never green', () => {
  // approve_push ran and came back empty — the move-to-review step failed.
  const out = formatApprovePushResult({ ok: true, body: { approved: true, result: null } });
  assert.equal(out.kind, 'error');
  assert.match(out.title, /did not finish/);
});

test('formatApprovePushResult: an unrecognised status is not assumed to be success', () => {
  const out = formatApprovePushResult({
    ok: true, body: { approved: true, result: { status: 'something_new' } },
  });
  assert.notEqual(out.kind, 'success');
  assert.match(out.message, /something_new/);
});

// ── Create pull request ────────────────────────────────────────────────────

test('formatCreatePullRequestResult: opened PRs are named', () => {
  const out = formatCreatePullRequestResult({
    ok: true,
    body: {
      created: true,
      created_pull_requests: [{ repository_id: 'client', url: 'https://host/pr/7' }],
      skipped_existing: [],
      failed_repositories: [],
    },
  }, 'UNA-3');
  assert.equal(out.kind, 'success');
  assert.equal(out.title, 'Opened 1 pull request(s) (UNA-3)');
  assert.match(out.message, /https:\/\/host\/pr\/7/);
});

test('formatCreatePullRequestResult: a skip says WHY, not just "skipped"', () => {
  // "already open" and "there is nothing to review" are different answers
  // and the operator acts differently on each.
  const out = formatCreatePullRequestResult({
    ok: true,
    body: {
      created_pull_requests: [],
      skipped_existing: [
        { repository_id: 'a', url: 'u' },
        { repository_id: 'b', reason: 'no changes vs main' },
      ],
      failed_repositories: [],
    },
  });
  assert.equal(out.kind, 'info');
  assert.match(out.message, /• a: PR already open/);
  assert.match(out.message, /• b: no changes vs main/);
});

test('formatCreatePullRequestResult: failures are red and lead', () => {
  const out = formatCreatePullRequestResult({
    ok: true,
    body: {
      created_pull_requests: [{ repository_id: 'ok', url: 'u' }],
      skipped_existing: [],
      failed_repositories: [{ repository_id: 'bad', error: '401' }],
    },
  });
  assert.equal(out.kind, 'error');
  assert.match(out.message.split('\n')[0], /^✗ bad: 401/);
});


// ── Green means the work really landed ───────
// "don't show me a updated source green box for this, it is very misleading"
// — a "Source not updated" toast had come out green. The colour is decided
// beside the title now.

const sourceResult = (body) => formatUpdateSourceResult({ ok: true, body: { pushed: {}, ...body } });

test('Update source: green only when a source really moved', () => {
  const out = sourceResult({ updated: true, updated_repositories: ['api'] });
  assert.equal(out.title, 'Source updated');
  assert.equal(out.kind, 'success');
});

test('Update source: a repository that failed makes it red, and says why', () => {
  const out = sourceResult({
    updated: false,
    updated_repositories: [],
    failed_repositories: [
      { repository_id: 'api', error: 'not updated, because its work did not reach the remote: 403' },
    ],
  });
  assert.equal(out.kind, 'error');
  assert.match(out.title, /^Source not updated/);
  assert.match(out.message, /did not reach the remote: 403/);
});

test('Update source: git refusing the switch is red, not updated', () => {
  const out = sourceResult({
    updated: false,
    updated_repositories: [],
    warnings: [{ repository_id: 'api', warning: 'local changes would be overwritten', blocked: true }],
  });
  assert.equal(out.kind, 'error');
  assert.match(out.title, /^Source not updated/);
  assert.doesNotMatch(out.message, /source updated for/);
});

test('Update source: some updated and some not is amber, problems first', () => {
  const out = sourceResult({
    updated: true,
    updated_repositories: ['web'],
    failed_repositories: [{ repository_id: 'api', error: 'boom' }],
  });
  assert.equal(out.kind, 'warning');
  assert.match(out.title, /^Source partially updated/);
  assert.ok(out.message.indexOf('api') < out.message.indexOf('source updated for'));
});

test('Update source: nothing to do is neither green nor a failure', () => {
  const out = sourceResult({
    updated: false,
    updated_repositories: [],
    skipped_repositories: [{ repository_id: 'api', reason: 'no changes in workspace clone' }],
  });
  assert.equal(out.title, 'Nothing to update');
  assert.equal(out.kind, 'info');
});

test('Update source: a note on a real update is amber', () => {
  const out = sourceResult({
    updated: true,
    updated_repositories: ['api'],
    warnings: [{ warning: 'changes carried across untouched', blocked: false }],
  });
  assert.equal(out.kind, 'warning');
});

test('Update source: a request that failed is red', () => {
  assert.equal(formatUpdateSourceResult({ ok: false, body: { error: 'nope' } }).kind, 'error');
});

test('formatPushSummary: one repository pushing does not hide the one that failed', () => {
  const out = formatPushSummary({
    pushed_repositories: ['web'],
    failed_repositories: [{ repository_id: 'api', error: '403' }],
  });
  assert.match(out, /✓ pushed 1 repo\(s\)/);
  assert.match(out, /✗ push failed: api: 403/);
});

test('formatPushSummary: a skip that is a problem always shows, a harmless one only alone', () => {
  const out = formatPushSummary({
    pushed_repositories: ['web'],
    skipped_repositories: [
      { repository_id: 'api', reason: 'clone is on master', problem: true },
      { repository_id: 'docs', reason: 'nothing to push' },
    ],
  });
  assert.match(out, /✗ could not push api: clone is on master/);
  assert.doesNotMatch(out, /docs/);
});

test('formatPushResult: a skip that is a problem is a failed push, not "Nothing to push"', () => {
  const out = formatPushResult({
    ok: true,
    body: { skipped_repositories: [{ repository_id: 'api', reason: 'clone is on master', problem: true }] },
  }, 'T-1');
  assert.equal(out.title, 'Push failed (T-1)');
  assert.equal(out.kind, 'error');
  assert.match(out.message, /✗ api: clone is on master/);
});

test('formatPushResult: pushed some with a problem elsewhere is amber', () => {
  const out = formatPushResult({
    ok: true,
    body: {
      pushed_repositories: ['web'],
      skipped_repositories: [{ repository_id: 'api', reason: 'clone is on master', problem: true }],
    },
  });
  assert.equal(out.kind, 'warning');
});

const finishResult = (body) => formatFinishResult({ ok: true, body: { pull_request: {}, ...body } });

test('Done: green only when everything landed', () => {
  const out = finishResult({
    finished: true, moved_to_review: true, pushed: { pushed_repositories: ['api'] },
    pull_request: { created_pull_requests: [{ url: 'u' }] },
  });
  assert.equal(out.title, 'Done — task finalised');
  assert.equal(out.kind, 'success');
});

test('Done: a repository left behind is amber even though the ticket moved', () => {
  const out = finishResult({
    finished: true, moved_to_review: true,
    pushed: { pushed_repositories: ['web'], failed_repositories: [{ repository_id: 'api', error: '403' }] },
  });
  assert.equal(out.title, 'Done — partial completion');
  assert.equal(out.kind, 'warning');
  assert.match(out.message, /✗ push failed: api: 403/);
});

test('Done: a pull request that failed beside one that opened is shown', () => {
  const out = finishResult({
    finished: true, moved_to_review: true, pushed: {},
    pull_request: {
      created_pull_requests: [{ url: 'u' }],
      failed_repositories: [{ repository_id: 'api', error: 'no token' }],
    },
  });
  assert.equal(out.kind, 'warning');
  assert.match(out.message, /✗ PR failed: api: no token/);
});

test('Done: nothing reaching the remote is red', () => {
  const out = finishResult({
    finished: false, moved_to_review: false, move_error: 'not moving',
    pushed: { failed_repositories: [{ repository_id: 'api', error: '403' }] },
  });
  assert.equal(out.kind, 'error');
});

test('Done: only the ticket move failing stays amber: the work landed', () => {
  const out = finishResult({
    finished: false, moved_to_review: false, move_error: 'tracker down',
    pushed: { pushed_repositories: ['api'] },
  });
  assert.equal(out.kind, 'warning');
});

test('Done: a request that failed is red', () => {
  assert.equal(formatFinishResult({ ok: false, body: {} }).kind, 'error');
});

test('Update source: a failed push is told once, as that repository\'s failure', () => {
  const out = sourceResult({
    updated: false,
    updated_repositories: [],
    pushed: { failed_repositories: [{ repository_id: 'api', error: 'remote: 403' }] },
    failed_repositories: [
      { repository_id: 'api', error: 'not updated, because its work did not reach the remote: remote: 403' },
    ],
  });
  assert.equal(out.message.split('remote: 403').length - 1, 1);
});

test('Update source: a harmless push skip is still mentioned', () => {
  const out = sourceResult({
    updated: true,
    updated_repositories: ['api'],
    pushed: { skipped_repositories: [{ repository_id: 'api', reason: 'nothing to push — origin already has every commit' }] },
  });
  assert.match(out.message, /• push skipped api: nothing to push/);
});


// A plan's sub-task: the repositories it did not change follow its main
// task's branch, so it can be tested with the rest of the plan.
test('formatUpdateSourceResult: a sub-task\'s other repositories are named on the main task\'s branch', () => {
  const out = formatUpdateSourceResult({
    ok: true,
    body: {
      updated: true,
      pushed: { pushed_repositories: ['api'] },
      updated_repositories: ['api'],
      main_branch: 'UNA-3267',
      main_branch_repositories: ['web', 'core'],
      skipped_repositories: [{ repository_id: 'docs', reason: "UNA-3267, the main task's branch, is not on the remote yet" }],
    },
  });
  assert.equal(out.title, 'Source updated');
  assert.equal(out.kind, 'success');
  assert.match(out.message, /✓ source updated for 1 repo\(s\): api/);
  assert.match(out.message, /✓ on UNA-3267, the main task's branch, for 2 repo\(s\): web, core/);
  assert.match(out.message, /• skipped docs: UNA-3267, the main task's branch, is not on the remote yet/);
});

test('formatUpdateSourceResult: only main-branch moves still read as updated, never "nothing"', () => {
  const out = formatUpdateSourceResult({
    ok: true,
    body: { updated: true, main_branch: 'UNA-1', main_branch_repositories: ['web'] },
  });
  assert.equal(out.title, 'Source updated');
  assert.doesNotMatch(out.message, /no source repositories updated/);
});


// ----- formatHandoverResult -----

function handover(status, steps, assignee = { handle: 'jane', name: 'Jane Doe' }) {
  return { ok: status !== 'failed', body: { status, assignee, steps } };
}

test('formatHandoverResult: every step done is green, one line each', () => {
  const toast = formatHandoverResult(handover('handed_over', [
    { step: 'assign', ok: true, detail: '' },
    { step: 'tag', ok: true, detail: '' },
    { step: 'comments', ok: true, detail: "deleted 2 of kato's comments" },
    { step: 'note', ok: true, detail: '' },
    { step: 'open', ok: true, detail: '' },
    { step: 'stop', ok: true, detail: 'stopped' },
  ]));
  assert.equal(toast.kind, 'success');
  assert.equal(toast.title, 'Handed over to Jane Doe');
  assert.deepEqual(toast.message.split('\n'), [
    'Assigned to Jane Doe.',
    'Tagged kato:wait-editing — their kato opens it as a chat and waits for them.',
    "Deleted 2 of kato's comments.",
    'Posted who has it now.',
    'Moved to Open — their kato picks it up on its next scan.',
    'Stopped the agent here.',
  ]);
});

test('formatHandoverResult: problems are red and listed first', () => {
  const toast = formatHandoverResult(handover('handed_over_with_problems', [
    { step: 'assign', ok: true, detail: '' },
    { step: 'tag', ok: true, detail: '' },
    { step: 'comments', ok: false, detail: 'not allowed' },
    { step: 'note', ok: false, detail: 'refused' },
    { step: 'open', ok: false, detail: 'workflow' },
    { step: 'stop', ok: false, detail: 'stuck' },
  ]));
  assert.equal(toast.kind, 'error');
  assert.equal(toast.title, 'Handed over to Jane Doe, with problems');
  const lines = toast.message.split('\n');
  assert.deepEqual(lines.slice(0, 4), [
    "⚠ Kato's old comments: not allowed. The hand-over note still clears them for every kato.",
    '⚠ The hand-over note was not posted: refused. Retry handover to release the ticket to Jane Doe.',
    '⚠ Not moved to Open: workflow. Move it to Open so their kato picks it up.',
    '⚠ The agent here did not stop: stuck',
  ]);
  assert.equal(lines[4], 'Assigned to Jane Doe.');
});

test('formatHandoverResult: a failed tag says the ticket was left where it was', () => {
  const toast = formatHandoverResult(handover('handed_over_with_problems', [
    { step: 'assign', ok: true, detail: '' },
    { step: 'tag', ok: false, detail: 'tag store down' },
  ]));
  assert.match(toast.message, /^⚠ Not tagged kato:wait-editing: tag store down\. The ticket was left where it was/);
});

test('formatHandoverResult: an unpublished pickup note leaves handover incomplete', () => {
  const result = handover('handed_over_with_problems', [
    { step: 'assign', ok: true, detail: '' },
    { step: 'note', ok: false, detail: 'refused' },
  ]);
  result.body.landed = false;
  const toast = formatHandoverResult(result);
  assert.equal(toast.title, 'Handover incomplete');
  assert.match(toast.message, /Retry handover/);
});

test('formatHandoverResult: left for their kato to start on by itself', () => {
  const done = formatHandoverResult(handover('handed_over', [
    { step: 'assign', ok: true, detail: '' },
    { step: 'untag', ok: true, detail: '' },
  ]));
  assert.equal(done.kind, 'success');
  assert.equal(done.message.split('\n')[1], 'Not tagged kato:wait-editing — their kato starts working on it by itself.');
  const stuck = formatHandoverResult(handover('handed_over_with_problems', [
    { step: 'assign', ok: true, detail: '' },
    { step: 'untag', ok: false, detail: 'tag store down' },
  ]));
  assert.equal(stuck.kind, 'error');
  assert.equal(stuck.message.split('\n')[0],
    '⚠ kato:wait-editing could not be taken off: tag store down. Their kato will open it as a chat and wait for Jane Doe instead.');
});

test('formatHandoverResult: a failed assignment is "Not handed over"', () => {
  const toast = formatHandoverResult(handover('failed', [
    { step: 'assign', ok: false, detail: 'Unknown user' },
  ], { handle: 'jane', name: '' }));
  assert.equal(toast.title, 'Not handed over');
  assert.equal(toast.kind, 'error');
  assert.equal(toast.message, '⚠ Not assigned to jane: Unknown user');
});

test('formatHandoverResult: nothing blocking, no agent, no names, an unknown step', () => {
  const toast = formatHandoverResult(handover('handed_over_with_problems', [
    { step: 'comments', ok: true, detail: '' },
    { step: 'stop', ok: true, detail: 'no agent was running' },
    { step: 'later', ok: true, detail: '' },
    { step: 'mystery', ok: false, detail: 'odd' },
  ], null));
  assert.deepEqual(toast.message.split('\n'), [
    '⚠ mystery: odd',
    "Nothing of kato's blocked it.",
    'No agent was running here.',
  ]);
  assert.equal(toast.title, 'Handed over to them, with problems');
});

test('formatHandoverResult: a refusal with no steps is the request failure', () => {
  assert.deepEqual(
    formatHandoverResult({ ok: false, status: 409, body: { error: 'agent is working' } }),
    { title: 'Not handed over', kind: 'error', message: 'agent is working' },
  );
  assert.equal(formatHandoverResult(null).title, 'Not handed over');
});


test('handoverLanded: only an answered request whose ticket got all the way to them', () => {
  assert.equal(handoverLanded({ ok: true, body: { landed: true } }), true);
  assert.equal(handoverLanded({ ok: true, body: { landed: false } }), false);
  assert.equal(handoverLanded({ ok: true, body: { landed: 'yes' } }), false);
  assert.equal(handoverLanded({ ok: true, body: {} }), false);  // an older kato
  assert.equal(handoverLanded({ ok: false, body: { landed: true } }), false);
  assert.equal(handoverLanded({ ok: true }), false);
  assert.equal(handoverLanded(null), false);
});

test('formatHandoverResult: deleting here was asked for but the ticket stopped half way', () => {
  const stopped = { ok: true, body: {
    status: 'handed_over_with_problems', landed: false, assignee: { handle: 'jane', name: 'Jane Doe' },
    steps: [{ step: 'assign', ok: true, detail: '' }, { step: 'tag', ok: false, detail: 'tag store down' }],
  } };
  const toast = formatHandoverResult(stopped, { removeHere: true });
  assert.equal(toast.kind, 'error');
  const lines = toast.message.split('\n');
  assert.match(lines[0], /^⚠ Not tagged kato:wait-editing: tag store down/);
  assert.equal(lines[1], KEPT_HERE_LINE);
  assert.equal(lines[2], 'Assigned to Jane Doe.');
  // Not asked for: not said.
  assert.ok(!formatHandoverResult(stopped).message.includes(KEPT_HERE_LINE));
});

test('formatHandoverResult: deleting here after a hand-over that landed adds nothing', () => {
  const landed = { ok: true, body: {
    status: 'handed_over', landed: true, assignee: { handle: 'jane', name: 'Jane Doe' },
    steps: [{ step: 'assign', ok: true, detail: '' }],
  } };
  const toast = formatHandoverResult(landed, { removeHere: true });
  assert.equal(toast.kind, 'success');
  assert.equal(toast.message, 'Assigned to Jane Doe.');
});
