"""A branch `<prefix>/<issue>-<slug>` is found as the spec feature `<slug>` by `status`, `merge-check` and `branch_slug`."""

from __future__ import annotations

import os
from pathlib import Path
from unittest import mock

from test_devloop import Sandbox, frontmatter, git, load_script, put, run_cli


def load_audit():
    from seal import audit
    return audit


class IssueBranchTests(Sandbox):
    def spec(self, slug: str = "widget", issue: str | None = "7") -> None:
        fields = {"feature": slug, "track": "L", "review_status": "approved"}
        if issue is not None:
            fields["issue"] = issue
        put(self.notes / "specs" / f"20261001 {slug}.md", frontmatter(**fields))

    def worktree(self, branch: str) -> Path:
        path = self.root / "wt"
        git(self.repo, "worktree", "add", "-q", "-b", branch, str(path), "origin/main")
        return path.resolve()

    def test_status_finds_the_spec_of_an_issue_branch(self) -> None:
        self.spec()
        out = self.status(cwd=self.worktree("feat/7-widget"))
        self.assertEqual((out["feature"], out["track"]), ("widget", "L"))

    def test_merge_check_finds_the_spec_of_an_issue_branch(self) -> None:
        self.spec()
        code, out = run_cli("merge-check", cwd=self.worktree("feat/7-widget"), env=self.env)
        self.assertEqual((out["feature"], out["track"]), ("widget", "L"), (code, out))

    def test_merge_check_feature_finds_the_issue_branch(self) -> None:
        self.spec()
        self.worktree("feat/7-widget")
        code, out = run_cli("merge-check", "--feature", "widget", cwd=self.repo, env=self.env)
        self.assertEqual((out["feature"], out["branch"]), ("widget", "feat/7-widget"), (code, out))

    def test_branch_slug_names_the_spec_feature(self) -> None:
        self.spec()
        wt = self.worktree("feat/7-widget")
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(load_script("autonomy").branch_slug(wt), "widget")

    def test_a_different_issue_stays_the_branch_unit(self) -> None:
        self.spec(issue="8")
        out = self.status(cwd=self.worktree("feat/7-widget"))
        self.assertEqual((out["feature"], out["track"]), ("7-widget", "S"))

    def test_feature_slug_maps_by_the_number_of_the_spec_issue(self) -> None:
        status = load_script("status")
        rows = [("", "7-widget", "widget"), (None, "7-widget", "widget"), ("012", "12-widget", "widget"),
                ("#7", "7-widget", "widget"), ("8", "7-widget", "7-widget"), ("abc", "7-widget", "7-widget")]
        for issue, segment, want in rows:
            with self.subTest(issue=issue, segment=segment):
                self.spec(issue=issue)
                with mock.patch.dict(os.environ, self.env):
                    self.assertEqual(status.feature_slug(self.repo, segment), want)

    def test_feature_docs_resolves_the_slug_of_an_issue_branch(self) -> None:
        audit = load_audit()
        put(self.notes / "specs" / "20261001 widget.md", frontmatter(feature="widget", track="L", issue="") + "\nspec sentence\n")
        for branch, want in (("feat/7-widget", 1), ("feat/widget", 1), ("feat/7-other", 0)):
            with self.subTest(branch=branch):
                wt = self.root / branch.replace("/", "-")
                git(self.repo, "worktree", "add", "-q", "-b", branch, str(wt), "origin/main")
                with mock.patch.dict(os.environ, self.env):
                    self.assertEqual(len(audit.feature_docs(wt)), want)

    def test_no_spec_keeps_the_branch_unit(self) -> None:
        out = self.status(cwd=self.worktree("fix/12-typo"))
        self.assertEqual((out["feature"], out["track"]), ("12-typo", "S"))

    def test_a_slug_that_starts_with_digits_is_found_whole(self) -> None:
        self.spec("2fa-login", issue=None)
        out = self.status(cwd=self.worktree("feat/2fa-login"))
        self.assertEqual((out["feature"], out["track"]), ("2fa-login", "L"))

    def test_status_feature_finds_the_worktree_of_an_issue_branch(self) -> None:
        self.spec()
        wt = self.worktree("feat/7-widget")
        out = self.status("--feature", "widget")
        self.assertEqual(out["worktree"], str(wt))

    def test_status_feature_finds_a_numbered_branch_of_a_spec_with_no_issue(self) -> None:
        self.spec(issue=None)
        wt = self.worktree("feat/7-widget")
        out = self.status("--feature", "widget")
        self.assertEqual(out["worktree"], str(wt))

    def test_merge_check_feature_finds_a_numbered_branch_of_a_spec_with_an_empty_issue(self) -> None:
        self.spec(issue="")
        self.worktree("feat/7-widget")
        code, out = run_cli("merge-check", "--feature", "widget", cwd=self.repo, env=self.env)
        self.assertEqual((out["feature"], out["branch"]), ("widget", "feat/7-widget"), (code, out))

    def test_status_feature_skips_a_numbered_branch_another_spec_names(self) -> None:
        self.spec(issue=None)
        self.spec("7-widget", issue=None)
        self.worktree("feat/7-widget")
        self.assertIsNone(self.status("--feature", "widget")["worktree"])

    def test_merge_check_feature_prefers_the_plain_branch_over_a_numbered_one(self) -> None:
        self.spec(issue=None)
        self.worktree("feat/widget")
        git(self.repo, "branch", "feat/7-widget", "origin/main")
        code, out = run_cli("merge-check", "--feature", "widget", cwd=self.repo, env=self.env)
        self.assertEqual((out["feature"], out["branch"]), ("widget", "feat/widget"), (code, out))

    def test_status_feature_matches_the_issue_number_with_leading_zeros(self) -> None:
        self.spec(issue="007")
        wt = self.worktree("feat/7-widget")
        self.assertEqual(self.status("--feature", "widget")["worktree"], str(wt))

    def test_status_feature_skips_an_issue_branch_another_spec_names(self) -> None:
        self.spec(issue="7")
        self.spec("7-widget", issue=None)
        self.worktree("feat/7-widget")
        self.assertIsNone(self.status("--feature", "widget")["worktree"])

    def test_main_lists_a_spec_whose_only_branch_is_a_numbered_origin_branch(self) -> None:
        self.spec(issue=None)
        git(self.repo, "update-ref", "refs/remotes/origin/feat/7-widget", "HEAD")
        self.assertEqual([f["feature"] for f in self.status()["features"]], ["widget"])

    def test_status_feature_skips_a_branch_of_another_issue(self) -> None:
        self.spec(issue="8")
        self.worktree("feat/7-widget")
        self.assertIsNone(self.status("--feature", "widget")["worktree"])
