#!/usr/bin/env python3
"""Held-out acceptance tests of the build driver refusals and queue (spec: 20261206 Build Driver, issue #413).

F4 (refusals) and F5 (queue), one test each; each docstring names the oracle lines (O<n>) it checks. Fixtures and
the choices the spec leaves open: `build_driver_support.py`.

Fixture choices the spec leaves open:
- F4 runs on a Claude only install, where `check_setup.py --harness codex` fails and `--harness claude` passes.
- "A worktree with no run" is a worktree `.claude/worktrees/<issue>-<slug>` on `feat/<issue>-<slug>` made by hand for
  an approved spec whose `issue:` is that number (D5 names it so).
- An unsafe target is refused with `bad-target` (B5: the target pattern); its shell text runs nothing.
"""

from __future__ import annotations

import json
import time
import unittest

from build_driver_support import BuildCase, pair


class RefusalsTest(BuildCase):

    def no_file_x(self, p) -> None:
        self.assertFalse([path for path in p.root.rglob("x") if path.is_file()], msg="shell text made a file x")

    def test_flow4_refusals(self) -> None:
        """F4: bad targets, a failed setup check, a busy target, an unsafe target or message.
        O6, O7, O8, O9, O20."""
        p = self.project("claude")
        ids = p.plan([("Alpha", "src/alpha.py", [], "S"), ("Beta", "src/beta.py", [], "S"),
                      ("Middle", "src/middle.py", [], "M"), ("Claimed", "src/claimed.py", [], "S")],
                     claims=("Claimed",))
        p.spec("draft-widget", review="draft")
        p.spec("old-widget", shipped="2026-11-01")
        p.spec("blue-widget", issue="77")
        a, b = ids["Alpha"], ids["Beta"]
        p.scenario(b, {"tools": 1, "wait": "beta"}, {"tools": 1, "message": "Nudged.", "exit": 0})
        before = (p.branches(), p.worktrees())

        def nothing_made(case: str) -> None:
            self.assertEqual((p.branches(), p.worktrees()), before, msg=f"{case}: a branch or worktree was made")
            self.assertEqual(p.issue_creates(), 0, msg=f"{case}: an issue was made")
            self.assertEqual(p.slice_status(a), "todo", msg=f"{case}: the good target was claimed")

        with self.subTest(oracle=6):
            bare = {k: v for k, v in p.env.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID",
                                                                 "CODEX_THREAD_ID")}
            code, out = p.build("start", a, env=bare)
            self.assertEqual(code, 2, msg=f"no harness variable: exit {code}")
            nothing_made("no harness")
        for bad in ("draft-widget", "old-widget", ids["Middle"], ids["Claimed"], "no-such-widget", "G99"):
            with self.subTest(oracle=7, target=bad):
                payload = self.refused(p.build("start", a, bad), "bad-target", bad)
                self.assertEqual(payload.get("target"), bad, msg="target of the refusal")
                nothing_made(bad)
        with self.subTest(oracle=8):
            payload = self.refused(p.build("start", f"{a}:codex"), "check-setup-failed", "codex harness")
            self.assertEqual(payload.get("harness"), "codex", msg="harness of the refusal")
            lines = payload.get("lines")
            self.assertTrue(isinstance(lines, list) and lines, msg="no check lines")
            nothing_made("codex setup")
        with self.subTest(oracle=20, case="target"):
            self.refused(p.build("start", f"{a};touch x"), "bad-target", "unsafe target")
            self.no_file_x(p)
            nothing_made("unsafe target")

        code, out, _ = p.start(b)
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        run_b = str((out.get("runs") or [{}])[0].get("run"))
        p.wait_calls(b, 1)
        p.wait_state(run_b, ("running",), timeout=20)
        with self.subTest(oracle=9, case="running"):
            payload = self.refused(p.build("start", b), "busy", "running target")
            self.assertEqual((payload.get("target"), payload.get("run")), (b, run_b), msg="busy target and run")
        self.ok(p.build("nudge", run_b, "$(touch x)"), "nudge")
        second = p.wait_calls(b, 2)[1]
        with self.subTest(oracle=20, case="message"):
            self.assertTrue(pair(second["argv"], "-p", "$(touch x)"), msg="message not literal")
            self.no_file_x(p)
        ended = p.wait_result(run_b, "stopped")
        self.assertEqual(ended.get("result"), "stopped", msg=f"nudged run: {json.dumps(ended)[:600]}")
        with self.subTest(oracle=9, case="ended stopped"):
            payload = self.refused(p.build("start", b), "busy", "stopped target")
            self.assertEqual(payload.get("run"), run_b, msg="busy run")
        with self.subTest(oracle=9, case="worktree with no run"):
            p.git(p.project, "worktree", "add", "-q", "-b", "feat/77-blue-widget",
                  str(p.project / ".claude" / "worktrees" / "77-blue-widget"), "origin/main")
            payload = self.refused(p.build("start", "blue-widget"), "busy", "worktree with no run")
            self.assertEqual(payload.get("target"), "blue-widget", msg="busy target")


