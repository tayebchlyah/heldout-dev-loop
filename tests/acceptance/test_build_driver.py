#!/usr/bin/env python3
"""Held-out acceptance tests of the build driver (spec: 20261206 Build Driver, issue #413): flows F1 and F2.

One test per `## Acceptance flows` item; each docstring names the `## Acceptance oracle` lines (O<n>) it checks.
F3: `test_build_driver_stall.py`; F4 and F5: `test_build_driver_refusals.py`; F6: `test_build_driver_garden.py`.
Fixtures and the choices the spec leaves open: `build_driver_support.py`.
"""

from __future__ import annotations

import json
import stat
import time
import unittest

from build_driver_support import (CALLER_SESSION, SECRET, STRIP, BuildCase, pair, path_rules, same_path, slug_of,
                                  values_of)

CLAUDE_FLAGS = (("--permission-mode", "auto"), ("--permission-prompts", "none"), ("--output-format", "stream-json"),
                ("--model", "opus"), ("--effort", "medium"))


def mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


class ParallelSlicesTest(BuildCase):

    def test_flow1_parallel_slices(self) -> None:
        """F1: two slices start, one PR merges, one waits; `status` and `watch` show both.
        O1, O2, O3, O5, O11 (merged, pr-waiting, report), O13 (no note), O15, O21, O22, O26."""
        p = self.project()
        ids = p.plan([("Alpha", "src/alpha.py", [], "S"), ("Beta", "src/beta.py", [], "S")])
        a, b = ids["Alpha"], ids["Beta"]
        p.scenario(a, {"tools": 1, "wait": "alpha", "pr": "MERGED", "message": "Alpha merged."})
        p.scenario(b, {"tools": 1, "wait": "beta", "pr": "OPEN", "message": "Beta waits for review."})

        code, out, took = p.start(a, b)
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        self.assertLess(took, 25, msg="build start waited for its children")
        runs = {r.get("target"): r for r in out.get("runs") or []}
        self.assertEqual(sorted(runs), sorted([a, b]), msg=f"runs: {json.dumps(out)[:600]}")
        issues = set()
        for sid, r in runs.items():
            run, issue = str(r.get("run")), str(r.get("issue")).lstrip("#")
            with self.subTest(oracle=1, target=sid, case="start output"):
                self.assertEqual(r.get("state"), "starting", msg="state not starting")
                self.assertTrue(issue.isdigit() and int(issue) >= 101, msg=f"issue {issue} not from the stub gh")
                issues.add(issue)
                self.assertTrue(run.startswith(f"{issue}-"), msg=f"run {run}")
                self.assertEqual(r.get("branch"), f"fix/{run}", msg="branch")
                self.assertTrue(same_path(r.get("worktree"), p.project / ".claude" / "worktrees" / run),
                                msg="worktree path")
                self.assertEqual(r.get("harness"), "claude", msg="harness")
                self.assertTrue(same_path(r.get("account"), p.root / "claude-a"), msg="account")
        self.assertEqual(len(issues), 2, msg="two runs share an issue")
        run_a, run_b = str(runs[a]["run"]), str(runs[b]["run"])
        wt = {a: p.project / ".claude" / "worktrees" / run_a, b: p.project / ".claude" / "worktrees" / run_b}
        watch = p.watch()

        first = {sid: p.wait_calls(sid, 1)[0] for sid in (a, b)}
        for sid, run in ((a, run_a), (b, run_b)):
            with self.subTest(oracle=1, target=sid, case="preparation"):
                self.assertTrue(wt[sid].is_dir(), msg="no worktree")
                branch = f"fix/{run}"
                self.assertEqual(p.git(p.project, "config", f"branch.{branch}.remote"), "origin", msg="remote")
                self.assertEqual(p.git(p.project, "config", f"branch.{branch}.merge"), f"refs/heads/{branch}",
                                 msg="merge ref")
                self.assertTrue(p.slice_status(sid).startswith("in progress"), msg="slice not claimed")
        self.assertEqual(p.issue_creates(), 2, msg="issue create count")
        with self.subTest(oracle=2):
            for sid, run in ((a, run_a), (b, run_b)):
                self.assertTrue(self.alive(first[sid]["pid"]), msg="fake child ended with the start shell")
                self.assertEqual(p.wait_state(run, ("running",), timeout=20).get("state"), "running", msg="state")
        for sid, run in ((a, run_a), (b, run_b)):
            call, argv = first[sid], first[sid]["argv"]
            with self.subTest(oracle=3, target=sid):
                self.assertEqual(call["name"], "claude", msg="not the claude fake")
                self.assertIn("-p", argv, msg="no -p")
                for flag, value in CLAUDE_FLAGS:
                    self.assertTrue(pair(argv, flag, value), msg=f"no {flag} {value}")
                self.assertTrue(same_path(call["cwd"], wt[sid]), msg="cwd not the worktree")
                prompt = argv[argv.index("-p") + 1] if "-p" in argv[:-1] else ""
                issue = str(runs[sid]["issue"]).lstrip("#")
                self.assertTrue(prompt.startswith(f"/garden {sid}"), msg="prompt does not start with /garden")
                self.assertIn(f"Issue: #{issue}", prompt, msg="no Issue line")
                self.assertIn(f"Build run: {run}", prompt, msg="no Build run line")
            env = call["env"]
            with self.subTest(oracle=5, target=sid):
                self.assertEqual(env.get("CLAUDE_CONFIG_DIR"), p.env["CLAUDE_CONFIG_DIR"], msg="CLAUDE_CONFIG_DIR")
                self.assertEqual(env.get("CODEX_HOME"), p.env["CODEX_HOME"], msg="CODEX_HOME")
                self.assertTrue(same_path(env.get("TMPDIR"), p.child_temp(run)),
                                msg="TMPDIR not <caller TMPDIR>/devloop-build-<key>-<run>")
                jobs = str(env.get("DEVLOOP_TEST_JOBS", ""))
                self.assertTrue(jobs.isdigit() and int(jobs) >= 2, msg="DEVLOOP_TEST_JOBS below 2")
                leaked = sorted(k for k in env if k in STRIP or k == "CODEX_THREAD_ID"
                                or k.startswith(("CLAUDE_CODE_MESSAGING_", "CODEX_COMPANION_")))
                self.assertEqual(leaked, [], msg=f"caller variables reach the child: {leaked}")
            with self.subTest(oracle=21, target=sid):
                folder = p.run_dir(run)
                self.assertEqual(mode(folder), 0o700, msg="run folder mode")
                self.assertEqual(mode(folder / "run.json"), 0o600, msg="run.json mode")
                deadline = time.time() + 15
                while not (folder / "events.jsonl").exists() and time.time() < deadline:
                    time.sleep(0.2)
                self.assertEqual(mode(folder / "events.jsonl"), 0o600, msg="events.jsonl mode")
            with self.subTest(oracle=22, target=sid):
                data = p.run_json(run)
                text = (p.run_dir(run) / "run.json").read_text()
                self.assertEqual(data.get("caller_session"), CALLER_SESSION, msg="caller_session")
                self.assertTrue(same_path(data.get("account"), p.root / "claude-a"), msg="run.json account")
                self.assertNotIn(SECRET, text, msg="run.json holds a caller variable value")
                self.assertNotIn(str(p.codex_home), text, msg="run.json holds CODEX_HOME")
        with self.subTest(flow="status shows both"):
            code, listing = p.build("status")
            self.assertEqual(code, 0, msg="build status failed")
            self.assertEqual(sorted(r.get("run") for r in listing.get("runs") or []), sorted([run_a, run_b]),
                             msg=f"status runs: {json.dumps(listing)[:600]}")

        p.release("alpha")
        p.release("beta")
        self.assertEqual(watch.finish(120), 0, msg="watch did not exit 0 once no run is live")
        with self.subTest(oracle=15):
            for run in (run_a, run_b):
                self.assertGreaterEqual(watch.count("started", run), 1, msg=f"no started line of {run}")
                self.assertEqual(watch.count("ended", run), 1, msg=f"ended lines of {run}")
        merged, waiting = p.status_of(run_a), p.status_of(run_b)
        with self.subTest(oracle=11, result="merged"):
            self.assertEqual((merged.get("state"), merged.get("result")), ("ended", "merged"),
                             msg=f"run a: {json.dumps(merged)[:600]}")
            self.assertEqual(merged.get("report"), "Alpha merged.", msg="report of a")
            self.assertIn("/pull/", str(merged.get("pr")), msg="pr of a")
        with self.subTest(oracle=11, result="pr-waiting"):
            self.assertEqual((waiting.get("state"), waiting.get("result")), ("ended", "pr-waiting"),
                             msg=f"run b: {json.dumps(waiting)[:600]}")
            self.assertEqual(waiting.get("report"), "Beta waits for review.", msg="report of b")
            reasons = waiting.get("reasons")
            self.assertTrue(isinstance(reasons, list) and reasons, msg="pr-waiting with no reasons")
        with self.subTest(oracle=26):
            deadline = time.time() + 30
            while time.time() < deadline and (wt[a].exists() or f"refs/heads/fix/{run_a}" in p.branches()):
                time.sleep(0.5)
            self.assertFalse(wt[a].exists(), msg="merged worktree kept")
            self.assertNotIn(f"refs/heads/fix/{run_a}", p.branches(), msg="merged branch kept")
            self.assertTrue(wt[b].is_dir(), msg="waiting worktree removed")
        with self.subTest(oracle=13, result="merged and pr-waiting"):
            for run in (run_a, run_b):
                self.assertFalse((p.wt_git_dir(run) / "dev-loop" / "pause.json").exists(), msg="pause note written")


