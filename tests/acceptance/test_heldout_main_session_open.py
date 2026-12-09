#!/usr/bin/env python3
"""Held-out tests of the checkouts the main-session wall leaves open (spec: Held-out Wall Main Session).

Fixture and seams: `heldout_main_session_support.py`. Each test also checks one `wt` call of O1 as the contrast:
the same fixture walls a feature worktree.
"""

from __future__ import annotations

import unittest

from heldout_main_session_support import D, READ_LINE, SUITE_FILE, Project, bash, monitor


class OpenCheckoutTests(Project):
    def test_o7_the_main_checkout_and_unwalled_worktrees_stay_open(self) -> None:
        """O7: Claude main session, cwd the main checkout on `main`, a linked worktree on `scratch` (no `/`) and
        one with no `dev-loop.json`: every call of O1, O3 and O4 gives exit 0. O1 in `wt` as the contrast."""
        scratch = self.worktree("scratch", "scratch")
        bare = self.worktree("bare", "feat/no-config")
        self.commit(bare, {"dev-loop.json": None}, "Drop the dev-loop.json")
        self.assertFalse((bare / "dev-loop.json").exists())

        for where, cwd in (("main checkout", self.main), ("scratch worktree", scratch),
                           ("worktree without dev-loop.json", bare)):
            self.expect_main_session_open("O7", cwd, where)
        contrast = self.claude(("Read", {"file_path": str(self.wt / SUITE_FILE)}), self.wt)
        self.assertEqual((contrast.returncode, contrast.stderr.strip()), (2, READ_LINE), contrast.stdout)


class ReleaseFlowTests(Project):
    def test_f3_o8_release_session_reads_and_runs_the_suite(self) -> None:
        """F3, O8: `/release` in `rel` (branch `release/v1.2.3`), no review table: the main session reads and runs
        the suite, and every call of O1, O3 and O4 gives exit 0. O1 in `wt` as the contrast."""
        flow = [("Read", {"file_path": str(self.rel / SUITE_FILE)}), bash(f"cat {SUITE_FILE}"),
                bash("make acceptance"), bash(f"{D} acceptance"), monitor("scripts/acceptance.sh")]
        self.expect("F3", self.batch(flow, lambda call: self.claude(call, self.rel)), None, "rel")
        self.expect_main_session_open("O8", self.rel, "rel")
        contrast = self.claude(bash(f"cat {SUITE_FILE}"), self.wt)
        self.assertEqual((contrast.returncode, contrast.stderr.strip()), (2, READ_LINE), contrast.stdout)


if __name__ == "__main__":
    unittest.main()
