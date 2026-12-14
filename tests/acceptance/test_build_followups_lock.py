#!/usr/bin/env python3
"""Held-out acceptance test of the build follow-ups gate queue (spec: 20261214 Build Followups, issue #413): F4.

Seam 3 of the spec: `bash -c 'source scripts/suite_lock.sh; suite_lock; <work>'` in a scratch git repo, several
processes, each in its own process group. The docstring names the oracle lines (O<n>).

Fixture choices the spec leaves open:
- The holder takes the lock, writes `held`, and keeps it until the test writes `release`. A waiter's work appends
  `<name> start`, sleeps 0.4 s, appends `<name> end` to `order.log`. Its stdout and stderr go to `out-<name>.log`;
  its wait line is the line there that starts with `suite lock: waiting for the suite run in`.
- "C does not wait for a timeout": `C start` shows in `order.log` within 3 s of `A end`.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SUITE_LOCK = REPO_ROOT / "scripts" / "suite_lock.sh"
WAIT = "suite lock: waiting for the suite run in"
HOLD = 'source "$1"; suite_lock || exit 7; echo held > "$2/held"; while [ ! -e "$2/release" ]; do sleep 0.1; done'
WORK = ('source "$1"; suite_lock || exit 7; echo "$3 start" >> "$2/order.log"; sleep 0.4; '
        'echo "$3 end" >> "$2/order.log"')


class Queue:
    """A scratch repo, a lock holder and named waiters."""

    def __init__(self, test: unittest.TestCase) -> None:
        self.test = test
        self.root = Path(tempfile.mkdtemp(prefix="suite-queue-")).resolve()
        test.addCleanup(shutil.rmtree, self.root, True)
        self.home, self.tmp, self.repo = self.root / "home", self.root / "tmp", self.root / "acme-gate"
        for folder in (self.home, self.tmp, self.repo):
            folder.mkdir()
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("GIT_", "DEV_LOOP", "DEVLOOP", "CLAUDE", "CODEX"))}
        self.env.update({"HOME": str(self.home), "TMPDIR": str(self.tmp), "GIT_CONFIG_NOSYSTEM": "1",
                         "GIT_CONFIG_GLOBAL": str(self.home / ".gitconfig"), "PYTHONDONTWRITEBYTECODE": "1"})
        for args in (("init", "-q", "-b", "main"), ("config", "user.name", "Robin Quill"),
                     ("config", "user.email", "robin@example.invalid"), ("config", "commit.gpgsign", "false"),
                     ("commit", "-q", "--allow-empty", "-m", "Base")):
            subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True)
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=self.repo,
                                env=self.env, check=True, capture_output=True, text=True).stdout.strip()
        self.queue_dir = Path(common) / "dev-loop" / "suite-queue"
        self.procs: dict[str, subprocess.Popen] = {}
        test.addCleanup(self.stop)

    def spawn(self, name: str, script: str) -> subprocess.Popen:
        out = open(self.root / f"out-{name}.log", "w")
        self.test.addCleanup(out.close)
        proc = subprocess.Popen(["bash", "-c", script, "bash", str(SUITE_LOCK), str(self.root), name],
                                cwd=self.repo, env=self.env, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, start_new_session=True)
        self.procs[name] = proc
        return proc

    def hold(self) -> None:
        self.spawn("holder", HOLD)
        self.until(lambda: (self.root / "held").exists(), "the holder never took the lock")

    def waiter(self, name: str) -> None:
        self.spawn(name, WORK)
        self.until(lambda: self.wait_line(name) is not None, f"waiter {name} printed no wait line")

    def wait_line(self, name: str) -> str | None:
        path = self.root / f"out-{name}.log"
        lines = [line.strip() for line in path.read_text().splitlines()] if path.exists() else []
        found = [line for line in lines if line.startswith(WAIT)]
        return found[0] if found else None

    def order(self) -> list[str]:
        path = self.root / "order.log"
        return [line.strip() for line in path.read_text().splitlines() if line.strip()] if path.exists() else []

    def release(self) -> None:
        (self.root / "release").write_text("")

    def kill(self, name: str) -> None:
        os.killpg(self.procs[name].pid, signal.SIGKILL)
        self.procs[name].wait(timeout=10)

    def until(self, ready, why: str, timeout: float = 20) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if ready():
                return
            time.sleep(0.05)
        raise AssertionError(why)

    def finish(self, names: tuple[str, ...], timeout: float = 30) -> None:
        for name in names:
            try:
                self.procs[name].wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                raise AssertionError(f"waiter {name} did not end")

    def tickets(self) -> list[str]:
        return sorted(os.listdir(self.queue_dir)) if self.queue_dir.is_dir() else []

    def stop(self) -> None:
        self.release()
        for proc in self.procs.values():
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
                proc.wait(timeout=10)


class GateQueueTest(unittest.TestCase):
    longMessage = False
    maxDiff = 0

    def test_flow4_gate_queue(self) -> None:
        """F4: three waiters take the lock in arrival order; a killed waiter is skipped. O14, O15, O16, O17."""
        with self.subTest(case="three waiters"):
            q = Queue(self)
            q.hold()
            for name in ("A", "B", "C"):
                q.waiter(name)
            places = {name: q.wait_line(name) for name in ("A", "B", "C")}
            q.release()
            q.finish(("holder", "A", "B", "C"))
            with self.subTest(oracle=14):
                self.assertEqual(q.order(), ["A start", "A end", "B start", "B end", "C start", "C end"],
                                 msg=f"lock order: {q.order()}")
            with self.subTest(oracle=16):
                for n, name in enumerate(("A", "B", "C"), 1):
                    self.assertTrue(str(places[name]).endswith(f"(queue place {n})"),
                                    msg=f"wait line of {name}: {places[name]}")
            with self.subTest(oracle=17):
                self.assertEqual(q.tickets(), [], msg=f"tickets left: {q.tickets()}")

        with self.subTest(case="a killed waiter", oracle=15):
            q = Queue(self)
            q.hold()
            for name in ("A", "B", "C"):
                q.waiter(name)
            q.kill("B")
            q.release()
            seen: dict[str, float] = {}

            def c_started() -> bool:
                for line in q.order():
                    seen.setdefault(line, time.time())
                return "C start" in seen

            q.until(c_started, "C never took the lock", timeout=30)
            q.finish(("holder", "A", "C"))
            self.assertEqual(q.order(), ["A start", "A end", "C start", "C end"], msg=f"lock order: {q.order()}")
            self.assertLess(seen["C start"] - seen["A end"], 3.0, msg="C waited after A released the lock")


if __name__ == "__main__":
    unittest.main()
