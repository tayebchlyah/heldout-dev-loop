"""`merge-check`: the `test-time-waived` and `slow-marked` reasons and the `test_time` key of `config-changed`."""

from __future__ import annotations

import json
from pathlib import Path

from test_devloop import git
from test_merge_check import MergeCheckCase

import ratchet


class MergeTestTimeTests(MergeCheckCase):
    def test_waiver_trailer_waits_for_the_user(self) -> None:
        wt, _ = self.reviewed_feature()
        out = self.ok(wt)
        self.assertEqual((out["merge"], self.reasons(out, "test-time-waived")), ("auto", []))
        git(wt, "commit", "-q", "--allow-empty", "-m", "grow", "-m", "Test-Time: new subsystem")
        sha = self.head(wt)
        self.gate_green(wt, sha)
        out = self.ok(wt)
        self.assertEqual(out["merge"], "human")
        self.assertEqual(self.reasons(out, "test-time-waived"),
                         [{"reason": "test-time-waived", "commit": sha, "waiver": "new subsystem"}])

    def test_slow_marked_rows(self) -> None:
        wt, sha = self.reviewed_feature()
        common = git(self.repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
        folder = Path(common) / "dev-loop" / "test-times" / "gate"
        folder.mkdir(parents=True)

        def record(rev: str, cwd: Path, times: dict) -> Path:
            tree = git(cwd, "rev-parse", f"{rev}^{{tree}}").strip()
            path = folder / f"{tree}.json"
            path.write_text(json.dumps({"tree": tree, "head": self.head(cwd), "at": "2026-12-14T00:00:00Z",
                                        "times": times, "skipped": []}))
            return path

        main = record("HEAD", self.repo, {"a": 1.0})
        head = record("HEAD", wt, {"a": 1.0, "n_slow_new": 3.0, "n_new": 1.0})
        out = self.ok(wt)
        self.assertEqual((out["merge"], self.reasons(out, "slow-marked")),
                         ("human", [{"reason": "slow-marked", "ids": ["n_slow_new"]}]))
        main_ref, head_sha = "refs/remotes/origin/main", self.head(wt)
        self.assertEqual(ratchet.slow_marked(self.repo, main_ref, head_sha), ["n_slow_new"])
        for name, path in (("no head record", head), ("no main record", main)):
            with self.subTest(name):
                text = path.read_text()
                path.unlink()
                self.assertEqual(ratchet.slow_marked(self.repo, main_ref, head_sha), [])
                path.write_text(text)
        for value in (False, {"gate": {"max": -1}}):
            with self.subTest(test_time=value):
                self.main_config({"version": "2.0.0", "test_time": value})
                self.assertEqual(ratchet.slow_marked(self.repo, main_ref, head_sha), [])

    def test_test_time_change_needs_a_human(self) -> None:
        base = {"version": "0.0.0"}
        five = {**base, "test_time": {"gate": {"unmarked": 5}}}
        rows = [
            ("branch adds the key", base, five, True),
            ("branch changes it", five, {**base, "test_time": {"gate": {"unmarked": 6}}}, True),
            ("branch drops it", five, base, True),
            ("equal value", five, five, False),
            ("branch sets false on an absent key", base, {**base, "test_time": False}, True),
        ]
        for name, main, branch, changed in rows:
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                self.main_config(main)
                wt = self.feature()
                self.commit(wt, "dev-loop.json", json.dumps(branch) + "\n")
                self.gate_green(wt, self.head(wt))
                self.assertEqual(self.reasons(self.ok(wt), "config-changed"),
                                 [{"reason": "config-changed"}] if changed else [])
