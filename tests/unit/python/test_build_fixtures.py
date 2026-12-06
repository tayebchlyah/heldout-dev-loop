#!/usr/bin/env python3
"""Tests for the `build` fixtures: fake harness, stub `gh`, stub `check_setup.py`, `BuildSandbox`."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_fixtures import BuildSandbox  # noqa: E402
from test_devloop import run_cli  # noqa: E402


class BuildFixtureTests(BuildSandbox):
    def run_fake(self, name: str, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([str(self.bins / name), *args], cwd=cwd or self.repo, env=self.env, text=True,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=10)

    def test_fake_claude_records_and_emits_scripted_events(self) -> None:
        self.plan({"session": "abc", "tools": 2, "last": "bye"})
        done = self.run_fake("claude", "-p", "hi")
        events = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual(events[0]["session_id"], "abc")
        self.assertEqual(sum(1 for e in events if e["type"] == "assistant"), 2)
        self.assertEqual((events[-1]["type"], events[-1]["result"]), ("result", "bye"))
        record = self.invocations()[0]
        self.assertEqual((record["argv"], record["stdin"], record["cwd"]), (["-p", "hi"], "", str(self.repo)))

    def test_fake_codex_writes_last_message_file(self) -> None:
        last = self.root / "last.md"
        done = self.run_fake("codex", "exec", "-C", str(self.repo), "--json", "-o", str(last), "hello")
        self.assertEqual(json.loads(done.stdout.splitlines()[0])["type"], "thread.started")
        self.assertEqual(last.read_text(), "done")

    def test_fake_ignores_sigint_on_request(self) -> None:
        self.plan({"sleep": 1.0, "ignore_sigint": True})
        proc = subprocess.Popen([str(self.bins / "claude"), "-p", "x"], cwd=self.repo, env=self.env, text=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        proc.stdout.readline()
        time.sleep(0.2)
        proc.send_signal(signal.SIGINT)
        time.sleep(0.2)
        self.assertIsNone(proc.poll())

    def test_stub_gh_numbers_issues_and_reports_prs(self) -> None:
        gh = [str(self.bins / "gh")]

        def call(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run([*gh, *args], env=self.env, text=True, capture_output=True, timeout=10)

        self.assertEqual(call("issue", "create", "--title", "a").stdout.strip(), "https://github.com/o/r/issues/101")
        self.assertEqual(call("issue", "create", "--title", "b").stdout.strip(), "https://github.com/o/r/issues/102")
        missing = call("pr", "view", "feat/x", "--json", "state,url")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("no pull requests found", missing.stderr)
        (self.gh_state / "prs.json").write_text(json.dumps({"feat/x": {"state": "OPEN", "url": "u"}}))
        self.assertEqual(json.loads(call("pr", "view", "feat/x", "--json", "state,url").stdout), {"state": "OPEN", "url": "u"})
        self.fail_gh()
        down = call("pr", "view", "feat/x", "--json", "state,url")
        self.assertEqual(down.returncode, 1)
        self.assertIn("network down", down.stderr)
        self.assertEqual(self.gh_calls()[0], ["issue", "create", "--title", "a"])

    def test_slices_load_through_garden_plan(self) -> None:
        code, out = run_cli("garden-plan", "slice", "G1", "--repo", str(self.repo), cwd=self.repo, env=self.env)
        self.assertEqual(code, 0, out)
        self.assertEqual((out["slice"]["track"], out["slice"]["status"]), ("S", "todo"))

    def test_teardown_kills_recorded_processes(self) -> None:
        own = subprocess.Popen(["sleep", "30"], start_new_session=True, stdin=subprocess.DEVNULL)
        shared = subprocess.Popen(["sleep", "30"], stdin=subprocess.DEVNULL)
        self.addCleanup(own.kill)
        self.addCleanup(shared.kill)
        folder = self.run_folder("r1")
        folder.mkdir(parents=True)
        (folder / "run.json").write_text(json.dumps({"supervisor_pid": own.pid, "child_pid": shared.pid}))
        self.kill_runs()
        self.assertFalse(self._alive(own.pid) or self._alive(shared.pid))

    def test_check_setup_stub(self) -> None:
        stub = self.repo / ".agents" / "skills" / "dev-loop" / "scripts" / "check_setup.py"
        env = {**self.env, "FAKE_SETUP_FAIL": "codex"}

        def check(harness: str) -> int:
            return subprocess.run([sys.executable, str(stub), "--harness", harness, "--repo", "."], cwd=self.repo,
                                  env=env, capture_output=True, text=True, timeout=10).returncode

        self.assertEqual((check("codex"), check("claude")), (1, 0))
        self.assertEqual(subprocess.run(["git", "status", "--porcelain"], cwd=self.repo, capture_output=True, text=True).stdout, "")


if __name__ == "__main__":
    unittest.main()
