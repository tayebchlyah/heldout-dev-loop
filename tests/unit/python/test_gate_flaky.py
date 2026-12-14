"""`gate --summary` `flaky`: ids red in an earlier run on the same working tree that pass now; `run.json`."""

from __future__ import annotations

from ratchet_fixtures import BASE, RatchetRepo, junit

PAIR = {"t1": 0.1, "t2": 0.1}


class GateFlakyTests(RatchetRepo):
    def test_failed_then_green_on_the_same_tree(self) -> None:
        self.gate(None, exit=1, raw=(junit(PAIR, failing=("t1",)),))
        code, out = self.gate(PAIR)
        self.assertEqual((code, out["flaky"]), (0, ["t1"]))
        self.gate(None, exit=1, raw=(junit(PAIR, failing=("t1",)),))
        (self.repo / "new.txt").write_text("x\n")
        code, out = self.gate(PAIR)
        self.assertEqual((code, out["flaky"]), (0, []))

    def test_ratchet_red_then_green(self) -> None:
        self.seed("gate", BASE, "main")
        self.branch()
        code, out = self.gate({**BASE, "n_new": 3.0})
        self.assertEqual((code, out["flaky"]), (1, []))
        code, out = self.gate({**BASE, "n_new": 1.5})
        self.assertEqual((code, out["flaky"]), (0, ["n_new"]))
        skipped = "<testsuite><testcase name='n_new' time='0'><skipped/></testcase></testsuite>"
        code, out = self.gate(BASE, raw=(skipped,))
        self.assertEqual((code, out["flaky"]), (0, []))
