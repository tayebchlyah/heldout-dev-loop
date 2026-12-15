"""Tests for build_run/queue.py: detached supervisor start and promotion of queued runs."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import sys
import time
from pathlib import Path
from unittest import mock

import support  # noqa: F401
from build_fixtures import BuildSandbox, record
from build_run import queue, runs


def sleeper(main: Path, run: str) -> list[str]:
    return [sys.executable, "-c", "import time; time.sleep(5)", "build", "_supervise", run]


class QueueTests(BuildSandbox):
    def setUp(self) -> None:
        super().setUp()
        paths = runs.repo_paths(self.repo)
        assert paths is not None
        self.main, self.common = paths
        patch = mock.patch.object(queue, "supervisor_argv", sleeper)
        patch.start()
        self.addCleanup(patch.stop)

    def reap(self, pid: int) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pid, signal.SIGKILL)

    def make(self, run: str, **fields: object) -> Path:
        return runs.create(self.common, run, record(**{"jobs": 1, **fields}))

    def test_promote_never_starts_a_bad_or_old_root_record(self) -> None:
        self.make("bad", harness="bash")
        old = self.common / "dev-loop" / "builds" / "old"
        old.mkdir(parents=True)
        (old / "run.json").write_text(json.dumps({**record(), "run": "old"}))
        self.assertEqual(queue.promote(self.main, self.common, self.env), [])
        self.assertEqual(json.loads((runs.folder(self.common, "bad") / "run.json").read_text())["state"], "queued")

    def state(self, run: str) -> dict:
        return runs.read(runs.folder(self.common, run)) or {}

    def test_spawn_detaches(self) -> None:
        folder = self.make("a")
        start = time.monotonic()
        pid = queue.spawn(self.main, folder, "a", self.env)
        self.assertLess(time.monotonic() - start, 0.5)
        self.addCleanup(self.reap, pid)
        self.assertEqual(os.getpgid(pid), pid)
        self.assertTrue(runs.is_supervisor(pid, "a"))
        self.assertEqual((folder / "stderr.log").stat().st_mode & 0o777, 0o600)

    def test_promote_respects_jobs(self) -> None:
        self.make("a")
        self.make("b")
        started = queue.promote(self.main, self.common, self.env)
        self.assertEqual(started, ["a"])
        self.assertEqual(self.state("a")["state"], "running")
        self.assertTrue(runs.alive(self.state("a")["supervisor_pid"]))
        self.assertEqual(self.state("b")["state"], "queued")
        self.assertEqual(queue.promote(self.main, self.common, self.env), [])

    def test_promote_waits_for_dependencies_and_cancels_on_failure(self) -> None:
        folder = self.make("a", state="running")
        pid = queue.spawn(self.main, folder, "a", self.env)
        self.addCleanup(self.reap, pid)
        runs.update(folder, supervisor_pid=pid)
        self.make("b", depends_on=["a"], jobs=3)
        self.assertEqual(queue.promote(self.main, self.common, self.env), [])
        runs.update(runs.folder(self.common, "a"), state="ended", result="merged", ended=runs.now_iso())
        self.assertEqual(queue.promote(self.main, self.common, self.env), ["b"])
        self.assertEqual(self.state("b")["state"], "running")

        self.make("c", state="ended", result="stopped", ended=runs.now_iso())
        self.make("d", depends_on=["c"])
        self.make("e", depends_on=["d"])
        self.assertEqual(queue.promote(self.main, self.common, self.env), [])
        d = self.state("d")
        self.assertEqual((d["state"], d["result"], d["report"]), ("ended", "cancelled", "dependency c ended stopped"))
        self.assertTrue(d["ended"])
        self.assertIsNone(d["worktree"])
        self.assertIsNone(self.state("e")["worktree"])
        self.assertEqual(self.state("e")["report"], "dependency d ended cancelled")
        self.assertEqual(self.state("e")["state"], "ended")

    def test_promote_ends_a_run_whose_supervisor_cannot_start(self) -> None:
        self.make("a")
        self.make("b", jobs=2)
        real = queue.spawn

        def flaky(main: Path, folder: Path, run: str, env: dict) -> int:
            if run == "a":
                raise OSError("no cwd")
            return real(main, folder, run, env)

        with mock.patch.object(queue, "spawn", flaky):
            self.assertEqual(queue.promote(self.main, self.common, self.env), ["b"])
        a = self.state("a")
        self.assertEqual((a["state"], a["result"], a["report"]), ("ended", "failed", "supervisor start failed: no cwd"))
        self.assertNotIn("supervisor_pid", a)
        self.assertEqual(self.state("b")["state"], "running")

    def test_promote_cancels_a_run_with_a_missing_dependency(self) -> None:
        self.make("a", depends_on=["ghost"])
        self.assertEqual(queue.promote(self.main, self.common, self.env), [])
        a = self.state("a")
        self.assertEqual((a["state"], a["result"], a["report"]), ("ended", "cancelled", "dependency ghost missing"))

    def test_promote_env_is_the_child_env(self) -> None:
        self.make("a")
        seen: list = []
        with mock.patch.object(queue, "spawn", lambda main, folder, run, env: seen.append(dict(env)) or 4000000):
            queue.promote(self.main, self.common, {**self.env, "TMPDIR": "/caller", "CLAUDE_CODE_SESSION_ID": "x"})
        self.assertNotIn("CLAUDE_CODE_SESSION_ID", seen[0])
        self.assertEqual(seen[0]["TMPDIR"], "/caller")
