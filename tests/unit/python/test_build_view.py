"""Tests for build_run/view.py: `devloop build status`, `log` and `watch`, the read-only views of the build runs."""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import support  # noqa: F401
from build_fixtures import HANG_SECONDS, BuildSandbox, record
from build_run import events, runs, view
from test_devloop import DEVLOOP, put


def snapshot(**fields: object) -> dict:
    base = {"run": "r", "target": "G1", "harness": "claude", "worktree": "/w", "state": "running", "stage": 3, "result": None,
            "report": None, "pr": None, "reasons": [], "idle_minutes": 0.0, "session": "s", "account": "default"}
    return {**base, **fields}


class ViewTests(BuildSandbox):
    def status(self, *args: str) -> dict:
        code, out = self.build("status", *args)
        self.assertEqual(code, 0, out)
        return out

    def start_and_end(self, *targets: str) -> None:
        code, out = self.build("start", "--no-issue", *targets)
        self.assertEqual(code, 0, out)
        for entry in out["runs"]:
            self.wait_ended(entry["run"])

    def fake_run(self, run: str, **fields: object) -> Path:
        live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.DEVNULL)
        self.addCleanup(live.wait)
        self.addCleanup(live.kill)
        return runs.create(self.repo / ".git", run, record(**{"state": "running", "supervisor_pid": live.pid, **fields}))

    def spawn_watch(self, *args: str) -> tuple[subprocess.Popen, "queue.Queue[str]"]:
        proc = subprocess.Popen([sys.executable, str(DEVLOOP), "build", "watch", *args, "--repo", str(self.repo)],
                                cwd=self.repo, env=self.env, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True)
        self.addCleanup(proc.stdout.close)
        lines: queue.Queue[str] = queue.Queue()
        reader = threading.Thread(target=lambda: [lines.put(line) for line in proc.stdout], daemon=True)
        reader.start()
        self.addCleanup(reader.join, HANG_SECONDS)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        return proc, lines

    def test_status_shows_runs_with_stage_and_result_slow(self) -> None:
        self.plan({})
        self.start_and_end("G1")
        run = self.status()["runs"][0]
        self.assertEqual((run["state"], run["result"], run["report"], run["session"], run["account"], run["idle_minutes"]),
                         ("ended", "stopped", "done", "s-0", "default", None))
        self.assertIsInstance(run["stage"], (int, str))

    def test_stalled_and_reset_by_logs(self) -> None:
        tree = self.repo / ".claude" / "worktrees" / "stall-run"
        tree.mkdir(parents=True)
        folder = self.fake_run("stall-run", stall=0.005, child_started=runs.now_iso(), worktree=str(tree))
        _, lines = self.spawn_watch("--run", "stall-run")
        seen = [json.loads(lines.get(timeout=HANG_SECONDS))]
        self.assertEqual(seen[0]["event"], "started")
        past = time.strftime(runs.ISO, time.gmtime(time.time() - 600))
        runs.update(folder, child_started=past)
        deadline = time.monotonic() + HANG_SECONDS
        while not any(item["event"] == "stalled" for item in seen) and time.monotonic() < deadline:
            try:
                seen.append(json.loads(lines.get(timeout=0.1)))
            except queue.Empty:
                pass
        self.assertEqual(view.row(self.repo, None, folder, runs.read(folder), time.time())["state"], "stalled")
        fresh = self.repo / ".git" / "dev-loop" / "logs" / "fresh.log"
        put(fresh, "x")
        future = time.time() + 600
        os.utime(fresh, (future, future))
        self.assertEqual(view.row(self.repo, None, folder, runs.read(folder), time.time())["state"], "running")
        while not lines.empty():
            seen.append(json.loads(lines.get()))
        self.assertEqual([item["event"] for item in seen].count("stalled"), 1, seen)

    def test_watch_prints_started_and_ended_then_exits_slow(self) -> None:
        self.plan({"sleep": 0.3})
        code, out = self.build("start", "--no-issue", "G1", "G2")
        self.assertEqual(code, 0, out)
        proc = subprocess.run([sys.executable, str(DEVLOOP), "build", "watch", "--repo", str(self.repo)], cwd=self.repo,
                              env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=HANG_SECONDS)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        for entry in out["runs"]:
            kinds = [e["event"] for e in events if e["run"] == entry["run"]]
            self.assertEqual((kinds.count("started"), kinds.count("ended")), (1, 1), events)

    def test_watch_exits_when_a_watched_run_vanishes(self) -> None:
        folder = self.fake_run("vanish-run")
        proc, lines = self.spawn_watch("--run", "vanish-run")
        self.assertEqual(json.loads(lines.get(timeout=HANG_SECONDS))["event"], "started")
        shutil.rmtree(folder)
        self.assertEqual(proc.wait(timeout=HANG_SECONDS), 0)

    def test_changes_rules(self) -> None:
        ended = snapshot(state="ended", result="stopped", report="done")
        rows = [
            (None, ended, True, ["ended"]),
            (None, snapshot(state="queued", stage=None), True, []),
            (None, snapshot(state="running"), True, ["started"]),
            (None, ended, False, ["started", "ended"]),
            (snapshot(state="queued"), snapshot(state="running"), False, ["started"]),
            (snapshot(stage=3), snapshot(stage=5), False, ["stage"]),
            (snapshot(pr=None), snapshot(pr="https://example.test/pr/1"), False, ["pr"]),
            (snapshot(state="running"), snapshot(state="stalled", idle_minutes=30.0), False, ["stalled"]),
            (snapshot(state="stalled"), snapshot(state="stalled"), False, []),
            (snapshot(state="ended"), snapshot(state="running"), False, ["started"]),
            (None, snapshot(state="stalled", idle_minutes=30.0), True, ["started", "stalled"]),
        ]
        for prev, cur, first, expected in rows:
            with self.subTest(prev=prev and prev["state"], cur=cur["state"], first=first):
                self.assertEqual([c["event"] for c in view.changes(prev, cur, first)], expected)

    def test_window_and_all(self) -> None:
        old = time.strftime(runs.ISO, time.gmtime(time.time() - 25 * 3600))
        self.fake_run("old-run", state="ended", ended=old, result="stopped")
        self.assertEqual(self.status()["runs"], [])
        self.assertEqual(len(self.status("--all")["runs"]), 1)
        self.assertEqual(len(self.status("--run", "old-run")["runs"]), 1)

    def test_log_lines(self) -> None:
        folder = self.fake_run("log-run", state="ended", ended=runs.now_iso())
        sent = [{"type": "system", "session_id": "s"},
                {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}},
                {"type": "result", "result": "done"}]
        put(folder / "events.jsonl", "".join(events.stamp(json.dumps(event), 1.0) for event in sent))
        code, out = self.build("log", "log-run", "--lines", "2")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["lines"], ['tool Bash: {"command": "ls"}', "result: done"])
        self.assertEqual(out["run"], "log-run")

    def test_unknown_run_and_lost_supervisor(self) -> None:
        code, out = self.build("status", "--run", "nope")
        self.assertEqual((code, out["error"]), (1, "unknown-run"))
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        runs.create(self.repo / ".git", "lost-run", record(state="running", supervisor_pid=dead.pid, target="G9"))
        run = self.status("--run", "lost-run")["runs"][0]
        self.assertEqual((run["state"], run["result"], run["report"]), ("ended", "failed", f"supervisor {dead.pid} gone"))

    def test_status_all_hides_each_bad_record(self) -> None:
        for run, fields in (("h", {"harness": "bash"}), ("k", {"kind": "other"}), ("s", {"session": "--dangerous"}),
                            ("w", {"worktree": str(self.repo)})):
            runs.create(self.repo / ".git", run, record(**fields))
        folder = runs.root(self.repo / ".git") / "n"
        folder.mkdir()
        (folder / "run.json").write_text(json.dumps({**record(), "run": "other"}))
        self.assertEqual(self.status("--all")["runs"], [])

    def test_run_id_with_path_parts_exits_2(self) -> None:
        for args in (["log", "../x"], ["status", "--run", "a/b"], ["watch", "--run", "."]):
            with self.subTest(args=args):
                done = subprocess.run([sys.executable, str(DEVLOOP), "build", *args, "--repo", str(self.repo)], cwd=self.repo,
                                      env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
                self.assertEqual(done.returncode, 2)
        self.assertEqual(list(self.repo.glob("../x")), [])
        self.assertFalse(runs.root(self.repo / ".git").exists())
        self.assertFalse((self.repo / ".git" / "dev-loop" / "builds").exists())
