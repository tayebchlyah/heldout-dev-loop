"""Supervisor of one `devloop build` run (`build _supervise <run>`): preparation of a queued run, the headless child and
its stream events, timeout and nudge, the result, then the pause note or the cleanup, then the queue.

Public API: `POLL_SECONDS`, `PR_POLL_SECONDS`, `STOP_GRACE_SECONDS`, `result_of`, `cmd_supervise`.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import autonomy
from build_run import child, events, prepare, queue, runs
from status import feature_slug

POLL_SECONDS = 0.5
PR_POLL_SECONDS = 60
STOP_GRACE_SECONDS = 60
DEVLOOP = Path(__file__).resolve().parent.parent / "devloop.py"


def _first_line(*texts: str) -> str:
    return next((line.strip() for text in texts for line in text.splitlines() if line.strip()), "")


def _pr(main: Path, branch: str) -> tuple[dict | None, list[dict]]:
    try:
        done = subprocess.run(["gh", "pr", "view", branch, "--json", "state,url"], cwd=main, capture_output=True,
                              text=True, stdin=subprocess.DEVNULL)
    except OSError as exc:
        return None, [{"reason": "gh-failed", "line": str(exc)}]
    if done.returncode:
        if "no pull requests found" in done.stderr:
            return None, []
        return None, [{"reason": "gh-failed", "line": _first_line(done.stderr, done.stdout) or f"exit {done.returncode}"}]
    try:
        pr = json.loads(done.stdout)
    except ValueError:
        return None, [{"reason": "gh-failed", "line": _first_line(done.stdout)}]
    return (pr if isinstance(pr, dict) and pr.get("state") in ("MERGED", "OPEN") else None), []


def _merge_reasons(worktree: Path) -> list[dict]:
    done = subprocess.run([sys.executable, str(DEVLOOP), "merge-check", "--repo", str(worktree)], capture_output=True,
                          text=True, stdin=subprocess.DEVNULL)
    try:
        data = json.loads(done.stdout)
    except ValueError:
        data = None
    data = data if isinstance(data, dict) else {}
    if done.returncode == 0 and isinstance(data.get("reasons"), list):
        return data["reasons"]
    return [{"reason": "merge-check-failed",
             "error": data.get("error") or _first_line(done.stderr) or f"exit {done.returncode}"}]


def result_of(main: Path, worktree: Path | None, branch: str | None, exit_code: int | None, cancelled: bool,
              timed_out: bool) -> dict:
    pr, reasons = _pr(main, branch) if branch else (None, [])
    if pr and pr["state"] == "MERGED":
        result = "merged"
    elif cancelled:
        result = "cancelled"
    elif timed_out:
        result = "timeout"
    elif pr:
        result, reasons = "pr-waiting", _merge_reasons(worktree)
    else:
        result = "stopped" if exit_code == 0 else "failed"
    return {"result": result, "pr": pr.get("url") if pr else None, "reasons": reasons}


def _devloop(*args: str, cwd: Path) -> None:
    subprocess.run([sys.executable, str(DEVLOOP), *args], cwd=cwd, stdin=subprocess.DEVNULL, stdout=sys.stderr)


class _Supervisor:
    def __init__(self, main: Path, common: Path, run: str) -> None:
        self.main, self.common, self.run = main, common, run
        self.folder = runs.folder(common, run)
        self.guard = threading.Lock()
        self.cancelled = False
        self.grants: list[Path] | None = None

    def on_signal(self, signum: int, frame: object) -> None:
        self.cancelled = True

    def save(self, **fields: object) -> dict:
        with self.guard, runs.locked(self.common):
            return runs.update(self.folder, **fields)

    def codex_grants(self, worktree: Path) -> list[Path]:
        if self.grants is None:
            git_dir = subprocess.run(["git", "-C", str(worktree), "rev-parse", "--absolute-git-dir"], capture_output=True,
                                     text=True, stdin=subprocess.DEVNULL).stdout.strip()
            self.grants = child.codex_grants(self.common, Path(git_dir))
        return self.grants

    def fresh(self, harness: str, text: str, data: dict, worktree: Path) -> list[str]:
        if harness == "claude":
            return child.claude_argv(text, data.get("model"), data["effort"])
        return child.codex_argv(text, worktree, self.folder, data["effort"], data.get("model"), self.codex_grants(worktree))

    def same(self, harness: str, text: str, data: dict, worktree: Path, session: str) -> list[str]:
        if harness == "claude":
            return child.claude_argv(text, data.get("model"), data["effort"], session)
        return child.codex_resume_argv(session, text, self.folder, data["effort"], data.get("model"),
                                       self.codex_grants(worktree))

    def first_argv(self, data: dict, worktree: Path) -> tuple[list[str], str]:
        resume = data.get("resume")
        if not resume:
            harness = data["harness"]
            text = child.prompt(data["kind"], data["target"], harness, self.run, data.get("issue"), worktree)
            return self.fresh(harness, text, data, worktree), harness
        harness = resume["harness"]
        if resume["mode"] == "resume":
            _devloop("pause", "--clear", "--repo", str(worktree), cwd=worktree)
            argv = self.same(harness, resume["prompt"], data, worktree, data["session"])
        else:
            argv = self.fresh(harness, resume["prompt"], data, worktree)
        self.save(resume=None, harness=harness)
        return argv, harness

    def nudge_argv(self, message: str, data: dict, worktree: Path, harness: str) -> list[str]:
        session = (runs.read(self.folder) or {}).get("session")
        if harness == "claude" or data.get("account") == child.account(harness, os.environ):
            return self.same(harness, message, data, worktree, session)
        return self.fresh(harness, child.continue_prompt(harness, message), data, worktree)

    def read_events(self, proc: subprocess.Popen, known: list[str | None]) -> None:
        fd = os.open(self.folder / "events.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as out:
            for line in proc.stdout:
                if not line.strip():
                    continue
                record = events.stamp(line, time.time())
                out.write(record)
                out.flush()
                session = events.session_of(json.loads(record)["e"])
                if session and session != known[0]:
                    known[0] = session
                    self.save(session=session)

    def start_child(self, argv: list[str], worktree: Path, known: list[str | None]) -> tuple[subprocess.Popen, threading.Thread]:
        err = os.open(self.folder / "stderr.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            proc = subprocess.Popen(argv, cwd=worktree, env=dict(os.environ), stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=err, text=True)
        finally:
            os.close(err)
        reader = threading.Thread(target=self.read_events, args=(proc, known), daemon=True)
        reader.start()
        stamp = runs.now_iso()
        with self.guard, runs.locked(self.common):
            current = runs.read(self.folder) or {}
            runs.update(self.folder, child_pid=proc.pid, child_started=stamp, state="running",
                        started=current.get("started") or stamp)
        return proc, reader

    def wait(self, proc: subprocess.Popen, timeout: float | None, first_start: float, poll_pr: Callable[[], None]) -> bool:
        timed_out, sigint_at, termed, last_pr = False, None, False, time.monotonic()
        while True:
            try:
                proc.wait(timeout=POLL_SECONDS)
                return timed_out
            except subprocess.TimeoutExpired:
                pass
            now = time.monotonic()
            if timeout is not None and sigint_at is None and now - first_start > timeout * 60:
                timed_out, sigint_at = True, now
                proc.send_signal(signal.SIGINT)
            elif sigint_at is not None and not termed and now - sigint_at > STOP_GRACE_SECONDS:
                termed = True
                proc.terminate()
            if now - last_pr >= PR_POLL_SECONDS:
                last_pr = now
                poll_pr()

    def poll_pr(self, branch: str) -> None:
        pr, _ = _pr(self.main, branch)
        if pr:
            self.save(pr=pr.get("url"))

    def child_loop(self, data: dict, worktree: Path, branch: str) -> tuple[int | None, bool, str]:
        exit_code, timed_out, harness = None, False, data["harness"]
        launch = None if self.cancelled else self.first_argv(data, worktree)
        first_start = None
        known: list[str | None] = [data.get("session")]
        while launch is not None:
            argv, harness = launch
            try:
                proc, reader = self.start_child(argv, worktree, known)
            except OSError as exc:
                print(f"child start failed: {exc}", file=sys.stderr)
                return None, timed_out, harness
            first_start = first_start if first_start is not None else time.monotonic()
            timed_out = self.wait(proc, data.get("timeout"), first_start, lambda: self.poll_pr(branch))
            reader.join()
            exit_code, launch = proc.returncode, None
            nudge = self.folder / "nudge.json"
            if nudge.exists() and not self.cancelled and not timed_out:
                message = json.loads(nudge.read_text())["message"]
                nudge.unlink()
                launch = self.nudge_argv(message, data, worktree, harness), harness
        return exit_code, timed_out, harness

    def end(self, worktree: Path, branch: str, exit_code: int | None, timed_out: bool, harness: str) -> str:
        outcome = result_of(self.main, worktree, branch, exit_code, self.cancelled, timed_out)
        session = (runs.read(self.folder) or {}).get("session")
        transcript = autonomy.find_transcript(session, harness, os.environ, Path.home()) if session else None
        report = events.last_message(events.read(self.folder / "events.jsonl"), self.folder / "last.md")
        self.save(ended=runs.now_iso(), exit=exit_code, report=report, transcript=transcript, state="ended", **outcome)
        result = outcome["result"]
        if result == "merged":
            _devloop("cleanup", "--branch", branch, "--repo", str(self.main), cwd=self.main)
        elif result != "pr-waiting" and worktree.is_dir():
            extra = [*(["--session", session] if session else []), *(["--transcript", transcript] if transcript else [])]
            _devloop("pause", "--repo", str(worktree), "--feature", feature_slug(self.main, branch.rsplit("/", 1)[-1]),
                     "--harness", harness, *extra, "--intent", f"build run {self.run} ended: {result}",
                     "--next", f"devloop build resume {self.run}", cwd=worktree)
        return result


def cmd_supervise(args: argparse.Namespace) -> int:
    paths = runs.repo_paths(Path(args.repo))
    if paths is None:
        print(json.dumps({"error": f"not a git repository: {args.repo}"}))
        return 1
    main, common = paths
    sup = _Supervisor(main, common, args.run_id)
    signal.signal(signal.SIGINT, sup.on_signal)
    signal.signal(signal.SIGTERM, sup.on_signal)
    with runs.locked(common):
        data = runs.read(sup.folder)
        if data is None:
            print(json.dumps({"error": "unknown-run", "run": args.run_id}))
            return 1
        failure = None
        if not data.get("worktree"):
            try:
                data = runs.update(sup.folder, **prepare.prepare(main, data))
            except prepare.PrepError as exc:
                failure = str(exc)
                runs.update(sup.folder, state="ended", ended=runs.now_iso(), exit=None, result="failed", report=failure,
                            pr=None, reasons=[])
    if failure is None:
        worktree, branch = Path(data["worktree"]), data["branch"]
        exit_code, timed_out, harness = sup.child_loop(data, worktree, branch)
        result = sup.end(worktree, branch, exit_code, timed_out, harness)
    else:
        result = "failed"
    queue.promote(main, common, os.environ)
    print(json.dumps({"run": args.run_id, "result": result}))
    return 0
