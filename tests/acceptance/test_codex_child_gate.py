#!/usr/bin/env python3
"""Held-out acceptance tests of the gate route of a Codex build child (spec: 20261226 Codex Child Gate, issue #490).

One test per `## Acceptance flows` item (flows 1, 2, 3 and 5; flow 4: `test_codex_child_gate_life.py`); each
docstring names the `## Acceptance oracle` lines (O<n>) it checks. Fixtures and the choices the spec leaves open:
`codex_child_gate_support.py`.
"""

from __future__ import annotations

import json
import sys
import unittest

from build_driver_support import ACCEPTANCE_COMMAND
from codex_child_gate_support import LAUNCHER, ROUTE, STARTUP_FAILURE, ChildGateCase, junit, put, route_of


class GreenGateTest(ChildGateCase):

    def test_flow1_codex_child_gets_a_green_gate(self) -> None:
        """Flow 1: a Codex child has a route and its gate runs in the launcher; a Claude child has no route.
        O1, O2, O3, O7."""
        p = self.gate_project()
        p.scenario("amber-widget", {"do": "green"})
        runs = self.start_runs(p, "amber-widget:codex", "birch-widget:claude", env=self.open_env(p))
        codex, claude = p.wait_calls("amber-widget", 1)[0], p.wait_calls("birch-widget", 1)[0]
        worktree = self.worktree(p, runs["amber-widget"])
        route = self.open_route(codex)
        with self.subTest(oracle=1):
            self.assertIs(type(route.get("port")), int, msg="port is not an integer")
            self.assertRegex(str(route.get("token")), r"\A[0-9a-f]{64}\Z", msg="token is not 64 hex characters")
            self.assertEqual(route.get("worktree"), worktree, msg="worktree")
            self.assertEqual((claude["name"], ROUTE in claude["env"]), ("claude", False), msg="claude child")

        green = self.wait_note(p, "green")
        with self.subTest(oracle=2):
            self.assertEqual((green["out"].get("exit"), green["out"].get("route")), (0, "supervisor"),
                             msg=f"gate JSON: {json.dumps(green['out'])[:600]}")
            for stream in ("stdout", "stderr"):
                self.assertIn(f"pelican gate {stream}", green["log"] or "", msg=f"{stream} not in the log")
        launches, gates = self.launches(p), self.probes(p, "gate")
        self.assertEqual((len(launches), len(gates)), (1, 1), msg="launcher starts, gate starts")
        with self.subTest(oracle=3):
            argv = launches[0]["argv"]
            self.assertEqual(argv[:3], [str(p.project.resolve()), worktree, "--"], msg="launcher argv")
            self.assertIn("scripts/gate.sh", " ".join(argv[3:]), msg="command")
            self.assertEqual(launches[0]["path"], str(p.project.resolve() / LAUNCHER), msg="launcher path")
            self.assertEqual((launches[0]["isolated"], launches[0]["stdin_null"]), (1, True), msg="-I, /dev/null")
            for name in ("TMPDIR", "CODEX_HOME", "ACME_TOKEN"):
                self.assertEqual(launches[0]["env"].get(name), codex["env"].get(name), msg=f"{name} of the child")
        with self.subTest(oracle=7):
            self.assertNotIn(ROUTE, gates[0]["env"], msg="the gate sees the route")


class RedGateAndAcceptanceTest(ChildGateCase):

    def test_flow2_red_gate_scope_and_acceptance(self) -> None:
        """Flow 2: exit code, JUnit failures and `GATE_SCOPE` cross the route; `acceptance` uses it too. O4, O5, O6."""
        p = self.gate_project()
        p.scenario("cedar-widget", {"do": "red_and_acceptance"})
        self.start_runs(p, "cedar-widget:codex", env=self.open_env(p))
        self.open_route(p.wait_calls("cedar-widget", 1)[0])
        acceptance = self.wait_note(p, "acceptance")
        red, changed, full = (self.notes(p, name)[0] for name in ("red", "changed", "full"))
        with self.subTest(oracle=4):
            self.assertEqual((red["out"].get("exit"), red["out"].get("route")), (3, "supervisor"),
                             msg=f"gate JSON: {json.dumps(red['out'])[:600]}")
            failures = red["out"].get("failures") or []
            self.assertEqual(len(failures), 1, msg=f"failures: {failures}")
            self.assertIn("pelican.widgets::test_red", failures[0], msg="failed case not named")
        with self.subTest(oracle=5):
            self.assertEqual([n["out"].get("route") for n in (changed, full)], ["supervisor"] * 2, msg="route")
            self.assertFalse(full["scope_in_child"], msg="GATE_SCOPE in the environment of the child")
            self.assertEqual([g["env"].get("GATE_SCOPE") for g in self.probes(p, "gate")], [None, "changed", None],
                             msg="GATE_SCOPE of the three gates")
        with self.subTest(oracle=6):
            self.assertEqual({key: acceptance["out"].get(key) for key in ("exit", "route", "cases")},
                             {"exit": 0, "route": "supervisor", "cases": 2},
                             msg=f"acceptance JSON: {json.dumps(acceptance['out'])[:600]}")
            launched = self.launches(p)[acceptance["before"]:]
            self.assertEqual(len(launched), 1, msg="launcher starts of acceptance")
            self.assertIn(ACCEPTANCE_COMMAND, " ".join(launched[0]["argv"]), msg="command")
            self.assertEqual(len(self.probes(p, "acceptance")), 1, msg="acceptance command starts")


