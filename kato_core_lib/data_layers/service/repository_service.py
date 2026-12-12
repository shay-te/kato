from __future__ import annotations

import copy
import os
import shutil
import threading
import time
from types import SimpleNamespace
from pathlib import Path

from bitbucket_core_lib.bitbucket_core_lib.helpers.git_auth import git_http_auth_header
from agent_core_lib.agent_core_lib.helpers.agent_prompt_utils import (
    PR_DESCRIPTION_FILENAME,
)
from git_core_lib.git_core_lib.client.git_client import GitClientMixin
from git_core_lib.git_core_lib.helpers.branch_name_utils import branch_name_problem
from git_core_lib.git_core_lib.helpers.git_clean_utils import (
    generated_artifact_paths_from_status,
    git_ready_command_summary,
    status_contains_only_removable_artifacts,
    validation_report_paths_from_status,
)
from kato_core_lib.data_layers.data.task import Task
from kato_core_lib.data_layers.data.fields import RepositoryFields
from kato_core_lib.helpers.kato_tag_utils import task_branch
from provider_client_base.provider_client_base.data.fields import PullRequestStates
from utils_core_lib.utils_core_lib.text_utils import (
    normalized_text,
    text_from_attr,
)
from kato_core_lib.data_layers.service.pull_request_lookup import PullRequestLookup
from kato_core_lib.data_layers.service.repository_inventory_service import (
    PullRequestApiNotSetUp,
    RepositoryInventoryService,
)
from kato_core_lib.data_layers.service.repository_publication_service import (
    RepositoryPublicationService,
)
from kato_core_lib.data_layers.service.workspace_manager import (
    _KATO_METADATA_FILENAME,
)


class _NothingToCommit(Exception):
    """Every dirty path was a publication exclusion — nothing left to save.

    Distinct from a git failure: an empty index here is the correct outcome
    (the only dirty file was a validation report), not an error to report.
    """


# ONE CLONE PER TARGET PATH, process-wide.
#
# Two provisioning runs for the same task overlap routinely — the Files-tab
# Sync button and the scan tick's reconcile share no lock — and each submits
# ``ensure_clone`` for the FULL repo set across four workers. Without this, the
# second call inspects a directory the first is still downloading into: the
# working tree is empty, no refs exist yet, and the only thing under
# ``objects/pack`` is the ``tmp_pack_*`` stream — which is exactly the
# signature of an INTERRUPTED clone, so the repair deleted a live clone out
# from under the other thread. git then died with "unable to write file
# …/objects/pack/pack-<sha>.pack: No such file or directory" and the sync
# reported a repository that had been cloning perfectly well (UNA-2417).
#
# Serialising per path makes "is this clone reusable?" and "clone it" one
# atomic decision, which is the only way the question can be answered
# correctly: any gap between them is the race.
_clone_locks_guard = threading.Lock()
_clone_locks: dict[str, threading.Lock] = {}

# A live download has BYTES on disk and was touched moments ago. Freshness
# alone is not enough: a clone killed a second before kato looks has an
# equally fresh scratch file — and it is EMPTY, which is the documented shape
# of a clone killed mid-fetch (see ``_is_partial_pack_download``). Both halves
# are load-bearing, and together they keep the repair working on a dead clone
# while never touching one that is still arriving.
_LIVE_DOWNLOAD_SECONDS = 10.0

#: How every ``push_skip_reason`` that means "the remote is not missing
#: anything" starts. Any other reason means work did NOT reach the remote.
NOTHING_TO_PUSH = 'nothing to push'
PUSH_WRONG_BRANCH = 'clone is on '


def _clone_lock_for(target: Path) -> threading.Lock:
    """The process-wide lock for one clone directory."""
    try:
        key = str(Path(target).resolve())
    except OSError:
        key = str(target)
    with _clone_locks_guard:
        lock = _clone_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _clone_locks[key] = lock
        return lock


def _temp_pack_stats(target: Path) -> dict[str, tuple[int, float]]:
    """``{name: (size, mtime)}`` for the scratch packs a fetch streams into."""
    pack = Path(target) / '.git' / 'objects' / 'pack'
    stats: dict[str, tuple[int, float]] = {}
    try:
        for child in pack.iterdir():
            if not _is_partial_pack_download(child.name):
                continue
            info = child.stat()
            stats[child.name] = (info.st_size, info.st_mtime)
    except OSError:
        return {}
    return stats


def _clone_download_is_live(target: Path) -> bool:
    """True when a pack is still arriving into this clone.

    The lock above serialises kato's OWN clones; this is the second line of
    defence for a clone it cannot see — a second kato, or the operator's own
    ``git clone`` into the same folder. A download in flight is
    indistinguishable on disk from an abandoned one apart from this: it has
    received bytes, and it received them just now.

    Unreadable answers False, so a permissions problem never blocks the
    repair.
    """
    now = time.time()
    return any(
        size > 0 and now - mtime < _LIVE_DOWNLOAD_SECONDS
        for size, mtime in _temp_pack_stats(target).values()
    )


def _is_partial_pack_download(name: str) -> bool:
    """True for the scratch files ``git`` writes while fetching a pack.

    A fetch streams into ``objects/pack/tmp_pack_XXXXXX`` and only renames it
    to ``pack-<sha>.pack`` once the whole thing has arrived, so a clone killed
    mid-download leaves one of these behind and NOTHING else. git treats them
    as garbage itself — ``git gc`` prunes stale ``tmp_*`` files.

    This is load-bearing for the interrupted-clone repair. Counting a
    tmp_pack as "real objects" is what made
    ``_clone_is_empty_of_objects`` answer False on the very shape it exists
    to recognise: the repair never fired, and the operator got git's raw
    "ambiguous argument 'HEAD'" instead — from a repo holding one 0-byte
    scratch file.

    Narrow on purpose. A FINISHED ``pack-<sha>.pack`` or ``.idx`` is real
    content and must keep answering False, because that answer is what
    licenses deleting the directory.
    """
    return str(name or '').startswith('tmp_')


def _is_per_task_workspace_clone(repository) -> bool:
    """True when ``repository.local_path`` is under a per-task kato workspace.

    Per-task clones live at ``<workspace_root>/<task_id>/<repo_id>/``
    next to a ``.kato-meta.json`` sidecar; legacy / shared clones live
    elsewhere on disk and don't carry the sidecar. We use this signal
    to keep per-task clones on the task branch across publish ops
    (the "restore to master after push" behavior is for shared clones).
    """
    local_path = str(getattr(repository, 'local_path', '') or '').strip()
    if not local_path:
        return False
    try:
        return (Path(local_path).parent / _KATO_METADATA_FILENAME).is_file()
    except OSError:
        return False


def _task_id_of_clone(repository) -> str:
    """The task a per-task workspace clone belongs to ('' for any other folder).

    A clone lives at ``<workspace_root>/<task_id>/<repo_id>/``: the folder
    above it is named by kato for the task, and never by the agent.
    """
    if not _is_per_task_workspace_clone(repository):
        return ''
    return Path(str(getattr(repository, 'local_path', '') or '').strip()).parent.name


def _in_progress_reason(operation: str) -> str:
    """What to tell the operator about a half-done ``git <operation>`` in a clone."""
    finish = 'git bisect reset' if operation == 'bisect' else f'git {operation} --continue'
    stop = 'git bisect reset' if operation == 'bisect' else f'git {operation} --abort'
    return (
        f'a git {operation} is in progress in the clone. Kato leaves it alone: '
        f'finish it ({finish}) or stop it ({stop}) first.'
    )


class RepositoryHasNoChangesError(RuntimeError):
    """Raised when a task branch has nothing to publish in a given repo.

    A typed exception (rather than a string-matched RuntimeError) lets
    the publisher tell ``"the work was a no-op for this repo"`` apart
    from genuine publish failures. The former is a normal outcome for
    multi-repo tasks where a repository is tagged for context but the
    agent didn't change any of its files; the latter blocks the task.
    """


