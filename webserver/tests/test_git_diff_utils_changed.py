"""Tests for ``changed_paths`` — the helper that powers the green
"modified on this branch" colouring + ``M`` badge in the Files tree.

The untracked paths are supplied by the same index read that builds the tree.
"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from kato_webserver import git_diff_utils


class ChangedPathsTests(unittest.TestCase):
    def test_empty_args_short_circuit(self) -> None:
        self.assertEqual(git_diff_utils.changed_paths('', 'origin/main', untracked_paths=[]), [])
        self.assertEqual(git_diff_utils.changed_paths('/repo', '', untracked_paths=[]), [])

    def test_unions_tracked_and_untracked_sorted_deduped(self) -> None:
        tracked = 'src/app.py\0README.md\0src/app.py\0'
        untracked = ['src/new_file.py', 'README.md']
        with patch.object(
            git_diff_utils, 'run_git', side_effect=['basesha\n', tracked],
        ) as git:
            self.assertEqual(
                git_diff_utils.changed_paths('/repo', 'origin/main', untracked_paths=untracked),
                ['README.md', 'src/app.py', 'src/new_file.py'],
            )
        self.assertEqual(git.call_count, 2)

    def test_only_tracked_when_no_untracked(self) -> None:
        with patch.object(
            git_diff_utils, 'run_git', side_effect=['basesha\n', 'a.py\0b.py\0'],
        ):
            self.assertEqual(
                git_diff_utils.changed_paths('/repo', 'origin/main', untracked_paths=[]),
                ['a.py', 'b.py'],
            )

    def test_only_untracked_when_no_tracked_diff(self) -> None:
        with patch.object(
            git_diff_utils, 'run_git', side_effect=['basesha\n', ''],
        ):
            self.assertEqual(
                git_diff_utils.changed_paths('/repo', 'origin/main', untracked_paths=['fresh.py']),
                ['fresh.py'],
            )

    def test_run_git_failure_degrades_to_empty(self) -> None:
        # run_git → None on every call (git missing / not a repo /
        # bad base ref): merge-base fails (falls back to base_ref), then
        # the diff fails too. Must degrade quietly.
        with patch.object(
            git_diff_utils, 'run_git', side_effect=[None, None],
        ):
            self.assertEqual(
                git_diff_utils.changed_paths('/repo', 'origin/bogus', untracked_paths=[]), [],
            )

    def test_head_needs_only_one_call_and_preserves_filename_whitespace(self) -> None:
        with patch.object(
            git_diff_utils, 'run_git',
            return_value='src/ x.py \0',
        ) as git:
            self.assertEqual(
                git_diff_utils.changed_paths('/repo', 'HEAD', untracked_paths=['y.py']),
                ['src/ x.py ', 'y.py'],
            )
        git.assert_called_once_with('/repo', ['diff', '--no-ext-diff', '--name-only', '-z', 'HEAD'], timeout=20)


class DiffBaseTests(unittest.TestCase):
    """``_diff_base`` resolves the merge-base, not the destination tip.

    Regression for the operator's report: Kato's Changes tab showed
    thousands of phantom DELETIONS (files master gained AFTER the task
    branch forked) that weren't in the PR. The PR uses three-dot
    ``base...HEAD``; diffing against the merge-base reproduces that.
    """

    def test_resolves_merge_base_of_base_ref_and_head(self) -> None:
        with patch.object(
            git_diff_utils, 'run_git', return_value='f0rkp0int\n',
        ) as mock_rg:
            self.assertEqual(
                git_diff_utils._diff_base('/repo', 'origin/master'),
                'f0rkp0int',
            )
        self.assertEqual(
            mock_rg.call_args.args[1], ['merge-base', 'origin/master', 'HEAD'],
        )

    def test_falls_back_to_head_when_no_common_ancestor(self) -> None:
        # Unrelated histories / unresolvable ref / merge-base timeout →
        # ``HEAD``, NOT the tip. Falling back to the tip is two-dot
        # semantics, which is precisely the phantom-deletion diff this
        # helper exists to prevent — and it would fire silently on the
        # freshest task, where the operator reads it as "kato deleted
        # the entire repo".
        with patch.object(git_diff_utils, 'run_git', return_value=None):
            self.assertEqual(
                git_diff_utils._diff_base('/repo', 'origin/master'),
                'HEAD',
            )

    def test_changed_paths_diffs_against_merge_base_not_tip(self) -> None:
        # The tracked-diff call must use the merge-base SHA, NOT the
        # passed-in tip ref — otherwise master's post-fork files show
        # up as deletions.
        with patch.object(
            git_diff_utils, 'run_git',
            side_effect=['f0rkp0int\n', 'changed.py\0'],
        ) as mock_rg:
            git_diff_utils.changed_paths('/repo', 'origin/master', untracked_paths=[])
        diff_call = mock_rg.call_args_list[1].args[1]
        # ``--no-ext-diff`` is part of the contract: without it a
        # ``diff.external`` line in the agent-writable .git/config runs a
        # host command whenever a diff is generated.
        self.assertEqual(
            diff_call, ['diff', '--no-ext-diff', '--name-only', '-z', 'f0rkp0int'],
        )


if __name__ == '__main__':
    unittest.main()
