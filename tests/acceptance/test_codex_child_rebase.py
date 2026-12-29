#!/usr/bin/env python3
"""Held-out acceptance tests of the Codex child path rules (spec: 20261227 Codex Child Rebase, issue #497): flows F1
to F3.

One test per `## Acceptance flows` item; each docstring names the `## Acceptance oracle` lines (O<n>) it checks.
Seam 1 of the spec: `devloop.py build start`, `resume` and `nudge` with the Build Driver setup
(`build_driver_support.py`: scratch project, bare `origin`, stub `gh`, fake `claude` and `codex` first on `PATH`).
The superseded lines are in `test_build_driver.py` (Build Driver O4) and `test_build_state_guard.py` (Build State
Guard O8). Seam 2, the macOS canary, is not part of this suite.

Fixture choices the spec leaves open:
- F1 runs in a repository whose path has a space and an accent, so O1, O2 and O5 read one argv.
- F2 resumes, then nudges, one run: the resumed child waits for the nudge.
- F3 starts the Claude child in one call with a Codex child, which must have the path rules.
"""

from __future__ import annotations

import json
import time
import unittest

from build_driver_support import FILESYSTEM_OPTION, BuildCase, Project, path_rules, values_of

SLUG = "blue-widget"
COMMON_PATHS = ("objects", "refs", "logs", "dev-loop", "packed-refs", "packed-refs.lock")


def permission_values(argv: list[str]) -> list[str]:
    """Each argv value that starts with `permissions.`, also when it is joined to its option."""
    found = []
    for arg in argv:
        for option in ("--config=", "-c=", "-c"):
            if arg.startswith(option):
                arg = arg[len(option):]
                break
        if arg.startswith("permissions."):
            found.append(arg)
    return found


def expected_rules(p: Project, run: str) -> dict[str, str]:
    """The seven write rules of O1, by exact path."""
    return {str(path): "write" for path in [*(p.common / name for name in COMMON_PATHS), p.wt_git_dir(run)]}


