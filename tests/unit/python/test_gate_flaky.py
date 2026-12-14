"""`gate --summary` `flaky`: ids red in an earlier run on the same working tree that pass now; `run.json`."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ratchet_fixtures import BASE, RatchetRepo, junit
from test_devloop import git, put

import flaky

PAIR = {"t1": 0.1, "t2": 0.1}


class FlakyCheckTests(unittest.TestCase):
    def test_check_rows(self) -> None:
        rows = [
            ("same tree", [("a", "T", '{"tree": "T", "red": ["t1"]}')], "T", [], {"t1"}, ["t1"]),
            ("other tree", [("a", "T", '{"tree": "U", "red": ["t1"]}')], "T", [], {"t1"}, []),
            ("not executed", [("a", "T", '{"tree": "T", "red": ["t1"]}')], "T", [], {"t2"}, []),
            ("red again", [("a", "T", '{"tree": "T", "red": ["t1"]}')], "T", ["t1"], {"t1"}, []),
            ("not json", [("a", "T", "nope"), ("b", "T", '{"tree": "T", "red": ["t1"]}')], "T", [], {"t1"}, ["t1"]),
            ("red not a list", [("a", "T", '{"tree": "T", "red": "t1"}')], "T", [], {"t1"}, []),
        ]
        for name, earlier, tree, red, executed, expected in rows:
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                for folder, _, text in earlier:
                    put(Path(tmp) / f"gate-{folder}-reports" / "run.json", text)
                current = Path(tmp) / "gate-now-reports"
                current.mkdir()
                self.assertEqual(flaky.check(current, tree, red, executed), expected)
                self.assertEqual(json.loads((current / "run.json").read_text()), {"tree": tree, "red": sorted(red)})


class TreeHashTests(RatchetRepo):
    def test_tree_hash_follows_the_working_tree(self) -> None:
        base = flaky.tree_hash(self.repo)
        self.assertEqual(flaky.tree_hash(self.repo), base)
        put(self.repo / "dev-loop.local.json", "{}\n")
        self.assertEqual(flaky.tree_hash(self.repo), base)
        put(self.repo / "new.txt", "x\n")
        untracked = flaky.tree_hash(self.repo)
        self.assertNotEqual(untracked, base)
        (self.repo / "new.txt").unlink()
        self.assertEqual(flaky.tree_hash(self.repo), base)
        put(self.repo / "run.sh", "exit 0\n")
        self.assertNotIn(flaky.tree_hash(self.repo), {base, untracked})


class GateFlakyTests(RatchetRepo):
    def test_failed_then_green_on_the_same_tree(self) -> None:
        self.gate(None, exit=1, raw=(junit(PAIR, failing=("t1",)),))
        code, out = self.gate(PAIR)
        self.assertEqual((code, out["flaky"]), (0, ["t1"]))

    def test_ratchet_red_then_green(self) -> None:
        self.seed("gate", BASE, "main")
        self.branch()
        self.assertEqual(self.gate({**BASE, "n_new": 3.0})[0], 1)
        code, out = self.gate({**BASE, "n_new": 1.5})
        self.assertEqual((code, out["flaky"]), (0, ["n_new"]))
