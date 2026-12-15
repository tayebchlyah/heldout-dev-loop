"""Tests for build_run/runs.py: run folder, run.json, locking, derived state, idle time."""

from __future__ import annotations

import calendar
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import support  # noqa: F401
from build_fixtures import record
from build_run import events, runs
from test_devloop import Sandbox, git, put

SLEEP = "import time; time.sleep(5)"


def iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


class RunsTests(Sandbox):
    def setUp(self) -> None:
        super().setUp()
        paths = runs.repo_paths(self.repo)
        assert paths is not None
        self.main, self.common = paths

    def helper(self, *args: str, new_session: bool = False) -> subprocess.Popen:
        proc = subprocess.Popen([sys.executable, "-c", SLEEP, *args], stdin=subprocess.DEVNULL, start_new_session=new_session)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        return proc

    def test_create_sets_modes_and_reads_back(self) -> None:
        folder = runs.create(self.common, "5-x", record())
        self.assertEqual(folder, runs.folder(self.common, "5-x"))
        self.assertEqual(mode(folder), 0o700)
        self.assertEqual(mode(folder / "run.json"), 0o600)
        self.assertFalse((folder / "tmp").exists())
        data = runs.read(folder)
        self.assertEqual((data["run"], data["target"]), ("5-x", "G1"))
        self.assertEqual(runs.parse_iso(data["created"]) // 60, time.time() // 60)
        with runs.locked(self.common):
            self.assertEqual(mode(runs.root(self.common)), 0o700)
        runs.create(self.common, "b", record())
        runs.update(runs.folder(self.common, "b"), created="2020-01-01T00:00:00Z")
        (runs.root(self.common) / "junk").mkdir()
        self.assertEqual([d["run"] for _, d in runs.all_runs(self.common)], ["b", "5-x"])
        self.assertEqual((self.main, self.common), (self.repo, self.repo / ".git"))
        self.assertIsNone(runs.repo_paths(self.root / "home"))

    def test_check_accepts_a_full_record_and_refuses_each_bad_field(self) -> None:
        name, tree = "r1", str(self.main / ".claude" / "worktrees" / "r1")
        good = {**record(), "run": name}
        self.assertTrue(runs.check(good, name, self.main))
        self.assertTrue(runs.check({**good, "worktree": tree, "session": "s-0", "branch": "fix/5-x", "model": "opus",
                                    "timeout": 0.5, "ended": "2026-12-15T00:00:00Z", "depends_on": ["a-1"],
                                    "resume": {"harness": "codex", "mode": "new", "prompt": "/continue"}}, name, self.main))
        bad = [("run", "r2"), ("harness", "bash"), ("kind", "other"), ("state", "done"), ("jobs", 0), ("jobs", True),
               ("worktree", str(self.main)), ("worktree", tree + "/"), ("session", "--dangerous"), ("session", "a b"),
               ("session", 123), ("branch", "main"), ("model", "-x"), ("effort", "high low"), ("timeout", 0),
               ("stall", "5"), ("ended", "yesterday"), ("ended", 5), ("depends_on", ["../x"]), ("depends_on", None),
               ("resume", {"harness": "bash"}), ("resume", "x")]
        for key, value in bad:
            with self.subTest(key=key, value=value):
                self.assertFalse(runs.check({**good, key: value}, name, self.main))
        self.assertFalse(runs.check([good], name, self.main))
        self.assertFalse(runs.check({k: v for k, v in good.items() if k != "harness"}, name, self.main))

    def test_option_free_refuses_a_dash_lead_whitespace_and_a_non_string(self) -> None:
        for value, want in [("opus", True), ("gpt-6.2-sol", True), ("-x", False), ("a b", False), ("a\tb", False),
                            ("", True), (5, False), (None, False)]:
            with self.subTest(value=value):
                self.assertEqual(runs.option_free(value), want)

    def test_main_of_does_not_keep_a_failed_lookup(self) -> None:
        common = Path("/no/such/common-dir")
        with mock.patch.object(runs, "_git", side_effect=[None, "worktree /p/main\n"]):
            self.assertIsNone(runs.main_of(common))
            self.assertEqual(runs.main_of(common), Path("/p/main"))
        self.assertEqual(runs.main_of(common), Path("/p/main"))

    def test_read_hides_a_bad_record_and_update_refuses_it(self) -> None:
        folder = runs.create(self.common, "r1", record(harness="bash"))
        self.assertIsNone(runs.read(folder))
        with self.assertRaises(runs.BadRecord):
            runs.update(folder, state="running")
        self.assertEqual(json.loads((folder / "run.json").read_text())["harness"], "bash")
        self.assertEqual(runs.all_runs(self.common), [])

    def test_run_folders_live_under_the_host_root(self) -> None:
        folder = runs.create(self.common, "r1", record())
        self.assertEqual(folder, self.common / "dev-loop-host" / "builds" / "r1")
        self.assertEqual(mode(self.common / "dev-loop-host"), 0o700)
        self.assertEqual(mode(runs.root(self.common)), 0o700)
        self.assertFalse((self.common / "dev-loop" / "builds").exists())

    def test_a_loose_host_root_is_closed_on_lock(self) -> None:
        (self.common / "dev-loop-host").mkdir(mode=0o755)
        os.chmod(self.common / "dev-loop-host", 0o755)
        with runs.locked(self.common):
            pass
        self.assertEqual(mode(self.common / "dev-loop-host"), 0o700)

    def test_all_runs_keep_creation_order_within_one_second(self) -> None:
        with mock.patch.object(runs, "now_iso", return_value="2026-01-01T00:00:00Z"):
            runs.create(self.common, "b", record())
            runs.create(self.common, "a", record())
        self.assertEqual([d["run"] for _, d in runs.all_runs(self.common)], ["b", "a"])

    def test_write_keeps_0600_and_replaces_atomically(self) -> None:
        folder = runs.create(self.common, "r1", record())
        self.assertEqual(runs.update(folder, result="x")["result"], "x")
        self.assertEqual(mode(folder / "run.json"), 0o600)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["run.json"])
        self.assertEqual(runs.read(folder)["result"], "x")

    def test_folder_refuses_path_parts(self) -> None:
        for bad in ("../x", "a/b", ".", "", "A1"):
            with self.assertRaises(ValueError, msg=bad):
                runs.folder(self.common, bad)

    def test_allocate_skips_used_ids(self) -> None:
        self.assertEqual(runs.allocate(self.common, self.main, "5-x"), "5-x")
        runs.create(self.common, "5-x", record())
        put(self.main / ".claude" / "worktrees" / "5-x-2" / "f")
        self.assertEqual(runs.allocate(self.common, self.main, "5-x"), "5-x-3")

    def test_lost_supervisor_reads_as_failed(self) -> None:
        done = self.helper()
        done.kill()
        done.wait()
        gone = runs.effective({"state": "running", "supervisor_pid": done.pid})
        self.assertEqual((gone["state"], gone["result"], gone["report"]), ("ended", "failed", f"supervisor {done.pid} gone"))
        live = self.helper()
        self.assertEqual(runs.effective({"state": "running", "supervisor_pid": live.pid})["state"], "running")
        self.assertEqual(runs.effective({"state": "running", "supervisor_pid": None})["state"], "running")
        kept = runs.effective({"state": "running", "supervisor_pid": done.pid, "ended": "2020-01-01T00:00:00Z"})
        self.assertEqual(kept["state"], "running")

    def test_is_supervisor_needs_the_command_tokens_and_group_lead(self) -> None:
        lead = self.helper("build", "_supervise", "r1", new_session=True)
        self.assertTrue(runs.is_supervisor(lead.pid, "r1"))
        self.assertFalse(runs.is_supervisor(lead.pid, "r1x"))
        self.assertFalse(runs.is_supervisor(lead.pid, "r"))
        follower = self.helper("build", "_supervise", "r1")
        self.assertFalse(runs.is_supervisor(follower.pid, "r1"))
        lead.kill()
        lead.wait()
        self.assertFalse(runs.is_supervisor(lead.pid, "r1"))
        self.assertFalse(runs.is_supervisor(None, "r1"))

    def test_idle_minutes_takes_the_latest_activity(self) -> None:
        now = time.time()
        live = self.helper()
        tree = self.main / ".claude" / "worktrees" / "r1"
        tree.mkdir(parents=True)
        folder = runs.create(self.common, "r1", record(state="running", supervisor_pid=live.pid, worktree=str(tree),
                                                       child_started=iso(now - 600), stall=1))
        data = runs.read(folder)
        self.assertAlmostEqual(runs.idle_minutes(folder, data, now), 10.0, delta=0.1)
        self.assertEqual(runs.shown_state(folder, data, now), "stalled")
        tool = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {}}]}}
        (folder / "events.jsonl").write_text(events.stamp(json.dumps(tool), now - 300))
        self.assertAlmostEqual(runs.idle_minutes(folder, data, now), 5.0, delta=0.1)
        log = Path(git(self.repo, "rev-parse", "--absolute-git-dir").strip()) / "dev-loop" / "logs" / "gate.log"
        put(log, "x")
        os.utime(log, (now - 120, now - 120))
        self.assertAlmostEqual(runs.idle_minutes(folder, data, now), 2.0, delta=0.1)
        data["stall"] = 5
        self.assertEqual(runs.shown_state(folder, data, now), "running")

    def test_window_keeps_live_runs_and_recent_ends(self) -> None:
        now = time.time()
        ended = lambda hours: {"state": "ended", "ended": iso(now - hours * 3600)}  # noqa: E731
        self.assertTrue(runs.in_window(ended(23), now))
        self.assertFalse(runs.in_window(ended(25), now))
        self.assertTrue(runs.in_window({"state": "queued"}, now))
        self.assertTrue(runs.in_window({"state": "running"}, now))
        self.assertIsNone(runs.idle_minutes(self.root, {"state": "queued"}, now))
        self.assertEqual(runs.shown_state(self.root, {"state": "queued"}, now), "queued")
        self.assertEqual(runs.shown_state(self.root, {"state": "ended"}, now), "ended")
        self.assertEqual(runs.parse_iso(runs.now_iso()) // 60, now // 60)
        self.assertEqual(runs.parse_iso("2020-01-01T00:00:00Z"), calendar.timegm((2020, 1, 1, 0, 0, 0)))
