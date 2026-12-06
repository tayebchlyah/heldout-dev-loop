#!/usr/bin/env python3
"""Held-out acceptance test of the build driver stall and nudge flow (spec: 20261206 Build Driver, issue #413): F3.

The stall threshold of the oracle is `--stall 1` (one minute), so the test waits a little over a minute: `slow` is in
its id. Fixtures and the choices the spec leaves open: `build_driver_support.py`.
"""

from __future__ import annotations

import json
import unittest

from build_driver_support import BuildCase, pair, put


class StallAndNudgeTest(BuildCase):

    def test_slow_flow3_stall_and_nudge(self) -> None:
        """F3: a quiet child is `stalled`; `nudge` resumes it with the message. O14, O16."""
        p = self.project()
        a = p.plan([("Alpha", "src/alpha.py", [], "S")])["Alpha"]
        p.scenario(a, {"tools": 1, "wait": "never"}, {"tools": 1, "message": "Stack fixed.", "exit": 0})
        code, out, _ = p.start(a, "--stall", "1")
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        run = str((out.get("runs") or [{}])[0].get("run"))
        watch = p.watch()
        first = p.wait_calls(a, 1)[0]

        stalled = p.wait_state(run, ("stalled",), timeout=110, every=2)
        with self.subTest(oracle=14, case="stalled"):
            idle = stalled.get("idle_minutes")
            self.assertTrue(isinstance(idle, (int, float)) and idle >= 1, msg=f"idle_minutes {idle}")
            self.assertTrue(watch.wait_for("stalled", run, 15), msg="no stalled watch line")
        put(p.wt_git_dir(run) / "dev-loop" / "logs" / "probe.log", "gate ran\n")
        fresh = p.wait_state(run, ("running",), timeout=15)
        with self.subTest(oracle=14, case="a log change resets the idle time"):
            idle = fresh.get("idle_minutes")
            self.assertTrue(isinstance(idle, (int, float)) and idle < 1, msg=f"idle_minutes {idle}")

        nudged = self.ok(p.build("nudge", run, "check the stack"), "nudge")
        self.assertEqual(nudged.get("run"), run, msg="nudge run")
        second = p.wait_calls(a, 2)[1]
        with self.subTest(oracle=16):
            self.assertTrue([s for s in p.signals() if s.get("pid") == first["pid"]], msg="no SIGINT to the child")
            self.assertTrue(pair(second["argv"], "--resume", first["session"]), msg="no --resume <session>")
            self.assertTrue(pair(second["argv"], "-p", "check the stack"), msg="message not the prompt")
        self.assertEqual(watch.finish(90), 0, msg="watch did not exit 0 once no run is live")
        with self.subTest(oracle=14, case="one stalled line"):
            self.assertEqual(watch.count("stalled", run), 1, msg="stalled lines")
        with self.subTest(oracle=16, case="no ended line between"):
            self.assertEqual(watch.count("ended", run), 1, msg="ended lines")
        last = p.status_of(run)
        self.assertEqual((last.get("result"), last.get("report")), ("stopped", "Stack fixed."),
                         msg=f"end of the nudged run: {json.dumps(last)[:600]}")


if __name__ == "__main__":
    unittest.main()
