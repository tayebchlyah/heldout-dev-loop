#!/usr/bin/env python3
"""Held-out acceptance tests of the build child temp folder key (spec: 20261221 Build Child Temp Key, issue #413):
flow F1.

One test per `## Acceptance flows` item; its docstring names the `## Acceptance oracle` lines (O<n>) it checks.
O1 to O4 replace Build Followups O1, O2, O5 and Build Driver O5: `test_build_followups.py`, `test_build_driver.py`.

Seam: `devloop.py build start` and `build status` with the Build Driver setup (`build_driver_support.py`), in two
scratch projects with their own git common dir, fakes and stub `gh`, and one caller `TMPDIR` for both starts.

Fixture choices the spec leaves open:
- Both projects plan the same Gardener slice and their stub `gh` both give issue 101, so the two runs share a run id.
- Each fake logs to `probes.jsonl` its `TMPDIR` and whether that folder exists when it starts, and, after its wait
  step, to `late.jsonl` whether that folder still exists and takes a new file.
- "The first run ends" is its status `ended` with the result; its folder check then waits up to 10 s.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import unittest

from build_driver_support import FAKE, BuildCase, Project, jsonl, put, repo_key, same_path

START_ANCHOR = 'if step.get("wait"):'
LATE_ANCHOR = 'if step.get("pr"):'
PROBE = r'''
tmp = os.environ.get("TMPDIR", "")
log("probes.jsonl", {"target": target, "n": n, "tmpdir": tmp, "exists": bool(tmp) and os.path.isdir(tmp)})
'''
LATE = r'''
tmp = os.environ.get("TMPDIR", "")
late = {"target": target, "n": n, "tmpdir": tmp, "exists": bool(tmp) and os.path.isdir(tmp), "wrote": False}
try:
    with open(os.path.join(tmp, "after-wait.txt"), "w") as handle:
        handle.write("still here\n")
    late["wrote"] = True
except OSError:
    pass
log("late.jsonl", late)
'''


class TwoClonesTest(BuildCase):

    def probed(self, name: str) -> Project:
        p = self.project_at(name)
        self.assertIn(START_ANCHOR, FAKE, msg="the Build Driver fake changed: no wait step")
        self.assertIn(LATE_ANCHOR, FAKE, msg="the Build Driver fake changed: no pr step")
        text = FAKE.replace(START_ANCHOR, PROBE + START_ANCHOR, 1).replace(LATE_ANCHOR, LATE + LATE_ANCHOR, 1)
        for fake in ("claude", "codex"):
            put(p.fakes / fake, f"#!{sys.executable}\n{text}")
            (p.fakes / fake).chmod(0o755)
        return p

    def project_at(self, name: str) -> Project:
        p = Project(self, self.root / name)
        self.addCleanup(p.kill_all)
        return p

    def records(self, p, log: str, target: str, timeout: float = 60) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            found = [r for r in jsonl(p.fakes / log) if r.get("target") == target]
            if found:
                return found[0]
            time.sleep(0.2)
        raise AssertionError(f"fake for {target}: no {log} record")

    def gone(self, folder, timeout: float = 10) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not os.path.lexists(folder):
                return True
            time.sleep(0.2)
        return not os.path.lexists(folder)

    def test_slow_flow1_two_clones_one_slice_id(self) -> None:
        """F1: two repositories with the same slice and issue number start `build start` at once with one caller
        `TMPDIR`; each child gets its own folder; the first run ends; the second child still has its folder and
        ends with its own result. O5, O1 and O2 for both runs."""
        shared = self.root / "caller-tmp"
        shared.mkdir()
        one, two = self.probed("one"), self.probed("two")
        sid_one = one.plan([("Alpha", "src/alpha.py", [], "S")])["Alpha"]
        sid_two = two.plan([("Alpha", "src/alpha.py", [], "S")])["Alpha"]
        self.assertEqual(sid_one, sid_two, msg="the two repositories do not share the slice id")
        one.scenario(sid_one, {"tools": 1, "wait": "go", "message": "One stopped.", "exit": 0})
        two.scenario(sid_two, {"tools": 1, "wait": "go", "message": "Two failed.", "exit": 3})

        results: dict[str, tuple] = {}

        def start(name, p, sid):
            results[name] = p.start(sid, env={**p.env, "TMPDIR": str(shared)})

        threads = [threading.Thread(target=start, args=("one", one, sid_one)),
                   threading.Thread(target=start, args=("two", two, sid_two))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        runs = {}
        for name in ("one", "two"):
            code, out, _ = results.get(name, (None, {}, 0))
            self.assertEqual(code, 0, msg=f"build start in {name}: exit {code}: {json.dumps(out)[:600]}")
            runs[name] = str((out.get("runs") or [{}])[0].get("run"))
        self.assertEqual(runs["one"], runs["two"], msg=f"the two runs do not share a run id: {runs}")
        run = runs["one"]
        key_one, key_two = repo_key(one.common), repo_key(two.common)
        self.assertNotEqual(key_one, key_two, msg="the two common dirs give one key")
        folder_one, folder_two = one.child_temp(run, shared), two.child_temp(run, shared)

        call_one, call_two = one.wait_calls(sid_one, 1)[0], two.wait_calls(sid_two, 1)[0]
        probe_one, probe_two = self.records(one, "probes.jsonl", sid_one), self.records(two, "probes.jsonl", sid_two)
        with self.subTest(oracle=5, case="two TMPDIR values"):
            tmp_one, tmp_two = call_one["env"].get("TMPDIR"), call_two["env"].get("TMPDIR")
            self.assertTrue(same_path(tmp_one, folder_one), msg="first child TMPDIR not <TMPDIR>/devloop-build-"
                                                                  "<key of its repository>-<run>")
            self.assertTrue(same_path(tmp_two, folder_two), msg="second child TMPDIR not <TMPDIR>/devloop-build-"
                                                                  "<key of its repository>-<run>")
            self.assertNotEqual(os.path.realpath(str(tmp_one)), os.path.realpath(str(tmp_two)),
                                msg="the two children share a TMPDIR")
        with self.subTest(oracle=1, case="folders while both children run"):
            self.assertTrue(probe_one.get("exists") and probe_two.get("exists"), msg="a child's TMPDIR is missing")
            self.assertTrue(folder_one.is_dir() and folder_two.is_dir(), msg="a temp folder is missing")

        one.release("go")
        ended_one = one.wait_result(run, "stopped")
        self.assertEqual(ended_one.get("result"), "stopped", msg=f"first run: {json.dumps(ended_one)[:600]}")
        with self.subTest(oracle=2, run="one"):
            self.assertTrue(self.gone(folder_one), msg="the first run's folder kept after its child ended")
        with self.subTest(oracle=5, case="the other folder after the first run ends"):
            self.assertTrue(self.alive(call_two["pid"]), msg="the second child is not running")
            self.assertEqual(two.status_of(run).get("state"), "running", msg="the second run is not running")
            self.assertTrue(folder_two.is_dir(), msg="the second run's folder was removed when the first ended")

        two.release("go")
        late = self.records(two, "late.jsonl", sid_two)
        ended_two = two.wait_result(run, "failed")
        with self.subTest(flow="the second child keeps its folder and ends with its own result"):
            self.assertTrue(late.get("exists") and late.get("wrote"), msg="the second child lost its TMPDIR")
            self.assertEqual((ended_two.get("result"), ended_two.get("report")), ("failed", "Two failed."),
                             msg=f"second run: {json.dumps(ended_two)[:600]}")
        with self.subTest(oracle=2, run="two"):
            self.assertTrue(self.gone(folder_two), msg="the second run's folder kept after its child ended")


if __name__ == "__main__":
    unittest.main()
