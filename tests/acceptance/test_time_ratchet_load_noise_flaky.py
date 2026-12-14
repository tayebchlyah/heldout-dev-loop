#!/usr/bin/env python3
"""Held-out acceptance tests for the `flaky` list of the gate (spec: Time Ratchet Load Noise).

F3 (flow 3, oracle 14, 15): `devloop.py gate --summary` runs on one working tree of a `NoiseRepo` of
`time_ratchet_load_noise_support.py`.

Fixture choices the spec leaves open:
- O14 runs in the main checkout with no baseline: ids `a` to `l` at 1 s, `m` at 40 s, `w` at 100 s and `t1` at
  1 s; the red run fails `t1` and its command exits 1. The file change is an unstaged edit of the tracked
  `README.md`, a different one before each of the two runs.
- O15 runs on the branch `feat/x` after a green base run in the main checkout, with no `gate_retime`.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from time_ratchet_load_noise_support import NoiseRepo, ids_named
from time_ratchet_support import BASE, find, with_times


class FlakyTests(unittest.TestCase):

    def repo(self) -> NoiseRepo:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return NoiseRepo(Path(tmp.name).resolve())

    def run_gate(self, repo: NoiseRepo, cwd: Path, times: dict[str, float], exit_code: int = 0,
                 failing: tuple[str, ...] = ()) -> tuple[int, dict]:
        repo.fixture(times, exit_code, failing)
        code, payload = repo.gate(cwd)
        self.assertNotIn("error", payload)
        return code, payload

    def test_f3_slow_rerun_to_green_names_flaky_ids(self) -> None:
        """F3, O14, O15."""
        repo = self.repo()
        times = with_times(BASE, t1=1.0)

        with self.subTest(oracle=14, case="same tree"):
            code, out = self.run_gate(repo, repo.repo, times, exit_code=1, failing=("t1",))
            self.assertEqual(code, 1, out)
            code, out = self.run_gate(repo, repo.repo, times)
            self.assertEqual(code, 0, out)
            flaky = out.get("flaky")
            self.assertEqual(len(flaky or []), 1, out)
            self.assertEqual(len(ids_named(flaky, "t1")), 1, out)

        with self.subTest(oracle=14, case="file change"):
            readme = repo.repo / "README.md"
            readme.write_text("# Acme shop\n\nA first draft.\n")
            code, out = self.run_gate(repo, repo.repo, times, exit_code=1, failing=("t1",))
            self.assertEqual(code, 1, out)
            readme.write_text("# Acme shop\n\nA second draft.\n")
            code, out = self.run_gate(repo, repo.repo, times)
            repo.git(repo.repo, "checkout", "-q", "--", "README.md")
            self.assertEqual(code, 0, out)
            self.assertEqual(out.get("flaky"), [], out)

        with self.subTest(oracle=15):
            other = self.repo()
            other.base_run()
            wt = other.branch()
            code, out = self.run_gate(other, wt, with_times(BASE, n_new=3.0))
            self.assertEqual(code, 1, out)
            self.assertEqual(len(find((out.get("ratchet") or {}).get("red"), "n_new")), 1, out)
            code, out = self.run_gate(other, wt, with_times(BASE, n_new=1.5))
            self.assertEqual(code, 0, out)
            self.assertEqual(len(ids_named(out.get("flaky"), "n_new")), 1, out)


if __name__ == "__main__":
    unittest.main()
