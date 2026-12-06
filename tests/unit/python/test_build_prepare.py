"""Tests for build_run/prepare.py: names, issue, branch, worktree and claim of a build run."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import support  # noqa: F401
from build_fixtures import BuildSandbox
from build_run import prepare, runs
from test_devloop import git

DEVLOOP = Path(__file__).resolve().parents[3] / "skill" / "scripts" / "devloop.py"


class PrepareTests(BuildSandbox):
    def setUp(self) -> None:
        super().setUp()
        paths = runs.repo_paths(self.repo)
        assert paths is not None
        self.main = paths[0]

    def data(self, **fields: object) -> dict:
        base = {"run": "101-first-slice", "kind": "slice", "target": "G1", "slug": "first-slice", "issue": None,
                "no_issue": False}
        return {**base, **fields}

    def prepare(self, **fields: object) -> dict:
        with mock.patch.dict("os.environ", self.env, clear=True):
            return prepare.prepare(self.main, self.data(**fields))

    def config(self, key: str) -> str:
        return git(self.repo, "config", key).strip()

    def claim(self, slice_id: str) -> str:
        done = subprocess.run([sys.executable, str(DEVLOOP), "garden-plan", "slice", slice_id, "--repo", str(self.main)],
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, env=self.env)
        return json.loads(done.stdout)["slice"]["status"]

    def test_names(self) -> None:
        self.assertEqual(prepare.branch_name("slice", 101, "first-slice"), "fix/101-first-slice")
        self.assertEqual(prepare.branch_name("slice", None, "x"), "fix/x")
        self.assertEqual(prepare.branch_name("spec", 7, "widget"), "feat/7-widget")
        self.assertEqual(prepare.run_base("slice", 101, "first-slice"), "101-first-slice")
        self.assertEqual(prepare.run_base("slice", None, "x"), "x")
        self.assertEqual(prepare.run_base("spec", 7, "widget"), "7-widget")
        self.assertEqual(prepare.run_base("spec", None, "widget"), "widget")

    def test_prepare_slice(self) -> None:
        got = self.prepare()
        self.assertEqual(got["issue"], 101)
        self.assertEqual(got["branch"], "fix/101-first-slice")
        tree = self.repo / ".claude" / "worktrees" / "101-first-slice"
        self.assertEqual(got["worktree"], str(tree))
        create = [c for c in self.gh_calls() if c[:2] == ["issue", "create"]]
        self.assertEqual(len(create), 1)
        self.assertEqual(create[0][create[0].index("--title") + 1], "First slice")
        self.assertTrue(create[0][create[0].index("--body") + 1].startswith("Garden slice G1: First slice"))
        self.assertEqual(self.config("branch.fix/101-first-slice.remote"), "origin")
        self.assertEqual(self.config("branch.fix/101-first-slice.merge"), "refs/heads/fix/101-first-slice")
        self.assertEqual(git(tree, "rev-parse", "--abbrev-ref", "HEAD").strip(), "fix/101-first-slice")
        self.assertEqual(git(tree, "rev-parse", "HEAD").strip(), git(self.repo, "rev-parse", "origin/main").strip())
        self.assertEqual(self.claim("G1"), "in progress")

    def test_prepare_no_issue(self) -> None:
        got = self.prepare(no_issue=True, run="first-slice")
        self.assertEqual(got["branch"], "fix/first-slice")
        self.assertIsNone(got["issue"])
        self.assertFalse([c for c in self.gh_calls() if c[:2] == ["issue", "create"]])

    def test_prepare_spec_uses_spec_issue_and_feat_branch(self) -> None:
        got = self.prepare(kind="spec", target="widget", slug="widget", issue=7, run="7-widget")
        self.assertEqual(got["issue"], 7)
        self.assertEqual(got["branch"], "feat/7-widget")
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(self.claim("G1"), "todo")

    def test_slice_view_keeps_the_garden_plan_error(self) -> None:
        with mock.patch.dict("os.environ", self.env, clear=True), self.assertRaises(prepare.PrepError) as caught:
            prepare.slice_view(self.main, "G9")
        self.assertEqual(str(caught.exception), "unknown-slice")

    def test_prepare_failure_names_the_step(self) -> None:
        git(self.repo, "branch", "fix/101-first-slice")
        with self.assertRaises(prepare.PrepError) as caught:
            self.prepare()
        self.assertIn("already exists", str(caught.exception))
