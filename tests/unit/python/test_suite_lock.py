#!/usr/bin/env python3
"""Tests for scripts/suite_lock.sh: one suite run at a time across the worktrees of a clone (#165)."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_devloop import git, put  # noqa: E402

from support import ROOT  # noqa: E402

LOCK = str(ROOT / "scripts" / "suite_lock.sh")
HOLD = '. "$0"; suite_lock || exit 9; echo held; read -r _'
TAKE = '. "$0"; suite_lock || exit 9; echo got'


def env() -> dict:
    return {k: v for k, v in os.environ.items() if k != "DEVLOOP_SUITE_LOCK_HELD"}


def wait_line(stream, want: str, limit: float = 20) -> str:
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        line = stream.readline()
        if line:
            return line.strip()
        time.sleep(0.05)
    raise AssertionError(f"no line {want!r} in {limit} s")


class SuiteLockTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.main = Path(tmp.name).resolve() / "main"
        self.main.mkdir()
        git(self.main, "init", "-q")
        put(self.main / "a.txt", "a\n")
        git(self.main, "add", "-A")
        git(self.main, "commit", "-q", "-m", "base")
        self.other = Path(tmp.name).resolve() / "other"
        git(self.main, "worktree", "add", "-q", "-b", "other", str(self.other))

    def hold(self, cwd: Path) -> subprocess.Popen:
        holder = subprocess.Popen(["bash", "-c", HOLD, LOCK], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, env=env())
        self.addCleanup(lambda: (holder.kill(), holder.communicate()))
        self.assertEqual(wait_line(holder.stdout, "held"), "held")
        return holder

    def spawn(self, script: str, *args: str) -> subprocess.Popen:
        proc = subprocess.Popen(["bash", "-c", script, LOCK, *args], cwd=self.other, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=env(), start_new_session=True)

        def stop() -> None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            proc.communicate()

        self.addCleanup(stop)
        return proc

    def test_a_second_worktree_waits_and_names_the_holder(self) -> None:
        holder = self.hold(self.main)
        taker = self.spawn(TAKE)
        self.assertEqual(wait_line(taker.stderr, "waiting"),
                         f"suite lock: waiting for the suite run in {self.main} (queue place 1)")
        time.sleep(0.5)
        self.assertIsNone(taker.poll())
        holder.communicate("\n", timeout=20)
        out, _ = taker.communicate(timeout=20)
        self.assertEqual((out, taker.returncode), ("got\n", 0))

    def test_a_denied_ps_waits_for_a_busy_lock(self) -> None:
        tools = self.main.parent / "tools"
        tools.mkdir()
        for name in ("git", "mkdir", "python3"):
            (tools / name).symlink_to(shutil.which(name))
        put(tools / "ps", "")
        holder = self.hold(self.main)
        taker = self.spawn(f"PATH='{tools}'; {TAKE}")
        self.assertEqual(wait_line(taker.stderr, "waiting"),
                         f"suite lock: waiting for the suite run in {self.main} (queue place 1)")
        holder.communicate("\n", timeout=20)
        out, err = taker.communicate(timeout=20)
        self.assertEqual((out, err, taker.returncode), ("got\n", "", 0))

    def waiter(self, name: str, order: Path) -> subprocess.Popen:
        return self.spawn('. "$0"; suite_lock || exit 9; echo "$1" >> "$2"; sleep 0.3', name, str(order))

    def queue_dir(self) -> Path:
        common = Path(git(self.main, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())
        return common / "dev-loop" / "suite-queue"

    def queued(self) -> list[str]:
        folder = self.queue_dir()
        return sorted(p.name for p in folder.iterdir()) if folder.exists() else []

    def test_waiters_take_the_lock_in_arrival_order(self) -> None:
        holder = self.hold(self.main)
        order = self.main.parent / "order.txt"
        waiters = []
        for name, place in (("A", 1), ("B", 2), ("C", 3)):
            waiters.append(self.waiter(name, order))
            self.assertTrue(wait_line(waiters[-1].stderr, "waiting").endswith(f"(queue place {place})"))
        holder.communicate("\n", timeout=20)
        for proc in waiters:
            proc.communicate(timeout=20)
            self.assertEqual(proc.returncode, 0)
        self.assertEqual(order.read_text(), "A\nB\nC\n")
        self.assertEqual(self.queued(), [])

    def test_a_killed_waiter_is_skipped(self) -> None:
        holder = self.hold(self.main)
        order = self.main.parent / "order.txt"
        waiters = []
        for name, place in (("A", 1), ("B", 2), ("C", 3)):
            waiters.append(self.waiter(name, order))
            self.assertTrue(wait_line(waiters[-1].stderr, "waiting").endswith(f"(queue place {place})"))
        os.killpg(waiters[1].pid, signal.SIGKILL)
        waiters[1].wait(timeout=20)
        holder.communicate("\n", timeout=20)
        for proc in (waiters[0], waiters[2]):
            proc.communicate(timeout=20)
            self.assertEqual(proc.returncode, 0)
        self.assertEqual(order.read_text(), "A\nC\n")

    def test_a_terminated_waiter_removes_its_ticket(self) -> None:
        self.hold(self.main)
        proc = self.waiter("A", self.main.parent / "order.txt")
        wait_line(proc.stderr, "waiting")
        os.killpg(proc.pid, signal.SIGTERM)
        deadline = time.monotonic() + 5
        while self.queued() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(self.queued(), [])

    def test_a_dead_ticket_is_removed(self) -> None:
        dead = subprocess.Popen(["true"])
        dead.wait()
        self.queue_dir().mkdir(parents=True)
        (self.queue_dir() / f"{1:020d}-{dead.pid}").write_text("x\n")
        holder = self.hold(self.main)
        taker = self.spawn(TAKE)
        self.assertTrue(wait_line(taker.stderr, "waiting").endswith("(queue place 1)"))
        holder.communicate("\n", timeout=20)
        out, _ = taker.communicate(timeout=20)
        self.assertEqual(out, "got\n")
        self.assertEqual(self.queued(), [])

    def session(self, *argv: str) -> subprocess.Popen:
        proc = subprocess.Popen(list(argv), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                start_new_session=True)

        def stop() -> None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            proc.communicate()

        self.addCleanup(stop)
        return proc

    def test_a_ticket_of_a_live_unrelated_process_without_a_lock_is_dead(self) -> None:
        other = self.session("sleep", "60")
        self.queue_dir().mkdir(parents=True)
        (self.queue_dir() / f"{1:020d}-{other.pid}").write_text("x\n")
        run = subprocess.run(["bash", "-c", TAKE, LOCK], cwd=self.other, capture_output=True, text=True,
                             env=env(), timeout=20)
        self.assertEqual((run.stdout, run.stderr, run.returncode), ("got\n", "", 0))
        self.assertEqual(self.queued(), [])

    def test_a_newcomer_behind_a_live_ticket_names_the_first_waiter(self) -> None:
        self.queue_dir().mkdir(parents=True)
        planted = self.session(
            sys.executable, "-c",
            "import fcntl, os, sys, time\n"
            "q = sys.argv[1] + '/.planting'\n"
            "f = open(q, 'w')\n"
            "f.write('/planted/worktree\\n')\n"
            "f.flush()\n"
            "fcntl.flock(f, fcntl.LOCK_EX)\n"
            "os.rename(q, sys.argv[1] + f'/{1:020d}-{os.getpid()}')\n"
            "print('ready', flush=True)\n"
            "time.sleep(60)\n",
            str(self.queue_dir()))
        self.assertEqual(wait_line(planted.stdout, "ready"), "ready")
        taker = self.spawn(TAKE)
        self.assertEqual(wait_line(taker.stderr, "waiting"),
                         "suite lock: waiting for the suite run in /planted/worktree (queue place 2)")

    def test_a_first_ticket_that_cannot_be_read_keeps_the_lock_holder_name(self) -> None:
        self.queue_dir().mkdir(parents=True)
        planted = self.session(
            sys.executable, "-c",
            "import fcntl, os, sys, time\n"
            "q = sys.argv[1] + '/.planting'\n"
            "os.mkdir(q)\n"
            "fd = os.open(q, os.O_RDONLY)\n"
            "fcntl.flock(fd, fcntl.LOCK_EX)\n"
            "os.rename(q, sys.argv[1] + f'/{1:020d}-{os.getpid()}')\n"
            "print('ready', flush=True)\n"
            "time.sleep(60)\n",
            str(self.queue_dir()))
        self.assertEqual(wait_line(planted.stdout, "ready"), "ready")
        taker = self.spawn(TAKE)
        self.assertEqual(wait_line(taker.stderr, "waiting"),
                         "suite lock: waiting for the suite run in an unknown worktree (queue place 2)")

    def test_a_waiter_whose_shell_is_killed_exits_and_removes_its_ticket(self) -> None:
        self.hold(self.main)
        proc = self.waiter("A", self.main.parent / "order.txt")
        wait_line(proc.stderr, "waiting")
        helper = int(subprocess.run(["pgrep", "-P", str(proc.pid)], capture_output=True, text=True).stdout.split()[0])
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=20)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                os.kill(helper, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        with self.assertRaises(ProcessLookupError):
            os.kill(helper, 0)
        self.assertEqual(self.queued(), [])

    def test_a_newcomer_does_not_jump_the_queue(self) -> None:
        holder = self.hold(self.main)
        order = self.main.parent / "order.txt"
        first = self.waiter("A", order)
        wait_line(first.stderr, "waiting")
        holder.communicate("\n", timeout=20)
        second = self.waiter("B", order)
        for proc in (first, second):
            proc.communicate(timeout=20)
            self.assertEqual(proc.returncode, 0)
        self.assertEqual(order.read_text(), "A\nB\n")

    @unittest.skipIf(os.geteuid() == 0, "root ignores file modes")
    def test_a_read_only_common_dir_still_takes_the_lock(self) -> None:
        subprocess.run(["bash", "-c", TAKE, LOCK], cwd=self.other, capture_output=True, text=True, env=env(),
                       timeout=20, check=True)
        folder = Path(git(self.main, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()) / "dev-loop"
        lock = folder / "suite.lock"
        lock.chmod(0o444)
        folder.chmod(0o555)
        self.addCleanup(lambda: (folder.chmod(0o755), lock.chmod(0o644)))
        holder = self.hold(self.main)
        taker = self.spawn(TAKE)
        self.assertEqual(wait_line(taker.stderr, "waiting"), f"suite lock: waiting for the suite run in {self.other}")
        holder.communicate("\n", timeout=20)
        out, _ = taker.communicate(timeout=20)
        self.assertEqual((out, taker.returncode), ("got\n", 0))

    @unittest.skipIf(os.geteuid() == 0, "root ignores file modes")
    def test_a_missing_lock_in_a_read_only_common_dir_takes_no_lock(self) -> None:
        common = Path(git(self.main, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())
        common.chmod(0o555)
        self.addCleanup(lambda: common.chmod(0o755))
        run = subprocess.run(["bash", "-c", TAKE, LOCK], cwd=self.other, capture_output=True, text=True,
                             env=env(), timeout=20)
        self.assertEqual((run.stdout, run.stderr, run.returncode), ("got\n", "", 0))

    def test_a_free_lock_is_taken_without_a_line(self) -> None:
        run = subprocess.run(["bash", "-c", TAKE, LOCK], cwd=self.other, capture_output=True, text=True,
                             env=env(), timeout=20)
        self.assertEqual((run.stdout, run.stderr, run.returncode), ("got\n", "", 0))
        lock = Path(git(self.main, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())
        top, pid = (lock / "dev-loop" / "suite.lock").read_text().splitlines()
        self.assertEqual(top, str(self.other))
        self.assertTrue(pid.isdigit(), pid)

    def test_a_run_under_the_holder_takes_no_lock_with_a_clean_env(self) -> None:
        script = ('. "$0"; suite_lock || exit 9; '
                  'env -u DEVLOOP_SUITE_LOCK_HELD bash -c \'. "$0"; suite_lock || exit 9; echo got\' "$0"')
        run = subprocess.run(["bash", "-c", script, LOCK], cwd=self.other, capture_output=True, text=True,
                             env=env(), timeout=20)
        self.assertEqual((run.stdout, run.stderr, run.returncode), ("got\n", "", 0))

    def run_script(self, name: str, skill: str, **extra: str) -> subprocess.CompletedProcess:
        repo = self.main
        for script in (name, "temp_leak.sh"):
            put(repo / "scripts" / script, (ROOT / "scripts" / script).read_text())
        put(repo / "tests" / "unit" / "python" / "test_dev_loop.py", skill)
        put(repo / "tests" / "unit" / "node" / "a.test.mjs", "")
        (repo / "node_modules" / "playwright").mkdir(parents=True, exist_ok=True)
        clean = {k: v for k, v in env().items() if k not in ("DEVLOOP_REPORT_DIR", "GATE_SCOPE")}
        return subprocess.run(["bash", f"scripts/{name}", "tests/unit/node"], cwd=repo, capture_output=True, text=True,
                              timeout=60, env={**clean, **extra})

    def test_gate_copied_alone_runs_with_no_lock(self) -> None:
        run = self.run_script("gate.sh", "print('SKILL-RAN')\n")
        self.assertIn("SKILL-RAN", run.stdout, run.stdout + run.stderr)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertFalse((self.main / ".git" / "dev-loop" / "suite.lock").exists())

    def test_the_suites_run_in_a_folder_under_tmpdir(self) -> None:
        tmpdir = self.main.parent / "sandbox tmp"
        tmpdir.mkdir()
        for name in ("gate.sh", "acceptance.sh"):
            with self.subTest(script=name):
                run = self.run_script(name, "import os\nprint('SUITE-TMP', os.path.dirname(os.environ['TMPDIR']))\n",
                                      TMPDIR=f"{tmpdir}/")
                self.assertIn(f"SUITE-TMP {tmpdir}\n", run.stdout, run.stdout + run.stderr)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertEqual(list(tmpdir.glob("dev-loop.*")), [])

    def test_a_failed_mktemp_stops_before_the_suites(self) -> None:
        for name in ("gate.sh", "acceptance.sh"):
            with self.subTest(script=name):
                run = self.run_script(name, "print('SKILL-RAN')\n", TMPDIR=str(self.main.parent / "missing"))
                self.assertIn("FAILED setup: mktemp", run.stdout, run.stdout + run.stderr)
                self.assertNotIn("SKILL-RAN", run.stdout)
                self.assertEqual(run.returncode, 1, run.stdout + run.stderr)

    def test_a_suite_with_no_exit_code_fails_the_gate(self) -> None:
        run = self.run_script("gate.sh", "import os, signal\nos.kill(os.getppid(), signal.SIGKILL)\n")
        self.assertIn("FAILED py: the suite left no exit code", run.stdout, run.stdout + run.stderr)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)

    def test_a_nested_run_takes_no_lock(self) -> None:
        self.hold(self.main)
        run = subprocess.run(["bash", "-c", TAKE, LOCK], cwd=self.other, capture_output=True, text=True,
                             env={**env(), "DEVLOOP_SUITE_LOCK_HELD": "1"}, timeout=20)
        self.assertEqual((run.stdout, run.stderr, run.returncode), ("got\n", "", 0))

    def test_outside_a_git_repo_no_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run = subprocess.run(["bash", "-c", TAKE, LOCK], cwd=tmp, capture_output=True, text=True,
                                 env=env(), timeout=20)
        self.assertEqual((run.stdout, run.returncode), ("got\n", 0), run.stderr)

    def test_a_child_left_running_keeps_no_lock_when_fd_9_is_closed(self) -> None:
        script = '. "$0"; suite_lock || exit 9; sleep 30 9>&- >/dev/null 2>&1 & echo $!'
        first = subprocess.run(["bash", "-c", script, LOCK], cwd=self.main, capture_output=True, text=True,
                               env=env(), timeout=20)
        self.addCleanup(lambda: subprocess.run(["kill", first.stdout.strip()], capture_output=True))
        run = subprocess.run(["bash", "-c", TAKE, LOCK], cwd=self.other, capture_output=True, text=True,
                             env=env(), timeout=20)
        self.assertEqual((run.stdout, run.stderr, run.returncode), ("got\n", "", 0))

    def test_gate_and_acceptance_take_the_lock_and_close_it_for_the_suites(self) -> None:
        for name, suites in (("gate.sh", 2), ("acceptance.sh", 2)):
            with self.subTest(script=name):
                text = (ROOT / "scripts" / name).read_text()
                self.assertIn(". scripts/suite_lock.sh\n", text)
                self.assertIn("suite_lock || exit 1\n", text)
                runs = [line for line in text.splitlines() if "test_dev_loop.py" in line or "node --test" in line]
                self.assertEqual(len(runs), suites, runs)
                for line in runs:
                    self.assertIn("9>&-", line)


if __name__ == "__main__":
    unittest.main()
