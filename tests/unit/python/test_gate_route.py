"""The gate route client `gate_route.py`: request, reports, `exit` 125, `direct`."""

from __future__ import annotations

import json
import socket
import tempfile
from pathlib import Path
from unittest import mock

from route_fixtures import StubRoute
from test_devloop import Sandbox, put, run_cli

import gate_route

GATE = ("#!/bin/sh\necho scope=$GATE_SCOPE\n"
        "printf '<testsuite><testcase classname=\"m.T\" name=\"bad\"><failure/></testcase></testsuite>' "
        '>"$DEVLOOP_REPORT_DIR/a.xml"\ntouch "$MARK"\nexit 3\n')


def closed_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as server:
        return server.getsockname()[1]


class GateRouteTests(Sandbox):
    def setUp(self) -> None:
        super().setUp()
        self.mark = self.root / "mark"
        self.env = {k: v for k, v in self.env.items() if k not in ("GATE_SCOPE", gate_route.KEY)}
        self.env["MARK"] = str(self.mark)

    def add_gate(self) -> None:
        put(self.repo / "scripts" / "gate.sh", GATE)
        (self.repo / "scripts" / "gate.sh").chmod(0o755)

    def test_the_route_runs_the_gate_and_brings_its_reports_home(self) -> None:
        self.add_gate()
        stub = StubRoute(self, self.repo, self.env)
        code, out = run_cli("gate", "--summary", "--changed", cwd=self.repo, env={**self.env, gate_route.KEY: stub.value})
        self.assertEqual((code, out["exit"], out["route"], out["scope"], out["failures"]),
                         (1, 3, "supervisor", "changed", ["FAILED m.T::bad"]))
        log = Path(out["log"])
        self.assertEqual(log.read_text(), "scope=changed\n")
        sent = stub.requests[0]
        self.assertEqual(sent["command"], [str(self.repo / "scripts" / "gate.sh")])
        self.assertEqual(set(sent["env"]), {"GATE_SCOPE", "DEVLOOP_REPORT_DIR"})
        self.assertFalse(Path(sent["env"]["DEVLOOP_REPORT_DIR"]).exists())
        self.assertTrue((log.parent / f"{log.stem}-reports" / "a.xml").is_file())

    def test_a_failed_route_gives_125_and_never_runs_the_command(self) -> None:
        closed = json.dumps({"port": closed_port(), "token": "t" * 64, "worktree": str(self.repo)})
        rows = [
            ("closed port", closed, None, ""),
            ("error reply", None, [b'{"error": "wrong token"}\n'], "\ngate route failed: wrong token"),
            ("cut reply", None, [b'{"out": "aGk="}\n'], "hi"),
            ("no json", None, [b"no json\n"], ""),
            ("bad value", "not json", None, ""),
        ]
        for name, value, replies, start in rows:
            with self.subTest(name):
                value = value or StubRoute(self, self.repo, self.env, replies).value
                log = self.root / "route.log"
                got = gate_route.run(["touch", str(self.mark)], log, self.repo,
                                     {**self.env, gate_route.KEY: value, "DEVLOOP_REPORT_DIR": str(self.root)})
                self.assertEqual((got["exit"], got["route"]), (125, "supervisor"))
                self.assertIn("gate route failed: ", log.read_text())
                self.assertTrue(log.read_text().startswith(start))
                self.assertFalse(self.mark.exists())

    def test_a_failed_route_lists_no_missing_report_and_no_hint(self) -> None:
        self.add_gate()
        run_cli("gate", "--summary", cwd=self.repo, env=self.env)
        closed = json.dumps({"port": closed_port(), "token": "t" * 64, "worktree": str(self.repo)})
        _, out = run_cli("gate", "--summary", cwd=self.repo, env={**self.env, gate_route.KEY: closed})
        self.assertEqual((out["exit"], out["failures"], "hint" in out), (125, [], False))

    def test_only_a_refused_connection_names_the_sandbox_setting(self) -> None:
        value = json.dumps({"port": 1, "token": "t", "worktree": str(self.repo)})
        log = self.root / "route.log"
        for target, named in ((socket, True), (tempfile, False)):
            name = "create_connection" if named else "mkdtemp"
            refused = PermissionError(1, "Operation not permitted")
            with self.subTest(name), mock.patch.object(target, name, side_effect=refused):
                got = gate_route.run(["true"], log, self.repo,
                                     {**self.env, gate_route.KEY: value, "DEVLOOP_REPORT_DIR": str(self.root)})
                self.assertEqual(got["exit"], 125)
                self.assertIn("Operation not permitted", log.read_text())
                self.assertEqual("allow_local_binding" in log.read_text(), named)

    def test_applies(self) -> None:
        link = self.root / "link"
        link.symlink_to(self.repo)

        def value(worktree: Path) -> str:
            return json.dumps({"port": 1, "token": "t", "worktree": str(worktree)})

        rows = [(None, False), ("", False), (value(self.repo), True), (value(link), True), (value(self.root), False),
                ("not json", True)]
        for text, want in rows:
            with self.subTest(text):
                self.assertIs(gate_route.applies(self.repo, {} if text is None else {gate_route.KEY: text}), want)

    def test_report_base(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            for temp, want in ((folder, Path(folder).resolve()), ("/opt/none", Path("/tmp").resolve())):
                with self.subTest(temp), mock.patch.object(tempfile, "gettempdir", return_value=temp):
                    self.assertEqual(gate_route.report_base(), want)

    def test_without_the_variable_the_gate_is_direct(self) -> None:
        self.add_gate()
        _, out = run_cli("gate", "--summary", cwd=self.repo, env=self.env)
        self.assertEqual((out["exit"], out["route"]), (3, "direct"))
        self.assertTrue(self.mark.exists())