class RefusalsTest(ChildGateCase):

    def test_flow3_refusals_and_failures(self) -> None:
        """Flow 3: bad requests start nothing, a launcher that cannot start and a closed port give 125.
        O8, O9, O10."""
        p = self.gate_project()
        p.scenario("delta-widget", {"do": "refusals"})
        self.start_runs(p, "delta-widget:codex", env=self.open_env(p))
        self.open_route(p.wait_calls("delta-widget", 1)[0])
        closed = self.wait_note(p, "closed")
        refused = self.notes(p, "refused")
        self.assertEqual(len(refused), 5, msg="refused requests")
        for note in refused:
            with self.subTest(oracle=8, case=note["case"]):
                self.assertTrue(isinstance(note["reply"]["error"], str) and note["reply"]["error"],
                                msg=f"no error reply: {json.dumps(note['reply'])[:400]}")
                self.assertEqual(note["launches"], 0, msg="the launcher started")
        with self.subTest(oracle=8, case="correct request after them"):
            correct = self.notes(p, "correct")[0]
            self.assertEqual((correct["reply"]["exit"], correct["launches"]), (0, 1),
                             msg=f"reply: {json.dumps(correct['reply'])[:400]}")
            for stream in ("stdout", "stderr"):
                self.assertIn(f"pelican correct {stream}", correct["reply"]["output"], msg=stream)
            self.assertEqual(self.probes(p, "refused"), [], msg="a refused command ran")
        with self.subTest(oracle=9):
            startup = self.notes(p, "startup")[0]
            self.assertEqual(startup["out"].get("exit"), 125, msg=f"JSON: {json.dumps(startup['out'])[:600]}")
            self.assertIn(STARTUP_FAILURE, startup["log"] or "", msg="log")
        with self.subTest(oracle=10):
            self.assertEqual((closed["code"], closed["out"].get("exit")), (1, 125),
                             msg=f"JSON: {json.dumps(closed['out'])[:600]}")
            self.assertIn("gate route failed", closed["log"] or "", msg="log")
            self.assertEqual((closed["launches"], self.probes(p, "gate")), (0, []), msg="scripts/gate.sh ran")


class NoRouteTest(ChildGateCase):

    def test_flow5_no_route_runs_the_command_directly(self) -> None:
        """Flow 5: `gate` and `acceptance` with no route, the gate of another repository in a child, and a Codex
        child on Linux. O15 (Linux only), O16, O17."""
        p = self.gate_project()
        put(p.fakes / "mode.json", json.dumps({"exit": 0, "junit": junit(red=False)}))
        for command, label in ((("gate", "--summary"), "gate"), (("acceptance",), "acceptance")):
            with self.subTest(oracle=16, command=label):
                _, out = p.devloop(*command)
                self.assertEqual((out.get("exit"), out.get("route")), (0, "direct"),
                                 msg=f"JSON: {json.dumps(out)[:600]}")
                self.assertEqual(len(self.probes(p, label)), 1, msg="command starts")

        self.other_repo(p)
        p.scenario("sample-widget", {"do": "elsewhere"})
        self.start_runs(p, "sample-widget:codex", env=self.open_env(p))
        call = p.wait_calls("sample-widget", 1)[0]
        elsewhere = self.wait_note(p, "elsewhere")
        with self.subTest(oracle=17):
            self.open_route(call)
            self.assertEqual((elsewhere["out"].get("exit"), elsewhere["out"].get("route")), (0, "direct"),
                             msg=f"JSON: {json.dumps(elsewhere['out'])[:600]}")
            self.assertEqual(len(self.probes(p, "other")), 1, msg="the gate of the other repository did not run")
        self.assertEqual(self.launches(p), [], msg="the launcher started")

        if sys.platform == "linux":
            with self.subTest(oracle=15):
                self.start_runs(p, "fir-widget:codex", env=p.env)
                self.assertIsNone(route_of(p.wait_calls("fir-widget", 1)[0]), msg="a route on Linux")


if __name__ == "__main__":
    unittest.main()
