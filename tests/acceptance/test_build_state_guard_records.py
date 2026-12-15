#!/usr/bin/env python3
"""Held-out acceptance tests of the build state guard (spec: 20261215 Build State Guard, issue #437): flows F2
and F4.

One test per `## Acceptance flows` item; each docstring names the `## Acceptance oracle` lines (O<n>) it checks.
F1, F3, F6, F8: `test_build_state_guard.py`; F5, F7: `test_build_state_guard_hosts.py`.
Fixtures and the choices the spec leaves open: `build_state_guard_support.py`. F2 changes one field of a record the
CLI wrote, so each bad record differs from a record the CLI lists in that field only, and the record listed again
once restored is the control.
"""

from __future__ import annotations

import json
import time
import unittest
from pathlib import Path

from build_driver_support import put
from build_state_guard_support import GuardCase


class PlantedRecordsTest(GuardCase):

    def test_slow_flow2_planted_records_are_absent(self) -> None:
        """F2: an old-root queued `run.json`, then bad fields under the new root (queued plants and an ended run
        changed in place); `build status --all`, `build resume` and the queue promotes; a child whose first event
        reports a bad session. O3, O4, O5."""
        p = self.guard_project()
        ids = p.plan([("Alpha", "src/alpha.py", [], "S"), ("Beta", "src/beta.py", [], "S"),
                      ("Gamma", "src/gamma.py", [], "S")])
        a, b, g = ids["Alpha"], ids["Beta"], ids["Gamma"]
        p.scenario(a, {"tools": 1, "wait": "alpha", "message": "Alpha paused.", "exit": 0})
        p.scenario(b, {"tools": 1, "message": "Beta stopped.", "exit": 0})
        p.scenario(g, {"tools": 1, "session": "--x", "wait": "gamma", "message": "Gamma went on."})

        code, out, _ = p.start(a, b, "--jobs", "1")
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        runs = {r.get("target"): r for r in out.get("runs") or []}
        self.assertEqual(sorted(runs), sorted([a, b]), msg=f"runs: {json.dumps(out)[:600]}")
        self.assertEqual(runs[b].get("state"), "queued", msg="second run not queued")
        run_a, run_b = str(runs[a]["run"]), str(runs[b]["run"])
        p.wait_calls(a, 1)
        queued = self.record(p, run_b)

        old = {**queued, "run": "old-planted"}
        self.plant(self.old_root(p) / "old-planted", old)
        plants = {"bad-harness": {**queued, "run": "bad-harness", "harness": "bash"},
                  "bad-kind": {**queued, "run": "bad-kind", "kind": "other"},
                  "bad-name": {**queued, "run": "beta-copy"},
                  "bad-session": {**queued, "run": "bad-session", "session": "--dangerous"}}
        for name, data in plants.items():
            self.plant(self.host_root(p) / "builds" / name, data)
        names = ["old-planted", "beta-copy", *plants]

        listing = self.listed(p, "--all")
        with self.subTest(oracle=3, case="status"):
            self.assertNotIn("old-planted", listing, msg="old-root run listed")
            self.assertIn(run_b, listing, msg="the real queued run not listed")
        with self.subTest(oracle="4, 5", case="queued plants in status"):
            self.assertEqual([n for n in names if n in listing], [], msg="a planted bad record is listed")

        p.release("alpha")
        self.assertEqual(p.wait_result(run_a, "stopped").get("result"), "stopped", msg="first run")
        self.assertEqual(p.wait_target(b, ("ended",)).get("result"), "stopped", msg="promoted run")
        self.settle(p, run_a, run_b)
        with self.subTest(oracle=3, case="promote"):
            self.assertFalse(self.started(p, "old-planted"), msg="the old-root queued run started")
            self.assertEqual(json.loads((self.old_root(p) / "old-planted" / "run.json").read_text()), old,
                             msg="the old-root record changed")
        with self.subTest(oracle="4, 5", case="promote"):
            self.assertEqual([n for n in names if self.started(p, n)], [], msg="a planted bad run started")

        path = p.run_dir(run_a) / "run.json"
        original = path.read_text()
        base = json.loads(original)
        for key in ("run", "harness", "kind", "worktree", "session"):
            self.assertIn(key, base, msg=f"run.json has no {key}")
        self.assertIn(run_a, self.listed(p, "--all"), msg="the ended run is not listed before the changes")
        cases = (("4", "harness bash", {"harness": "bash"}), ("4", "run not the folder name", {"run": "other-run"}),
                 ("4", "kind other", {"kind": "other"}), ("4", "worktree the main checkout",
                                                          {"worktree": str(p.project)}),
                 ("5", "session --dangerous", {"session": "--dangerous"}), ("5", "session a b", {"session": "a b"}))
        starts = len(p.calls(a))
        for oracle, case, change in cases:
            put(path, json.dumps({**base, **change}, indent=2) + "\n")
            with self.subTest(oracle=oracle, case=case):
                self.assertEqual([r for r in self.listed(p, "--all") if r in (run_a, "other-run")], [],
                                 msg="listed by build status --all")
                self.assertEqual([r for r in self.listed(p) if r in (run_a, "other-run")], [],
                                 msg="listed by build status")
                self.refused(p.build("resume", run_a), "unknown-run", f"resume with {case}")
                time.sleep(1)
                self.assertEqual(len(p.calls(a)), starts, msg="a child started")
            put(path, original)
        with self.subTest(case="control: the record restored is listed"):
            self.assertIn(run_a, self.listed(p, "--all"), msg="restored record not listed")

        code, out, _ = p.start(g)
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        run_g = str((out.get("runs") or [{}])[0].get("run"))
        child = p.wait_calls(g, 1)[0]
        ended = self.wait_ended(p, run_g)
        with self.subTest(oracle=5, case="bad session from the child"):
            self.assertEqual((ended.get("state"), ended.get("result"), ended.get("report")),
                             ("ended", "failed", "refused: bad session"), msg=f"run: {json.dumps(ended)[:600]}")
            self.assertNotEqual(self.record(p, run_g).get("session"), "--x", msg="run.json saved session --x")
            self.assertTrue(self.wait_dead(child["pid"], 15), msg="the child was not stopped")
        self.settle(p, run_g)
        with self.subTest(oracle="3, 4, 5", case="promote after a later start"):
            self.assertEqual([n for n in names if self.started(p, n)], [], msg="a planted run started")


