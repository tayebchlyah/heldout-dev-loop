"""Tests for build_run/control.py: `devloop build nudge`, `resume` and `stop`."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

import support  # noqa: F401
import models
from build_fixtures import HANG_SECONDS, BuildSandbox, record
from build_run import control, prepare, runs, supervise, targets
from test_devloop import run_cli


class ControlTests(BuildSandbox):
    def setUp(self) -> None:
        super().setUp()
        paths = runs.repo_paths(self.repo)
        assert paths is not None
        self.main, self.common = paths
        self.spec("alpha")
        self.spec("beta")

    def start(self, *args: str, env: dict | None = None) -> list[str]:
        code, out = self.build("start", *args, env=env)
        self.assertEqual(code, 0, out)
        return [r["run"] for r in out["runs"]]

    def wait_for(self, run: str, key: str, timeout: float = HANG_SECONDS) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            data = self.run_json(run)
            if data.get(key):
                return data
            time.sleep(0.05)
        self.fail(f"run {run} has no {key} within {timeout} s")

    def wait_invocations(self, count: int) -> list[dict]:
        deadline = time.monotonic() + HANG_SECONDS
        while time.monotonic() < deadline:
            found = self.invocations()
            if len(found) >= count:
                return found
            time.sleep(0.05)
        self.fail(f"fewer than {count} invocations within {HANG_SECONDS} s")

    def pause_note(self, run: str) -> Path:
        tree = Path(self.run_json(run)["worktree"])
        done = subprocess.run(["git", "-C", str(tree), "rev-parse", "--absolute-git-dir"], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
        return Path(done.stdout.strip()) / "dev-loop" / "pause.json"

    def ended_run(self, **extra: object) -> str:
        with mock.patch.dict("os.environ", self.env, clear=True):
            unit = targets.resolve(self.main, self.notes, [("alpha", "claude")], {}, False)[0]
            run = runs.allocate(self.common, self.main, prepare.run_base(unit["issue"], unit["slug"]))
            data = {"state": "ended", "jobs": 3, "stall": 20, "timeout": None, "model": None, "effort": "medium",
                    "harness": "claude", "account": "default", "depends_on": [], "no_issue": False, "worktree": None,
                    "session": "s-0", "ended": runs.now_iso(), "result": "stopped", **unit, **extra}
            folder = runs.create(self.common, run, data)
            runs.update(folder, **prepare.prepare(self.main, {**data, "run": run}))
        return run

    def synthetic(self, run: str, **fields: object) -> str:
        runs.create(self.common, run, record(**{"state": "ended", "effort": "medium", "account": "default", "session": "s-0", **fields}))
        return run

    def leader(self, run: str) -> subprocess.Popen:
        proc = subprocess.Popen([sys.executable, "-c", "import signal, time; signal.signal(signal.SIGINT, signal.SIG_DFL); time.sleep(30)", "build", "_supervise", run],
                                start_new_session=True, stdin=subprocess.DEVNULL)
        self.addCleanup(proc.kill)
        threading.Thread(target=proc.wait, daemon=True).start()
        return proc

    def worktree_dir(self, name: str) -> str:
        path = self.main / ".claude" / "worktrees" / name
        path.mkdir(parents=True)
        return str(path)

    def test_nudge_resumes_the_same_session_slow(self) -> None:
        self.plan({"session": "s1", "sleep": 30}, {"session": "s1", "sleep": 0.3})
        run = self.start("alpha")[0]
        self.wait_for(run, "session")
        code, out = self.build("nudge", run, "check the stack")
        self.assertEqual((code, out["run"], out["state"]), (0, run, "running"))
        found = self.wait_invocations(2)
        self.assertIsNone(self.run_json(run).get("ended"))
        argv = found[1]["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], "s1")
        self.assertEqual(argv[argv.index("-p") + 1], "check the stack")
        self.assertTrue(self.wait_ended(run)["ended"])
        self.assertEqual(len(self.invocations()), 2)

    def test_resume_same_harness_slow(self) -> None:
        run = self.ended_run(model="own-model")
        code, out = self.build("resume", run)
        self.assertEqual((code, out["run"], out["state"]), (0, run, "running"))
        record = self.wait_invocations(1)[0]
        argv = record["argv"]
        self.assertEqual(record["name"], "claude")
        self.assertEqual(argv[argv.index("--model") + 1], "own-model")
        self.assertIn("-p", argv)
        self.assertEqual(argv[argv.index("-p") + 1], "continue")
        self.assertEqual(argv[argv.index("--resume") + 1], "s-0")
        self.assertEqual(record["cwd"], str(Path(self.run_json(run)["worktree"]).resolve()))
        self.wait_ended(run)

    def test_resume_other_harness_slow(self) -> None:
        run = self.ended_run(model="first-model", effort="first-effort")
        tree = self.run_json(run)["worktree"]
        note = self.pause_note(run)
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text("{}")
        code, out = self.build("resume", run, "--harness", "codex")
        self.assertEqual((code, out["state"]), (0, "running"))
        record = self.wait_invocations(1)[0]
        argv = record["argv"]
        self.assertEqual(record["name"], "codex")
        self.assertEqual(argv[argv.index("-C") + 1], tree)
        self.assertEqual(argv.count("--add-dir"), 5)
        self.assertEqual(argv[-1], "$continue")
        self.assertNotIn("resume", argv)
        self.assertNotIn("first-model", argv)
        role = models.resolve(self.main, "codex")["build"]
        data = self.run_json(run)
        self.assertEqual((data["model"], data["effort"]), (role["model"], role["effort"]))
        self.assertTrue(note.exists())
        self.wait_ended(run)

    def test_resume_reads_the_environment_at_its_call_slow(self) -> None:
        run = self.ended_run(account="/acc/a")
        self.assertEqual(self.run_json(run)["account"], "/acc/a")
        code, _ = self.build("resume", run, env={**self.env, "CLAUDE_CONFIG_DIR": "/acc/b"})
        self.assertEqual(code, 0)
        record = self.wait_invocations(1)[0]
        self.assertEqual(record["env"]["CLAUDE_CONFIG_DIR"], "/acc/b")
        self.assertEqual(self.run_json(run)["account"], "/acc/b")
        self.wait_ended(run)

    def test_resume_after_lost_supervisor_slow(self) -> None:
        self.plan({"sleep": 30}, {})
        run = self.start("alpha")[0]
        data = self.wait_for(run, "child_pid")
        self.wait_invocations(1)
        os.killpg(data["supervisor_pid"], signal.SIGKILL)
        deadline = time.monotonic() + HANG_SECONDS
        while time.monotonic() < deadline and runs.alive(data["supervisor_pid"]):
            time.sleep(0.02)
        code, out = self.build("resume", run)
        self.assertEqual((code, out["state"]), (0, "running"))
        self.wait_invocations(2)
        self.wait_ended(run)

    def test_resume_gets_a_fresh_temp_folder_slow(self) -> None:
        self.plan({"touch_tmp": True}, {})
        run = self.start("alpha")[0]
        self.wait_ended(run)
        deadline = time.monotonic() + HANG_SECONDS
        code, _ = self.build("resume", run)
        while code and time.monotonic() < deadline:
            time.sleep(0.05)
            code, _ = self.build("resume", run)
        self.assertEqual(code, 0)
        first, second = self.wait_invocations(2)
        self.assertEqual(second["env"]["TMPDIR"], first["env"]["TMPDIR"])
        self.assertNotIn("mark", second["tmp_entries"])
        self.wait_ended(run)
        self.assertFalse(Path(first["env"]["TMPDIR"]).exists())

    def test_resume_refusals(self) -> None:
        other = subprocess.Popen(["sleep", "30"], start_new_session=True, stdin=subprocess.DEVNULL)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        self.synthetic("r-running", state="running", supervisor_pid=other.pid)
        self.synthetic("r-nowt", worktree=str(self.main / ".claude" / "worktrees" / "r-nowt"))
        self.synthetic("r-setup", worktree=self.worktree_dir("r-setup"))
        self.synthetic("r-alive", worktree=self.worktree_dir("r-alive"), supervisor_pid=self.leader("r-alive").pid)
        self.synthetic("r-models", worktree=self.worktree_dir("r-models"))
        (self.main / "dev-loop.local.json").write_text('{"models": 1}')
        for run, args, env, error in (
            ("r-running", [], self.env, "not-ended"),
            ("r-alive", [], self.env, "not-ended"),
            ("r-nowt", [], self.env, "no-worktree"),
            ("r-setup", ["--harness", "codex"], {**self.env, "FAKE_SETUP_FAIL": "codex"}, "check-setup-failed"),
            ("r-models", ["--harness", "codex"], self.env, "bad-config"),
        ):
            with self.subTest(error):
                before = self.run_json(run)
                code, out = self.build("resume", run, *args, env=env)
                self.assertEqual((code, out["error"]), (1, error))
                self.assertEqual(self.run_json(run), before)

    def test_resume_of_a_bad_record_is_unknown_and_starts_nothing(self) -> None:
        run = self.synthetic("bad-run", harness="bash")
        code, out = self.build("resume", run)
        self.assertEqual((code, out), (1, {"error": "unknown-run", "run": run}))
        self.assertEqual(self.invocations(), [])

    def test_stop_cancels_and_checks_the_leader(self) -> None:
        self.plan({"sleep": 30})
        run = self.start("alpha")[0]
        data = self.wait_for(run, "child_pid")
        code, out = self.build("stop", run)
        self.assertEqual((code, out["run"], out["state"]), (0, run, "ended"))
        after = self.run_json(run)
        self.assertEqual((after["state"], after["result"]), ("ended", "cancelled"))
        self.assertFalse(runs.alive(data["child_pid"]))
        gone = self.temp_folder(run)
        deadline = time.monotonic() + HANG_SECONDS
        while gone.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(gone.exists())
        other = subprocess.Popen(["sleep", "30"], start_new_session=True, stdin=subprocess.DEVNULL)
        try:
            self.synthetic("s-foreign", state="running", supervisor_pid=other.pid)
            code, out = self.build("stop", "s-foreign")
            self.assertEqual((code, out["error"]), (1, "not-supervisor"))
            self.assertIsNone(other.poll())
        finally:
            other.kill()
            other.wait()

    def test_nudge_refusals(self) -> None:
        other = subprocess.Popen(["sleep", "30"], start_new_session=True, stdin=subprocess.DEVNULL)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        self.synthetic("n-ended")
        self.synthetic("n-nosession", state="running", session=None)
        self.synthetic("n-foreign", state="running", supervisor_pid=other.pid)
        for run, error in (("n-ended", "not-running"), ("n-nosession", "no-session"), ("n-foreign", "not-supervisor")):
            with self.subTest(error):
                code, out = self.build("nudge", run, "hello")
                self.assertEqual((code, out["error"]), (1, error))
                self.assertFalse((self.run_folder(run) / "nudge.json").exists())

    def test_stop_ends_cancelled_when_the_supervisor_dies_of_the_signal(self) -> None:
        proc = self.leader("s-dies")
        self.synthetic("s-dies", state="running", supervisor_pid=proc.pid)
        deadline = time.monotonic() + HANG_SECONDS
        while time.monotonic() < deadline and not runs.is_supervisor(proc.pid, "s-dies"):
            time.sleep(0.02)
        code, out = self.build("stop", "s-dies")
        self.assertEqual((code, out["state"]), (0, "ended"))
        data = self.run_json("s-dies")
        self.assertEqual((data["state"], data["result"], data["report"]), ("ended", "cancelled", "supervisor gone"))

    def resume_in_process(self, run: str, *patchers: object, harness: str | None = None) -> tuple[int, str]:
        args = argparse.Namespace(repo=str(self.repo), run_id=run, all=False, harness=harness, message=None)
        out = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.dict("os.environ", self.env, clear=True))
            stack.enter_context(contextlib.redirect_stdout(out))
            for patcher in patchers:
                stack.enter_context(patcher)
            return control.cmd_resume(args), out.getvalue()

    def test_harness_change_clears_session_before_child_reports(self) -> None:
        run = self.synthetic("switched", worktree=self.worktree_dir("switched"))
        with mock.patch.object(control.queue, "spawn", return_value=None):
            code, out = self.resume_in_process(run, harness="codex")
        self.assertEqual(code, 0, out)
        data = self.run_json(run)
        self.assertEqual((data["harness"], data["session"]), ("codex", None))

    def test_resume_failure_restores_the_run(self) -> None:
        self.synthetic("e-run", worktree=self.worktree_dir("e-run"))
        before = self.run_json("e-run")
        code, out = self.resume_in_process("e-run", mock.patch.object(control.child, "child_env", side_effect=ValueError("boom")))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["error"], "resume error: boom")
        self.assertEqual(self.run_json("e-run"), before)

    def test_resume_removes_a_stale_nudge(self) -> None:
        self.synthetic("n-stale", worktree=self.worktree_dir("n-stale"))
        (self.run_folder("n-stale") / "nudge.json").write_text('{"message": "old"}')
        done = subprocess.Popen(["true"], stdin=subprocess.DEVNULL)
        done.wait()
        code, _ = self.resume_in_process("n-stale", mock.patch.object(control.queue, "spawn", return_value=done.pid))
        self.assertEqual(code, 0)
        self.assertFalse((self.run_folder("n-stale") / "nudge.json").exists())

    def test_stop_queued_and_all(self) -> None:
        self.plan({"sleep": 30})
        first, second = self.start("--jobs", "1", "alpha", "beta")
        self.wait_for(first, "child_pid")
        self.assertEqual(self.run_json(second)["state"], "queued")
        code, out = self.build("stop", "--all")
        self.assertEqual(code, 0)
        self.assertEqual({r["run"]: r["state"] for r in out["runs"]}, {first: "ended", second: "ended"})
        queued = self.run_json(second)
        self.assertEqual((queued["result"], queued["report"]), ("cancelled", "stopped while queued"))
        self.assertFalse(queued.get("worktree"))
        self.assertEqual(self.run_json(first)["result"], "cancelled")

    def test_stop_terms_a_child_that_ignores_sigint(self) -> None:
        self.plan({"sleep": 30, "ignore_sigint": True})
        run = self.start("alpha")[0]
        self.wait_for(run, "child_pid")
        args = argparse.Namespace(repo=str(self.repo), run_id=run, all=False)
        with mock.patch.dict("os.environ", self.env, clear=True), mock.patch.object(supervise, "STOP_GRACE_SECONDS", 0.3), \
                contextlib.redirect_stdout(io.StringIO()):
            begin = time.monotonic()
            code = control.cmd_stop(args)
            took = time.monotonic() - begin
        self.assertEqual(code, 0)
        self.assertLess(took, 1.5)
        self.assertEqual(self.run_json(run)["result"], "cancelled")

    def test_message_starting_with_dash_or_empty_exits_2_slow(self) -> None:
        run = self.ended_run()
        repo = ["--repo", str(self.repo)]
        for args in (("nudge", run, "--", "-p"), ("nudge", run, ""), ("resume", run, "--", "--x")):
            with self.subTest(args):
                code, out = run_cli("build", args[0], *repo, *args[1:], cwd=self.repo, env=self.env)
                self.assertEqual(code, 2, out)
        self.assertEqual(self.invocations(), [])
        code, _ = run_cli("build", "resume", *repo, run, "$(touch x)", cwd=self.repo, env=self.env)
        self.assertEqual(code, 0)
        record = self.wait_invocations(1)[0]
        self.assertEqual(record["argv"][record["argv"].index("-p") + 1], "$(touch x)")
        self.wait_ended(run)
        self.assertFalse((self.repo / "x").exists())
        self.assertFalse((Path(self.run_json(run)["worktree"]) / "x").exists())


if __name__ == "__main__":
    import unittest

    unittest.main()