class CodexChildRebaseTest(BuildCase):

    def start_codex(self, p: Project, *steps: dict) -> tuple[str, dict]:
        """`build start` of the spec target in Codex: the run id and the first fake start."""
        p.spec(SLUG, issue="77")
        p.scenario(SLUG, *steps)
        code, out, _ = p.start(f"{SLUG}:codex")
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        call = p.wait_calls(SLUG, 1)[0]
        self.assertEqual(call["name"], "codex", msg="not the codex fake")
        return str((out.get("runs") or [{}])[0].get("run")), call

    def test_flow1_codex_start(self) -> None:
        """F1: a Codex child starts in a repository whose path has a space and an accent. O1, O2, O5."""
        root = self.root / "d\u00e9p\u00f4t client"
        root.mkdir()
        p = Project(self, root)
        self.addCleanup(p.kill_all)
        run, call = self.start_codex(p, {"tools": 1, "message": "Widget stopped."})
        argv, rules = call["argv"], path_rules(call["argv"])
        with self.subTest(oracle="1 and 5"):
            given = [v for v in values_of(argv, "-c") if v.startswith(FILESYSTEM_OPTION)]
            self.assertEqual(len(given), 1, msg=f"{len(given)} -c values start with {FILESYSTEM_OPTION}")
            self.assertEqual(rules, expected_rules(p, run), msg=f"path rules: {json.dumps(rules)[:900]}")
        with self.subTest(oracle=2):
            self.assertEqual([x for x in argv if x.startswith(("--add-dir", "--sandbox")) or x == "-s"], [],
                             msg="--add-dir or --sandbox given")
            self.assertNotIn("--dangerously-bypass-hook-trust", argv, msg="hook trust bypass given")
            others = [v for v in permission_values(argv) if not v.startswith(FILESYSTEM_OPTION)]
            self.assertEqual(others, [], msg=f"other permissions values: {others}")
            closed = {str(p.common), str(p.common / "config"), str(p.common / "hooks")}
            self.assertEqual([g for g in rules if g in closed or "dev-loop-host" in g], [],
                             msg="a path rule for a closed path")
        p.wait_result(run, "stopped")

    def test_flow2_codex_resume_and_nudge(self) -> None:
        """F2: a stopped Codex run is resumed, then nudged; each new child keeps the path rules of the first start,
        with the Build Driver resume and nudge (same session, the message as prompt). O3, O4."""
        p = self.project()
        run, first = self.start_codex(p, {"tools": 1, "message": "Widget stopped."},
                                      {"tools": 1, "wait": "never"},
                                      {"tools": 1, "message": "Stack checked."})
        p.wait_result(run, "stopped")
        session = p.status_of(run).get("session")
        self.assertEqual(session, first["session"], msg="session of the first child not stored")

        self.ok(p.build("resume", run), "resume")
        second = p.wait_calls(SLUG, 2)[1]
        self.assert_same_rules(p, run, first, second, session, "3")

        deadline = time.time() + 30
        while time.time() < deadline and p.status_of(run).get("session") != second["session"]:
            time.sleep(0.3)
        self.assertEqual(p.status_of(run).get("session"), second["session"], msg="session of the resumed child")
        self.ok(p.build("nudge", run, "check the stack"), "nudge")
        third = p.wait_calls(SLUG, 3)[2]
        self.assert_same_rules(p, run, first, third, second["session"], "4")
        self.assertEqual(third["argv"][-1], "check the stack", msg="nudge message not the prompt")
        p.wait_result(run, "stopped")

    def assert_same_rules(self, p: Project, run: str, first: dict, call: dict, session: str, oracle: str) -> None:
        argv = call["argv"]
        self.assertEqual(call["name"], "codex", msg="not the codex fake")
        self.assertIn("resume", argv, msg="not a session resume")
        self.assertIn(session, argv[argv.index("resume"):], msg="not the stored session")
        with self.subTest(oracle=oracle):
            given = [v for v in values_of(argv, "-c") if v.startswith(FILESYSTEM_OPTION)]
            start = [v for v in values_of(first["argv"], "-c") if v.startswith(FILESYSTEM_OPTION)]
            self.assertEqual(len(given), 1, msg=f"{len(given)} -c values start with {FILESYSTEM_OPTION}")
            self.assertEqual(given, start, msg="not the option value of build start")
            self.assertEqual(path_rules(argv), expected_rules(p, run), msg="path rules")
            self.assertLess(argv.index(given[0]), argv.index("resume"), msg="option after the word resume")
            self.assertEqual([x for x in argv if x.startswith("--add-dir")], [], msg="--add-dir given")

    def test_flow3_claude_start(self) -> None:
        """F3: a Claude child starts next to a Codex child; only the Codex child has path rules. O6."""
        p = self.project()
        p.spec(SLUG, issue="77")
        p.spec("red-widget", issue="78")
        for slug in (SLUG, "red-widget"):
            p.scenario(slug, {"tools": 1, "message": "Widget stopped."})
        code, out, _ = p.start("red-widget:claude", f"{SLUG}:codex")
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        runs = {r.get("target"): str(r.get("run")) for r in out.get("runs") or []}
        claude, codex = p.wait_calls("red-widget", 1)[0], p.wait_calls(SLUG, 1)[0]
        self.assertEqual((claude["name"], codex["name"]), ("claude", "codex"), msg="harness of each child")
        with self.subTest(oracle=6):
            self.assertEqual(permission_values(claude["argv"]), [], msg="a Claude child got a permissions value")
        with self.subTest(oracle=1, case="the Codex child of the same call"):
            self.assertEqual(path_rules(codex["argv"]), expected_rules(p, runs[SLUG]), msg="path rules")
        for run in runs.values():
            p.wait_result(run, "stopped")


if __name__ == "__main__":
    unittest.main()
