#!/usr/bin/env python3
"""Held-out acceptance tests of the build state guard (spec: 20261215 Build State Guard, issue #437): flows F1, F3,
F6 and F8.

One test per `## Acceptance flows` item; each docstring names the `## Acceptance oracle` lines (O<n>) it checks.
F2 and F4: `test_build_state_guard_records.py`; F5 and F7: `test_build_state_guard_hosts.py`.
Fixtures and the choices the spec leaves open: `build_state_guard_support.py`.
"""

from __future__ import annotations

import json
import os
import signal
import time
import unittest

from build_driver_support import path_rules, put, same_path
from build_state_guard_support import HOST, GuardCase, host_runs, jsonl, mode

DASH_MESSAGE = "--dangerously-skip-permissions"


class NewRootTest(GuardCase):

    def test_flow1_run_folder_under_the_host_root(self) -> None:
        """F1: a Claude slice run and a Codex spec run start; `build status` lists both; their run folders are
        under the host root. O1, O2, O8, O9."""
        p = self.guard_project()
        a = p.plan([("Alpha", "src/alpha.py", [], "S")])["Alpha"]
        p.spec("blue-widget", issue="77")
        p.scenario(a, {"tools": 1, "message": "Alpha stopped."})
        p.scenario("blue-widget", {"tools": 1, "message": "Widget stopped."})

        code, out, _ = p.start(a, "blue-widget:codex")
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        runs = {r.get("target"): str(r.get("run")) for r in out.get("runs") or []}
        self.assertEqual(sorted(runs), sorted([a, "blue-widget"]), msg=f"runs: {json.dumps(out)[:600]}")
        run_a, run_s = runs[a], runs["blue-widget"]
        with self.subTest(oracle=1, case="after build start"):
            for run in (run_a, run_s):
                folder = self.host_root(p) / "builds" / run
                self.assertTrue(folder.is_dir(), msg=f"no run folder <common>/{HOST}/builds/{run}/")
                self.assertEqual(mode(folder), 0o700, msg=f"run folder mode of {run}")
                self.assertTrue((folder / "run.json").is_file(), msg=f"no run.json in the run folder of {run}")
            self.assertFalse(os.path.lexists(self.old_root(p)), msg="<common>/dev-loop/builds/ exists")
        with self.subTest(oracle=2):
            self.assertTrue(self.host_root(p).is_dir(), msg=f"no <common>/{HOST}/")
            self.assertEqual(mode(self.host_root(p)), 0o700, msg=f"<common>/{HOST}/ mode")
        with self.subTest(flow="status lists both"):
            self.assertEqual(sorted(self.listed(p)), sorted([run_a, run_s]), msg="build status runs")

        slice_call = p.wait_calls(a, 1)[0]
        spec_call = p.wait_calls("blue-widget", 1)[0]
        with self.subTest(oracle=8):
            self.assertEqual(spec_call["name"], "codex", msg="spec run did not start the codex fake")
            rules = path_rules(spec_call["argv"])
            for name in ("objects", "refs", "logs", "dev-loop", "packed-refs", "packed-refs.lock"):
                self.assertEqual([v for g, v in rules.items() if same_path(g, p.common / name)], ["write"],
                                 msg=f"no one write path rule for {name}")
            self.assertEqual([v for g, v in rules.items() if same_path(g, p.wt_git_dir(run_s))], ["write"],
                             msg="no one write path rule for <common>/worktrees/<name>")
            self.assertFalse([g for g in rules if HOST in g or HOST in os.path.realpath(g)],
                             msg=f"a path rule names {HOST}")
            self.assertFalse([g for g in rules if same_path(g, p.common)], msg="rule for the common git dir")
        with self.subTest(oracle=9):
            for call in (slice_call, spec_call):
                self.assertEqual(call["env"].get("DEVLOOP_BUILD_CHILD"), "1",
                                 msg=f"{call['name']} child: DEVLOOP_BUILD_CHILD not 1")

        for run in (run_a, run_s):
            p.wait_result(run, "stopped")
        self.settle(p, run_a, run_s)
        with self.subTest(oracle=1, case="after the runs end"):
            self.assertFalse(os.path.lexists(self.old_root(p)), msg="<common>/dev-loop/builds/ exists")


