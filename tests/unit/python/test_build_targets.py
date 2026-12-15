"""Tests for build_run/targets.py: target syntax, resolution to units, busy units."""

from __future__ import annotations

import subprocess
import sys

import support  # noqa: F401
from build_fixtures import BuildSandbox, record
from build_run import runs, targets
from test_devloop import git

SLEEP = "import time; time.sleep(5)"


class TargetTests(BuildSandbox):
    def setUp(self) -> None:
        super().setUp()
        paths = runs.repo_paths(self.repo)
        assert paths is not None
        self.main, self.common = paths

    def resolve(self, *names: str, issues: dict | None = None, no_issue: bool = False) -> list[dict]:
        return targets.resolve(self.main, self.notes, [(n, "claude") for n in names], issues or {}, no_issue)

    def refusal(self, *names: str, no_issue: bool = False) -> str:
        with self.assertRaises(targets.BadTarget) as caught:
            self.resolve(*names, no_issue=no_issue)
        return caught.exception.payload["why"]

    def add_run(self, run: str, target: str, state: str, **fields: object) -> None:
        path = runs.create(self.common, run, record(target=target, state=state, **fields))
        runs.update(path, created=f"2026-12-0{len(runs.all_runs(self.common))}T00:00:00Z")

    def test_parse_pattern_and_harness(self) -> None:
        self.assertEqual(targets.parse("G1:codex"), ("G1", "codex"))
        self.assertEqual(targets.parse("my-feat"), ("my-feat", None))
        for raw, why in (("G1;touch x", "pattern"), ("G1 x", "pattern"), ("../x", "pattern"), ("Feat", "pattern"),
                         ("G1:bash", "harness")):
            with self.assertRaises(targets.BadTarget) as caught:
                targets.parse(raw)
            self.assertEqual(caught.exception.payload, {"error": "bad-target", "target": raw, "why": why})
        self.assertFalse((self.repo / "x").exists())

    def test_slice_slug(self) -> None:
        self.assertEqual(targets.slice_slug("Fix the: parser!", "G1"), "fix-the-parser")
        cut = targets.slice_slug("word " * 12, "G1")
        self.assertLessEqual(len(cut), 40)
        self.assertFalse(cut.endswith("-"))
        self.assertEqual(targets.slice_slug("a" * 39 + " b", "G1"), "a" * 39)
        self.assertEqual(targets.slice_slug("!!!", "G7"), "g7")

    def test_resolve_slices_and_specs(self) -> None:
        self.spec("widget")
        units = self.resolve("G1", "G2", "widget")
        self.assertEqual([(u["kind"], u["slug"], u["issue"]) for u in units],
                         [("slice", "first-slice", None), ("slice", "second-slice", None), ("spec", "widget", 7)])
        self.assertEqual(units[0]["title"], "First slice")
        mapped = self.resolve("G1", "widget", issues={"G1": 41, "widget": 42})
        self.assertEqual([u["issue"] for u in mapped], [41, 42])

    def test_resolve_refusals(self) -> None:
        self.spec("draft", review_status="draft")
        self.spec("old", shipped="2026-11-01")
        self.spec("noissue", issue=None)
        for names, why in ((("G3",), "track"), (("G4",), "not-todo"), (("G9",), "unknown"), (("nope",), "unknown"),
                           (("draft",), "not-approved"), (("old",), "shipped"), (("noissue",), "no-issue"),
                           (("G5",), "depends-on"), (("G1", "G1"), "duplicate")):
            self.assertEqual(self.refusal(*names), why, names)
        self.assertEqual(self.resolve("noissue", no_issue=True)[0]["issue"], None)
        both = self.resolve("G1", "G5")
        self.assertEqual([u["depends_on"] for u in both], [[], ["G1"]])

    def test_busy(self) -> None:
        units = self.resolve("G1")
        self.assertIsNone(targets.busy(self.main, self.common, units))
        self.add_run("r-queued", "G1", "queued")
        self.assertEqual(targets.busy(self.main, self.common, units), {"error": "busy", "target": "G1", "run": "r-queued"})
        runs.update(runs.folder(self.common, "r-queued"), state="ended", result="merged")
        self.assertIsNone(targets.busy(self.main, self.common, units))
        live = subprocess.Popen([sys.executable, "-c", SLEEP], stdin=subprocess.DEVNULL)
        self.addCleanup(live.wait)
        self.addCleanup(live.kill)
        self.add_run("r-live", "G1", "running", supervisor_pid=live.pid, worktree=str(self.main / ".claude" / "worktrees" / "r-live"))
        self.assertEqual(targets.busy(self.main, self.common, units)["run"], "r-live")
        runs.update(runs.folder(self.common, "r-live"), state="ended", result="stopped")
        self.assertEqual(targets.busy(self.main, self.common, units)["run"], "r-live")
        self.add_run("r-merged", "G1", "ended", result="merged")
        self.assertIsNone(targets.busy(self.main, self.common, units))

    def test_run_busy_needs_no_resolve(self) -> None:
        self.assertIsNone(targets.run_busy(self.common, ["G4", "nope"]))
        self.add_run("r-stopped", "G4", "ended", result="stopped", worktree=str(self.main / ".claude" / "worktrees" / "r-stopped"))
        self.add_run("r-merged", "nope", "ended", result="merged")
        self.add_run("r-failed", "G1", "ended", result="failed", worktree=None)
        self.add_run("r-cancelled", "G2", "ended", result="cancelled", worktree=None)
        self.assertIsNone(targets.run_busy(self.common, ["G1", "G2", "nope"]))
        self.assertEqual(targets.run_busy(self.common, ["nope", "G4"]), {"error": "busy", "target": "G4", "run": "r-stopped"})
        self.add_run("r-queued", "G2", "queued", worktree=None)
        self.assertEqual(targets.run_busy(self.common, ["G2"])["run"], "r-queued")

    def test_busy_worktree_without_run(self) -> None:
        units = self.resolve("G1")
        tree = self.main / ".claude" / "worktrees" / "r-own"
        git(self.repo, "worktree", "add", "-q", "-b", "fix/55-first-slice", str(tree))
        self.assertEqual(targets.busy(self.main, self.common, units), {"error": "busy", "target": "G1", "run": None})
        runs.create(self.common, "r-own", record(target="G1", state="ended", result="merged", worktree=str(tree)))
        self.assertIsNone(targets.busy(self.main, self.common, units))