class WorktreeGitDirTest(GuardCase):

    def test_flow4_codex_worktree_git_dir_rewritten(self) -> None:
        """F4: two Codex runs stop; one worktree `.git` file then points to a git dir outside `<common>/worktrees`,
        the other to the first run's git dir; `build resume` of each: no `codex` launch, the run ends `failed`.
        O7."""
        p = self.guard_project()
        ids = p.plan([("Alpha", "src/alpha.py", [], "S"), ("Beta", "src/beta.py", [], "S")])
        a, b = ids["Alpha"], ids["Beta"]
        for target in (a, b):
            p.scenario(target, {"tools": 1, "message": "Stopped here.", "exit": 0},
                       {"tools": 1, "message": "Went on."})
        code, out, _ = p.start(f"{a}:codex", f"{b}:codex")
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        runs = {r.get("target"): str(r.get("run")) for r in out.get("runs") or []}
        self.assertEqual(sorted(runs), sorted([a, b]), msg=f"runs: {json.dumps(out)[:600]}")
        for target in (a, b):
            self.assertEqual(p.wait_result(runs[target], "stopped").get("result"), "stopped", msg=f"run {target}")
            self.assertEqual(p.calls(target)[0]["name"], "codex", msg="not the codex fake")
        self.settle(p, *runs.values())

        dotgit = {t: p.project / ".claude" / "worktrees" / runs[t] / ".git" for t in (a, b)}
        original = {t: dotgit[t].read_text() for t in (a, b)}
        self.addCleanup(lambda: [put(dotgit[t], original[t]) for t in (a, b)])
        first_git_dir = Path(original[a].split(":", 1)[1].strip())
        elsewhere = p.root / "elsewhere"
        p.git(p.root, "init", "-q", str(elsewhere))
        put(dotgit[a], f"gitdir: {elsewhere / '.git'}\n")
        put(dotgit[b], f"gitdir: {first_git_dir}\n")

        for target, case in ((a, "git dir outside <common>/worktrees"), (b, "git dir of another worktree")):
            run = runs[target]
            code, payload = p.build("resume", run)
            with self.subTest(oracle=7, case=case):
                self.assertEqual(code, 0, msg=f"resume: exit {code}: {json.dumps(payload)[:600]}")
                deadline, ended = time.time() + 60, {}
                while time.time() < deadline:
                    ended = p.status_of(run)
                    if ended.get("state") == "ended" and ended.get("report") != "Stopped here.":
                        break
                    time.sleep(0.5)
                self.assertEqual((ended.get("state"), ended.get("result")), ("ended", "failed"),
                                 msg=f"run: {json.dumps(ended)[:600]}")
                self.assertTrue(str(ended.get("report")).startswith("bad worktree git dir:"),
                                msg=f"report: {str(ended.get('report'))[:300]}")
                self.assertEqual(len(p.calls(target)), 1, msg="codex launched")
            self.settle(p, run)


if __name__ == "__main__":
    unittest.main()
