#!/usr/bin/env python3
"""Held-out acceptance test of the life of the gate route (spec: 20261226 Codex Child Gate, issue #490): flow 4.

The docstring names the `## Acceptance oracle` lines (O<n>) it checks. Fixtures and the choices the spec leaves
open: `codex_child_gate_support.py`.
"""

from __future__ import annotations

import json
import threading
import time
import unittest

from codex_child_gate_support import ChildGateCase, alive


class RouteLifeTest(ChildGateCase):

    def wait_exit(self, pid: int) -> float:
        deadline = time.time() + 30
        while alive(pid):
            self.assertLess(time.time(), deadline, msg="the child did not end")
            time.sleep(0.1)
        return time.time()

    def assert_new_token(self, p, tokens: dict, case: str) -> None:
        self.assertTrue(tokens["old"]["error"], msg=f"{case}: old token: {json.dumps(tokens['old'])[:400]}")
        self.assertEqual(self.probes(p, "old"), [], msg=f"{case}: the old token got a run")
        self.assertEqual(tokens["new"]["exit"], 0, msg=f"{case}: new token: {json.dumps(tokens['new'])[:400]}")

    def test_slow_flow4_route_lives_and_ends_with_its_child(self) -> None:
        """Flow 4: two requests run one after the other, a gate ends with its child and with `build stop`, `resume`
        and `nudge` give a new token, the run folder holds none. O11, O12, O13, O14."""
        p = self.gate_project()
        env = self.open_env(p)
        p.scenario("garnet-widget", {"do": "two_then_leave"}, {"do": "old_token_then_wait"},
                   {"do": "old_token_then_gate"})
        run = self.start_runs(p, "garnet-widget:codex", env=env)["garnet-widget"]
        first = p.wait_calls("garnet-widget", 1)[0]
        routes = [self.open_route(first)]

        held = self.wait_note(p, "held")
        with self.subTest(oracle=12, case="the child ends"):
            self.assert_gone("child end", held["gate"], routes[0]["port"], self.wait_exit(first["pid"]))
        with self.subTest(oracle=11):
            replies = self.notes(p, "pair")[0]["replies"]
            self.assertEqual({label: reply["exit"] for label, reply in replies.items()}, {"left": 0, "right": 0},
                             msg=f"replies: {json.dumps(replies)[:600]}")
            spans = sorted((self.probes(p, label)[0]["time"], self.probes(p, label, "end")[0]["time"])
                           for label in ("left", "right"))
            self.assertGreaterEqual(spans[1][0], spans[0][1], msg="the two commands overlap")

        self.assertEqual(p.wait_result(run, "stopped").get("result"), "stopped", msg="first child")
        self.ok(p.build("resume", run, env=env), "resume")
        second = p.wait_calls("garnet-widget", 2)[1]
        routes.append(self.open_route(second))
        resumed = self.wait_note(p, "tokens", 1)

        self.ok(p.build("nudge", run, "look at the gate again", env=env), "nudge")
        routes.append(self.open_route(p.wait_calls("garnet-widget", 3)[2]))
        nudged = self.wait_note(p, "tokens", 2)
        with self.subTest(oracle=13):
            self.assertEqual(len({route["token"] for route in routes}), 3, msg="a token is used again")
            self.assert_new_token(p, resumed, "resume")
            self.assert_new_token(p, nudged, "nudge")

        held = self.wait_note(p, "held", 2)
        stopped: list[tuple[int, dict]] = []
        stop = threading.Thread(target=lambda: stopped.append(p.build("stop", run, env=env)))
        since = time.time()
        stop.start()
        try:
            with self.subTest(oracle=12, case="build stop"):
                self.assert_gone("build stop", held["gate"], routes[2]["port"], since)
        finally:
            stop.join()
        self.ok(stopped[0], "build stop")

        with self.subTest(oracle=14):
            files = [path for path in p.run_dir(run).rglob("*") if path.is_file()]
            self.assertIn("events.jsonl", [path.name for path in files], msg="no event log")
            tokens = [route["token"].encode() for route in routes]
            leaks = [path.name for path in files if any(token in path.read_bytes() for token in tokens)]
            self.assertEqual(leaks, [], msg="files of the run folder that hold a token")


if __name__ == "__main__":
    unittest.main()
