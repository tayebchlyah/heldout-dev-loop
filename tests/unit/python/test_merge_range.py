"""`merge-check`: the range rule, a squash after review counts as reviewed when the landing diff equals the reviewed one."""

from __future__ import annotations

from pathlib import Path
from unittest import mock

from test_devloop import git, load_script, put
from test_merge_check import MergeCheckCase


class MergeRangeTests(MergeCheckCase):
    def reviewed_three(self) -> tuple[Path, str]:
        wt = self.feature()
        self.commit(wt, "src/app.py", "print('a')\n")
        self.commit(wt, "src/b.py", "print('b')\n")
        self.commit(wt, "src/app.py", "print('a')\nprint('c')\n")
        reviewed = self.head(wt)
        self.gate_green(wt, reviewed)
        return wt, reviewed

    def squash(self, wt: Path) -> None:
        git(wt, "reset", "-q", "--soft", "origin/main")
        git(wt, "commit", "-q", "-m", "squash")

    def new_main_commit(self, wt: Path) -> None:
        self.commit(self.repo, "other.txt", "m\n", "M")
        git(self.repo, "push", "-q", "origin", "main")
        git(wt, "fetch", "-q", "origin")

    def test_a_squash_with_the_reviewed_tree_merges_auto(self) -> None:
        wt, _ = self.reviewed_three()
        self.squash(wt)
        out = self.ok(wt)
        self.assertEqual(self.reasons(out, "unreviewed"), [])
        self.assertEqual(self.reasons(out, "dropped"), [])
        self.assertIs(out["reviewed_range"], True)
        self.assertEqual(out["merge"], "auto")
        self.assertEqual(out["unreviewed_minor"], [])

    def test_a_squash_that_reverts_a_new_main_commit_waits(self) -> None:
        wt, reviewed = self.reviewed_three()
        self.new_main_commit(wt)
        new = git(wt, "commit-tree", f"{reviewed}^{{tree}}", "-p", "origin/main", "-m", "squash").strip()
        git(wt, "reset", "-q", "--hard", new)
        out = self.ok(wt)
        self.assertEqual([r["commit"] for r in self.reasons(out, "unreviewed")], [new])
        self.assertIs(out["reviewed_range"], False)

    def test_a_squash_with_one_more_line_waits(self) -> None:
        wt, _ = self.reviewed_three()
        git(wt, "reset", "-q", "--soft", "origin/main")
        put(wt / "src" / "app.py", "print('a')\nprint('c')\nprint('d')\n")
        git(wt, "add", "-A")
        git(wt, "commit", "-q", "-m", "squash")
        out = self.ok(wt)
        self.assertEqual([r["commit"] for r in self.reasons(out, "unreviewed")], [self.head(wt)])
        self.assertIs(out["reviewed_range"], False)

    def test_a_squash_that_flips_a_file_mode_waits(self) -> None:
        wt = self.feature()
        self.new_main_commit(wt)
        git(wt, "rebase", "-q", "origin/main")
        self.commit(wt, "other.txt", "m\nn\n")
        reviewed = self.head(wt)
        self.gate_green(wt, reviewed)
        git(wt, "reset", "-q", "--soft", "origin/main")
        git(wt, "update-index", "--chmod=+x", "other.txt")
        git(wt, "commit", "-q", "-m", "squash")
        out = self.ok(wt)
        self.assertEqual([r["commit"] for r in self.reasons(out, "unreviewed")], [self.head(wt)])
        self.assertIs(out["reviewed_range"], False)
        merge_check = load_script("merge_check")
        with mock.patch.object(merge_check, "diff_patch_id", lambda *a: "same"):
            self.assertFalse(merge_check.range_matches(wt, "origin/main", self.head(wt), reviewed))

    def test_a_matched_range_keeps_other_reasons(self) -> None:
        self.main_config({"version": "2.0.0", "merge_human_paths": ["src/*"]})
        wt, _ = self.reviewed_three()
        self.squash(wt)
        out = self.ok(wt)
        self.assertTrue(self.reasons(out, "human-path"))
        self.assertEqual(out["merge"], "human")
        self.assertIs(out["reviewed_range"], True)

    def test_no_review_has_reviewed_range_false(self) -> None:
        wt = self.feature()
        self.commit(wt, "src/app.py", "print('a')\n")
        out = self.ok(wt)
        self.assertTrue(self.reasons(out, "no-review"))
        self.assertIs(out["reviewed_range"], False)

    def test_a_rebased_squash_over_an_unrelated_main_commit_matches(self) -> None:
        wt, _ = self.reviewed_three()
        self.new_main_commit(wt)
        git(wt, "rebase", "-q", "origin/main")
        self.squash(wt)
        out = self.ok(wt)
        self.assertIs(out["reviewed_range"], True)
        self.assertEqual(out["merge"], "auto")

    def test_an_empty_landing_diff_never_matches(self) -> None:
        wt = self.feature()
        self.gate_green(wt, self.head(wt))
        self.assertIs(self.ok(wt)["reviewed_range"], False)

    def test_the_per_commit_rule_still_reports_without_a_match(self) -> None:
        wt, _ = self.reviewed_three()
        self.commit(wt, "src/c.py", "print('x')\n")
        out = self.ok(wt)
        self.assertEqual([r["commit"] for r in self.reasons(out, "unreviewed")], [self.head(wt)])
        self.assertIs(out["reviewed_range"], False)