class RepositoryService(GitClientMixin, RepositoryInventoryService):
    """Manage repository worktree preparation, branch publication, and cleanup."""

    def __init__(self, repositories_config, max_retries: int) -> None:
        super().__init__(repositories_config, max_retries)
        self._publication_service = RepositoryPublicationService(self, max_retries)
        # ``task_id -> branch`` a plan's sub-task merges into ('' = none);
        # see ``attach_plan_merge_target``. None until the host wires it.
        self._plan_merge_target = None
        # Serialises merge-finalisation so a burst of polled reads (Files
        # tab + Changes tab both refresh ~every 5s) can't race two commits
        # of the same pending merge. Finalisation is rare, so one lock for
        # the service is plenty.
        self._merge_finalize_lock = threading.Lock()

    def _build_git_http_auth_header(self, repository) -> str:
        return git_http_auth_header(
            self._with_host_token(repository),
            bitbucket_username_attr=RepositoryFields.BITBUCKET_USERNAME,
        )

    def _with_host_token(self, repository):
        """``repository`` carrying its git host's token from Settings.

        A repository got its token only when its pull request API was set up
        (``_prepare_pull_request_api``), so a git call that came first — the
        Push button after a restart — sent NO token, and git signed in with
        whatever login the computer had saved for that address (a username in
        the remote makes git ask the Keychain / credential manager). An old one
        missing a scope refused the push with a 403 while the token in Settings
        could push (UNA-3477, 2026-11-17). A copy: the inventory's own object is
        left as it was. An SSH remote signs in with a key, never a token.
        """
        if repository is None or text_from_attr(repository, 'token'):
            return repository
        remote = text_from_attr(repository, 'remote_url').lower()
        if not remote.startswith(('https://', 'http://')):
            return repository
        try:
            provider = self._resolved_pull_request_provider(repository)
        except PullRequestApiNotSetUp:
            return repository
        _, token = self._resolved_pull_request_api_values(repository, provider)
        if not token:
            return repository
        resolved = copy.copy(repository)
        resolved.provider = provider
        resolved.token = token
        return resolved

    def prepare_task_repositories(
        self, repositories: list[object], *, pull_requests_required: bool = True,
    ) -> list[object]:
        """Ready each repository. With ``pull_requests_required`` off, a repository
        pull requests cannot be set up for is still ready for its branch."""
        self._validate_git_executable()
        return [
            self._prepare_task_repository(repository, pull_requests_required=pull_requests_required)
            for repository in repositories
        ]

    def ensure_clone(self, repository, target_path) -> None:
        """Clone the repo's remote into ``target_path`` if it isn't already.

        Idempotent: if ``target_path/.git`` exists the objects are already
        there, so the clone is skipped (the rest of the pipeline will fetch /
        reset / check out the task branch). Used by per-task workspace mode —
        each ticket gets its own clone-set so parallel tasks don't share
        branch state.

        ``.git`` existing is NOT proof the clone finished. ``git clone``
        creates the git directory first and checks the working tree out
        afterwards, so an interruption between the two — a killed process, a
        network drop, a full disk — leaves a folder holding nothing but
        ``.git``. This used to return on that state unconditionally, and
        because the check only ever asked "does .git exist", every later run
        agreed the repo was "already on disk, reusing". The clone stayed
        empty permanently and the agent reported it: "event-core-lib cloned
        but is empty — only a .git directory, no checked-out files".
        """
        self._validate_git_executable()
        target = Path(str(target_path))
        # Held across the reuse check AND the clone — see ``_clone_lock_for``.
        with _clone_lock_for(target):
            self._ensure_clone_locked(repository, target)

    def _ensure_clone_locked(self, repository, target: Path) -> None:
        """``ensure_clone``'s body, with this path's clone lock held."""
        if (target / '.git').is_dir():
            self._restore_unchecked_out_clone(repository, target)
            if (target / '.git').is_dir():
                return
            # The clone was removed as unrepairable (an interrupted clone
            # holding no objects). Fall through and fetch it again in THIS
            # call — returning here would leave the folder missing until
            # some later tick, and the repos behind it unbranched again.
        target.parent.mkdir(parents=True, exist_ok=True)
        remote_url = normalized_text(text_from_attr(repository, 'remote_url'))
        if not remote_url:
            raise ValueError(
                f'cannot clone repository {repository.id}: no remote_url configured'
            )
        # ``git -C <parent> clone <url> <name>`` keeps the call shape the
        # rest of this service uses. Auth is whatever the user has set
        # up on their host (ssh-agent, git credential helper, or token
        # baked into the URL); kato doesn't manage credentials at the
        # transport layer.
        try:
            self._run_git(
                str(target.parent),
                ['clone', *self._clone_speedup_args(repository, target), remote_url,
                 target.name],
                f'failed to clone {repository.id} from {remote_url} into {target}',
                repository,
            )
        except Exception:
            # A NON-ZERO CLONE IS NOT ALWAYS A FAILED CLONE.
            #
            # git's own words for the case this handles:
            #
            #     warning: Clone succeeded, but checkout failed.
            #     You can inspect what was checked out with 'git status'
            #     and retry with 'git restore --source=HEAD :/'
            #
            # The objects are all there and the branch is set; only the
            # working tree is empty. git exits non-zero anyway, so this call
            # raised and the repair below — which does exactly what git's
            # advice says — was never reached. The operator got a clone that
            # looked like kato had deleted every file in the repo, and had to
            # restore it by hand.
            #
            # So: attempt the restore first, and re-raise only if the clone is
            # still unusable. The restore is safe here for the same reason it
            # is safe anywhere — it refuses to touch a directory that holds
            # any file besides ``.git``.
            if not self._clone_is_usable_after_repair(repository, target):
                raise
            self.logger.warning(
                'clone of %s exited non-zero but left a complete repository; '
                'restored the working tree instead of failing the task',
                repository.id,
            )
            return
        # A clone of an EMPTY remote — a repository created on the provider
        # with no commits and no branches yet — exits 0 and lands with no
        # objects and no refs: byte-for-byte the state an interrupted clone
        # leaves. The repair below therefore deleted it as "interrupted", the
        # sync logged "✓ cloned", and branch prep then failed on the missing
        # folder with "missing local repository path" — every sync, a fresh
        # clone thrown away, and nothing naming the real cause (UNA-3237).
        #
        # git exited 0, so this is not an interruption: the remote has nothing
        # to clone, and there is no branch to fork the task branch from or to
        # open a pull request into. Only the operator can fix that, so say so.
        # Nothing is left behind — the folder holds only ``.git`` — and the
        # next sync after the first push clones it normally.
        if self._clone_is_empty_of_objects(target):
            if [entry.name for entry in target.iterdir()] == ['.git']:
                shutil.rmtree(target, ignore_errors=True)
            raise RuntimeError(
                f'{repository.id} is an empty repository — its remote has no '
                f'commits or branches yet, so there is no branch to start the '
                f'task from. Push a first commit to it (for example a README '
                f'on its default branch), then sync again'
            )
        # A clone that exits 0 is still not proof of a usable checkout. The
        # reuse path below already had to learn this; a FRESH clone can land
        # the same way — ``--reference-if-able ... --dissociate`` does real
        # work after the objects arrive, and an interruption there leaves the
        # same ``.git``-only folder. Verified here too so the agent is never
        # handed an empty repository on the very first pickup: "he will just
        # delete the entire code from some repos".
        self._restore_unchecked_out_clone(repository, target)

    def _clone_is_usable_after_repair(self, repository, target: Path) -> bool:
        """Try to rescue a clone whose checkout failed. True when it worked.

        Never raises: the caller is already on a failure path and re-raises
        the ORIGINAL clone error, which names the real cause. A repair that
        also fails must not replace that with its own.
        """
        if not (target / '.git').is_dir():
            return False
        try:
            self._restore_unchecked_out_clone(repository, target)
        except Exception:
            self.logger.exception(
                'could not restore the working tree for %s after a failed '
                'clone', repository.id,
            )
            return False
        try:
            return any(
                entry.name != '.git' for entry in target.iterdir()
            )
        except OSError:
            return False

    def _restore_unchecked_out_clone(self, repository, target: Path) -> None:
        """Check out a clone that has ``.git`` but no working files.

        The repair is a checkout, not a re-clone: the objects are already on
        disk, so materialising the tree costs nothing and keeps whatever the
        interrupted clone did manage to fetch.

        ``-f`` is safe here ONLY because of the emptiness test above it. The
        working tree is verified to contain nothing at all besides ``.git``
        before this runs, so there is provably no uncommitted work for the
        force to discard. Do not lift that guard: this same flag, reached
        without that proof, is what destroyed 41 files of an operator's work
        through ``_make_git_ready_for_work``.

        An unborn HEAD with no objects is re-fetched (see below); an unborn
        HEAD that does hold objects returns quietly.

        A failed repair does raise. Past that point the clone is known to have
        commits and no files, which makes it unusable — handing that folder to
        the agent is what produced "cloned but is empty, only a .git
        directory". Raising routes it into
        ``provision_task_workspace_clones``'s existing handler, which marks
        the workspace errored and emits the mission-log line the UI turns into
        a notification. No new plumbing: the same path any clone failure takes.
        """
        try:
            if any(entry.name != '.git' for entry in target.iterdir()):
                return  # Files are present — the clone completed.
        except OSError:
            return
        try:
            head = self._git_stdout(
                str(target),
                ['rev-parse', '--verify', 'HEAD'],
                f'failed to read HEAD for {repository.id} at {target}',
                repository,
            )
        except Exception:
            head = ''
        if not normalized_text(head):
            # Unborn HEAD with an empty working tree. An INTERRUPTED clone
            # lands here with zero objects and no refs — ``git clone``
            # creates the directory before it fetches, so a process killed in
            # between leaves nothing else. (So does a clone of an EMPTY
            # remote: the two are identical on disk. Re-fetching tells them
            # apart — the fresh clone exits 0 and still holds nothing, which
            # ``_ensure_clone_locked`` reports as an empty repository.)
            #
            # Returning here left an interrupted clone unrepairable forever:
            # ``ensure_clone`` sees ``.git`` and skips, every later tick
            # agrees, and the agent is handed an empty folder while the
            # repos behind it never get branched. Re-cloning is not
            # guesswork when the clone provably holds nothing — there is
            # nothing to lose by fetching it again.
            if self._clone_is_empty_of_objects(target):
                if _clone_download_is_live(target):
                    # A clone is streaming into this directory right now, and
                    # a download in flight looks exactly like an abandoned
                    # one. Deleting it here is what killed the other clone
                    # mid-pack; leave it alone and let it finish.
                    self.logger.info(
                        'workspace clone for %s at %s is still downloading — '
                        'leaving it to finish', repository.id, target,
                    )
                    return
                self.logger.warning(
                    'workspace clone for %s at %s holds no git objects — an '
                    'interrupted clone; removing it so it can be cloned again',
                    repository.id, target,
                )
                shutil.rmtree(target, ignore_errors=True)
            return
        self.logger.warning(
            'workspace clone for %s at %s has no checked-out files; '
            'restoring the working tree from HEAD', repository.id, target,
        )
        self._run_git(
            str(target),
            ['checkout', '-f', 'HEAD'],
            f'failed to restore the working tree for {repository.id} at {target} '
            f'(the clone has commits but no checked-out files)',
            repository,
        )

    @staticmethod
    def _clone_is_empty_of_objects(target: Path) -> bool:
        """True when the clone has no git objects AND no refs.

        The signature of an interrupted clone, and deliberately narrow: a
        repository with any commit has refs or objects on disk. A clone of an
        EMPTY remote also answers True — it is identical on disk — and holds
        nothing to lose either. Anything unreadable answers False, so a
        permissions problem never becomes a deletion.
        """
        try:
            objects = target / '.git' / 'objects'
            if not objects.is_dir():
                return False
            for entry in objects.iterdir():
                # ``info`` and ``pack`` exist in every fresh clone; anything
                # else under objects/ means real content arrived.
                if entry.name not in ('info', 'pack'):
                    return False
                if entry.name == 'pack' and entry.is_dir():
                    if any(
                        not _is_partial_pack_download(child.name)
                        for child in entry.iterdir()
                    ):
                        return False
            refs = target / '.git' / 'refs'
            if refs.is_dir():
                for _root, _dirs, files in os.walk(refs):
                    if files:
                        return False
            packed = target / '.git' / 'packed-refs'
            return not packed.is_file()
        except OSError:
            return False

    def _clone_speedup_args(self, repository, target: Path) -> list[str]:
        """Reuse the operator's existing checkout as a local object source.

        A per-task workspace clone re-downloaded the WHOLE history over the
        network every time, which is what made the Files-tab sync button feel
        broken on a large repo (~39s for a 144MB repo here, vs ~7s with this).
        The inventory already knows where that repo is checked out on disk —
        the objects are sitting right there, so the network only has to carry
        what the local copy is missing.

        ``--dissociate`` is NOT optional: without it the new clone keeps an
        ``objects/info/alternates`` pointer at the operator's working tree,
        and the workspace silently corrupts the day they delete that
        directory or it gets gc'd. Dissociating copies the borrowed objects
        in, so the result is byte-for-byte an ordinary independent clone —
        same history, same refs, no external dependency.

        ``--reference-if-able`` (not ``--reference``) so a stale or
        unreadable path degrades to a normal clone instead of failing it.
        """
        local_path = normalized_text(text_from_attr(repository, 'local_path'))
        if not local_path:
            return []
        reference = Path(local_path)
        try:
            # Must be a real repository, and never the clone we're creating.
            if not (reference / '.git').is_dir():
                return []
            if reference.resolve() == target.resolve():
                return []
        except OSError:
            return []
        return ['--reference-if-able', str(reference), '--dissociate']

    def restore_task_repositories(
        self,
        repositories: list[object],
        *,
        force: bool = False,
    ) -> list[object]:
        self._validate_git_executable()
        for repository in repositories:
            self._restore_task_repository(repository, force=force)
        return repositories

    def prepare_task_branches(
        self,
        repositories: list[object],
        repository_branches: dict[str, str],
    ) -> list[object]:
        self._validate_git_executable()
        # PER-REPO ISOLATION. One repo's fault must not cost the others their
        # task branch.
        #
        # This was a bare loop, so the FIRST repo that raised ended the whole
        # pass and every repo after it in the list was simply never prepped —
        # left on the remote's default branch, silently, with push and PR
        # then skipping them because the task branch did not exist. One
        # corrupt clone (an interrupted ``git clone`` leaves ``.git`` with no
        # objects) took out every repo behind it, and the same abort came
        # from any per-repo fault: a clone whose local default branch is
        # ahead of origin, an untracked nested git repo ``clean -fd`` cannot
        # remove, an unreachable remote.
        #
        # Every repo is now attempted, and the failures are raised TOGETHER
        # at the end so the caller still fails loudly — the operator gets the
        # full list of what went wrong instead of only the first thing.
        failures: list[str] = []
        for repository in repositories:
            branch_name = normalized_text(repository_branches.get(repository.id, ''))
            if not branch_name:
                raise ValueError(
                    f'missing task branch name for repository {repository.id}'
                )
            try:
                self._refuse_branching_the_source_tree(repository, branch_name)
                self._prepare_task_branch(repository, branch_name)
            except Exception as exc:
                self.logger.exception(
                    'failed to prepare task branch %s for repository %s; '
                    'continuing with the other repositories',
                    branch_name, repository.id,
                )
                failures.append(f'{repository.id}: {exc}')
        if failures:
            raise RuntimeError(
                'failed to prepare task branches for '
                f'{len(failures)} of {len(repositories)} repositor'
                f'{"y" if len(failures) == 1 else "ies"} — the rest were '
                f'prepared: {"; ".join(failures)}'
            )
        return repositories

    def _refuse_branching_the_source_tree(self, repository, branch_name: str) -> None:
        """Refuse to create a task branch in the operator's SOURCE checkout.

        In workspace mode every task gets its own clone under the workspaces
        root, and branch prep is supposed to run against that clone. The
        repository objects carrying workspace paths are shallow copies —
        ``provision_task_workspace_clones`` returns the INVENTORY originals
        untouched whenever the workspace service is missing, so a single
        unwired dependency turns branch prep loose on the operator's live
        source tree instead. The symptom is not a crash: branches quietly
        appear in the folders the operator actually works in, while the task
        clone the agent is editing sits on master and never gets a PR.

        That source tree is a RUNNING system — the same reason
        ``update_source_to_task_branch`` refuses to stash. Checking out a
        branch under it can move files out from under a dev server, and it
        is never something the autonomous flow should do on its own.

        Fail-closed and BEFORE any git runs: with both roots configured and
        pointing at different trees, a path under the source root is a wiring
        bug by definition, and refusing costs one failed task while
        proceeding edits repositories kato does not own.
        """
        local_path = normalized_text(text_from_attr(repository, 'local_path'))
        source = self._source_tree_containing(local_path)
        if source is None:
            return
        raise RuntimeError(
            f'refusing to create branch {branch_name!r} in {local_path} — that '
            f'is inside the source tree ({source}), not this task\'s workspace '
            f'clone under {os.environ.get("KATO_WORKSPACES_ROOT", "")}. kato '
            f'never branches the folders you work in. The workspace clone was '
            f'not wired into branch preparation; check that '
            f'KATO_WORKSPACES_ROOT is set and the task workspace exists.'
        )

    @staticmethod
    def _source_tree_containing(local_path: str):
        """The operator's source root when ``local_path`` sits inside it.

        ``None`` when it does not, when either root is unconfigured, or when
        the two roots name the same tree — a legacy single-clone install,
        where the operator's checkout IS the working copy and everything
        below is legitimate.

        Extracted so the branch guard and the WIPE guard cannot disagree.
        They did, and in the worst possible direction: the branch guard was
        wired up while ``_make_git_ready_for_work`` was left open, so kato
        refused to CREATE A BRANCH in the operator's checkout and then ran
        ``checkout -f`` + ``reset --hard`` + ``clean -fd`` over the very same
        path. The cheap operation was guarded and the destructive one was
        not.
        """
        path = normalized_text(local_path)
        source_root = normalized_text(os.environ.get('REPOSITORY_ROOT_PATH', ''))
        # The workspaces root FALLS BACK to kato's own default, exactly as
        # WorkspaceManager.from_config does.
        #
        # Reading the env var alone made both guards inert on a normal
        # install: KATO_WORKSPACES_ROOT is documented as "Empty =
        # ~/.kato/workspaces" and the default is applied INTERNALLY, never
        # written back to the environment. So an operator who never set it
        # had no source-tree protection at all, while the tests — which set
        # both vars explicitly — passed. A guard that only works when a
        # variable happens to be set is worse than none, because everyone
        # believes it is on.
        workspaces_root = normalized_text(
            os.environ.get('KATO_WORKSPACES_ROOT', ''),
        ) or str(Path.home() / '.kato' / 'workspaces')
        # A source root is still REQUIRED: without it there is no "operator's
        # tree" to name.
        if not path or not source_root:
            return None
        # And the workspaces root must EXIST. That is what separates the two
        # installs the same env can describe:
        #
        #   * workspace mode — kato clones per task, so the root is on disk
        #     by the time branch prep runs (provisioning created it). A path
        #     under the source root here is a wiring bug, and guarding it is
        #     the whole point.
        #   * legacy single-clone — no per-task clones, so no root on disk,
        #     and the operator's checkout IS the thing to branch. Guarding it
        #     would break the install outright.
        #
        # Without this the default fallback above turned every legacy install
        # into a hard failure; with it, both are right.
        try:
            if not Path(workspaces_root).expanduser().is_dir():
                return None
        except OSError:
            return None
        try:
            source = Path(source_root).expanduser().resolve()
            workspaces = Path(workspaces_root).expanduser().resolve()
            candidate = Path(path).expanduser().resolve()
        except Exception:
            return None
        if source == workspaces or candidate.is_relative_to(workspaces):
            return None
        return source if candidate.is_relative_to(source) else None

    def get_repository(self, repository_id: str):
        # ``_repositories`` is lazy-initialized via ``_ensure_repositories``
        # — iterating it directly trips on ``None`` when nothing has
        # warmed the inventory yet (e.g. the planning UI's publish-state
        # poll firing before the first scan). Use the ensure-helper so
        # the load is idempotent and the iteration is always safe.
        for repository in self._ensure_repositories():
            if repository.id == repository_id:
                return repository
        # Direct folder lookup fallback — same fast path used by
        # _resolve_repository_for_tag, so a repo resolved by tag during
        # task setup is always findable here even if the warm-up walk
        # missed it (e.g. timing, walk error, or Windows path edge case).
        direct = self._discover_repository_at_named_folder(repository_id)
        if direct is not None:
            return direct
        raise ValueError(f'unknown repository id: {repository_id}')

    def build_branch_name(self, task: Task, repository) -> str:
        return self.task_branch_name(task.id)

    def task_branch_name(self, task_id: object) -> str:
        """The branch a task works on: the one it was named, else its id."""
        return task_branch(task_id, self._recorded_task_tags(normalized_text(task_id)))

    def create_pull_request(
        self,
        repository,
        title: str,
        source_branch: str,
        description: str = '',
        commit_message: str = '',
    ) -> dict[str, str]:
        created = self._publication_service.create_pull_request(
            repository,
            title,
            source_branch,
            description=description,
            commit_message=commit_message,
        )
        # The review scan finds it now, not when a remembered "none" expires.
        self.pull_request_lookup.forget(repository, source_branch)
        return created

    def update_source_to_task_branch(
        self,
        repository,
        branch_name: str,
    ) -> dict[str, object]:
        """Switch the source-folder clone of ``repository`` to ``branch_name``.

        For the planning UI's "Update source" button: after a per-task
        clone has pushed its branch to the remote, the operator's
        live / running system (which lives at ``repository.local_path``
        in the inventory, NOT in the per-task workspace) needs to be
        on that branch and up-to-date so it can be tested end-to-end.

        NEVER STASHES. This used to stash → switch → pull → pop, which
        looks safe and is not: the operator's source folder is a RUNNING
        system, and the round trip rewrites their working files twice.
        A local dev config would revert for the duration of the switch and
        come back with a new mtime, so a running dev server picked up the
        committed config mid-switch and had to be restarted by hand on
        every single branch switch. Preserving the changes is not enough
        when the file itself is what a process is watching.

        Git does not need the stash here: ``git checkout`` carries
        uncommitted changes across a branch switch on its own, and only
        refuses when the switch would actually overwrite one of them.
        That refusal is rare and it is exactly the case a human should
        look at — so it is reported, not worked around.

        Steps:
          1. ``git fetch origin --prune``
          2. ``git checkout <branch_name>`` — uncommitted changes come
             along untouched. If git refuses because the switch would
             overwrite them, STOP: nothing is changed, and the blocking
             files are named in the result for the operator.
          3. ``git pull --ff-only origin <branch_name>``. Same rule: if
             the fast-forward would overwrite local changes, git refuses
             and we report which files rather than forcing it.

        Returns a status dict:
            {
              'updated': bool,   # False when a local change blocked it
              'blocked': bool,   # local changes stood in the way
              'blocking_paths': list[str],
              'carried_changes': bool,   # had local edits and kept them
              'warning': str,    # operator-readable note, may be empty
            }

        Raises ``RuntimeError`` only on truly catastrophic failures
        (missing local_path, not a git repo, fetch failed). A local
        change blocking the switch is NOT an exception — it is a normal
        answer the operator acts on.
        """
        local_path = str(getattr(repository, 'local_path', '') or '').strip()
        if not local_path:
            raise RuntimeError(
                f'repository {repository.id} has no local_path set; '
                'cannot update source folder',
            )
        if not (Path(local_path) / '.git').is_dir():
            raise RuntimeError(
                f'source folder for repository {repository.id} at '
                f'{local_path} is not a git repository',
            )
        # What the operator has in flight. Kept for the message only —
        # nothing is stashed, moved, or rewritten.
        try:
            status_output = self._working_tree_status(local_path)
        except Exception as exc:
            raise RuntimeError(
                f'failed to inspect source folder for {repository.id}: {exc}',
            ) from exc
        carried_changes = bool(status_output.strip())
        self._run_git(
            local_path,
            ['fetch', 'origin', '--prune'],
            f'failed to fetch origin for {repository.id} source folder',
        )
        # Checkout and pull are attempted WITHOUT touching the working
        # tree first. Git carries uncommitted changes across on its own and
        # refuses only when the operation would overwrite one of them —
        # which is the case a human should see, not one to force past.
        try:
            self._run_git(
                local_path,
                ['checkout', branch_name],
                f'failed to checkout branch {branch_name}',
            )
        except RuntimeError as exc:
            if not self._is_local_change_refusal(exc):
                raise
            return self._blocked_by_local_changes(
                repository, local_path, branch_name, exc, 'switching to',
            )
        try:
            self._run_git(
                local_path,
                ['pull', '--ff-only', 'origin', branch_name],
                f'failed to fast-forward {branch_name}',
            )
        except RuntimeError as exc:
            if not self._is_local_change_refusal(exc):
                raise
            return self._blocked_by_local_changes(
                repository, local_path, branch_name, exc, 'pulling',
            )
        warning = ''
        if carried_changes:
            # Said explicitly: the operator needs to know their edits are
            # still there and were never round-tripped through a stash.
            warning = (
                f'switched {repository.id} to {branch_name} and pulled; your '
                'uncommitted changes were carried across untouched (nothing '
                'was stashed)'
            )
        return {
            'updated': True,
            'blocked': False,
            'blocking_paths': [],
            'carried_changes': carried_changes,
            'warning': warning,
        }

    def _blocked_by_local_changes(
        self, repository, local_path: str, branch_name: str,
        exc: RuntimeError, action: str,
    ) -> dict:
        """Report a switch git refused, without changing anything.

        The old code stashed up front so this could not happen. It can now,
        and that is the point: it means the incoming branch genuinely
        conflicts with what the operator has open, which is a decision for
        them. Kato names the files and stops.
        """
        blocking = self._paths_from_git_refusal(str(exc))
        self.logger.warning(
            'update-source: %s %s in %s was blocked by local changes (%s)',
            action, branch_name, local_path, ', '.join(blocking) or exc,
        )
        listed = ', '.join(blocking) if blocking else 'see the detail below'
        return {
            'updated': False,
            'blocked': True,
            'blocking_paths': blocking,
            'carried_changes': True,
            'warning': (
                f'{repository.id}: kato did not finish {action} {branch_name} '
                f'because your local changes would be overwritten ({listed}). '
                f'Nothing was stashed or changed in {local_path} — your work '
                'and your current branch are exactly as you left them. '
                f'Detail: {exc}'
            ),
        }

    @staticmethod
    def _is_local_change_refusal(exc: Exception) -> bool:
        """Did git refuse specifically because of UNCOMMITTED work?

        Only that case is the operator's to decide about. A branch that
        does not exist, a diverged fast-forward, an unreachable origin —
        those are real failures and must keep raising, or removing the
        stash would quietly convert every error into a friendly "your
        local changes are in the way" that names no files and hides the
        actual problem.
        """
        detail = str(exc or '').lower()
        return any(marker in detail for marker in (
            'would be overwritten',
            'local changes to',
            'your local changes',
            'please commit your changes or stash them',
            'not uptodate',
        ))

    @staticmethod
    def _paths_from_git_refusal(detail: str) -> list[str]:
        """Pull the file list out of git's "would be overwritten" message.

        Git prints the offending paths on their own indented lines between
        the refusal and the "Please commit or stash" advice. Naming them is
        the difference between an operator knowing what to do and re-reading
        a wall of git output.
        """
        paths: list[str] = []
        collecting = False
        for line in str(detail or '').splitlines():
            lowered = line.strip().lower()
            if 'would be overwritten' in lowered or 'local changes to' in lowered:
                collecting = True
                continue
            if collecting:
                if not line.startswith((' ', '\t')) or not line.strip():
                    collecting = False
                    continue
                if lowered.startswith(('please', 'aborting', 'error', 'hint')):
                    collecting = False
                    continue
                paths.append(line.strip())
        return paths

    def publish_review_fix(
        self,
        repository,
        branch_name: str,
        commit_message: str = '',
    ) -> None:
        self._publication_service.publish_review_fix(
            repository,
            branch_name,
            commit_message=commit_message,
        )

    def list_pull_request_comments(
        self,
        repository,
        pull_request_id: str,
    ) -> list[dict[str, str]]:
        return self._publication_service.list_pull_request_comments(
            repository,
            pull_request_id,
        )

    @property
    def pull_request_lookup(self) -> PullRequestLookup:
        """THE way a branch's pull requests are asked of the host (remembered,
        paused on a 429) — see ``pull_request_lookup``."""
        lookup = self.__dict__.get('_pull_request_lookup')
        if lookup is None:
            lookup = PullRequestLookup(self._ask_host_for_pull_requests)
            self.__dict__['_pull_request_lookup'] = lookup
        return lookup

    def find_pull_requests(
        self,
        repository,
        *,
        source_branch: str = '',
        title_prefix: str = '',
        state: str = PullRequestStates.OPEN,
        cached: bool = True,
    ) -> list[dict[str, str]]:
        """The branch's open pull requests. ``cached``: an answer up to
        ``ANSWER_TTL_SECONDS`` old will do (polls, the UI); False asks now (an
        operator about to open one). Raises ``LookupPaused`` while the host
        asked kato to slow down and nothing remembered answers."""
        if not self._publication_service._ensure_pr_api_or_log_once(repository, 'lookup'):
            # No pull request API for it (a dependency repo with no token):
            # logged once per process, and no pull requests is the answer.
            return []
        return self.pull_request_lookup.find(
            repository,
            source_branch=source_branch,
            title_prefix=title_prefix,
            state=state,
            cached=cached,
        )

    def _ask_host_for_pull_requests(
        self, repository, *, source_branch: str, title_prefix: str, state: str,
    ) -> list[dict[str, str]]:
        """The one call that reaches the host — only ``PullRequestLookup`` makes it."""
        lookup = {'source_branch': source_branch, 'state': state}
        if title_prefix:
            lookup['title_prefix'] = title_prefix
        return self._pull_request_data_access(repository).find_pull_requests(**lookup)

    def pull_request_states(
        self,
        repository,
        *,
        source_branch: str,
    ) -> list[dict[str, str]]:
        """Every pull request ``source_branch`` has on ``repository``, any state.

        Each is the provider's normalized pull request: ``id``, ``url``,
        ``state`` (``open`` / ``merged`` / ``declined``, ``''`` if unknown),
        ``destination_branch``, ``created_at``.

        Unlike :meth:`find_pull_requests`, this never answers ``[]`` for "could
        not ask": a pull request API that cannot be prepared, or a provider
        call that fails, RAISES. Whoever asks whether a branch was merged
        reads ``[]`` as "this branch has no pull request", so a swallowed
        failure would be a wrong answer, not a missing one.
        """
        branch = normalized_text(source_branch)
        if not branch:
            # Without a branch the lookup is every pull request the
            # repository has — never what "this branch's states" means.
            raise ValueError(
                f'a source branch is required to read pull request states '
                f'for repository {repository.id}'
            )
        self._prepare_pull_request_api(repository)
        return self.pull_request_lookup.find(
            repository, source_branch=branch, state=PullRequestStates.ALL, cached=False,
        )

    def decline_open_pull_requests(self, repository, *, source_branch: str) -> list[dict[str, str]]:
        """Decline every OPEN pull request ``source_branch`` has on
        ``repository`` (the work was thrown away); returns those declined.
        Raises — never answers [] — when the pull request API cannot be asked
        or the host refuses, so a pull request left open is never reported as
        handled."""
        declined = []
        for pull_request in self.pull_request_states(repository, source_branch=source_branch):
            if str(pull_request.get('state') or '').lower() != PullRequestStates.OPEN:
                continue
            self._pull_request_data_access(repository).decline_pull_request(str(pull_request.get('id') or ''))
            declined.append(pull_request)
        return declined

    def _resolve_branch_state(self, repository, normalized_branch: str):
        """Shared preamble for the branch gates: validate + read HEAD.

        Returns ``(local_path, current_branch)`` once the workspace clone
        is locatable and its HEAD branch is readable, or ``None`` on any
        failure (empty path/branch, missing ``.git``, or a ``_current_branch``
        error). Callers map ``None`` to their own on-failure default —
        ``branch_needs_push`` to ``False`` (don't promise a push), and
        ``workspace_has_task_changes`` to ``True`` (fall through to the
        update path). They also keep their own ``current_branch !=
        normalized_branch`` handling and divergent tails.
        """
        local_path = str(getattr(repository, 'local_path', '') or '').strip()
        if not local_path or not normalized_branch:
            return None
        try:
            if not (Path(local_path) / '.git').is_dir():
                return None
        except OSError:
            return None
        try:
            current_branch = self._current_branch(local_path)
        except Exception:
            return None
        return local_path, current_branch

    def branch_needs_push(self, repository, branch_name: str) -> bool:
        """True when ``Push`` would actually publish something.

        The boolean face of :meth:`push_skip_reason` — an empty reason
        means the push would do real work.
        """
        return not self.push_skip_reason(repository, branch_name)

    def pull_request_skip_reason(self, repository, branch_name: str) -> str:
        """Why a pull request here would have nothing in it — ``''`` to open one.

        Opening a PR whose branch matches its destination produces an EMPTY
        pull request: no files, no diff, nothing to review. The operator has
        to notice and decline it, once per repo, every time.

        Two ways a task branch ends up with nothing to show, both reported:

        * the agent made a change and then reverted it, so the branch's
          commits cancel out;
        * a multi-repo task where one repo has the fix and the others were
          already merged — publishing re-opens a PR for every repo.

        The test is the DIFF against the destination, not the commit count:
        a revert leaves commits behind but no net change, and a commit-count
        check would call that publishable.

        Compared against the REMOTE destination (``origin/<branch>``) where
        possible — the local copy of it can be many commits stale, which
        would make an already-merged branch look like it still has work.

        Best-effort in the SAFE direction: any git failure returns ``''`` so
        the PR is still attempted. A missed empty PR is an annoyance; a
        suppressed real one loses work.
        """
        normalized_branch = (branch_name or '').strip()
        if not normalized_branch:
            return ''
        # Deliberately NOT ``_resolve_branch_state``: that also reads which
        # branch is checked out, which this comparison does not care about —
        # the refs are compared directly. Depending on it would make the
        # guard silently pass (publish) for a clone sitting on another
        # branch, which is one of the states that produces an empty PR.
        local_path = str(getattr(repository, 'local_path', '') or '').strip()
        if not local_path:
            return ''
        try:
            if not (Path(local_path) / '.git').is_dir():
                return ''
        except OSError:
            return ''
        try:
            destination = self.destination_branch(repository)
        except Exception:
            return ''
        if not destination or destination == normalized_branch:
            return ''
        base = self._pull_request_base_ref(local_path, destination)
        if not base:
            return ''
        try:
            # ``--quiet`` exits 1 when there IS a difference. Three dots so
            # the comparison is against the merge base: destination commits
            # the branch has not merged are not the branch's changes.
            self._run_git(
                local_path,
                ['diff', '--quiet', f'{base}...{normalized_branch}'],
                'diff check failed',
                repository,
            )
        except Exception:
            # Non-zero exit — there IS a diff, which is the publishable case.
            return ''
        return (
            f'no changes on {normalized_branch!r} compared with '
            f'{base!r} — a pull request would be empty'
        )

    def _pull_request_base_ref(self, local_path: str, destination: str) -> str:
        """``origin/<destination>`` when it exists, else the local branch."""
        remote_ref = f'origin/{destination}'
        try:
            self._run_git(
                local_path,
                ['rev-parse', '--verify', '--quiet', remote_ref],
                'remote ref check failed',
                None,
            )
            return remote_ref
        except Exception:
            pass
        try:
            self._run_git(
                local_path,
                ['rev-parse', '--verify', '--quiet', destination],
                'local ref check failed',
                None,
            )
            return destination
        except Exception:
            return ''

    def recover_clone_onto_task_branch(self, repository, branch_name: str) -> str:
        """Move a clone that never got branch-prepped onto its task branch.

        The classic mid-task repo: added after the task started, so nothing
        ever put its clone on the task branch. The agent then works on
        ``master``, and every push reports "nothing to push" — accurate, and
        a dead end. The operator's changes are sitting right there, and the
        only thing standing between them and a pull request is a checkout.

        Attempted ONLY when it is provably safe: the clone must have no
        commits of its own on the wrong branch. Uncommitted work is fine and
        is the normal case — the checkout below carries a dirty tree across
        with it, so the changes arrive on the task branch intact.

        The uncommitted tree is the WHOLE POINT of this method: a clone that
        was never branch-prepped has the agent's entire output sitting in it
        unstaged. The first version of this routed through
        ``_prepare_task_branch`` on the reasoning that it is "the" way to get
        onto a task branch. It is not — it is the START-OF-TASK path, and on
        a dirty tree it wipes to ``origin/<destination>`` without a stash.
        That shipped and destroyed 41 files of real work. Recovery must use
        ``_checkout_task_branch_preserving_worktree`` and nothing else.

        A clone that DOES have commits on the wrong branch is left alone and
        reported. Those commits would stay behind on that branch, and moving
        them is a rebase-or-cherry-pick decision with a real chance of losing
        work — not something to do silently on the operator's behalf while
        they are looking at a button that says "push".

        Returns '' on success, or a reason describing why it was not done.
        """
        normalized_branch = normalized_text(branch_name)
        if not normalized_branch:
            return 'no task branch name'
        state = self._resolve_branch_state(repository, normalized_branch)
        if state is None:
            return 'workspace clone is missing or its branch is unreadable'
        local_path, current_branch = state
        if current_branch == normalized_branch:
            return ''
        # Mid-rebase HEAD is detached, so the clone LOOKS like it is on the
        # wrong branch. Moving it now would abandon the half-applied rebase.
        in_progress = self._detached_operation_in_progress(local_path, current_branch)
        if in_progress:
            return _in_progress_reason(in_progress)
        # Same refusal ``prepare_task_branches`` makes, repeated here because
        # this method creates a branch WITHOUT going through it — a caller
        # holding an inventory object would otherwise branch the operator's
        # own checkout, which is exactly what happened the first time this
        # recovery was wired into the sync path.
        try:
            self._refuse_branching_the_source_tree(
                SimpleNamespace(id=repository.id, local_path=local_path),
                normalized_branch,
            )
        except RuntimeError as exc:
            return str(exc)
        try:
            destination_branch = self.destination_branch(repository)
            reference = self._comparison_reference(local_path, destination_branch)
        except Exception:
            return 'could not resolve the destination branch to compare against'
        try:
            # Same helper the push pre-check uses, so "has its own commits"
            # means the same thing in both places.
            own_commits = self._ahead_count(local_path, reference, current_branch)
        except Exception:
            return 'could not read the clone\'s commit history'
        if own_commits:
            return (
                f'clone is on {current_branch!r} and has {own_commits} '
                f'commit(s) of its own there. Moving them to '
                f'{normalized_branch!r} is a rebase or cherry-pick, which '
                f'kato will not do for you — do it in the clone, then push.'
            )
        try:
            self._checkout_task_branch_preserving_worktree(
                repository,
                local_path,
                normalized_branch,
            )
        except Exception as exc:
            return f'could not move the clone onto {normalized_branch!r}: {exc}'
        return ''

    def _moved_onto_task_branch(
        self, repository, current: str, branch_name: str,
    ) -> str:
        """Put kato's OWN clone back on its task branch. '' when it is there.

        A workspace clone on the wrong branch is kato's to fix: it created the
        folder, and nobody chose that branch — a re-clone simply lands on the
        remote's default branch. Refusing with "checkout first" made the
        operator do git surgery on kato's workspace to unblock a button
        (UNA-2417: "objective_love_core_lib: workspace is on 'master',
        expected 'UNA-2417' — checkout first", on every repo action, forever).

        Uses the safe recovery, so uncommitted work is carried across and a
        clone holding its OWN commits on the wrong branch is still refused —
        moving those is a rebase decision, not kato's to make. The returned
        reason says that, which is actionable; "checkout first" was not.
        """
        if current == branch_name:
            return ''
        reason = self.recover_clone_onto_task_branch(repository, branch_name)
        if reason:
            return (
                f'workspace is on {current!r}, expected {branch_name!r} — '
                f'{reason}'
            )
        self.logger.info(
            'moved the %s workspace clone onto its task branch %s before '
            'continuing', getattr(repository, 'id', '<unknown>'), branch_name,
        )
        return ''

    def _checkout_task_branch_preserving_worktree(
        self,
        repository,
        local_path: str,
        branch_name: str,
    ) -> None:
        """Move onto ``branch_name`` carrying any uncommitted work with it.

        Deliberately NOT ``_prepare_task_branch``. That is the start-of-task
        cleanup path: when the tree is dirty it calls
        ``_make_git_ready_for_work``, which runs ``checkout -f`` →
        ``reset --hard origin/<destination>`` → ``clean -fd`` and keeps NO
        stash of what it removed. Against a fresh clone that is correct and
        intended. Against a clone holding the agent's uncommitted output it
        deletes precisely the work the recovery exists to rescue.

        No ``-f``, no ``reset``, no ``clean`` here. A plain checkout carries
        modified files onto the new branch, and in the rare case where it
        could not, git REFUSES instead of overwriting — that refusal becomes
        the caller's reason string. The failure mode is "nothing happened",
        never "your changes are gone".
        """
        existing = self._git_stdout(
            local_path,
            ['branch', '--list', branch_name],
            f'failed to list local branches at {local_path}',
            repository,
        )
        self._run_git(
            local_path,
            ['checkout', branch_name] if existing else ['checkout', '-b', branch_name],
            f'failed to move repository at {local_path} onto {branch_name}',
            repository,
        )

    def push_skip_reason(self, repository, branch_name: str) -> str:
        """Why ``Push`` would do nothing here — ``''`` when it would push.

        The on-demand push path (``publish_review_fix``) refuses to
        proceed unless three preconditions hold; this check mirrors all
        three so the planning UI doesn't enable a button whose click
        would error:

        1. The workspace is currently checked out on ``branch_name`` —
           ``_assert_branch_checked_out`` rejects everything else.
        2. There would be at least one commit ahead of the destination
           branch after committing any dirty tree —
           ``_ensure_branch_is_publishable`` raises
           ``RepositoryHasNoChangesError`` when the branch is in sync.
        3. The push would actually send work to the remote — ``origin/
           <branch>`` is missing or behind, OR the working tree is dirty
           (the new commit will move local past origin).

        It returns the REASON rather than a bare False because every
        one of these failures used to reach the operator as the same
        "nothing to push" line. A repo whose clone never got moved onto
        the task branch (the classic symptom of a repo added mid-task)
        is indistinguishable, in that wording, from a repo that is
        genuinely in sync — so the work looked pushed when it was
        sitting untouched on master. Callers surface this text.

        Best-effort: any git failure yields a reason (never a push
        promise), so the button stays disabled rather than promising a
        push that won't work.
        """
        normalized_branch = (branch_name or '').strip()
        if not normalized_branch:
            return 'no task branch name'
        state = self._resolve_branch_state(repository, normalized_branch)
        if state is None:
            return 'workspace clone is missing or its branch is unreadable'
        local_path, current_branch = state
        # Precondition 1 — publish_review_fix asserts the workspace is
        # checked out on the task branch. If it isn't (e.g. workspace
        # was reset to master after a prior publish, or the clone was
        # added mid-task and never branch-prepped), there's nothing the
        # Push button can do without first checking out.
        if current_branch != normalized_branch:
            return (
                f'{PUSH_WRONG_BRANCH}{current_branch!r}, not the task branch '
                f'{normalized_branch!r} — nothing was committed to the '
                f'task branch, so there is nothing to push'
            )
        try:
            is_dirty = bool(self._working_tree_status(local_path).strip())
        except Exception:
            return 'could not read the working tree'
        # Precondition 2 — branch must be (or become, after committing
        # dirty tree) ahead of the destination branch.
        try:
            destination_branch = self.destination_branch(repository)
            comparison_reference = self._comparison_reference(
                local_path, destination_branch,
            )
        except Exception:
            return 'could not determine the destination branch'
        try:
            ahead_destination = self._ahead_count(
                local_path, comparison_reference, normalized_branch,
            )
        except Exception:
            return 'could not compare the task branch with its destination'
        if ahead_destination == 0 and not is_dirty:
            return f'{NOTHING_TO_PUSH} — no commits on the task branch and a clean tree'
        # Precondition 3 — push must send something the remote doesn't
        # already have. Dirty tree → upcoming commit will exceed origin.
        if is_dirty:
            return ''
        remote_reference = f'origin/{normalized_branch}'
        try:
            remote_branch_exists = self._git_reference_exists(
                local_path, remote_reference,
            )
        except Exception:
            return 'could not read the remote branch'
        if not remote_branch_exists:
            return ''
        try:
            ahead_remote, _behind = self._left_right_commit_counts(
                local_path, normalized_branch, remote_reference,
            )
        except Exception:
            return 'could not compare the task branch with origin'
        if ahead_remote > 0:
            return ''
        return f'{NOTHING_TO_PUSH} — origin already has every commit'

    def workspace_has_task_changes(self, repository, branch_name: str) -> bool:
        """True when the workspace clone has commits on the task branch.

        Drives the "Update source" skip path: ``update_source_to_task_branch``
        only does fetch / checkout / pull — it never commits. So the only
        thing that can propagate from the workspace to the operator's
        source folder is a commit that already lives on the task branch.
        Untracked artifacts left behind by the agent's test runs (npm
        install caches, .pytest_cache, build outputs, etc.) are
        deliberately NOT a "change" signal: counting them would falsely
        flip every repo to "changed" and pull the operator off their
        current branch for nothing.

        Returns ``True`` on any inspection failure so unexpected git
        states fall through to the update path rather than silently
        swallow real work the operator was expecting.

        Skip rules (return ``False``):
        - Workspace HEAD is not on the task branch — the agent never
          moved off master, so there is nothing branch-shaped to ship.
        - Workspace IS on the task branch but has zero commits ahead of
          the destination branch — branch exists but is empty of work.
        """
        normalized_branch = (branch_name or '').strip()
        state = self._resolve_branch_state(repository, normalized_branch)
        if state is None:
            return True
        local_path, current_branch = state
        if current_branch != normalized_branch:
            return False
        try:
            destination_branch = self.destination_branch(repository)
            comparison_reference = self._comparison_reference(
                local_path, destination_branch,
            )
            ahead = self._ahead_count(
                local_path, comparison_reference, normalized_branch,
            )
        except Exception:
            return True
        return ahead > 0

    def pull_workspace_clone(
        self,
        repository,
        branch_name: str,
        *,
        merge_when_diverged: bool = False,
        keep_conflicts: bool = True,
    ) -> dict[str, object]:
        """Bring ``origin/<branch_name>`` into the per-task workspace clone
        of ``repository``: a fast-forward, or — when asked — a merge.

        Operator-driven. Drives the planning UI's ``Pull`` button —
        symmetric to ``Push``. Refuses cleanly (does NOT auto-stash)
        when the working tree is dirty: pulling would risk colliding
        with in-progress agent edits, and the safer move is to let
        the operator commit / discard those first. ``update_source``
        is the place where we DO auto-stash, because it's targeting
        the operator's own checkout, not kato's working clone.

        A branch that moved on BOTH sides (commits here origin lacks, and
        commits on origin this clone lacks) cannot fast-forward. By default
        that is reported as ``diverged``. With ``merge_when_diverged`` —
        the task a plan was split from, whose remote branch is where every
        sub-task's pull request merges — origin's branch is merged in
        instead, exactly as ``Merge master`` merges the default branch:
        never a rebase (it would rewrite commits already shared and need a
        force push onto the branch the sub-tasks merge into), and nothing
        is pushed. On a conflict the markers are left for the agent to
        resolve (``keep_conflicts``), or the merge is aborted and the clone
        left as it was (``keep_conflicts=False``: a pull nobody pressed).

        Returns a status dict with one of:
            {'pulled': True,  'updated': bool, 'commits_pulled': int}
                (+ 'merged': True when origin's branch was merged in)
            {'pulled': False, 'conflicts': True, 'conflicted_files': [...]}
            {'pulled': False, 'reason': '<short>', 'detail': '<long>'}
        """
        local_path = str(getattr(repository, 'local_path', '') or '').strip()
        normalized_branch = (branch_name or '').strip()
        if not local_path:
            return {
                'pulled': False, 'reason': 'no_local_path',
                'detail': f'repository {repository.id} has no local_path set',
            }
        if not (Path(local_path) / '.git').is_dir():
            return {
                'pulled': False, 'reason': 'not_a_git_repo',
                'detail': f'workspace clone for {repository.id} at '
                          f'{local_path} is not a git repository',
            }
        if not normalized_branch:
            return {
                'pulled': False, 'reason': 'no_branch',
                'detail': f'no task branch for {repository.id}',
            }
        try:
            current = self._current_branch(local_path)
        except Exception as exc:
            return {
                'pulled': False, 'reason': 'branch_lookup_failed',
                'detail': str(exc),
            }
        # The branch the workspace is on must be the task branch we are
        # pulling into; otherwise a fast-forward would land in the wrong
        # place. Kato moves its own clone there rather than refusing — see
        # ``_moved_onto_task_branch`` — and reports only what it cannot fix.
        blocked = self._moved_onto_task_branch(
            repository, current, normalized_branch,
        )
        if blocked:
            return {
                'pulled': False, 'reason': 'wrong_branch_checked_out',
                'detail': blocked,
            }
        try:
            dirty = bool(self._working_tree_status(local_path).strip())
        except Exception as exc:
            return {
                'pulled': False, 'reason': 'status_check_failed',
                'detail': str(exc),
            }
        if dirty:
            return {
                'pulled': False, 'reason': 'dirty_working_tree',
                'detail': 'workspace has uncommitted changes; commit or '
                          'discard them before pulling',
            }
        try:
            self._run_git(
                local_path, ['fetch', 'origin', '--prune'],
                f'failed to fetch origin for {repository.id} workspace',
                repository,
            )
        except RuntimeError as exc:
            return {'pulled': False, 'reason': 'fetch_failed', 'detail': str(exc)}
        remote_reference = f'origin/{normalized_branch}'
        try:
            remote_exists = self._git_reference_exists(local_path, remote_reference)
        except Exception as exc:
            return {
                'pulled': False, 'reason': 'remote_lookup_failed',
                'detail': str(exc),
            }
        if not remote_exists:
            # No remote branch to pull from. Common right after a
            # fresh task before anything was pushed; not an error,
            # just a no-op.
            return {
                'pulled': True, 'updated': False, 'commits_pulled': 0,
                'reason': 'remote_branch_missing',
            }
        try:
            ahead, behind = self._left_right_commit_counts(
                local_path, normalized_branch, remote_reference,
            )
        except Exception as exc:
            return {
                'pulled': False, 'reason': 'commit_count_failed',
                'detail': str(exc),
            }
        if behind == 0:
            return {'pulled': True, 'updated': False, 'commits_pulled': 0}
        if ahead > 0:
            return self._pull_diverged_clone(
                repository, local_path, remote_reference, int(ahead), int(behind),
                merge=merge_when_diverged, keep_conflicts=keep_conflicts,
            )
        try:
            self._run_git(
                local_path,
                ['merge', '--ff-only', f'refs/remotes/{remote_reference}'],
                f'failed to fast-forward {repository.id} workspace from origin',
                repository,
            )
        except RuntimeError as exc:
            return {'pulled': False, 'reason': 'pull_failed', 'detail': str(exc)}
        return {'pulled': True, 'updated': True, 'commits_pulled': int(behind)}

    def _pull_diverged_clone(
        self,
        repository,
        local_path: str,
        remote_reference: str,
        ahead: int,
        behind: int,
        *,
        merge: bool,
        keep_conflicts: bool,
    ) -> dict[str, object]:
        """``pull_workspace_clone`` for a branch that moved on both sides."""
        if not merge:
            return {
                'pulled': False, 'reason': 'diverged',
                'detail': (
                    f'the task branch and {remote_reference} have both moved '
                    f'({ahead} commit(s) here are not on origin, {behind} on '
                    f'origin are not here), and Pull only fast-forwards: merge '
                    f'{remote_reference} into the task branch, then push'
                ),
            }
        merged = self._merge_into_clone(
            repository, local_path, remote_reference,
            keep_conflicts=keep_conflicts,
        )
        if merged.get('merged'):
            return {
                'pulled': True, 'updated': True, 'commits_pulled': behind,
                'merged': True,
            }
        conflicted = merged.get('conflicts') or []
        if conflicted and keep_conflicts:
            return {
                'pulled': False, 'conflicts': True,
                'conflicted_files': conflicted,
            }
        if conflicted:
            return {
                'pulled': False, 'reason': 'merge_conflicts',
                'detail': (
                    f'merging {remote_reference} conflicts in '
                    f'{", ".join(conflicted)}; the clone was left as it was — '
                    f'press Pull to merge it and resolve them'
                ),
            }
        return {'pulled': False, 'reason': 'merge_failed', 'detail': merged['error']}

    def _merge_into_clone(
        self,
        repository,
        local_path: str,
        remote_reference: str,
        *,
        keep_conflicts: bool = True,
    ) -> dict[str, object]:
        """``git merge --no-edit <remote_reference>`` in a workspace clone.

        The ONE merge behind ``Merge master`` and a diverged ``Pull``.
        Returns ``{'merged': True}``, ``{'conflicts': [paths]}`` (markers and
        ``MERGE_HEAD`` left in place when ``keep_conflicts``, else aborted),
        or ``{'error': detail}`` (aborted, the tree left clean).
        """
        # ``_run_git_subprocess`` (not ``_run_git``) — a merge
        # conflict is a non-zero exit we EXPECT and want to handle,
        # not raise on.
        merge_result = self._run_git_subprocess(
            local_path,
            ['merge', '--no-edit', remote_reference],
            repository,
        )
        if merge_result.returncode == 0:
            return {'merged': True}
        conflicted = self._unmerged_paths(local_path)
        if conflicted and keep_conflicts:
            # Leave the conflict markers + MERGE_HEAD in place — the
            # agent resolves them by editing files; kato's normal
            # commit/push finalises the merge.
            return {'conflicts': conflicted}
        # A conflict nobody is there to resolve, or a non-zero exit with no
        # unmerged paths (git refusing for another reason): abort so the
        # tree is left clean rather than half-merged.
        self._run_git_subprocess(local_path, ['merge', '--abort'], repository)
        if conflicted:
            return {'conflicts': conflicted}
        return {'error': (
            merge_result.stderr.strip()
            or merge_result.stdout.strip()
            or 'git merge failed'
        )}

    def _merge_preflight(
        self,
        repository,
        local_path: str,
        normalized_branch: str,
    ) -> dict[str, object]:
        """Validate the clone is safe to merge into.

        Returns ``{'error': <status dict>}`` on any refusal, or
        ``{'default_branch': <name>}`` when the clone is on the task
        branch with a clean tree and the default branch is known.
        """
        def fail(reason: str, detail: str) -> dict[str, object]:
            return {'error': {
                'merged': False, 'reason': reason, 'detail': detail,
            }}

        if not local_path:
            return fail(
                'no_local_path',
                f'repository {repository.id} has no local_path set',
            )
        if not (Path(local_path) / '.git').is_dir():
            return fail(
                'not_a_git_repo',
                f'workspace clone for {repository.id} at {local_path} '
                f'is not a git repository',
            )
        if not normalized_branch:
            return fail('no_branch', f'no task branch for {repository.id}')
        current, reason, detail = self._current_branch_repairing_the_clone(
            repository, local_path, normalized_branch,
        )
        if reason:
            return fail(reason, detail)
        blocked = self._moved_onto_task_branch(
            repository, current, normalized_branch,
        )
        if blocked:
            return fail('wrong_branch_checked_out', blocked)
        # A plan sub-task merges its plan's branch, not master — even one a
        # sibling's pull request put on the remote after this clone was made.
        self._fetch_plan_merge_branch(repository)
        try:
            return {'default_branch': self.destination_branch(repository)}
        except ValueError as exc:
            return fail('default_branch_unknown', str(exc))

    def _current_branch_repairing_the_clone(
        self,
        repository,
        local_path: str,
        branch_name: str,
    ) -> tuple[str, str, str]:
        """``(branch, reason, detail)`` — repairing an interrupted clone once.

        ``reason`` is empty when ``branch`` is usable.

        An INTERRUPTED clone reaches here with a raw git fatal:

            fatal: ambiguous argument 'HEAD': unknown revision or path not
            in the working tree.

        ``git clone`` creates the directory and points HEAD at the
        placeholder ``refs/heads/.invalid`` before it fetches, so a run
        killed in between — a dropped network, a full disk, a kato restart —
        leaves a folder holding nothing but an empty ``.git``. It can never
        recover on its own: every later pass sees ``.git`` and agrees the
        repo is "already on disk", so the operator clicks Merge, gets git's
        own wording for a state they cannot act on, and clicks it again.

        So kato repairs it here rather than reporting it. The repair is not
        new — ``ensure_clone`` has always known how to do exactly this — it
        simply only ran during PROVISIONING, which a merge does not do.
        """
        try:
            return self._current_branch(local_path), '', ''
        except Exception as exc:
            # Anything OTHER than the interrupted-clone signature is a real
            # git fault and is reported as one. Never repair on a guess: the
            # repair deletes the directory.
            if not self._clone_is_empty_of_objects(Path(local_path)):
                return '', 'branch_lookup_failed', str(exc)
        repair_failure = self._repair_incomplete_clone(
            repository, local_path, branch_name,
        )
        if repair_failure:
            return '', 'incomplete_clone', repair_failure
        try:
            return self._current_branch(local_path), '', ''
        except Exception as exc:
            return '', 'incomplete_clone', (
                f'the workspace clone for {repository.id} never finished '
                f'downloading; kato re-cloned it, but it still has no usable '
                f'checkout: {exc}'
            )

    def _repair_incomplete_clone(
        self,
        repository,
        local_path: str,
        branch_name: str,
    ) -> str:
        """Re-fetch a clone interrupted before it downloaded anything.

        Returns '' when the clone is usable again, or a sentence naming what
        stopped the repair — the operator still hears about it, they are
        just not asked to perform it.

        Deleting and re-fetching is safe here ONLY because of the caller's
        ``_clone_is_empty_of_objects`` guard: the folder is verified to hold
        no objects, no refs and no files, so there is provably nothing to
        lose. Do not reach this without that proof — ``ensure_clone`` removes
        the directory. It is the same standing rule as
        ``_restore_unchecked_out_clone``'s ``checkout -f``: the destructive
        step is licensed by the emptiness test, not by the caller's intent.
        """
        target = Path(local_path)
        self.logger.warning(
            'workspace clone for %s at %s never finished downloading; '
            're-cloning it', repository.id, target,
        )
        try:
            self.ensure_clone(repository, target)
        except Exception as exc:
            return (
                f'the workspace clone for {repository.id} never finished '
                f'downloading, and re-cloning it failed: {exc}'
            )
        if not (target / '.git').is_dir() or self._clone_is_empty_of_objects(target):
            return (
                f'the workspace clone for {repository.id} never finished '
                f'downloading, and re-cloning it produced another empty clone'
            )
        # A fresh clone lands on the remote's default branch, so the task
        # branch the interrupted clone never got is still missing. Without
        # this the repair "succeeds" and the merge then refuses with
        # ``wrong_branch_checked_out`` — a second unactionable message for
        # the same fault.
        try:
            self._prepare_task_branch(repository, branch_name)
        except Exception as exc:
            return (
                f'kato re-cloned {repository.id} after an interrupted clone, '
                f'but could not recreate the task branch {branch_name!r}: {exc}'
            )
        self.logger.info(
            're-cloned %s and recreated task branch %s', repository.id, branch_name,
        )
        return ''

    def merge_default_branch_into_clone(
        self,
        repository,
        branch_name: str,
    ) -> dict[str, object]:
        """Fetch + merge the repo's default branch into the task branch.

        Drives the planning UI's ``Merge master`` button. The agent's
        per-task clone is intentionally blocked from running git, so
        when the task branch falls behind ``origin/<default>`` and
        develops conflicts the agent has no way to pull + merge
        itself. This does the git plumbing on the operator's behalf
        and — crucially — when the merge conflicts it does NOT abort:
        the conflict markers + ``MERGE_HEAD`` are left in the working
        tree so the agent can resolve them by editing files, and
        kato's normal commit/push flow finalises the merge.

        Returns one of:
            {'merged': True,  'updated': bool, 'default_branch': str,
             'commits_merged': int}
            {'merged': False, 'conflicts': True, 'default_branch': str,
             'conflicted_files': [str, ...]}
            {'merged': False, 'reason': '<short>', 'detail': '<long>'}
        """
        local_path = str(getattr(repository, 'local_path', '') or '').strip()
        normalized_branch = (branch_name or '').strip()
        preflight = self._merge_preflight(
            repository, local_path, normalized_branch,
        )
        if preflight.get('error'):
            return preflight['error']
        default_branch = preflight['default_branch']
        # The agent's in-progress edits would make the merge git-unsafe —
        # but refusing here turned every "Merge master" click into a chore
        # (and the UI misread the refusal as "already up to date"). Save
        # the work as a WIP commit on the task branch instead: kato owns
        # the git plumbing, the later push includes it, and a conflicted
        # merge can no longer tangle uncommitted files.
        wip_committed = False
        try:
            status_output = self._working_tree_status(local_path)
            dirty = bool(status_output.strip())
        except Exception as exc:
            return {
                'merged': False, 'reason': 'status_check_failed',
                'detail': str(exc),
            }
        if dirty:
            try:
                self._run_git(
                    local_path, ['add', '-A'],
                    f'failed to stage in-progress work for {repository.id}',
                    repository,
                )
                # Kato's publication exclusions have to hold HERE too. A
                # blanket ``add -A`` used to sweep the agent's
                # ``validation_report.md`` into this commit — and once the
                # report is TRACKED, the publish path can never strip it
                # again: its ``reset``+``clean`` only reach files that are
                # untracked or merely staged. That is exactly how one report
                # rode three "WIP: save in-progress work" commits onto a task
                # branch and into the PR, growing on every later run.
                #
                # Unstage rather than delete: the agent may still be writing
                # the report, and publication CONSUMES it (it becomes the PR
                # description, then the file is cleaned). Leaving it dirty in
                # the tree is harmless for the merge — these paths don't exist
                # on the default branch, so they cannot conflict.
                excluded = self._unstage_publication_excluded_paths(
                    local_path, status_output, repository,
                )
                # Only worth a round-trip when something actually left the
                # index; otherwise a dirty tree plus ``add -A`` guarantees
                # there is something to commit.
                if excluded and not self._staged_paths(local_path):
                    # Everything dirty was excluded — there is nothing to
                    # save, and ``git commit`` would fail on an empty index.
                    raise _NothingToCommit
                self._run_git(
                    local_path,
                    ['commit', '-m',
                     f'WIP: save in-progress work before merging '
                     f'{default_branch} (kato)'],
                    f'failed to save in-progress work for {repository.id}',
                    repository,
                )
            except _NothingToCommit:
                wip_committed = False
            except RuntimeError as exc:
                return {
                    'merged': False, 'reason': 'wip_commit_failed',
                    'detail': str(exc),
                }
            else:
                wip_committed = True
        try:
            self._run_git(
                local_path, ['fetch', 'origin', '--prune'],
                f'failed to fetch origin for {repository.id} workspace',
                repository,
            )
        except RuntimeError as exc:
            return {'merged': False, 'reason': 'fetch_failed', 'detail': str(exc)}
        remote_reference = f'origin/{default_branch}'
        try:
            remote_exists = self._git_reference_exists(
                local_path, remote_reference,
            )
        except Exception as exc:
            return {
                'merged': False, 'reason': 'remote_lookup_failed',
                'detail': str(exc),
            }
        if not remote_exists:
            return {
                'merged': False, 'reason': 'remote_default_missing',
                'detail': f'{remote_reference} does not exist on origin',
            }
        try:
            _ahead, behind = self._left_right_commit_counts(
                local_path, normalized_branch, remote_reference,
            )
        except Exception as exc:
            return {
                'merged': False, 'reason': 'commit_count_failed',
                'detail': str(exc),
            }
        if behind == 0:
            # Task branch already contains every commit from the
            # default branch — nothing to merge.
            return {
                'merged': True, 'updated': False, 'commits_merged': 0,
                'default_branch': default_branch,
                'wip_committed': wip_committed,
            }
        merged = self._merge_into_clone(repository, local_path, remote_reference)
        if merged.get('merged'):
            return {
                'merged': True, 'updated': True,
                'commits_merged': int(behind),
                'default_branch': default_branch,
                'wip_committed': wip_committed,
            }
        if merged.get('conflicts'):
            return {
                'merged': False, 'conflicts': True,
                'default_branch': default_branch,
                'conflicted_files': merged['conflicts'],
            }
        return {'merged': False, 'reason': 'merge_failed', 'detail': merged['error']}

    def _unmerged_paths(self, local_path: str) -> list[str]:
        """Repo-relative paths with conflict (unmerged) index entries."""
        result = self._run_git_subprocess(
            local_path,
            ['diff', '--no-ext-diff', '--name-only', '--diff-filter=U'],
        )
        if result.returncode != 0:
            return []
        return [
            line.strip()
            for line in result.stdout.splitlines()
            if line.strip()
        ]

    def _merge_in_progress(self, local_path: str) -> bool:
        """True when a merge started in this clone is still pending.

        ``MERGE_HEAD`` exists between ``git merge`` conflicting and the
        finalising commit — it's the marker that ``merge_default_branch_into_clone``
        left the tree mid-merge for the agent to resolve.
        """
        git_dir = Path(local_path) / '.git'
        if not os.environ.get('GIT_DIR'):
            try:
                if git_dir.is_dir() and not (git_dir / 'MERGE_HEAD').exists():
                    return False
            except OSError:
                pass
        result = self._run_git_subprocess(
            local_path, ['rev-parse', '-q', '--verify', 'MERGE_HEAD'],
        )
        return result.returncode == 0

    def _file_still_conflicted(self, local_path: str, rel_path: str) -> bool:
        """True when the working-tree file still carries git conflict markers.

        The agent resolves a conflict by EDITING the file to remove the
        ``<<<<<<<`` / ``>>>>>>>`` markers — it can't ``git add`` (sandbox),
        so the index keeps the path unmerged and ``git ls-files --unmerged``
        can't tell "resolved but unstaged" from "still conflicted". The
        working-tree markers are the honest signal. We key on the opening
        and closing markers (7 chars + a space) — those effectively never
        occur in real source, so no false "still conflicted".
        """
        full = os.path.join(local_path, rel_path)
        try:
            with open(full, 'r', encoding='utf-8', errors='replace') as handle:
                for line in handle:
                    if line.startswith(('<<<<<<< ', '>>>>>>> ')):
                        return True
        except OSError:
            # File removed as part of the resolution (delete/modify
            # conflict resolved by deletion) — nothing left to conflict.
            return False
        return False

    def finalize_merge_if_resolved(self, repository) -> dict[str, object]:
        """Commit a pending merge once the agent has resolved its conflicts.

        ``merge_default_branch_into_clone`` deliberately leaves ``MERGE_HEAD``
        + conflict markers in the tree so the agent can resolve them by
        editing files. The agent can't run git, so without this the merge
        never completes: the index keeps its unmerged entries and the
        working tree carries every merged-in change — so the Changes/Files
        diff shows ALL of the default branch's changes, not just the task
        branch's (the "hard to track" bug). This finalises the merge —
        the completion of the operator's own "Merge master" click — but
        ONLY when every conflicted file's markers are gone, so a half-done
        resolution is never committed.

        Returns:
            {'finalized': True,  'repository_id': str, 'default_branch': str}
            {'finalized': False, 'reason': '<short>', ...}
        """
        local_path = str(getattr(repository, 'local_path', '') or '').strip()
        if not local_path:
            return {'finalized': False, 'reason': 'no_local_path'}
        with self._merge_finalize_lock:
            if not self._merge_in_progress(local_path):
                return {'finalized': False, 'reason': 'no_pending_merge'}
            unresolved = [
                path for path in self._unmerged_paths(local_path)
                if self._file_still_conflicted(local_path, path)
            ]
            if unresolved:
                return {
                    'finalized': False, 'reason': 'conflicts_remain',
                    'unresolved_files': unresolved,
                }
            try:
                # ``add -A`` stages the resolved files. The pre-merge WIP
                # commit means the only uncommitted work here IS the merge
                # resolution, so this never sweeps up unrelated edits.
                self._run_git(
                    local_path, ['add', '-A'],
                    f'failed to stage resolved merge for {repository.id}',
                    repository,
                )
                # ``--no-edit`` keeps git's prepared MERGE_MSG → a proper
                # merge commit.
                self._run_git(
                    local_path, ['commit', '--no-edit'],
                    f'failed to finalize merge for {repository.id}',
                    repository,
                )
            except RuntimeError as exc:
                return {
                    'finalized': False, 'reason': 'commit_failed',
                    'detail': str(exc),
                }
            return {'finalized': True, 'repository_id': repository.id}

    def resolve_review_comment(self, repository, comment) -> None:
        self._publication_service.resolve_review_comment(repository, comment)

    def reply_to_review_comment(self, repository, comment, body: str) -> None:
        self._publication_service.reply_to_review_comment(repository, comment, body)

    def attach_plan_merge_target(self, merge_target) -> None:
        """Wire ``task_id -> branch`` ('' = none): the branch a plan's
        sub-task merges into, which is the branch of the task it was split
        from (``plan_queue/merge_target.py``)."""
        self._plan_merge_target = merge_target

    def plan_merge_branch(self, task_id: object) -> str:
        """The branch ``task_id``'s pull requests go into when it is a plan's
        sub-task, '' for any other task."""
        task_id = normalized_text(task_id)
        merge_target = getattr(self, '_plan_merge_target', None)
        if merge_target is None or not task_id:
            return ''
        try:
            branch = normalized_text(merge_target(task_id))
        except Exception:
            self.logger.exception('could not tell whether task %s is a plan sub-task', task_id)
            return ''
        # It goes on git command lines (refs, a push): only a real branch name.
        problem = branch_name_problem(branch) if branch else ''
        if problem:
            self.logger.warning(
                'task %s: its plan branch %r cannot be used (%s); it merges into '
                'the repository destination', task_id, branch, problem,
            )
            return ''
        return branch

    def destination_branch(self, repository) -> str:
        """The branch ``repository``'s work merges into.

        For the clone of a plan's sub-task: the branch of the task the plan was
        split from, once that branch is on the remote (the first sub-task's
        pull request puts it there: ``put_plan_merge_branch_on_remote``). Until
        then the sub-task is cut from, and compared with, the repository's own
        destination, which is where that branch is cut from. Every other
        repository: its configured destination, else the remote's default.
        """
        merge_branch = self._plan_merge_branch_of_clone(repository)
        if merge_branch:
            return merge_branch
        configured_branch = text_from_attr(repository, 'destination_branch')
        if configured_branch:
            return configured_branch
        self._validate_local_path(repository)
        try:
            inferred_branch = self._infer_default_branch(repository.local_path)
        except ValueError as exc:
            raise ValueError(
                f'unable to determine destination branch for repository {repository.id}'
            ) from exc
        if not inferred_branch:
            raise ValueError(
                f'unable to determine destination branch for repository {repository.id}'
            )
        return inferred_branch

    def destination_branch_of_clone(self, repository, local_path: str) -> str:
        """Where the task clone at ``local_path`` of ``repository`` merges:
        its plan's branch for a plan sub-task (as ``destination_branch``),
        else the repository's destination, read off ``repository`` itself."""
        clone = SimpleNamespace(id=text_from_attr(repository, 'id'), local_path=str(local_path or ''))
        return self._plan_merge_branch_of_clone(clone) or self.destination_branch(repository)

    def _plan_merge_branch_of_clone(self, repository) -> str:
        """The plan branch this clone merges into, once the clone sees it on
        the remote; '' for a clone of any other task, or any other folder."""
        branch = self.plan_merge_branch(_task_id_of_clone(repository))
        if not branch:
            return ''
        local_path = text_from_attr(repository, 'local_path')
        if not self._git_reference_exists(local_path, f'refs/remotes/origin/{branch}'):
            return ''
        return branch

    def put_plan_merge_branch_on_remote(self, repository) -> str:
        """Before a plan sub-task's pull request: make sure the branch it goes
        into is on the remote. Returns that branch ('' for any other clone).

        A branch that is missing is cut from the repository's own destination
        as the remote holds it now: that is where the main task's branch starts,
        and it carries nothing nobody pushed. This runs only as part of opening
        the sub-task's pull request, which is the operator's push, so kato
        still never publishes on its own. The empty lease refuses to move a
        branch someone else pushed meanwhile; then theirs is used.
        """
        branch = self.plan_merge_branch(_task_id_of_clone(repository))
        if not branch:
            return ''
        local_path = text_from_attr(repository, 'local_path')
        if not self.remote_has_branch(local_path, branch, repository):
            base = self._own_destination_branch(repository)
            if base == branch:
                return ''
            self._run_git(
                local_path, ['fetch', 'origin', f'{base}:refs/remotes/origin/{base}'],
                f'failed to fetch {base} to cut {branch} from', repository,
            )
            commit = self._git_stdout(
                local_path, ['rev-parse', '--verify', f'refs/remotes/origin/{base}^{{commit}}'],
                f'{base} is not on the remote, so {branch} cannot be cut from it', repository,
            )
            try:
                self.push_commit_as_new_branch(local_path, commit, branch, repository)
            except RuntimeError:
                if not self.remote_has_branch(local_path, branch, repository):
                    raise
            self.logger.info(
                'created %s on the remote of %s from %s, for the pull requests of its plan',
                branch, text_from_attr(repository, 'id'), base,
            )
        self._fetch_remote_branch(local_path, branch, repository)
        return branch

    def _fetch_plan_merge_branch(self, repository) -> None:
        """Before a git action decides what a plan sub-task merges: bring its
        plan's branch in from the remote. The clone may predate it — the first
        sub-task's pull request creates it — and ``destination_branch`` reads
        only what the clone has. Not on the remote yet, or the remote
        unreachable: nothing changes, and the action's own fetch says which."""
        branch = self.plan_merge_branch(_task_id_of_clone(repository))
        if not branch:
            return
        try:
            self._fetch_remote_branch(text_from_attr(repository, 'local_path'), branch, repository)
        except RuntimeError:
            return

    def _fetch_remote_branch(self, local_path: str, branch: str, repository=None) -> None:
        """``origin/<branch>`` in the clone, as the remote has it now (forced:
        a remote-tracking ref follows the remote, rewritten or not)."""
        self._run_git(
            local_path, ['fetch', 'origin', f'+refs/heads/{branch}:refs/remotes/origin/{branch}'],
            f'failed to fetch {branch}', repository,
        )

    def _own_destination_branch(self, repository) -> str:
        """What ``repository`` merges into without a plan: the inventory's
        answer, never the clone's (the clone's ``destination_branch`` is
        where the CLONE merges, a plan's branch included)."""
        try:
            source = self.get_repository(text_from_attr(repository, 'id'))
        except ValueError as exc:
            raise ValueError(
                f'unable to determine the destination branch of repository '
                f'{text_from_attr(repository, "id")}: it is not in the repository list'
            ) from exc
        return self.destination_branch(source)

    def is_branch_pushable(self, repository, branch_name: str) -> bool:
        """True when kato can push ``branch_name`` to ``repository``'s remote.

        Non-raising counterpart of ``_ensure_branch_is_pushable``. Used by the
        preflight to PARTITION repos into writable vs read-only (reference): a
        repo kato lacks push rights to (e.g. an external library returning a
        403) is marked read-only instead of rejecting the whole task.
        """
        try:
            self._ensure_branch_is_pushable(
                text_from_attr(repository, 'local_path'),
                branch_name,
                repository,
            )
            return True
        except Exception:
            return False

    def _ensure_branch_is_pushable(
        self,
        local_path: str,
        branch_name: str,
        repository=None,
    ) -> None:
        try:
            self._push_branch(local_path, branch_name, repository, dry_run=True)
        except RuntimeError as exc:
            error_text = str(exc)
            error_detail = error_text.split(': ', 1)[1] if ': ' in error_text else error_text
            if (
                'could not read Password' in error_text
                or 'terminal prompts disabled' in error_text
                or 'Authentication failed' in error_text
                or 'credentials lack one or more required privilege scopes' in error_text
            ):
                raise RuntimeError(
                    f'[Error] {local_path} missing git push permissions. cannot work. '
                    f'{error_detail}'
                ) from None
            raise RuntimeError(
                f'[Error] {local_path} git push validation failed. {error_detail}'
            ) from None

    def _prepare_task_repository(self, repository, *, pull_requests_required: bool = True):
        if pull_requests_required:
            self._prepare_repository_access(repository)
        else:
            self._prepare_repository_git_access(repository)
            self._publication_service.prepare_api_if_possible(repository)
        setattr(repository, 'destination_branch', self.destination_branch(repository))
        # A per-task workspace clone is NOT put back on the destination
        # branch here.
        #
        # ``_prepare_workspace_for_task`` exists for the shared checkout of a
        # legacy single-clone install: return it to master, ready for the
        # next task. Against a per-task clone it is actively wrong, and it
        # ran as preflight STEP 5 while the task branch was only created at
        # STEP 8. Anything returning in between — a task whose description is
        # too thin to act on, one repo raising while the earlier ones had
        # already been processed — left the entire workspace sitting on
        # master with no task branch anywhere. That is the report exactly:
        # "he will clone all the repos but will not create the branch by the
        # task name in them, all the repos will sit on master."
        #
        # ``_publish_branch_updates`` already refuses this for the same
        # reason (per-task clones "must STAY on the task branch across
        # publish operations"); preflight simply never got the same guard.
        if _is_per_task_workspace_clone(repository):
            return repository
        self._prepare_workspace_for_task(
            repository.local_path,
            repository.destination_branch,
            repository,
        )
        return repository

    def _make_git_ready_or_restore_stash(
        self, local_path: str, destination_branch: str, repository,
    ) -> str:
        """Stash, make ready, and PUT THE WORK BACK if that fails.

        The stash and the wipe were two independent steps: ``git stash push``
        empties the working tree, and ``_make_git_ready_for_work`` then does
        ``fetch origin`` first. If the fetch failed — an unreachable remote,
        an expired token — the exception propagated and nothing popped the
        stash. The repo was left on its old branch with an EMPTY tree and the
        operator's work parked in a stash nothing mentions: "some repos" with
        their code gone, and it repeated on every tick.

        Recoverable, but only by an operator who thinks to run ``git stash
        list`` inside the clone. Popping it back on failure means the failed
        attempt simply changes nothing.
        """
        self._stash_before_forced_restore(repository)
        try:
            return self._make_git_ready_for_work(
                local_path, destination_branch, repository,
            )
        except Exception:
            try:
                self._run_git(
                    local_path,
                    ['stash', 'pop'],
                    f'failed to restore stashed work at {local_path}',
                    repository,
                )
            except Exception:
                # The work stays on the stash list rather than being lost;
                # say so loudly, since this is the one path where the
                # operator has to go and find it.
                self.logger.exception(
                    'could not restore stashed work at %s after a failed '
                    'restore — it is still available via `git stash list`',
                    local_path,
                )
            raise

    def _stash_before_forced_restore(self, repository) -> None:
        """Park the working tree so a forced restore can be undone.

        ``git stash push -u`` keeps untracked files too — ``clean -fd`` is
        part of what follows, so leaving them out would preserve half the
        work and delete the rest.

        The stash is left ON the stash list deliberately. Nothing pops it:
        the task has just failed, and silently reapplying its half-finished
        output to a branch the operator is about to look at would be its own
        kind of damage. It sits in ``git stash list`` with the task branch in
        its message, and ``git stash apply`` brings it back.

        Raises if the stash fails, which aborts the restore before anything
        destructive runs. A repo left on the task branch with its work intact
        is a far better outcome than a tidy branch and no work.

        The stale-index-lock retry is why this is not a bare ``_run_git``.
        That helper recovers from a stale lock only when git names it —
        ``_is_git_index_lock_error`` wants both "index.lock" and "file
        exists" in the output — and ``git stash`` under a stale lock says
        only ``error: could not write index``. Without the retry, a lock
        left behind by a killed git process (the case
        ``test_restore_task_repositories_recovers_from_stale_git_index_lock``
        exists for) would turn a fully recoverable restore into a hard
        abort, and fail-closed would have made kato LESS able to finish.
        """
        args = [
            'stash', 'push', '--include-untracked', '-m',
            f'kato: work in progress before forced restore of {repository.id}',
        ]
        message = (
            f'failed to stash work in progress for {repository.id} before '
            f'restoring it; refusing to discard the changes'
        )
        try:
            self._run_git(repository.local_path, args, message, repository)
            return
        except Exception:
            if not self._clear_stale_git_index_lock(repository.local_path):
                raise
        self._run_git(repository.local_path, args, message, repository)

    def _restore_task_repository(self, repository, force: bool = False) -> None:
        # A per-task workspace clone is never "restored" to the destination
        # branch. It belongs to one task and must STAY on that task's branch
        # — the same rule ``_publish_branch_updates`` and
        # ``_restore_workspace_after_publication`` already apply. This was
        # the one restore site of the four that did not, and it is the one
        # every task FAILURE goes through
        # (``task_failure_handler`` → ``restore_task_repositories(force=True)``
        # over ``prepared_task.repositories``, which are the workspace
        # clones).
        #
        # The result was the operator's report exactly: a task that fails for
        # any reason ends with every repo back on master, and the ones the
        # agent had worked in emptied. It never healed either — each 180s
        # tick re-ran the failure and added another stash, leaving the
        # clones on master forever.
        #
        # Note this also covers CLEAN clones. The early return below needs
        # ``current_branch == destination_branch``, which a clone on its task
        # branch never satisfies, so an untouched repo was moved to master
        # too — dragged there by a sibling repo's failure.
        if _is_per_task_workspace_clone(repository):
            return
        local_path = text_from_attr(repository, 'local_path')
        if local_path and not (Path(local_path) / '.git').is_dir():
            self.logger.info(
                'skipping repository restore for %s because %s is no longer a git checkout',
                repository.id,
                local_path,
            )
            return
        self._validate_local_path(repository)
        destination_branch = text_from_attr(repository, 'destination_branch') or self.destination_branch(
            repository
        )
        current_branch = self._current_branch(repository.local_path)
        dirty_worktree = bool(self._working_tree_status(repository.local_path))
        if current_branch == destination_branch and not dirty_worktree:
            return
        if dirty_worktree and not force:
            self.logger.warning(
                'skipping repository restore for %s because the worktree is dirty on branch %s',
                repository.id,
                current_branch or '<unknown>',
            )
            return
        if dirty_worktree and force:
            self.logger.warning(
                'forcing repository restore for %s to branch %s despite dirty worktree on branch %s',
                repository.id,
                destination_branch,
                current_branch or '<unknown>',
            )
        try:
            if dirty_worktree and force:
                # Stash FIRST. What follows is checkout -f → reset --hard →
                # clean -fd with no safety net of its own, and on this path
                # the dirty tree is the agent's entire output for the task.
                # A failed task therefore used to end with every repo the
                # agent had touched back on the destination branch and empty
                # — "all the repos will sit on master and he will just delete
                # the entire code from some repos". ("Some" because a repo
                # the agent never modified is clean and returns early above.)
                #
                # Refuses to continue if the stash does not take: a restore
                # that cannot be undone is not worth a tidy branch state.
                self._make_git_ready_or_restore_stash(
                    repository.local_path, destination_branch, repository,
                )
            else:
                self._run_git(
                    repository.local_path,
                    ['checkout', destination_branch],
                    f'failed to restore repository at {repository.local_path} to {destination_branch}',
                    repository,
                )
            self.logger.info(
                'restored repository at %s to branch %s after task rejection',
                repository.local_path,
                destination_branch,
            )
        except Exception as exc:
            self.logger.warning(
                'failed to restore repository %s to %s after task rejection: %s',
                repository.id,
                destination_branch,
                exc,
            )

    def _prepare_task_branch(self, repository, branch_name: str):
        self._validate_local_path(repository)
        # A plan sub-task is cut from its plan's branch, and ``destination_branch``
        # reads only what the clone already has. Fetched FIRST: a clone made
        # before that branch reached the remote (or before the work it waits
        # for was merged into it) was cut from master and missed that work —
        # the fetch inside ``_prepare_workspace_for_branch`` came too late to
        # change the answer.
        self._fetch_plan_merge_branch(repository)
        # Asked every time, not read off the attribute: a plan sub-task's clone
        # is cut from its plan's branch, which the attribute (copied from the
        # inventory's configured destination) does not know.
        destination_branch = self.destination_branch(repository)
        setattr(repository, 'destination_branch', destination_branch)
        task_id = _task_id_of_clone(repository)
        if self.plan_merge_branch(task_id):
            # Said in the log for every sub-task: which branch it starts from
            # is the first thing to check when its agent misses earlier work.
            self.logger.info(
                'task %s: %s starts from %s', task_id, text_from_attr(repository, 'id'), destination_branch,
            )
        self._prepare_workspace_for_branch(
            repository.local_path,
            destination_branch,
            branch_name,
            repository,
        )
        return repository

    def _publish_repository_branch(
        self,
        repository,
        branch_name: str,
        *,
        commit_message: str,
        default_commit_message: str,
    ) -> str:
        self._validate_local_path(repository)
        destination_branch = self.destination_branch(repository)
        self._publish_branch_updates(
            repository.local_path,
            branch_name,
            destination_branch,
            normalized_text(commit_message) or default_commit_message,
            repository,
        )
        return destination_branch

    def _prepare_branch_for_publication(
        self,
        local_path: str,
        branch_name: str,
        destination_branch: str,
        commit_message: str,
    ) -> str:
        self._assert_branch_checked_out(local_path, branch_name)
        validation_report_description = self._commit_branch_changes_if_needed(
            local_path,
            branch_name,
            commit_message,
        )
        self._ensure_branch_is_publishable(
            local_path,
            branch_name,
            destination_branch,
        )
        return validation_report_description

    def _detached_operation_in_progress(self, local_path: str, current_branch: str) -> str:
        """A half-done rebase / am / bisect, asked only when HEAD is detached.

        Those three are what detach HEAD mid-operation, which is how a clone
        comes to look like it is "not on its branch" to the paths that then
        move it. A merge / cherry-pick / revert keeps HEAD on the task branch,
        so those paths return before they get here; and on any other branch an
        unfinished one with conflicts makes the stash before the wipe fail,
        which already refuses. Asking only when detached keeps the every-tick
        branch-prep path at the git calls it always made.
        """
        if current_branch not in ('', 'HEAD'):
            return ''
        return self.git_operation_in_progress(local_path)

    def _assert_branch_checked_out(self, local_path: str, branch_name: str) -> None:
        current_branch = self._current_branch(local_path)
        if current_branch == branch_name:
            return
        in_progress = self.git_operation_in_progress(local_path)
        if in_progress:
            raise RuntimeError(f'{local_path}: {_in_progress_reason(in_progress)}')
        raise RuntimeError(
            f'expected repository at {local_path} to be on branch {branch_name}, '
            f'but found {current_branch or "<unknown>"}'
        )

    def _commit_branch_changes_if_needed(
        self,
        local_path: str,
        branch_name: str,
        commit_message: str,
    ) -> str:
        # The description now lives in the TASK folder, beside the clones
        # rather than inside one, so it is readable whether or not this repo
        # had changes — read it before the early return.
        task_folder_description = self._pr_description_from_task_folder(local_path)
        status_output = self._working_tree_status(local_path)
        if not status_output:
            return task_folder_description
        self._run_git(local_path, ['add', '-A'], f'failed to stage changes for branch {branch_name}')
        self._unstage_and_discard_generated_artifacts(local_path, branch_name, status_output)
        # Legacy path: an agent (or an older prompt) that still writes
        # ``validation_report.md`` into the repo root. Kept so such a file is
        # still stripped before the push instead of riding into the PR — its
        # text is only used when the task folder has none.
        validation_report_descriptions = self._unstage_and_read_validation_reports(
            local_path, branch_name, status_output
        )
        if task_folder_description:
            validation_report_descriptions = [task_folder_description]
        self._run_git(local_path, ['add', '-A'], f'failed to restage cleanup changes for branch {branch_name}')
        self._run_git(local_path, ['commit', '-m', commit_message], f'failed to commit changes for branch {branch_name}')
        self._ensure_clean_worktree(local_path, branch_name)
        return '\n\n'.join(validation_report_descriptions).strip()

    def _pr_description_from_task_folder(self, local_path: str) -> str:
        """Text of ``<task folder>/pr_description.md``, or ``''``.

        The task folder is the clone's PARENT — the one folder every repo of
        a task lives under, and the agent's ``--add-dir`` scope. Writing the
        description there instead of inside a clone is what makes "never
        committed" structural: git cannot stage a file outside its worktree.
        Shared by every repo of a multi-repo task, so each PR gets the same
        description.
        """
        task_folder = os.path.dirname(os.path.normpath(str(local_path or '')))
        if not task_folder:
            return ''
        return self._validation_report_text(
            os.path.join(task_folder, PR_DESCRIPTION_FILENAME),
        ) or ''

    def _unstage_publication_excluded_paths(
        self,
        local_path: str,
        status_output: str,
        repository=None,
    ) -> list[str]:
        """Unstage everything kato never publishes: reports + build artifacts.

        Same set ``_commit_branch_changes_if_needed`` excludes at publish
        time, but WITHOUT the ``clean`` — this runs mid-task, so the files
        must survive on disk (see the merge call site). Returns what it
        excluded so the caller can tell an emptied index from an untouched one.
        """
        # A "generated artifact" is only disposable if the repo does not TRACK
        # it. The classification is a bare top-level-name match against
        # {build, dist, out, coverage, target}, and some repos genuinely commit
        # their build output — ``ob-love-admin-client`` has 446 files under
        # ``build/`` on master.
        #
        # Unstaging one of those leaves it DIRTY in the working tree, and the
        # caller's whole justification for that is "these paths don't exist on
        # the default branch, so they cannot conflict". When they do exist, git
        # refuses the merge outright:
        #
        #   error: Your local changes to the following files would be
        #   overwritten by merge: build/asset-manifest.json, build/index.html
        #
        # ...and every "Merge master" click failed with nothing the operator
        # could do about it. Asking git whether the path is on the destination
        # branch replaces the guess with the fact.
        destination = self._merge_exclusion_reference(local_path, repository)
        excluded = [
            *self._validation_report_paths_from_status(status_output),
            *[
                path
                for path in self._generated_artifact_paths_from_status(status_output)
                if not self._path_exists_on_ref(local_path, destination, path)
            ],
        ]
        for path in excluded:
            self._run_git(
                local_path,
                ['reset', 'HEAD', '--', path],
                f'failed to exclude {path} from the in-progress commit',
                repository,
            )
        return excluded

    def _merge_exclusion_reference(self, local_path: str, repository) -> str:
        """The ref to ask "is this path part of the repo?" — '' when unknown.

        Prefers ``origin/<destination>`` and falls back to the local branch,
        the same order the diff comparison uses. An unknown destination yields
        '' and every artifact is treated as untracked, i.e. the old behaviour.
        """
        try:
            destination = self.destination_branch(repository)
        except Exception:
            return ''
        if not destination:
            return ''
        try:
            return self._comparison_reference(local_path, destination)
        except Exception:
            return ''

    def _path_exists_on_ref(self, local_path: str, ref: str, path: str) -> bool:
        """Is ``path`` present in ``ref``'s tree? False when it cannot be told.

        False is the safe default: it keeps the pre-existing "exclude it"
        behaviour, so a git hiccup can never start sweeping a repo's committed
        build output into a WIP commit.
        """
        if not ref or not path:
            return False
        try:
            result = self._run_git_subprocess(
                local_path, ['cat-file', '-e', f'{ref}:{path}'], None,
            )
        except Exception:
            return False
        return getattr(result, 'returncode', 1) == 0

    def _staged_paths(self, local_path: str) -> list[str]:
        output = self._git_stdout(
            local_path,
            ['diff', '--no-ext-diff', '--cached', '--name-only'],
            f'failed to inspect staged paths for repository at {local_path}',
        )
        return [line for line in output.splitlines() if line.strip()]

    def _unstage_and_discard_generated_artifacts(
        self,
        local_path: str,
        branch_name: str,
        status_output: str,
    ) -> None:
        artifact_paths = self._generated_artifact_paths_from_status(status_output)
        if not artifact_paths:
            return
        # Park first. This runs on the PUBLISH path, and unlike its sibling
        # ``_discard_only_generated_artifacts`` it had NO stash and no
        # "status contains only artifacts" guard — so it fired even when
        # real source edits sat in the same commit, and an UNTRACKED file
        # under build/dist/out/coverage/target was deleted outright: no
        # stash, no commit, only a dangling blob with its filename gone.
        #
        # The classification is a bare top-level-name match, so a repo whose
        # deliverable genuinely lives in one of those directories loses it.
        # Stashing keeps the cleanup and makes a misclassification
        # recoverable instead of terminal.
        self._stash_before_forced_restore(
            SimpleNamespace(
                id=Path(local_path).name or 'repository', local_path=local_path,
            ),
        )
        for artifact_path in artifact_paths:
            self._run_git(
                local_path,
                ['reset', 'HEAD', '--', artifact_path],
                f'failed to exclude generated artifact path {artifact_path} from branch {branch_name}',
            )
            self._run_git(
                local_path,
                ['clean', '-fd', '--', artifact_path],
                f'failed to clean generated artifact path {artifact_path} from branch {branch_name}',
            )

    def _unstage_and_read_validation_reports(
        self,
        local_path: str,
        branch_name: str,
        status_output: str,
    ) -> list[str]:
        descriptions: list[str] = []
        for validation_report_path in self._validation_report_paths_from_status(status_output):
            self._run_git(
                local_path,
                ['reset', 'HEAD', '--', validation_report_path],
                f'failed to exclude validation report file {validation_report_path} from branch {branch_name}',
            )
            # The report is published as a task comment, not as a committed file.
            full_path = os.path.join(local_path, validation_report_path)
            description = self._validation_report_text(full_path)
            if description is None:
                self.logger.warning(
                    'validation report file was reported by git status but missing at %s', full_path
                )
            elif not description:
                self.logger.warning('validation report file was empty at %s', full_path)
            else:
                descriptions.append(description)
            self._run_git(
                local_path,
                ['clean', '-fd', '--', validation_report_path],
                f'failed to clean validation report file {validation_report_path} from branch {branch_name}',
            )
        return descriptions

    def _ensure_branch_is_publishable(
        self,
        local_path: str,
        branch_name: str,
        destination_branch: str,
    ) -> None:
        # Refresh the destination ref FIRST. Everything below is a commit-count
        # comparison against it, and in a per-task workspace clone the local
        # ``master`` / ``origin/master`` refs are only as fresh as the last
        # fetch — which for a long-running task is whenever the workspace was
        # provisioned. A branch whose pull request was merged upstream hours
        # ago still looks "ahead" against that stale ref, so this method
        # returns "publishable", the provider is asked to open a pull request
        # that has nothing to merge, and the operator gets a bare
        # "400 Client Error" for a task that actually SHIPPED. The
        # already-merged branch below exists precisely to report that case
        # honestly, and it can only fire if the ref is current.
        self._refresh_destination_ref(local_path, destination_branch)
        comparison_ref = self._comparison_reference(local_path, destination_branch)
        ahead_count = self._ahead_count(local_path, comparison_ref, branch_name)
        if ahead_count >= 1:
            return
        # Zero commits ahead has two very different causes, and the
        # operator must be able to tell them apart from the one-line
        # skip message — otherwise an already-shipped task reads like
        # "create pull request failed".
        #
        # The discriminator is the BEHIND count (commits in the
        # comparison ref the branch lacks). ``_ahead_count`` with the
        # refs swapped is exactly that, so the black-box git lib needs
        # no new method:
        #   - behind >= 1: the comparison ref advanced PAST the
        #     branch while the branch holds nothing new — the branch's
        #     commits are already contained in it, i.e. this task's
        #     pull request was already merged upstream. A completed
        #     task, not a failure or an empty-handed agent run.
        #   - behind == 0: the branch is level with the comparison
        #     ref — the agent genuinely produced no commits here.
        #
        # (An ancestor check can't discriminate: ahead == 0 already
        # implies the branch tip is contained in the comparison ref,
        # so ``--is-ancestor`` is unconditionally true here.)
        behind_count = self._ahead_count(local_path, branch_name, comparison_ref)
        if behind_count >= 1:
            raise RepositoryHasNoChangesError(
                f'branch {branch_name} is already merged into {comparison_ref} '
                f'— nothing new to open a pull request for'
            )
        raise RepositoryHasNoChangesError(
            f'branch {branch_name} has no task changes ahead of {comparison_ref}'
        )

    def _ensure_branch_has_task_changes(
        self,
        local_path: str,
        branch_name: str,
        destination_branch: str,
    ) -> None:
        if self._working_tree_status(local_path):
            return
        self._ensure_branch_is_publishable(local_path, branch_name, destination_branch)

    def _publish_branch_updates(
        self,
        local_path: str,
        branch_name: str,
        destination_branch: str,
        commit_message: str,
        repository=None,
        *,
        restore_workspace: bool = True,
    ) -> str:
        validation_report_description = ''
        try:
            validation_report_description = self._prepare_branch_for_publication(
                local_path,
                branch_name,
                destination_branch,
                commit_message,
            )
            self._push_branch(local_path, branch_name, repository)
        finally:
            # Per-task workspace clones (``~/.kato/workspaces/<task_id>/<repo>/``)
            # are owned exclusively by one task — they must STAY on the
            # task branch across publish operations so the next push /
            # PR / Files-tab open finds the correct HEAD. Without this
            # guard, the on-demand "Push" UI button would push and then
            # restore to master; the subsequent "Pull request" click
            # would then fail with "expected branch X but found master".
            if restore_workspace and not _is_per_task_workspace_clone(repository):
                self._prepare_workspace_for_task(local_path, destination_branch, repository)
        return validation_report_description

    def _prepare_workspace_for_task(
        self,
        local_path: str,
        destination_branch: str,
        repository=None,
    ) -> None:
        current_branch = self._current_branch(local_path)
        if self._working_tree_status(local_path):
            # The THIRD route into the wipe, and the one with the most to
            # lose: this runs only for clones that are NOT per-task
            # workspaces, i.e. the operator's own checkout, after a publish.
            # ``update_source_to_task_branch`` refuses to stash for exactly
            # this folder because it is a RUNNING system — yet this path
            # went straight to reset --hard + clean -fd on it.
            #
            # Parked, not refused: restoring the source folder to its
            # destination branch is the documented behaviour here and other
            # callers depend on it. Only the silent discarding goes away.
            self._stash_before_forced_restore(
                repository if repository is not None
                else SimpleNamespace(id=Path(local_path).name, local_path=local_path),
            )
            current_branch = self._make_git_ready_for_work(
                local_path,
                destination_branch,
                repository,
            )
        current_branch = self._ensure_destination_branch_checked_out(
            local_path,
            destination_branch,
            current_branch,
        )
        self._validate_destination_branch_tracking_state(local_path, destination_branch)
        if self._uses_remote_destination_sync(repository):
            self._pull_destination_branch(local_path, destination_branch, repository)
        current_branch = self._current_branch(local_path)
        self._assert_current_branch(local_path, destination_branch, current_branch)
        self._ensure_clean_worktree(local_path, current_branch)

    def _prepare_workspace_for_branch(
        self,
        local_path: str,
        destination_branch: str,
        branch_name: str,
        repository=None,
    ) -> None:
        current_branch = self._current_branch(local_path)
        # Already prepared — do nothing at all.
        #
        # Preparing a branch is not a once-per-task event: the scan loop
        # re-runs pickup every tick, and the sync / push paths prepare again
        # before they publish. From the second pass onward the clone is
        # already on the task branch AND dirty, because that dirty tree is
        # the agent's work in progress. Falling through from here ran
        # ``_make_git_ready_for_work`` — checkout -f, reset --hard
        # origin/<destination>, clean -fd — and threw that work away; and
        # ``_ensure_clean_worktree`` below would then have refused the task
        # for having uncommitted changes anyway.
        #
        # That is the reported failure: "he will clone all the repos but
        # will not create the branch by the task name in them, all the repos
        # will sit on master and he will just delete the entire code from
        # some repos". "Some" because a repo the agent had not touched is
        # clean, so it never entered the wipe.
        #
        # Nothing below can improve on "the branch is already checked out",
        # and every other path here is destructive by design, so returning
        # is both the correct and the only safe answer.
        if current_branch and current_branch == normalized_text(branch_name):
            # Stale BUILD OUTPUT is still worth clearing on a reused branch,
            # and this helper is the one that can tell it apart from real
            # work: it acts only when the status contains nothing BUT
            # generated artifacts and validation reports, and returns
            # without touching anything the moment a source edit is mixed
            # in. So an untracked ``build/`` goes, and the agent's
            # half-finished change never does.
            status_output = self._working_tree_status(local_path)
            if status_output:
                self._discard_only_generated_artifacts(
                    local_path, status_output, current_branch,
                )
            return
        in_progress = self._detached_operation_in_progress(local_path, current_branch)
        if in_progress:
            # Everything below is checkout -f / reset --hard territory. A
            # rebase the agent (or the operator) is halfway through is not a
            # stranded clone to tidy up — it is work in flight.
            raise RuntimeError(f'{local_path}: {_in_progress_reason(in_progress)}')
        if self._working_tree_status(local_path):
            # Park the tree before the wipe.
            #
            # ``_make_git_ready_for_work`` is checkout -f → reset --hard →
            # clean -fd with no safety net, and it is right for the case it
            # was written for: a clone being made ready to START work. But a
            # clone that is dirty and NOT on its task branch is just as often
            # one that got stranded on the default branch — a prep that
            # failed, a run that died — and then went on to collect the
            # agent's output. Wiping it there is the "he will just delete the
            # entire code from some repos" report, reached by a second route
            # than the already-fixed one.
            #
            # We cannot tell the two apart from git state alone, so the tree
            # is stashed (untracked included, because clean -fd takes those
            # too) and the wipe proceeds. Nothing is lost either way, and a
            # genuinely disposable tree costs one unused stash entry.
            current_branch = self._make_git_ready_or_restore_stash(
                local_path, destination_branch, repository,
            )
        self._validate_destination_branch_tracking_state(local_path, destination_branch)
        if self._uses_remote_destination_sync(repository):
            self._fetch_origin_for_branch_preparation(local_path, repository)
        current_branch, should_sync_task_branch = self._ensure_task_branch_checked_out(
            local_path,
            destination_branch,
            branch_name,
            current_branch,
            repository=repository,
        )
        self._assert_current_branch(local_path, branch_name, current_branch)
        self._ensure_clean_worktree(local_path, current_branch)
        if should_sync_task_branch and self._uses_remote_destination_sync(repository):
            if self._sync_checked_out_task_branch(local_path, branch_name, repository):
                current_branch = self._current_branch(local_path)
                self._assert_current_branch(local_path, branch_name, current_branch)
                self._ensure_clean_worktree(local_path, current_branch)

    def _ensure_clean_worktree(self, local_path: str, current_branch: str = '') -> None:
        status_output = self._working_tree_status(local_path)
        if not status_output:
            return
        if self._discard_only_generated_artifacts(local_path, status_output, current_branch):
            status_output = self._working_tree_status(local_path)
            if not status_output:
                return
        status_details = status_output.strip()
        self.logger.warning(
            'repository at %s still has uncommitted changes on branch %s:\n%s',
            local_path,
            current_branch or '<unknown>',
            status_details,
        )
        raise RuntimeError(
            f'repository at {local_path} has uncommitted changes on branch '
            f'{current_branch or "<unknown>"}; refusing to start a new task\n'
            f'{status_details}'
        )

    def _discard_only_generated_artifacts(
        self,
        local_path: str,
        status_output: str,
        current_branch: str,
    ) -> bool:
        generated_artifact_paths = self._generated_artifact_paths_from_status(status_output)
        validation_report_paths = self._validation_report_paths_from_status(status_output)
        removable_paths = [*generated_artifact_paths, *validation_report_paths]
        if not removable_paths:
            return False
        if not self._status_contains_only_removable_artifacts(
            status_output,
            generated_artifact_paths,
            validation_report_paths,
        ):
            return False
        if not current_branch:
            return False
        self.logger.warning(
            'discarding generated artifacts on branch %s before continuing:\n%s',
            current_branch,
            status_output.strip(),
        )
        # Park them first. This was the ONE remaining path that destroyed
        # files with nothing to recover from — no stash, no commit, no
        # reflog entry.
        #
        # It looks safe because it only fires when the status contains
        # nothing but "generated artifacts", but that classification is a
        # bare top-level-name match against {build, dist, out, coverage,
        # target}. A repo whose deliverable or source genuinely lives under
        # one of those names — a static site in ``out/``, a Maven module in
        # ``target/`` — has the agent's entire output silently deleted on
        # the next tick. And ``clean -fd`` takes every untracked file, not
        # only the ones that were classified.
        #
        # Stashing keeps the cheap-cleanup behaviour (the tree still comes
        # out clean) while making a misclassification recoverable instead of
        # terminal. A genuinely disposable build directory costs one unused
        # stash entry.
        self._stash_before_forced_restore(
            SimpleNamespace(
                id=Path(local_path).name or 'repository', local_path=local_path,
            ),
        )
        self._run_git(
            local_path,
            ['checkout', '-f', current_branch],
            (
                f'failed to discard generated artifacts while resetting branch '
                f'{current_branch} at {local_path}'
            ),
        )
        self._run_git(
            local_path,
            ['clean', '-fd'],
            f'failed to remove generated artifacts while cleaning branch {current_branch}',
        )
        return True

    def _make_git_ready_for_work(
        self,
        local_path: str,
        destination_branch: str,
        repository=None,
    ) -> str:
        # GUARDS FIRST. Everything below this point is destructive:
        # ``checkout -f`` → ``reset --hard origin/<dest>`` → ``clean -fd``.
        #
        # (1) Never against the operator's own checkout. This is the method
        #     that actually destroys things, and it had no source-tree gate —
        #     only the branch-creating paths did. An operator watched their
        #     working file revert, an untracked file vanish and a local commit
        #     disappear from ``git log`` while kato was, in the same run,
        #     politely refusing to create a branch in that folder.
        #
        # (2) Never silently drop local COMMITS. The "you have N local
        #     commits, refusing to start a new task" check used to run AFTER
        #     this call, so on a dirty tree it could never fire — the reset
        #     had already discarded them. And the stash below parks the
        #     working tree only: a commit is not stashed, so that loss was
        #     unrecoverable outside the reflog. Checked here, before the
        #     reset, which is the only place it can do its job.
        source = self._source_tree_containing(local_path)
        if source is not None:
            raise RuntimeError(
                f'refusing to reset {local_path} — that is inside the source '
                f'tree ({source}), not a per-task workspace clone. kato never '
                f'discards work in the folders you work in.'
            )
        self._validate_destination_branch_tracking_state(
            local_path, destination_branch,
        )
        include_remote_sync = self._uses_remote_destination_sync(repository)
        self.logger.info(
            'making git ready before starting work at %s: %s',
            local_path,
            git_ready_command_summary(
                destination_branch,
                include_remote_sync=include_remote_sync,
            ),
        )
        if include_remote_sync:
            self._run_git(
                local_path,
                ['fetch', 'origin'],
                f'failed to fetch origin for repository at {local_path}',
                repository,
            )
        self._run_git(
            local_path,
            ['checkout', '-f', destination_branch],
            f'failed to switch repository at {local_path} to {destination_branch}',
            repository,
        )
        if include_remote_sync:
            self._run_git(
                local_path,
                ['reset', '--hard', f'origin/{destination_branch}'],
                (
                    f'failed to reset repository at {local_path} to '
                    f'origin/{destination_branch}'
                ),
                repository,
            )
        self._run_git(
            local_path,
            ['clean', '-fd'],
            f'failed to remove untracked files while cleaning repository at {local_path}',
            repository,
        )
        current_branch = self._current_branch(local_path)
        self._assert_current_branch(local_path, destination_branch, current_branch)
        self._ensure_clean_worktree(local_path, current_branch)
        return current_branch

    @staticmethod
    def _uses_remote_destination_sync(repository) -> bool:
        return bool(
            repository is not None
            and (
                normalized_text(text_from_attr(repository, 'remote_url'))
                or normalized_text(text_from_attr(repository, 'repo_slug'))
            )
        )

    def _ensure_destination_branch_checked_out(
        self,
        local_path: str,
        destination_branch: str,
        current_branch: str,
    ) -> str:
        if current_branch and current_branch != destination_branch:
            self._run_git(
                local_path,
                ['checkout', destination_branch],
                f'failed to switch repository at {local_path} to {destination_branch}',
            )
            current_branch = self._current_branch(local_path)
        self._assert_current_branch(local_path, destination_branch, current_branch)
        return current_branch

    def _ensure_task_branch_checked_out(
        self,
        local_path: str,
        destination_branch: str,
        branch_name: str,
        current_branch: str,
        repository=None,
    ) -> tuple[str, bool]:
        if current_branch == branch_name:
            return current_branch, True
        restored_branch, should_sync_task_branch = self._checkout_existing_task_branch(
            local_path,
            branch_name,
        )
        if restored_branch:
            return restored_branch, should_sync_task_branch
        current_branch = self._ensure_destination_branch_checked_out(
            local_path,
            destination_branch,
            current_branch,
        )
        # Fresh task-branch path: fast-forward the destination branch to
        # origin/<destination> before forking. Without this, a local
        # ``master`` that's behind the remote (typical immediately after
        # the previous task's PR was merged) would seed the new task
        # branch with stale code, and the agent's first commit would
        # silently re-introduce the just-merged changes on top.
        if self._uses_remote_destination_sync(repository):
            self._sync_destination_branch_to_origin(
                local_path, destination_branch, repository,
            )
        self._create_task_branch(local_path, branch_name, destination_branch)
        return self._current_branch(local_path), False

    def _sync_destination_branch_to_origin(
        self,
        local_path: str,
        destination_branch: str,
        repository,
    ) -> None:
        """Reset the local destination branch to ``origin/<destination>``.

        Idempotent and safe to call when the local branch is already at
        the remote head (the reset is a no-op). Loud failure if the
        remote ref is missing — the caller relies on a synced base.
        """
        self._run_git(
            local_path,
            ['reset', '--hard', f'origin/{destination_branch}'],
            (
                f'failed to fast-forward {destination_branch} to '
                f'origin/{destination_branch} at {local_path}'
            ),
            repository,
        )

    def _checkout_existing_task_branch(
        self,
        local_path: str,
        branch_name: str,
    ) -> tuple[str, bool]:
        local_branch_ref = f'refs/heads/{branch_name}'
        remote_branch_ref = f'refs/remotes/origin/{branch_name}'
        if self._git_reference_exists(local_path, local_branch_ref):
            self._run_git(
                local_path,
                ['checkout', branch_name],
                f'failed to switch repository at {local_path} to {branch_name}',
            )
            return self._current_branch(local_path), True
        if not self._git_reference_exists(local_path, remote_branch_ref):
            return '', False
        self._run_git(
            local_path,
            ['checkout', '-b', branch_name, f'origin/{branch_name}'],
            f'failed to restore branch {branch_name} from origin/{branch_name}',
        )
        return self._current_branch(local_path), False

    def _fetch_origin_for_branch_preparation(
        self,
        local_path: str,
        repository=None,
    ) -> None:
        self._run_git(
            local_path,
            ['fetch', 'origin'],
            f'failed to fetch origin before preparing branch at {local_path}',
            repository,
        )

    def _sync_checked_out_task_branch(
        self,
        local_path: str,
        branch_name: str,
        repository=None,
    ) -> bool:
        remote_branch = f'origin/{branch_name}'
        if not self._git_reference_exists(local_path, remote_branch):
            return False
        self.logger.info(
            'syncing branch %s with %s before starting work',
            branch_name,
            remote_branch,
        )
        self._rebase_branch_onto_remote(local_path, branch_name, remote_branch, repository)
        return True

    def _create_task_branch(
        self,
        local_path: str,
        branch_name: str,
        destination_branch: str,
    ) -> None:
        self._run_git(
            local_path,
            ['checkout', '-b', branch_name],
            f'failed to create branch {branch_name} from {destination_branch}',
        )

    @staticmethod
    def _assert_current_branch(
        local_path: str,
        destination_branch: str,
        current_branch: str,
    ) -> None:
        if current_branch == destination_branch:
            return
        raise RuntimeError(
            f'repository at {local_path} is on branch '
            f'{current_branch or "<unknown>"} instead of {destination_branch}'
        )

    def _validate_destination_branch_tracking_state(
        self,
        local_path: str,
        destination_branch: str,
    ) -> None:
        remote_reference = f'origin/{destination_branch}'
        if not self._git_reference_exists(local_path, remote_reference):
            return
        # No local branch, no local commits: a plan's branch in a fresh
        # sub-task clone exists only as ``origin/<branch>``.
        if not self._git_reference_exists(local_path, f'refs/heads/{destination_branch}'):
            return
        ahead_count, _ = self._left_right_commit_counts(
            local_path,
            destination_branch,
            remote_reference,
        )
        if ahead_count > 0:
            raise RuntimeError(
                f'destination branch {destination_branch} at {local_path} has '
                f'{ahead_count} local commit(s) not on {remote_reference}; '
                'refusing to start a new task'
            )

    def _refresh_destination_ref(self, local_path: str, destination_branch: str) -> None:
        """Best-effort ``git fetch origin <dest>`` before an ahead/behind check.

        BEST-EFFORT by design: a publish must not fail because the operator is
        offline or the remote briefly refused. On failure the comparison simply
        falls back to whatever ref is already on disk — the pre-existing
        behaviour — so this can only ever make the answer fresher.
        """
        normalized_branch = (destination_branch or '').strip()
        if not normalized_branch:
            return
        try:
            self._run_git(
                local_path,
                ['fetch', 'origin', normalized_branch],
                f'failed to refresh origin/{normalized_branch} before '
                f'checking whether the branch is publishable',
            )
        except Exception:
            self.logger.warning(
                'could not refresh origin/%s at %s — the merged/ahead check '
                'will use the ref already on disk, which may be stale',
                normalized_branch, local_path,
            )

    def _comparison_reference(self, local_path: str, destination_branch: str) -> str:
        # ``origin/<dest>`` FIRST. A per-task workspace clone never checks out
        # or pulls its local ``master``, so that ref is frozen at clone time
        # while ``origin/master`` is what ``_refresh_destination_ref`` just
        # updated. Preferring the local branch meant the freshly fetched ref
        # was ignored and the comparison stayed stale even after a good fetch.
        for reference in (f'origin/{destination_branch}', destination_branch):
            if self._git_reference_exists(local_path, reference):
                return reference
        raise RuntimeError(
            f'destination branch {destination_branch} is not available locally'
        )

    def current_head_sha(self, repository) -> str:
        """Return ``HEAD`` SHA of ``repository``'s checkout (empty on failure).

        Public so the review-fix path can snapshot HEAD before
        spawning the agent and compare after to verify the agent
        actually committed something. Without this check, an agent
        that ran but produced no edits would still get its reply
        posted and the comment resolved if the task branch had any
        prior commits ahead of base — leading to the "kato pushed a
        follow-up update" lie even when nothing was pushed.
        """
        local_path = str(getattr(repository, 'local_path', '') or '').strip()
        if not local_path:
            return ''
        try:
            return self._git_stdout(
                local_path,
                ['rev-parse', 'HEAD'],
                f'failed to read HEAD sha for {local_path}',
            ).strip()
        except Exception:
            return ''

    def has_dirty_working_tree(self, repository) -> bool:
        """True when the repository has uncommitted edits (tracked or untracked).

        Used alongside ``current_head_sha`` for the "did the agent do
        anything?" check. A clean tree + an unmoved HEAD is the
        unambiguous "nothing happened" signal.
        """
        local_path = str(getattr(repository, 'local_path', '') or '').strip()
        if not local_path:
            return False
        try:
            return bool(self._working_tree_status(local_path).strip())
        except Exception:
            return False

    @staticmethod
    def _validation_report_paths_from_status(status_output: str) -> list[str]:
        return validation_report_paths_from_status(status_output)

    @staticmethod
    def _validation_report_text(validation_report_full_path: str) -> str | None:
        if not os.path.exists(validation_report_full_path):
            return None
        return Path(validation_report_full_path).read_text(encoding='utf-8').strip()

    @staticmethod
    def _generated_artifact_paths_from_status(status_output: str) -> list[str]:
        return generated_artifact_paths_from_status(status_output)

    @classmethod
    def _status_contains_only_removable_artifacts(
        cls,
        status_output: str,
        generated_artifact_paths: list[str],
        validation_report_paths: list[str],
    ) -> bool:
        return status_contains_only_removable_artifacts(
            status_output,
            generated_artifact_paths,
            validation_report_paths,
        )
