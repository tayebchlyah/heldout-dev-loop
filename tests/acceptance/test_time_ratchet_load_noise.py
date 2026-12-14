#!/usr/bin/env python3
"""Held-out acceptance tests for the time ratchet re-time and the `near` list (spec: Time Ratchet Load Noise).

F1 (flow 1, oracle 1 to 8): `devloop.py gate --summary` on the `NoiseRepo` scratch repos of
`time_ratchet_load_noise_support.py`, one subtest per oracle line. Base run: ids `a` to `l` at 1 s, `m` at 40 s,
`w` at 100 s (sum 152 s), green, in the clean main checkout.

Fixture choices the spec leaves open:
- Flow 1 loads the machine by doubling every time (`factor` 2.0); its new id `n_new` runs 5 s (2.5 s after the
  factor) and re-times at 1.2 s, so its record time differs from the 1.5 s of oracle 1 on the same tree.
- Oracle 4 uses the new ids `n_new` and `n_two` at 3 s; oracle 5 the new ids `n_extra_00` to `n_extra_10`.
- Oracle 6 uses its own repo: `main` maps no `gate_retime`, a branch commit adds it to the branch `dev-loop.json`.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from time_ratchet_load_noise_support import NoiseRepo, is_id, record_time
from time_ratchet_support import BASE, find, with_times


class RetimeTests(unittest.TestCase):

    def repo(self, **kwargs: object) -> NoiseRepo:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return NoiseRepo(Path(tmp.name).resolve(), **kwargs)

    def ratchet(self, payload: dict) -> dict:
        self.assertNotIn("error", payload)
        self.assertIsInstance(payload.get("ratchet"), dict, payload)
        return payload["ratchet"]

    def one(self, items: object, name: str, payload: dict) -> dict:
        found = find(items, name)
        self.assertEqual(len(found), 1, payload)
        return found[0]

    def run_gate(self, repo: NoiseRepo, cwd: Path, times: dict[str, float]) -> tuple[int, dict, dict]:
        repo.fixture(times)
        code, payload = repo.gate(cwd)
        return code, payload, self.ratchet(payload)

    def retime(self, ratchet: dict, payload: dict) -> dict:
        retime = ratchet.get("retime")
        self.assertIsInstance(retime, dict, payload)
        return retime

    def test_f1_slow_retime_and_near(self) -> None:
        """F1, O1 to O8."""
        repo = self.repo(retime=True)
        repo.base_run()
        wt = repo.branch()

        with self.subTest(flow=1):
            repo.set_retime({"n_new": 1.2})
            doubled = {name: seconds * 2 for name, seconds in BASE.items()}
            code, out, ratchet = self.run_gate(repo, wt, with_times(doubled, n_new=5.0))
            self.assertEqual(ratchet.get("factor"), 2.0, out)
            self.assertEqual(ratchet.get("red"), [], out)
            retime = self.retime(ratchet, out)
            self.assertEqual(retime.get("state"), "done", out)
            item = self.one(retime.get("items"), "n_new", out)
            self.assertEqual((item.get("loaded"), item.get("seconds")), (2.5, 1.2), out)
            self.assertIs(ratchet.get("ok"), True, out)
            self.assertEqual(code, 0, out)
            record = repo.record(wt)
            self.assertIsNotNone(record, out)
            self.assertAlmostEqual(record_time(record, "n_new"), 1.2, delta=0.05, msg=str(record))

        with self.subTest(oracle=1):
            repo.set_retime({"n_new": 1.5})
            code, out, ratchet = self.run_gate(repo, wt, with_times(BASE, n_new=3.0))
            self.assertEqual(ratchet.get("red"), [], out)
            retime = self.retime(ratchet, out)
            self.assertEqual(retime.get("state"), "done", out)
            items = retime.get("items")
            self.assertEqual(len(items or []), 1, out)
            item = self.one(items, "n_new", out)
            self.assertEqual((item.get("loaded"), item.get("seconds")), (3.0, 1.5), out)
            self.assertIs(ratchet.get("ok"), True, out)
            self.assertEqual(code, 0, out)
            record = repo.record(wt)
            self.assertIsNotNone(record, out)
            self.assertAlmostEqual(record_time(record, "n_new"), 1.5, delta=0.05, msg=str(record))

        with self.subTest(oracle=2):
            repo.set_retime({"n_new": 2.5})
            code, out, ratchet = self.run_gate(repo, wt, with_times(BASE, n_new=3.0))
            item = self.one(ratchet.get("red"), "n_new", out)
            self.assertEqual((item.get("seconds"), item.get("rule")), (2.5, "unmarked"), out)
            self.assertEqual(ratchet.get("reason"), "red", out)
            self.assertIs(ratchet.get("ok"), False, out)
            self.assertEqual(code, 1, out)

        with self.subTest(oracle=3):
            repo.set_retime({"n_new": 1.5}, exit_code=1)
            code, out, ratchet = self.run_gate(repo, wt, with_times(BASE, n_new=3.0))
            item = self.one(self.retime(ratchet, out).get("items"), "n_new", out)
            self.assertIn("seconds", item, out)
            self.assertIsNone(item.get("seconds"), out)
            red = self.one(ratchet.get("red"), "n_new", out)
            self.assertEqual(red.get("seconds"), 3.0, out)
            self.assertEqual(code, 1, out)

        with self.subTest(oracle=4):
            repo.set_retime({"n_new": 2.5, "n_two": 2.5})
            code, out, ratchet = self.run_gate(repo, wt, with_times(BASE, n_two=3.0, n_new=3.0))
            calls = repo.retime_calls()
            self.assertEqual(len(calls), 2, (calls, out))
            self.assertTrue(is_id(calls[0], "n_new"), (calls, out))
            self.assertTrue(is_id(calls[1], "n_two"), (calls, out))
            self.assertEqual(repo.overlaps(), 0, (calls, out))

        with self.subTest(oracle=5):
            repo.set_retime({})
            many = {f"n_extra_{number:02d}": 3.0 for number in range(11)}
            code, out, ratchet = self.run_gate(repo, wt, with_times(BASE, **many))
            self.assertEqual(self.retime(ratchet, out).get("state"), "over-cap", out)
            self.assertEqual(repo.retime_calls(), [], out)
            self.assertEqual(len(ratchet.get("red") or []), 11, out)

        with self.subTest(oracle=7):
            repo.set_retime({})
            code, out, ratchet = self.run_gate(repo, wt, BASE)
            self.assertEqual(self.retime(ratchet, out).get("state"), "none", out)
            self.assertEqual(repo.retime_calls(), [], out)

        with self.subTest(oracle=8, seconds=1.8):
            code, out, ratchet = self.run_gate(repo, wt, with_times(BASE, n_new=1.8))
            self.assertEqual(ratchet.get("red"), [], out)
            near = ratchet.get("near")
            self.assertEqual(len(near or []), 1, out)
            item = self.one(near, "n_new", out)
            self.assertEqual((item.get("seconds"), item.get("rule"), item.get("limit")), (1.8, "unmarked", 2), out)
        with self.subTest(oracle=8, seconds=1.4):
            code, out, ratchet = self.run_gate(repo, wt, with_times(BASE, n_new=1.4))
            self.assertEqual(ratchet.get("near"), [], out)
        with self.subTest(oracle=8, slow=8):
            code, out, ratchet = self.run_gate(repo, wt, with_times(BASE, n_slow_new=8.0))
            item = self.one(ratchet.get("near"), "n_slow_new", out)
            self.assertEqual((item.get("rule"), item.get("limit")), ("marked", 10), out)

    def test_o6_branch_only_retime_key_is_unmapped(self) -> None:
        """O6."""
        repo = self.repo()
        repo.base_run()
        wt = repo.branch()
        commands = {**repo.extra["commands"], "gate_retime": repo.retime_command}
        repo.commit(wt, {"dev-loop.json": repo.branch_config(commands=commands)}, "Map the re-time on the branch")
        repo.set_retime({"n_new": 1.5})
        code, out, ratchet = self.run_gate(repo, wt, with_times(BASE, n_new=3.0))
        self.assertEqual(self.retime(ratchet, out).get("state"), "unmapped", out)
        self.assertEqual(repo.retime_calls(), [], out)


if __name__ == "__main__":
    unittest.main()