class DashNudgeTest(GuardCase):

    def test_flow3_dash_led_nudge_message_refused(self) -> None:
        """F3: a running child, a `nudge.json` whose message starts with `-`, SIGINT to the child as `nudge` sends
        it: no launch with that text, the run ends `failed`. O6."""
        p = self.guard_project()
        a = p.plan([("Alpha", "src/alpha.py", [], "S")])["Alpha"]
        p.scenario(a, {"tools": 1, "wait": "never"}, {"tools": 1, "message": "Resumed with the nudge."})
        code, out, _ = p.start(a)
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        run = str((out.get("runs") or [{}])[0].get("run"))
        first = p.wait_calls(a, 1)[0]
        deadline = time.time() + 30
        while time.time() < deadline and not p.status_of(run).get("session"):
            time.sleep(0.3)
        self.assertEqual(p.status_of(run).get("state"), "running", msg="run not running")
        self.assertTrue(p.status_of(run).get("session"), msg="no session known")
        folder = p.run_dir(run)
        self.assertTrue(folder.is_dir(), msg=f"no run folder <common>/{HOST}/builds/{run}/")

        put(folder / "nudge.json", json.dumps({"message": DASH_MESSAGE}) + "\n")
        (folder / "nudge.json").chmod(0o600)
        os.kill(first["pid"], signal.SIGINT)
        ended = self.wait_ended(p, run)
        with self.subTest(oracle=6, case="run end"):
            self.assertEqual((ended.get("state"), ended.get("result"), ended.get("report")),
                             ("ended", "failed", "refused: message starts with -"),
                             msg=f"run: {json.dumps(ended)[:600]}")
        with self.subTest(oracle=6, case="no launch"):
            launches = [c for c in p.calls() if any(DASH_MESSAGE in str(x) for x in c.get("argv") or [])]
            self.assertEqual(launches, [], msg="a fake launch got the dash-led message")
            self.assertEqual(len(p.calls(a)), 1, msg="the child was launched again")


class TempLinkTest(GuardCase):

    def test_flow6_temp_folder_link_keeps_the_host_file_mode(self) -> None:
        """F6: the child plants, in its `TMPDIR`, symlinks to a host file of mode `0400` (and a host folder of mode
        `0500`) and exits; after the run ends the host file mode is still `0400`. O11 (and D8)."""
        p = self.guard_project()
        secret, shelf = p.root / "host-secret.txt", p.root / "host-shelf"
        put(secret, "host only\n")
        put(shelf / "kept.txt", "kept\n")
        secret.chmod(0o400)
        shelf.chmod(0o500)
        a = p.plan([("Alpha", "src/alpha.py", [], "S")])["Alpha"]
        p.scenario(a, {"tools": 1, "link": [str(secret), str(shelf)], "message": "Linked.", "exit": 0})
        code, out, _ = p.start(a)
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        run = str((out.get("runs") or [{}])[0].get("run"))
        ended = p.wait_result(run, "stopped")
        self.assertEqual(ended.get("result"), "stopped", msg=f"run: {json.dumps(ended)[:600]}")
        self.assertTrue([r for r in jsonl(p.fakes / "links.jsonl") if r.get("target") == a],
                        msg="the fake planted no link")
        temp = p.child_temp(run)
        deadline = time.time() + 15
        while os.path.lexists(temp) and time.time() < deadline:
            time.sleep(0.2)
        self.settle(p, run)
        with self.subTest(oracle=11):
            self.assertEqual(mode(secret), 0o400, msg="host file mode changed through the link")
            self.assertEqual(secret.read_text(), "host only\n", msg="host file changed")
        with self.subTest(decision="D8", case="folder target"):
            self.assertEqual(mode(shelf), 0o500, msg="host folder mode changed through the link")
            self.assertEqual(sorted(os.listdir(shelf)), ["kept.txt"], msg="host folder changed")


class ExpectCommonTest(GuardCase):

    def test_flow8_host_runs_get_the_expected_common_dir(self) -> None:
        """F8: runs that end merged, pr-waiting and stopped; the supervisor's `cleanup`, `merge-check` and `pause`
        runs see `DEVLOOP_EXPECT_COMMON` equal to the common git dir. O13."""
        p = self.guard_project()
        ids = p.plan([("Alpha", "src/alpha.py", [], "S"), ("Beta", "src/beta.py", [], "S"),
                      ("Gamma", "src/gamma.py", [], "S")])
        a, b, g = ids["Alpha"], ids["Beta"], ids["Gamma"]
        p.scenario(a, {"tools": 1, "pr": "MERGED", "message": "Alpha merged."})
        p.scenario(b, {"tools": 1, "pr": "OPEN", "message": "Beta waits for review."})
        p.scenario(g, {"tools": 1, "message": "Gamma stopped.", "exit": 0})
        env, log = self.recorder(p)
        code, out, _ = p.start(a, b, g, env=env)
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        runs = {r.get("target"): str(r.get("run")) for r in out.get("runs") or []}
        self.assertEqual(sorted(runs), sorted([a, b, g]), msg=f"runs: {json.dumps(out)[:600]}")
        for target, result in ((a, "merged"), (b, "pr-waiting"), (g, "stopped")):
            ended = p.wait_result(runs[target], result)
            self.assertEqual(ended.get("result"), result, msg=f"run of {target}: {json.dumps(ended)[:600]}")
        self.settle(p, *runs.values())
        seen = host_runs(log)
        for command in ("merge-check", "pause", "cleanup"):
            with self.subTest(oracle=13, command=command):
                values = seen.get(command) or []
                self.assertTrue(values, msg=f"no {command} run of the supervisor recorded")
                bad = [v for v in values if not same_path(v, p.common)]
                self.assertEqual(bad, [], msg=f"{command}: DEVLOOP_EXPECT_COMMON not the common git dir: {bad[:3]}")


if __name__ == "__main__":
    unittest.main()
