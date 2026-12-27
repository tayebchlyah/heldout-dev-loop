"""`gate --summary` re-time of red ids with `commands.gate_retime`."""

from __future__ import annotations

import json
from pathlib import Path

from ratchet_fixtures import BASE, RatchetRepo
from route_fixtures import StubRoute
from test_devloop import git, put

import retime

RETIME = """echo "$DEVLOOP_TEST_IDS" >> "$RETIME_LOG"
[ -e "$RETIME_LOG.lock" ] && echo overlap >> "$RETIME_LOG"
touch "$RETIME_LOG.lock"
t=$(sed -n "s/^$DEVLOOP_TEST_IDS=//p" "$RETIME_TIMES" 2>/dev/null)
[ -n "$t" ] && printf "<testsuite><testcase name='%s' time='%s'/></testsuite>" "$DEVLOOP_TEST_IDS" "$t" \
  > "$DEVLOOP_REPORT_DIR/r.xml"
rm -f "$RETIME_LOG.lock"
exit "${RETIME_EXIT:-0}"
"""
MAIN = "refs/remotes/origin/main"


def red(id: str, seconds: float) -> dict:
    return {"id": id, "seconds": seconds, "baseline": None, "rule": "unmarked", "limit": 2}


class RetimeTests(RatchetRepo):
    def setUp(self) -> None:
        super().setUp()
        put(self.root / "retime.sh", RETIME)
        self.calls = self.root / "calls.txt"
        self.times = self.root / "times.txt"
        self.env.update({"RETIME_SCRIPT": str(self.root / "retime.sh"), "RETIME_LOG": str(self.calls),
                         "RETIME_TIMES": str(self.times)})

    def mapped(self, on_main: bool = True) -> None:
        if on_main:
            self.main_config({"commands": {"gate": "sh run.sh", "acceptance": "sh run.sh",
                                           "gate_retime": 'sh "$RETIME_SCRIPT"'}})
        self.seed("gate", BASE, "main")
        self.branch()

    def run_retime(self, run: dict, times: str = "", **env: str) -> tuple[dict, list[str]]:
        self.calls.write_text("")
        self.times.write_text(times)
        self.reports(run)
        log = self.root / "gate.log"
        payload, _ = retime.gate_ratchet(self.repo, self.junit, MAIN, log, {**self.env, **env})
        return payload, self.calls.read_text().split()

    def test_retime_rows(self) -> None:
        self.mapped()
        many = {f"n{i:02}": 3.0 for i in range(11)}
        rows = [
            ("lower kept", {"n_new": 3.0}, "n_new=1.5\n", {}, [], "done",
             [{"id": "n_new", "loaded": 3.0, "seconds": 1.5}], ["n_new"]),
            ("still red", {"n_new": 3.0}, "n_new=2.5\n", {}, [red("n_new", 2.5)], "done",
             [{"id": "n_new", "loaded": 3.0, "seconds": 2.5}], ["n_new"]),
            ("exit 1", {"n_new": 3.0}, "n_new=1.5\n", {"RETIME_EXIT": "1"}, [red("n_new", 3.0)], "done",
             [{"id": "n_new", "loaded": 3.0, "seconds": None}], ["n_new"]),
            ("no case", {"n_new": 3.0}, "", {}, [red("n_new", 3.0)], "done",
             [{"id": "n_new", "loaded": 3.0, "seconds": None}], ["n_new"]),
            ("two ids", {"n_a": 3.0, "n_b": 3.0}, "n_a=3.0\nn_b=3.0\n", {}, [red("n_a", 3.0), red("n_b", 3.0)],
             "done", [{"id": "n_a", "loaded": 3.0, "seconds": 3.0}, {"id": "n_b", "loaded": 3.0, "seconds": 3.0}],
             ["n_a", "n_b"]),
            ("over cap", many, "", {}, [red(i, 3.0) for i in sorted(many)], "over-cap", [], []),
            ("none", {}, "", {}, [], "none", [], []),
        ]
        for name, extra, times, env, reds, state, items, calls in rows:
            with self.subTest(name):
                payload, seen = self.run_retime({**BASE, **extra}, times, **env)
                self.assertEqual((payload["red"], payload["retime"], seen),
                                 (reds, {"state": state, "items": items}, calls))
                self.assertEqual((payload["ok"], payload["reason"]), (not reds, "red" if reds else None))

    def test_retime_key_only_on_the_branch_is_unmapped(self) -> None:
        self.mapped(on_main=False)
        config = json.loads((self.repo / "dev-loop.json").read_text())
        config["commands"]["gate_retime"] = 'sh "$RETIME_SCRIPT"'
        put(self.repo / "dev-loop.json", json.dumps(config))
        git(self.repo, "commit", "-q", "-am", "branch key")
        payload, seen = self.run_retime({**BASE, "n_new": 3.0}, "n_new=1.5\n")
        self.assertEqual((payload["retime"]["state"], seen, payload["red"]), ("unmapped", [], [red("n_new", 3.0)]))

    def test_retime_uses_the_route(self) -> None:
        self.mapped()
        stub = StubRoute(self, self.repo, self.env)
        payload, _ = self.run_retime({**BASE, "n_new": 3.0}, "n_new=1.5\n", DEVLOOP_GATE_ROUTE=stub.value)
        self.assertEqual(payload["red"], [])
        self.assertEqual(stub.requests[0]["env"]["DEVLOOP_TEST_IDS"], "n_new")

    def test_a_failed_route_in_a_retime_fails_the_gate_with_125(self) -> None:
        self.mapped()
        stub = StubRoute(self, self.repo, {**self.env, "RATCHET_EXIT": "0"})
        run = stub.answer
        stub.answer = lambda request: ([b'{"error": "wrong token"}\n'] if "DEVLOOP_TEST_IDS" in request["env"]
                                       else run(request))
        code, out = self.gate({**BASE, "n_a": 3.0, "n_b": 3.0}, env={"DEVLOOP_GATE_ROUTE": stub.value})
        self.assertEqual((code, out["exit"], out["ratchet"]["retime"], len(stub.requests)),
                         (1, 125, {"state": "route-failed", "items": []}, 2))
        self.assertIn("gate route failed: wrong token", Path(out["log"]).read_text())

    def test_retime_through_the_gate(self) -> None:
        self.mapped()
        self.times.write_text("n_new=1.5\n")
        code, out = self.gate({**BASE, "n_new": 3.0})
        self.assertEqual((code, out["ratchet"]["retime"]["state"], out["ratchet"]["red"]), (0, "done", []))
        record = json.loads(Path(out["ratchet"]["record"]).read_text())
        self.assertEqual(record["times"]["n_new"], 1.5)
        reports = Path(out["log"]).parent / f"{Path(out['log']).stem}-reports"
        self.assertEqual(sorted(p.name for p in reports.glob("*.xml")), ["r0.xml"])
