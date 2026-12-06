"""A branch `<prefix>/<issue>-<slug>` is found as the spec feature `<slug>` by `status`, `merge-check` and `branch_slug`."""

from __future__ import annotations

import os
from pathlib import Path
from unittest import mock

from test_devloop import Sandbox, frontmatter, git, load_script, put, run_cli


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