class StopAndContinueTest(BuildCase):

    def pause_note(self, p, run: str) -> dict:
        path = p.wt_git_dir(run) / "dev-loop" / "pause.json"
        deadline = time.time() + 15
        while not path.is_file() and time.time() < deadline:
            time.sleep(0.2)
        self.assertTrue(path.is_file(), msg="no pause note")
        return json.loads(path.read_text())

    def test_flow2_stop_and_continue(self) -> None:
        """F2: a child stops with no PR, the pause note is written, `resume` in the same harness, then in Codex.
        O4, O11 (stopped, failed, report), O12, O13, O17, O18, O25."""
        p = self.project()
        a = p.plan([("Alpha", "src/alpha.py", [], "S")])["Alpha"]
        p.scenario(a, {"tools": 1, "message": "PR merged", "exit": 0},
                   {"tools": 1, "message": "Gate still red.", "exit": 3},
                   {"tools": 1, "message": "Codex stopped here.", "exit": 0})
        code, out, _ = p.start(a)
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        run = str((out.get("runs") or [{}])[0].get("run"))
        wt = p.project / ".claude" / "worktrees" / run
        ended = p.wait_result(run, "stopped")
        first = p.wait_calls(a, 1)[0]
        with self.subTest(oracle=12):
            self.assertEqual(ended.get("result"), "stopped", msg=f"no PR, exit 0: {json.dumps(ended)[:600]}")
            self.assertEqual(ended.get("report"), "PR merged", msg="report is not the last message")
        with self.subTest(oracle=13, result="stopped"):
            note = self.pause_note(p, run)
            self.assertEqual((note.get("harness"), note.get("session")), ("claude", first["session"]),
                             msg="pause note harness and session")
            self.assertTrue(isinstance(note.get("transcript"), str) and note["transcript"], msg="no transcript")
            self.assertIn(f"devloop build resume {run}", str(note.get("next")), msg="next")

        other_account = str(p.root / "claude-b")
        self.ok(p.build("resume", run, env={**p.env, "CLAUDE_CONFIG_DIR": other_account}), "resume")
        second = p.wait_calls(a, 2)[1]
        with self.subTest(oracle=17, harness="claude"):
            self.assertEqual(second["name"], "claude", msg="not the claude fake")
            self.assertTrue(pair(second["argv"], "-p", "continue"), msg="no -p continue")
            self.assertTrue(pair(second["argv"], "--resume", first["session"]), msg="no --resume <session>")
            self.assertTrue(same_path(second["cwd"], wt), msg="cwd not the worktree")
        with self.subTest(oracle=18):
            self.assertEqual(second["env"].get("CLAUDE_CONFIG_DIR"), other_account, msg="start account reused")
        failed = p.wait_result(run, "failed")
        with self.subTest(oracle=11, result="failed"):
            self.assertEqual((failed.get("result"), failed.get("report")), ("failed", "Gate still red."),
                             msg=f"exit 3: {json.dumps(failed)[:600]}")
        with self.subTest(oracle=13, result="failed"):
            self.assertIn(f"devloop build resume {run}", str(self.pause_note(p, run).get("next")), msg="next")

        self.ok(p.build("resume", run, "--harness", "codex"), "resume --harness codex")
        third = p.wait_calls(a, 3)[2]
        argv = third["argv"]
        with self.subTest(oracle=17, harness="codex"):
            self.assertEqual(third["name"], "codex", msg="not the codex fake")
            self.assertEqual(argv[:1], ["exec"], msg="not codex exec")
            self.assertEqual(argv[-1:], ["$continue"], msg="prompt not $continue")
        with self.subTest(oracle=4):
            self.assertTrue([v for v in values_of(argv, "-C") if same_path(v, wt)], msg="no -C <worktree>")
            self.assertIn("--json", argv, msg="no --json")
            keys = {v.replace('"', "").replace(" ", "") for v in values_of(argv, "-c")}
            self.assertIn("approval_policy=never", keys, msg="no approval_policy never")
            self.assertIn("default_permissions=dev-workspace", keys, msg="no dev-workspace profile")
            rules = path_rules(argv)
            for name in ("objects", "refs", "logs", "dev-loop", "packed-refs", "packed-refs.lock",
                         f"worktrees/{run}"):
                self.assertEqual([v for g, v in rules.items() if same_path(g, p.common / name)], ["write"],
                                 msg=f"no one write path rule for {name}")
            self.assertFalse([x for x in argv if x.startswith("--add-dir")], msg="--add-dir given")
            self.assertFalse([g for g in rules if same_path(g, p.common)], msg="rule for the common git dir")
            self.assertFalse([x for x in argv if x.startswith("--sandbox") or x == "-s"], msg="--sandbox given")
            self.assertNotIn("--dangerously-bypass-hook-trust", argv, msg="hook trust bypass given")
            self.assertEqual(third["stdin"], "", msg="stdin not empty")
        stopped = p.wait_result(run, "stopped")
        with self.subTest(oracle=11, harness="codex"):
            self.assertEqual((stopped.get("result"), stopped.get("report")), ("stopped", "Codex stopped here."),
                             msg=f"codex run: {json.dumps(stopped)[:600]}")

        slug = p.run_json(run).get("slug") or slug_of(run)
        with self.subTest(oracle=25):
            self.ok(p.devloop("pause", "--repo", str(wt), "--feature", str(slug), "--harness", "codex",
                              "--session", "s1", "--transcript", "/x.jsonl", "--intent", "probe the note",
                              "--next", "probe the next step"), "pause --harness")
            note = self.pause_note(p, run)
            self.assertEqual((note.get("harness"), note.get("session"), note.get("transcript")),
                             ("codex", "s1", "/x.jsonl"), msg="pause note values")
            code, _ = p.devloop("pause", "--repo", str(wt), "--event", "--session", "s1")
            self.assertEqual(code, 2, msg="pause --event --session did not exit 2")


if __name__ == "__main__":
    unittest.main()
