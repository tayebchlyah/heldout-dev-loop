#!/usr/bin/env python3
"""Held-out acceptance tests for real suite growth, Go cached packages and the `slow-marked` merge reason
(spec: Time Ratchet Load Noise).

F2 (flow 2, oracle 9, 10, 12, 16): `devloop.py gate --summary` and `merge-check` on a `NoiseRepo` of
`time_ratchet_load_noise_support.py`, with the `Test-Time` waiver of the Test Time Ratchet spec. O11 and O13: the
gate on their own repos. Base run: ids `a` to `l` at 1 s, `m` at 40 s, `w` at 100 s (sum 152 s), green, in the
clean main checkout.

Fixture choices the spec leaves open:
- The branch is Track M: a spec `Features/20261029 X/Spec.md`, its plan and the ledger line `Feature gate: green at
  <head>` after the last commit, so the waiver and the slow ids are the reasons that matter.
- The `Test-Time: new subsystem` trailer sits on a commit that adds `src/subsystem.py`.
- O16 "no record for the HEAD tree": a later branch commit `src/more.py` with no gate run on it. O16 `test_time`
  `false`: a gate run on that commit writes its record, then a pushed `main` commit sets `test_time` to `false`.
- O13: the cached cases are `TestCachedA` and `TestCachedB` at 50 s each, `classname` `example.com/m/a`, beside the
  base ids; the gate log is the stdout of the gate command.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from merge_check_binding_support import config_text, reasons
from time_ratchet_load_noise_support import NoiseRepo, ids_named, junit_cases, record_time
from time_ratchet_support import BASE, LETTERS, find, with_times

SLOW_IDS = ("n1_slow", "n2_slow", "n3_slow")
CACHED = ("TestCachedA", "TestCachedB")
PACKAGE = "example.com/m/a"


class GrowthTests(unittest.TestCase):

    def repo(self, **kwargs: object) -> NoiseRepo:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return NoiseRepo(Path(tmp.name).resolve(), **kwargs)

    def ratchet(self, payload: dict) -> dict:
        self.assertNotIn("error", payload)
        self.assertIsInstance(payload.get("ratchet"), dict, payload)
        return payload["ratchet"]

    def run_gate(self, repo: NoiseRepo, cwd: Path, times: dict[str, float]) -> tuple[int, dict, dict]:
        repo.fixture(times)
        code, payload = repo.gate(cwd)
        return code, payload, self.ratchet(payload)

    def check(self, repo: NoiseRepo, wt: Path) -> dict:
        repo.review(wt, repo.head(wt), "M", slug="x")
        code, out = repo.merge_check(wt)
        self.assertNotIn("error", out)
        self.assertEqual(code, 0, out)
        return out

    def slow_marked(self, out: dict) -> list[dict]:
        return reasons(out, "slow-marked")

    def test_f2_slow_growth_waiver_and_slow_marked_merge(self) -> None:
        """F2, O9, O10, O12, O16."""
        repo = self.repo()
        repo.spec("x", "M")
        repo.base_run()
        wt = repo.branch()

        with self.subTest(oracle=9):
            code, out, ratchet = self.run_gate(repo, wt, with_times(BASE, **{name: 1.5 for name in "abcdef"}))
            self.assertEqual(ratchet.get("factor"), 1.0, out)
            growth = ratchet.get("growth") or {}
            self.assertEqual(growth.get("share"), 0.0, out)
            self.assertIs(growth.get("ok"), True, out)

        with self.subTest(oracle=12):
            code, out, ratchet = self.run_gate(repo, wt, {name: s for name, s in BASE.items() if name != "k"})
            self.assertEqual((ratchet.get("growth") or {}).get("share"), -0.007, out)

        with self.subTest(oracle=10, seconds=2):
            code, out, ratchet = self.run_gate(repo, wt, with_times(BASE, **{name: 2.0 for name in SLOW_IDS}))
            self.assertIs((ratchet.get("growth") or {}).get("ok"), True, out)
            self.assertIs(ratchet.get("ok"), True, out)
            self.assertEqual(code, 0, out)

        four = with_times(BASE, **{name: 4.0 for name in SLOW_IDS})
        with self.subTest(oracle=10, seconds=4):
            code, out, ratchet = self.run_gate(repo, wt, four)
            self.assertEqual(ratchet.get("red"), [], out)
            growth = ratchet.get("growth") or {}
            self.assertEqual(growth.get("share"), 0.079, out)
            self.assertIs(growth.get("ok"), False, out)
            self.assertIs(ratchet.get("ok"), False, out)
            self.assertEqual(ratchet.get("reason"), "growth", out)
            self.assertEqual(code, 1, out)

        with self.subTest(flow=2, step="waiver"):
            commit = repo.trailer_commit(wt, "src/subsystem.py", "new subsystem")
            code, out, ratchet = self.run_gate(repo, wt, four)
            self.assertEqual((ratchet.get("growth") or {}).get("waived"), "new subsystem", out)
            self.assertIs(ratchet.get("ok"), True, out)
            self.assertEqual(code, 0, out)
            self.assertIsNotNone(repo.record(wt), out)

        with self.subTest(flow=2, step="merge-check"):
            out = self.check(repo, wt)
            self.assertEqual(out.get("merge"), "human", out)
            waived = reasons(out, "test-time-waived")
            self.assertEqual(len(waived), 1, out)
            self.assertEqual((waived[0].get("commit"), waived[0].get("waiver")), (commit, "new subsystem"), out)
            marked = self.slow_marked(out)
            self.assertEqual(len(marked), 1, out)
            ids = marked[0].get("ids")
            self.assertEqual(len(ids or []), 3, out)
            for name in SLOW_IDS:
                self.assertEqual(len(ids_named(ids, name)), 1, out)

        with self.subTest(oracle=16, case="no record for the HEAD tree"):
            repo.commit(wt, {"src/more.py": "MORE = 1\n"}, "Add more")
            self.assertIsNone(repo.record(wt))
            out = self.check(repo, wt)
            self.assertEqual(self.slow_marked(out), [], out)

        with self.subTest(oracle=16, case="test_time false"):
            code, out, ratchet = self.run_gate(repo, wt, four)
            self.assertEqual(code, 0, out)
            self.assertIsNotNone(repo.record(wt), out)
            self.assertEqual(len(self.slow_marked(self.check(repo, wt))), 1)
            repo.advance_main({"dev-loop.json": config_text(**{**repo.extra, "test_time": False})}, "Turn it off")
            out = self.check(repo, wt)
            self.assertEqual(self.slow_marked(out), [], out)

    def test_o11_growth_counts_leaf_ids_only(self) -> None:
        """O11."""
        repo = self.repo()
        nested = with_times(BASE, **{"p": 4.0, "p/sub": 4.0})
        repo.base_run(nested)
        wt = repo.branch()
        code, out, ratchet = self.run_gate(repo, wt, with_times(nested, **{"q": 4.0, "q/sub": 4.0}))
        self.assertEqual((ratchet.get("growth") or {}).get("share"), 0.026, out)

    def test_o13_go_cached_packages_leave_the_ratchet(self) -> None:
        """O13: the `standard-quiet` and the default `gotestsum` log line."""
        repo = self.repo()
        repo.base_run()
        wt = repo.branch()
        cases = [(name, seconds, None) for name, seconds in BASE.items()]
        cases += [(name, 50.0, PACKAGE) for name in CACHED]
        for line in (f"ok  \t{PACKAGE}\t(cached)\n", "✓  a (cached)\n"):
            with self.subTest(oracle=13, line=line):
                repo.set_log(line)
                repo.fixture_xml(junit_cases(cases))
                code, out = repo.gate(wt)
                ratchet = self.ratchet(out)
                for name in CACHED:
                    self.assertEqual(find(ratchet.get("red"), name), [], out)
                    self.assertEqual(find(ratchet.get("attention"), name), [], out)
                cached = ratchet.get("cached")
                if line.startswith("ok"):
                    self.assertEqual(cached, [PACKAGE], out)
                else:
                    self.assertIsInstance(cached, list, out)
                    self.assertEqual(len(cached), 1, out)
                    self.assertTrue(cached[0] == "a" or cached[0].endswith("/a"), out)
                self.assertEqual(code, 0, out)
                record = repo.record(wt)
                self.assertIsNotNone(record, out)
                for name in CACHED:
                    self.assertIsNone(record_time(record, name), record)
                    self.assertEqual(len(ids_named(record.get("skipped"), name)), 1, record)
                for name in LETTERS:
                    self.assertIsNotNone(record_time(record, name), record)


if __name__ == "__main__":
    unittest.main()