class QueueTest(BuildCase):

    def test_flow5_queue(self) -> None:
        """F5: `--jobs 1` and a `depends_on` slice. O10."""
        p = self.project()
        ids = p.plan([("Alpha", "src/alpha.py", [], "S"), ("Beta", "src/beta.py", [], "S"),
                      ("Gamma", "src/gamma.py", [], "S"), ("Delta", "src/delta.py", ["Gamma"], "S")])
        a, b, c, d = ids["Alpha"], ids["Beta"], ids["Gamma"], ids["Delta"]
        p.scenario(a, {"tools": 1, "wait": "alpha", "message": "Alpha stopped."})
        p.scenario(b, {"tools": 1, "message": "Beta stopped."})
        p.scenario(c, {"tools": 1, "wait": "gamma", "message": "Gamma stopped."})
        p.scenario(d, {"tools": 1, "message": "Delta ran."})

        with self.subTest(case="depends_on slice not in the call"):
            payload = self.refused(p.build("start", d), "bad-target", "depends_on")
            self.assertEqual((payload.get("target"), payload.get("why")), (d, "depends-on"), msg="target and why")
            self.assertEqual(p.issue_creates(), 0, msg="an issue was made")

        code, out, _ = p.start(a, b, "--jobs", "1")
        self.assertEqual(code, 0, msg=f"build start --jobs 1: exit {code}: {json.dumps(out)[:600]}")
        runs = out.get("runs") or []
        self.assertEqual([r.get("target") for r in runs], [a, b], msg=f"runs: {json.dumps(out)[:600]}")
        first, queued = runs
        with self.subTest(case="second queued"):
            self.assertEqual(first.get("state"), "starting", msg="first not starting")
            self.assertEqual(queued.get("state"), "queued", msg="second not queued")
            self.assertEqual((queued.get("issue"), queued.get("branch"), queued.get("worktree")), (None, None, None),
                             msg="a queued run has an issue, branch or worktree")
        p.wait_calls(a, 1)
        time.sleep(2)
        self.assertEqual(p.calls(b), [], msg="the queued run started while the first runs")
        self.assertEqual([r.get("state") for r in p.runs_of(b)], ["queued"], msg="status of the queued run")
        p.release("alpha")
        p.wait_result(str(first.get("run")), "stopped")
        p.wait_calls(b, 1, timeout=60)
        beta = p.wait_target(b, ("ended",))
        self.assertEqual(beta.get("result"), "stopped", msg=f"queued run: {json.dumps(beta)[:600]}")

        code, out, _ = p.start(c, d)
        self.assertEqual(code, 0, msg=f"build start with depends_on: exit {code}: {json.dumps(out)[:600]}")
        runs = {r.get("target"): r for r in out.get("runs") or []}
        self.assertEqual(sorted(runs), sorted([c, d]), msg=f"runs: {json.dumps(out)[:600]}")
        self.assertEqual(runs[d].get("state"), "queued", msg="dependent slice not queued")
        run_c = str(runs[c].get("run"))
        p.release("gamma")
        self.assertEqual(p.wait_result(run_c, "stopped").get("result"), "stopped", msg="dependency run")
        delta = p.wait_target(d, ("ended",))
        with self.subTest(case="dependency ended stopped"):
            self.assertEqual(delta.get("result"), "cancelled", msg=f"dependent run: {json.dumps(delta)[:600]}")
            self.assertEqual(delta.get("report"), f"dependency {run_c} ended stopped", msg="cancel report")
            self.assertEqual(p.calls(d), [], msg="the dependent child started")
            self.assertEqual(len(p.worktrees()), 4, msg="worktree count: main and three runs")
            self.assertEqual(p.issue_creates(), 3, msg="issue count: three runs")


if __name__ == "__main__":
    unittest.main()
