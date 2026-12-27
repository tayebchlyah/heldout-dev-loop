"""Tests for build_run/supervise.py: the supervisor of one build run, from preparation to its result."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
from pathlib import Path
from unittest import mock

import support  # noqa: F401
from build_fixtures import HANG_SECONDS, BuildSandbox, record
from build_run import child, prepare, queue, route, runs, supervise, targets
from test_devloop import git

URL = "https://github.com/o/r/pull/5"


class SuperviseTests(BuildSandbox):
    def setUp(self) -> None:
        super().setUp()
        paths = runs.repo_paths(self.repo)
        assert paths is not None
        self.main, self.common = paths

    def prepared(self, target: str, harness: str = "claude", ready: bool = True, **extra: object) -> str:
        with mock.patch.dict("os.environ", self.env, clear=True):
            unit = targets.resolve(self.main, self.notes, [(target, harness)], {}, False)[0]
            if ready and unit["kind"] == "slice" and not extra.get("no_issue"):
                unit["issue"] = prepare.create_issue(self.main, prepare.slice_view(self.main, target))
            run = runs.allocate(self.common, self.main, prepare.run_base(unit["issue"], unit["slug"]))
            data = {"state": "running", "jobs": 3, "stall": 20, "timeout": None, "model": None, "effort": "medium",
                    "harness": harness, "account": "default", "depends_on": [], "no_issue": False, "worktree": None,
                    **unit, **extra}
            folder = runs.create(self.common, run, data)
            if ready:
                runs.update(folder, **prepare.prepare(self.main, {**data, "run": run}))
        return run

    def supervise(self, run: str, env: dict | None = None) -> int:
        folder = runs.folder(self.common, run)
        proc = subprocess.Popen(
            [sys.executable, str(prepare.DEVLOOP), "build", "_supervise", run, "--repo", str(self.repo)],
            cwd=self.repo, env=env or child.child_env(self.env, folder, 3), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        try:
            out, err = proc.communicate(timeout=HANG_SECONDS)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            self.fail(f"supervisor of {run} did not end within {HANG_SECONDS} s")
        self.assertEqual(proc.returncode, 0, err)
        return proc.returncode

    def pause_note(self, run: str) -> Path:
        tree = Path(self.run_json(run)["worktree"])
        return Path(git(tree, "rev-parse", "--absolute-git-dir").strip()) / "dev-loop" / "pause.json"

    def test_merged_pr_gives_merged_and_cleans_up_slow(self) -> None:
        self.plan({"pr": {"state": "MERGED", "url": URL}, "last": "all done"})
        run = self.prepared("G1")
        self.assertEqual(run, "101-first-slice")
        tree = Path(self.run_json(run)["worktree"])
        self.supervise(run)
        data = self.run_json(run)
        self.assertEqual((data["result"], data["pr"], data["report"], data["session"]), ("merged", URL, "all done", "s-0"))
        self.assertEqual(data["state"], "ended")
        self.assertFalse(tree.exists())
        refs = subprocess.run(["git", "-C", str(self.repo), "show-ref", "--verify", "refs/heads/fix/101-first-slice"],
                              capture_output=True, stdin=subprocess.DEVNULL)
        self.assertNotEqual(refs.returncode, 0)
        self.assertFalse(list((self.repo / ".git").glob("worktrees/*/dev-loop/pause.json")))

    def test_open_pr_gives_pr_waiting_with_reasons(self) -> None:
        self.plan({"pr": {"state": "OPEN", "url": URL}})
        run = self.prepared("G1", no_issue=True)
        self.supervise(run)
        data = self.run_json(run)
        self.assertEqual((data["result"], data["pr"]), ("pr-waiting", URL))
        self.assertIsInstance(data["reasons"], list)
        self.assertTrue(data["reasons"])
        self.assertNotIn("merge-check-failed", [r.get("reason") for r in data["reasons"]])
        self.assertFalse(self.pause_note(run).exists())

    def check_pause(self, exit_code: int, result: str) -> None:
        self.plan({"exit": exit_code})
        run = self.prepared("G1")
        self.supervise(run)
        data = self.run_json(run)
        self.assertEqual((data["result"], data["exit"], data["report"], data["pr"]), (result, exit_code, "done", None))
        note = json.loads(self.pause_note(run).read_text())
        self.assertEqual((note["harness"], note["session"], note["feature"]), ("claude", "s-0", "101-first-slice"))
        self.assertEqual(note["next"], f"devloop build resume {run}")
        self.assertEqual(note["intent"], f"build run {run} ended: {result}")
        self.assertEqual(note["open"], child.resume_brief("slice", "G1", run, 101))

    def test_no_pr_and_exit_0_gives_stopped_and_a_pause_note(self) -> None:
        self.check_pause(0, "stopped")

    def test_no_pr_and_exit_3_gives_failed_and_a_pause_note(self) -> None:
        self.check_pause(3, "failed")

    def test_words_never_make_a_merge(self) -> None:
        self.plan({"last": "PR merged"})
        run = self.prepared("G1", no_issue=True)
        self.supervise(run)
        data = self.run_json(run)
        self.assertEqual((data["result"], data["report"]), ("stopped", "PR merged"))

    def test_gh_failure_is_reported_not_merged(self) -> None:
        self.plan({"pr": {"state": "MERGED", "url": URL}})
        run = self.prepared("G1", no_issue=True)
        self.fail_gh()
        self.supervise(run)
        data = self.run_json(run)
        self.assertEqual((data["result"], data["pr"]), ("stopped", None))
        self.assertEqual(data["reasons"], [{"reason": "gh-failed", "line": "network down"}])

    def test_a_bad_session_from_the_child_is_refused_and_not_saved(self) -> None:
        for session, target in (("--x", "G1"), (123, "G2")):
            with self.subTest(session=session):
                self.plan({"session": session, "sleep": 5})
                run = self.prepared(target, no_issue=True)
                before = len(self.invocations())
                self.supervise(run)
                data = self.run_json(run)
                self.assertEqual((data["state"], data["result"], data["report"]), ("ended", "failed", "refused: bad session"))
                self.assertIsNone(data.get("session"))
                self.assertEqual(len(self.invocations()), before + 1)

    def test_a_dash_nudge_message_is_refused_before_a_launch(self) -> None:
        self.plan({"exit": 0})
        run = self.prepared("G1", no_issue=True)
        (self.run_folder(run) / "nudge.json").write_text(json.dumps({"message": "--dangerously-skip-permissions"}))
        self.supervise(run)
        data = self.run_json(run)
        self.assertEqual((data["result"], data["report"]), ("failed", "refused: message starts with -"))
        self.assertEqual(len(self.invocations()), 1)

    def test_a_dash_resume_prompt_is_refused_before_a_launch(self) -> None:
        run = self.prepared("G1", no_issue=True, resume={"harness": "claude", "mode": "new", "prompt": "-p x"})
        self.supervise(run)
        data = self.run_json(run)
        self.assertEqual((data["result"], data["report"]), ("failed", "refused: message starts with -"))
        self.assertEqual(self.invocations(), [])

    def test_a_codex_worktree_git_dir_outside_or_of_another_run_is_refused(self) -> None:
        other = self.root / "other"
        git(self.root, "init", "-q", str(other))
        git(self.repo, "worktree", "add", "-q", "-b", "fix/sib", str(self.repo / ".claude" / "worktrees" / "sib"))
        self.spec("gamma")
        cases = (("outside", "G1", other / ".git"), ("sibling", "G2", self.common / "worktrees" / "sib"),
                 ("broken", "gamma", self.root / "nope"))
        for label, target, gitdir in cases:
            with self.subTest(label):
                run = self.prepared(target, harness="codex", no_issue=True)
                (Path(self.run_json(run)["worktree"]) / ".git").write_text(f"gitdir: {gitdir}\n")
                self.supervise(run)
                data = self.run_json(run)
                self.assertEqual(data["result"], "failed")
                self.assertTrue(data["report"].startswith("bad worktree git dir:"), data["report"])
                self.assertFalse([i for i in self.invocations() if i["name"] == "codex"])

    def test_a_codex_worktree_git_dir_link_to_a_sibling_is_refused(self) -> None:
        sib = self.repo / ".claude" / "worktrees" / "sib"
        git(self.repo, "worktree", "add", "-q", "-b", "fix/sib", str(sib))
        run = self.prepared("G1", harness="codex", no_issue=True)
        dot = Path(self.run_json(run)["worktree"]) / ".git"
        dot.unlink()
        dot.symlink_to(sib / ".git")
        self.supervise(run)
        data = self.run_json(run)
        self.assertEqual(data["result"], "failed")
        self.assertTrue(data["report"].startswith("bad worktree git dir:"), data["report"])
        self.assertFalse([i for i in self.invocations() if i["name"] == "codex"])

    def test_a_codex_worktree_with_a_relative_gitdir_file_gets_its_grants(self) -> None:
        version = re.search(r"(\d+)\.(\d+)", git(self.repo, "version"))
        if (int(version[1]), int(version[2])) < (2, 48):
            self.skipTest("git older than 2.48 has no worktree.useRelativePaths")
        git(self.repo, "config", "worktree.useRelativePaths", "true")
        self.plan({"exit": 0})
        run = self.prepared("G1", harness="codex", no_issue=True)
        tree = Path(self.run_json(run)["worktree"])
        gitdir = Path(git(tree, "rev-parse", "--absolute-git-dir").strip())
        self.assertFalse(Path((gitdir / "gitdir").read_text().strip()).is_absolute())
        self.supervise(run)
        self.assertEqual(self.run_json(run)["report"], "done")
        self.assertTrue([i for i in self.invocations() if i["name"] == "codex"])

    def test_a_codex_child_gets_the_kit_grants_only(self) -> None:
        self.plan({"exit": 0})
        run = self.prepared("G1", harness="codex", no_issue=True)
        self.supervise(run)
        argv = self.invocations()[0]["argv"]
        grants = [argv[i + 1] for i, a in enumerate(argv) if a == "--add-dir"]
        want = [self.common / p for p in ("objects", "refs", "logs", "dev-loop")] + [self.common / "worktrees" / run]
        self.assertEqual([Path(g).resolve() for g in grants], [w.resolve() for w in want])
        self.assertFalse(any("dev-loop-host" in g for g in grants))

    def test_events_are_stamped_and_files_are_0600(self) -> None:
        self.plan({"tools": 2})
        run = self.prepared("G1", no_issue=True)
        self.supervise(run)
        folder = self.run_folder(run)
        records = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
        self.assertEqual([r["e"]["type"] for r in records], ["system", "assistant", "assistant", "result"])
        self.assertTrue(all(isinstance(r["t"], float) for r in records))
        for name in ("events.jsonl", "run.json", "stderr.log"):
            self.assertEqual((folder / name).stat().st_mode & 0o777, 0o600, name)
        data = self.run_json(run)
        self.assertTrue(data["started"] and data["child_started"] and isinstance(data["child_pid"], int))

    def test_timeout_ends_with_timeout_slow(self) -> None:
        self.plan({"sleep": 5})
        run = self.prepared("G1", no_issue=True, timeout=0.005)
        self.supervise(run)
        self.assertEqual(self.run_json(run)["result"], "timeout")

    def test_a_signal_during_the_first_argv_starts_no_child(self) -> None:
        sup = supervise._Supervisor(self.main, self.common, "x")

        def first(data: dict, worktree: Path) -> tuple[list[str], str]:
            sup.cancelled = True
            return ["claude"], "claude"

        with mock.patch.object(sup, "first_argv", side_effect=first), mock.patch.object(sup, "start_child") as start:
            got = sup.child_loop({"harness": "claude"}, Path("."), "b")
        start.assert_not_called()
        self.assertEqual(got, (None, False, "claude"))

    def test_codex_grant_uses_the_real_worktree_git_dir(self) -> None:
        stale = self.common / "worktrees" / "101-first-slice"
        stale.mkdir(parents=True)
        run = self.prepared("G1", "codex")
        self.supervise(run)
        tree = Path(self.run_json(run)["worktree"])
        real = git(tree, "rev-parse", "--absolute-git-dir").strip()
        self.assertTrue(real.endswith("101-first-slice1"))
        argv = [i for i in self.invocations() if i["name"] == "codex"][0]["argv"]
        grants = [argv[n + 1] for n, a in enumerate(argv) if a == "--add-dir"]
        self.assertIn(real, grants)
        self.assertNotIn(str(stale), grants)
        self.assertEqual(self.run_json(run)["report"], "done")
        self.assertEqual((self.run_folder(run) / "last.md").stat().st_mode & 0o777, 0o600)

    def test_queued_run_is_prepared_by_its_supervisor(self) -> None:
        run = self.prepared("G1", ready=False)
        self.supervise(run)
        data = self.run_json(run)
        self.assertEqual((data["issue"], data["branch"]), (101, "fix/101-first-slice"))
        self.assertTrue(Path(data["worktree"]).is_dir())
        self.assertEqual(self.invocations()[0]["cwd"], str(Path(data["worktree"]).resolve()))
        self.assertEqual(data["result"], "stopped")

    def supervise_here(self, run: str) -> int:
        for number in (signal.SIGINT, signal.SIGTERM):
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        env = child.child_env(self.env, runs.folder(self.common, run), 3)
        with mock.patch.dict("os.environ", env, clear=True), contextlib.redirect_stdout(io.StringIO()):
            return supervise.cmd_supervise(argparse.Namespace(run_id=run, repo=str(self.repo)))

    def script(self, text: str) -> mock._patch:
        path = self.root / "child.py"
        path.write_text(text)
        return mock.patch.object(child, "claude_argv", lambda *a, **k: [sys.executable, str(path), str(self.root)])

    def test_a_grandchild_holding_stdout_does_not_hang_the_end(self) -> None:
        run = self.prepared("G1", no_issue=True)
        with self.script(GRANDCHILD), mock.patch.object(supervise, "READER_GRACE_SECONDS", 0.1):
            self.addCleanup(self.kill_grandchild)
            self.supervise_here(run)
        data = self.run_json(run)
        self.assertEqual((data["state"], data["result"], data["session"]), ("ended", "stopped", "g-1"))

    def kill_grandchild(self) -> None:
        with contextlib.suppress(FileNotFoundError, ProcessLookupError):
            os.kill(int((self.root / "grandchild.pid").read_text()), signal.SIGKILL)

    def test_a_supervisor_error_ends_the_run_failed_and_promotes_the_queue(self) -> None:
        run = self.prepared("G1", no_issue=True)
        (self.run_folder(run) / "nudge.json").write_text("not json")
        runs.create(self.common, "queued-b", record())
        sleeper = [sys.executable, "-c", "import time; time.sleep(5)", "build", "_supervise", "queued-b"]
        with mock.patch.object(queue, "supervisor_argv", lambda main, name: sleeper):
            self.assertEqual(self.supervise_here(run), 0)
        data = self.run_json(run)
        self.assertEqual((data["state"], data["result"]), ("ended", "failed"))
        self.assertTrue(data["report"].startswith("supervisor error: "), data["report"])
        self.assertFalse((self.run_folder(run) / "nudge.json").exists())
        self.assertFalse(self.temp_folder(run).exists())
        self.assertEqual(self.run_json("queued-b")["state"], "running")
        self.assertEqual(json.loads(self.pause_note(run).read_text())["intent"], f"build run {run} ended: failed")

    def test_timeout_kills_a_child_that_ignores_sigint_and_sigterm(self) -> None:
        run = self.prepared("G1", no_issue=True, timeout=0.002)
        nudge = self.run_folder(run) / "nudge.json"
        nudge.write_text(json.dumps({"message": "late"}))
        with self.script(STUBBORN), mock.patch.multiple(supervise, POLL_SECONDS=0.05, STOP_GRACE_SECONDS=0.05):
            self.supervise_here(run)
        data = self.run_json(run)
        self.assertEqual((data["result"], data["exit"]), ("timeout", -signal.SIGKILL))
        self.assertFalse(nudge.exists())

    def test_the_temp_folder_is_gone_after_each_result(self) -> None:
        cases = (("stopped", {"exit": 0}), ("failed", {"exit": 1}), ("pr-waiting", {"pr": {"state": "OPEN", "url": URL}}))
        self.spec("alpha")
        for (result, step), target in zip(cases, ("G1", "G2", "alpha")):
            with self.subTest(result):
                self.plan(step)
                run = self.prepared(target, no_issue=True)
                self.supervise(run)
                self.assertEqual(self.run_json(run)["result"], result)
                self.assertEqual(self.invocations()[-1]["tmp_mode"], "0o700")
                self.assertFalse(self.temp_folder(run).exists())

    def test_a_leftover_entry_at_the_temp_path_is_replaced(self) -> None:
        for kind, target in (("file", "G1"), ("link", "G2")):
            with self.subTest(kind):
                run = self.prepared(target, no_issue=True)
                path = self.temp_folder(run)
                if kind == "file":
                    path.write_text("x")
                else:
                    outside = self.root / "outside"
                    outside.mkdir()
                    (outside / "keep.txt").write_text("k")
                    path.symlink_to(outside)
                self.supervise(run)
                last = self.invocations()[-1]
                self.assertEqual((last["tmp_mode"], last["tmp_entries"]), ("0o700", []))
                self.assertFalse(path.exists() or path.is_symlink())
                if kind == "link":
                    self.assertTrue((self.root / "outside" / "keep.txt").exists())

    def test_a_read_only_subfolder_of_the_temp_folder_is_removed(self) -> None:
        self.plan({"exit": 0})
        run = self.prepared("G1", no_issue=True)
        path = self.temp_folder(run)
        (path / "ro").mkdir(parents=True)
        (path / "ro" / "x").write_text("x")
        (path / "ro").chmod(0o555)
        try:
            self.supervise(run)
        finally:
            if (path / "ro").exists():
                (path / "ro").chmod(0o755)
        self.assertEqual(self.run_json(run)["result"], "stopped")
        self.assertFalse(path.exists())

    def test_open_up_never_changes_a_link_target(self) -> None:
        temp, outside = self.root / "t", self.root / "outside"
        (temp / "d").mkdir(parents=True)
        outside.mkdir()
        (outside / "f").write_text("x")
        os.chmod(outside / "f", 0o400)
        os.chmod(outside, 0o500)
        (temp / "file-link").symlink_to(outside / "f")
        real = os.scandir

        def swap(target):
            entries = list(real(target))
            if (temp / "d").is_dir() and not (temp / "d").is_symlink():
                (temp / "d").rmdir()
                (temp / "d").symlink_to(outside)
            return iter(entries)
        try:
            with mock.patch.object(supervise.os, "scandir", swap):
                supervise.open_up(temp)
            self.assertEqual(stat.S_IMODE((outside / "f").stat().st_mode), 0o400)
            self.assertEqual(stat.S_IMODE(outside.stat().st_mode), 0o500)
        finally:
            os.chmod(outside, 0o700)

    def test_open_up_opens_a_mode_0_top_folder_and_never_follows_a_link_there(self) -> None:
        temp, outside = self.root / "t0", self.root / "outside0"
        temp.mkdir()
        (temp / "f").write_text("x")
        os.chmod(temp, 0)
        self.addCleanup(lambda: temp.exists() and os.chmod(temp, 0o700))
        supervise.open_up(temp)
        shutil.rmtree(temp, ignore_errors=True)
        self.assertFalse(temp.exists())
        outside.mkdir()
        os.chmod(outside, 0o500)
        self.addCleanup(lambda: outside.exists() and os.chmod(outside, 0o700))
        link = self.root / "link0"
        link.symlink_to(outside)
        supervise.open_up(link)
        self.assertEqual(stat.S_IMODE(outside.stat().st_mode), 0o500)

    def test_a_record_that_goes_bad_under_a_running_child_stops_it_and_ends(self) -> None:
        run = self.prepared("G1", no_issue=True)
        record_path = self.run_folder(run) / "run.json"
        pid_path, fired = self.root / "child.pid", []
        text = ("import json, os, sys, time\n"
                f"open({str(pid_path)!r}, 'w').write(str(os.getpid()))\n"
                f"p = {str(record_path)!r}\n"
                "d = json.load(open(p))\nd['harness'] = 'bash'\njson.dump(d, open(p, 'w'))\n" + INIT +
                "time.sleep(300)\n")

        def watchdog() -> None:
            fired.append(1)
            with contextlib.suppress(OSError, ValueError):
                os.kill(int(pid_path.read_text()), signal.SIGKILL)

        timer = threading.Timer(HANG_SECONDS, watchdog)
        timer.start()
        self.addCleanup(timer.cancel)
        with self.script(text):
            self.assertEqual(self.supervise_here(run), 0)
        self.assertEqual(fired, [])

    def test_an_unreadable_temp_subfolder_keeps_the_result(self) -> None:
        self.plan({"exit": 0})
        run = self.prepared("G1", no_issue=True)
        path = self.temp_folder(run)
        (path / "w" / "x").mkdir(parents=True)
        (path / "w").chmod(0o300)
        self.addCleanup(shutil.rmtree, path, True)
        self.addCleanup(lambda: (path / "w").chmod(0o700) if (path / "w").exists() else None)
        self.supervise(run)
        self.assertEqual(self.run_json(run)["result"], "stopped")
        self.assertFalse(path.exists())

    def test_host_devloop_runs_get_the_expected_common_dir(self) -> None:
        log = self.root / "host-env.jsonl"
        recorder = self.root / "recorder.py"
        recorder.write_text("import json, os, sys\n"
                            f"open({str(log)!r}, 'a').write(json.dumps([sys.argv[1], os.environ.get('DEVLOOP_EXPECT_COMMON')]) + '\\n')\n"
                            "print(json.dumps({'reasons': []}))\n")
        self.spec("alpha")
        cases = (("G1", {"exit": 1}), ("G2", {"pr": {"state": "OPEN", "url": URL}}),
                 ("alpha", {"pr": {"state": "MERGED", "url": URL}}))
        for target, step in cases:
            with self.subTest(target):
                self.plan(step)
                run = self.prepared(target, no_issue=True)
                with mock.patch.object(supervise, "DEVLOOP", recorder):
                    self.supervise_here(run)
        rows = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual({name for name, _ in rows}, {"pause", "merge-check", "cleanup"})
        self.assertEqual({value for _, value in rows}, {str(self.common)})

    def test_a_missing_caller_temp_folder_is_made(self) -> None:
        self.plan({"exit": 0})
        run = self.prepared("G1", no_issue=True)
        path = self.temp_folder(run)
        path.parent.rmdir()
        self.supervise(run)
        self.assertEqual(self.invocations()[-1]["tmp_mode"], "0o700")
        self.assertEqual(self.run_json(run)["result"], "stopped")
        self.assertFalse(path.exists())

    def test_a_child_start_failure_leaves_no_temp_folder(self) -> None:
        run = self.prepared("G1", no_issue=True)
        with mock.patch.object(child, "claude_argv", lambda *a, **k: [str(self.root / "missing-binary")]):
            self.supervise_here(run)
        self.assertEqual(self.run_json(run)["result"], "failed")
        self.assertFalse(self.temp_folder(run).exists())

    def test_a_stop_ends_a_child_that_ignores_sigint_then_sigterm(self) -> None:
        sup = supervise._Supervisor(self.main, self.common, "x")
        sup.cancelled = True
        cases = {"term": "import signal, time\nsignal.signal(signal.SIGINT, signal.SIG_IGN)\n",
                 "kill": "import signal, time\nsignal.signal(signal.SIGINT, signal.SIG_IGN)\n"
                         "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"}
        for name, head in cases.items():
            with self.subTest(name):
                script = self.root / f"{name}.py"
                script.write_text(head + "print('up', flush=True)\ntime.sleep(30)\n")
                proc = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE)
                self.addCleanup(proc.stdout.close)
                self.addCleanup(proc.kill)
                proc.stdout.readline()
                with mock.patch.multiple(supervise, POLL_SECONDS=0.05, CANCEL_TERM_SECONDS=0.1, CANCEL_KILL_SECONDS=0.1):
                    sup.wait(proc, None, 0.0, lambda: None)
                expected = -signal.SIGTERM if name == "term" else -signal.SIGKILL
                self.assertEqual(proc.returncode, expected)

    def test_only_a_codex_child_gets_a_route(self) -> None:
        self.env.update(DEVLOOP_TEST_GATE_ROUTE="1", DEVLOOP_GATE_ROUTE="stale")
        for target, harness in (("G1", "codex"), ("G2", "claude")):
            self.supervise(self.prepared(target, harness, no_issue=True))
        codex, claude = self.invocations()
        value = json.loads(codex["env"]["DEVLOOP_GATE_ROUTE"])
        self.assertEqual(set(value), {"port", "token", "worktree"})
        self.assertRegex(value["token"], r"^[0-9a-f]{64}$")
        self.assertEqual(value["worktree"], str(Path(codex["cwd"]).resolve()))
        with self.assertRaises(ConnectionRefusedError):
            socket.create_connection(("127.0.0.1", value["port"]), timeout=5)
        self.assertNotIn("DEVLOOP_GATE_ROUTE", claude["env"])

    def test_no_route_on_another_platform_without_the_switch(self) -> None:
        self.env.pop("DEVLOOP_TEST_GATE_ROUTE", None)
        run = self.prepared("G1", "codex", no_issue=True)
        with mock.patch.object(route.sys, "platform", "linux"):
            self.supervise_here(run)
        self.assertNotIn("DEVLOOP_GATE_ROUTE", self.invocations()[0]["env"])

    def test_a_stop_or_a_timeout_closes_the_route_before_the_child_ends(self) -> None:
        code = ("import signal, time\nsignal.signal(signal.SIGINT, signal.SIG_IGN)\nprint('up', flush=True)\n"
                "time.sleep(0.4)\n")
        for name, cancelled, timeout in (("cancelled", True, None), ("timeout", False, 0.0)):
            with self.subTest(name):
                sup = supervise._Supervisor(self.main, self.common, "x")
                sup.cancelled = cancelled
                proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE)
                self.addCleanup(proc.stdout.close)
                self.addCleanup(proc.kill)
                proc.stdout.readline()
                seen = []
                sup.route = mock.Mock()
                sup.route.stop.side_effect = lambda: seen.append(proc.poll())
                with mock.patch.object(supervise, "POLL_SECONDS", 0.05):
                    sup.wait(proc, timeout, 0.0, lambda: None)
                self.assertIsNone(seen[0])

    def test_a_route_that_cannot_open_fails_the_run(self) -> None:
        self.env["DEVLOOP_TEST_GATE_ROUTE"] = "1"
        run = self.prepared("G1", "codex", no_issue=True)
        with mock.patch.object(route, "Route", side_effect=OSError("no port")):
            self.supervise_here(run)
        self.assertEqual((self.run_json(run)["result"], self.invocations()), ("failed", []))
        self.assertFalse(self.temp_folder(run).exists())

    def test_a_child_start_removes_the_last_message_file_of_the_one_before(self) -> None:
        folder = runs.create(self.common, "y", record(state="running"))
        (folder / "last.md").write_text("A")
        sup = supervise._Supervisor(self.main, self.common, "y")
        proc, reader, stop = sup.start_child([sys.executable, "-c", "pass"], self.root, [None], "claude")
        self.assertFalse((folder / "last.md").exists())
        proc.wait()
        stop.set()
        reader.join()
        proc.stdout.close()
        sup.drop_temp()

    def test_an_error_after_the_end_record_keeps_the_real_result(self) -> None:
        run = self.prepared("G1", no_issue=True)
        with mock.patch.object(supervise, "feature_slug", side_effect=RuntimeError("notes gone")):
            self.supervise_here(run)
        data = self.run_json(run)
        self.assertEqual((data["result"], data["report"]), ("stopped", "done"))

    def test_an_error_while_the_child_runs_kills_the_child(self) -> None:
        self.plan({"sleep": 5, "pr": {"state": "OPEN", "url": URL}})
        run = self.prepared("G1", no_issue=True)
        real = supervise._Supervisor.save

        def flaky(sup: object, **fields: object) -> dict:
            if "pr" in fields and "state" not in fields:
                raise OSError("disk full")
            return real(sup, **fields)

        with mock.patch.object(supervise._Supervisor, "save", flaky), \
                mock.patch.multiple(supervise, POLL_SECONDS=0.05, PR_POLL_SECONDS=0.2):
            self.supervise_here(run)
        data = self.run_json(run)
        self.assertEqual((data["result"], data["report"]), ("failed", "supervisor error: disk full"))
        with self.assertRaises(ProcessLookupError):
            os.kill(data["child_pid"], 0)


INIT ='print(json.dumps({"type": "system", "subtype": "init", "session_id": "g-1"}), flush=True)\n'
GRANDCHILD = ("import json, os, subprocess, sys\n"
              "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
              "open(os.path.join(sys.argv[1], 'grandchild.pid'), 'w').write(str(p.pid))\n" + INIT)
STUBBORN = ("import json, signal, time\n"
            "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n" + INIT + "time.sleep(30)\n")
