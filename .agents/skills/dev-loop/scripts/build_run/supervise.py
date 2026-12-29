"""Supervisor of one `devloop build` run (`build _supervise <run>`): preparation of a queued run, the headless child and
its stream events, timeout and nudge, the result, then the pause note or the cleanup, then the queue.

Public API: `POLL_SECONDS`, `PR_POLL_SECONDS`, `STOP_GRACE_SECONDS`, `READER_GRACE_SECONDS`, `READ_TICK_SECONDS`,
`Refused`, `result_of`, `cmd_supervise`.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import IO, Callable

import autonomy
from build_run import child, events, prepare, queue, route, runs
from gate_route import KEY
from status import feature_slug

POLL_SECONDS = 0.5
PR_POLL_SECONDS = 60
STOP_GRACE_SECONDS = 60
CANCEL_TERM_SECONDS = 60
CANCEL_KILL_SECONDS = 5
READER_GRACE_SECONDS = 2
READ_TICK_SECONDS = 0.1
DEVLOOP = Path(__file__).resolve().parent.parent / "devloop.py"
DASH = "refused: message starts with -"


class Refused(Exception):
    pass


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


def _expect(common: Path) -> dict:
    return {**os.environ, "DEVLOOP_EXPECT_COMMON": str(common)}


def _merge_reasons(worktree: Path, common: Path) -> list[dict]:
    done = subprocess.run([sys.executable, str(DEVLOOP), "merge-check", "--repo", str(worktree)], capture_output=True,
                          text=True, stdin=subprocess.DEVNULL, env=_expect(common))
    try:
        data = json.loads(done.stdout)
    except ValueError:
        data = None
    data = data if isinstance(data, dict) else {}
    if done.returncode == 0 and isinstance(data.get("reasons"), list):
        return data["reasons"]
    return [{"reason": "merge-check-failed",
             "error": data.get("error") or _first_line(done.stderr) or f"exit {done.returncode}"}]


def result_of(main: Path, common: Path, worktree: Path | None, branch: str | None, exit_code: int | None,
              cancelled: bool, timed_out: bool) -> dict:
    pr, reasons = _pr(main, branch) if branch else (None, [])
    if pr and pr["state"] == "MERGED":
        result = "merged"
    elif cancelled:
        result = "cancelled"
    elif timed_out:
        result = "timeout"
    elif pr:
        result, reasons = "pr-waiting", _merge_reasons(worktree, common)
    else:
        result = "stopped" if exit_code == 0 else "failed"
    return {"result": result, "pr": pr.get("url") if pr else None, "reasons": reasons}


def open_up(folder: Path) -> None:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with contextlib.suppress(OSError):
        try:
            fd = os.open(folder, flags)
        except PermissionError:
            os.chmod(folder, 0o700, follow_symlinks=False)
            fd = os.open(folder, flags)
        _open_fd(fd, flags)


def _open_fd(fd: int, flags: int) -> None:
    try:
        os.fchmod(fd, os.fstat(fd).st_mode | 0o700)
        for entry in list(os.scandir(fd)):
            if entry.is_dir(follow_symlinks=False):
                with contextlib.suppress(OSError, NotImplementedError):
                    _open_fd(_open_at(entry.name, fd, flags), flags)
    finally:
        os.close(fd)


def _open_at(name: str, parent: int, flags: int) -> int:
    try:
        return os.open(name, flags, dir_fd=parent)
    except PermissionError:
        os.chmod(name, 0o700, dir_fd=parent, follow_symlinks=False)
        return os.open(name, flags, dir_fd=parent)


def _devloop(*args: str, cwd: Path, common: Path) -> None:
    subprocess.run([sys.executable, str(DEVLOOP), *args], cwd=cwd, stdin=subprocess.DEVNULL, stdout=sys.stderr,
                   env=_expect(common))


class _Supervisor:
    def __init__(self, main: Path, common: Path, run: str) -> None:
        self.main, self.common, self.run = main, common, run
        self.folder = runs.folder(common, run)
        self.temp = child.temp_folder(os.environ, common, run)
        self.guard = threading.Lock()
        self.cancelled = False
        self.grants: list[Path] | None = None
        self.child: subprocess.Popen | None = None
        self.route: route.Route | None = None
        self.result: str | None = None
        self.refusal: str | None = None

    def on_signal(self, signum: int, frame: object) -> None:
        self.cancelled = True

    def save(self, **fields: object) -> dict:
        with self.guard, runs.locked(self.common):
            return runs.update(self.folder, **fields)

    def codex_grants(self, worktree: Path) -> list[Path]:
        if self.grants is None:
            done = subprocess.run(["git", "-C", str(worktree), "rev-parse", "--absolute-git-dir"], capture_output=True,
                                  text=True, stdin=subprocess.DEVNULL)
            git_dir = done.stdout.strip()
            if not (done.returncode == 0 and git_dir and self.own_git_dir(Path(git_dir), worktree)):
                raise Refused(f"bad worktree git dir: {git_dir}")
            self.grants = child.codex_grants(self.common, Path(git_dir))
        return self.grants

    def own_git_dir(self, git_dir: Path, worktree: Path) -> bool:
        if git_dir.resolve().parent != (self.common / "worktrees").resolve():
            return False
        try:
            back = (git_dir / "gitdir").read_text().strip()
        except OSError:
            return False
        dot = worktree.resolve() / ".git"
        return not os.path.islink(dot) and (git_dir / back).resolve() == dot

    def fresh(self, harness: str, text: str, data: dict, worktree: Path) -> list[str]:
        if harness == "claude":
            return child.claude_argv(text, data.get("model"), data.get("effort"))
        return child.codex_argv(text, worktree, self.folder, data.get("effort"), data.get("model"), self.codex_grants(worktree))

    def same(self, harness: str, text: str, data: dict, worktree: Path, session: str) -> list[str]:
        if harness == "claude":
            return child.claude_argv(text, data.get("model"), data.get("effort"), session)
        return child.codex_resume_argv(session, text, self.folder, data.get("effort"), data.get("model"),
                                       self.codex_grants(worktree))

    def first_argv(self, data: dict, worktree: Path) -> tuple[list[str], str]:
        resume = data.get("resume")
        if not resume:
            harness = data["harness"]
            text = child.prompt(data["kind"], data["target"], harness, self.run, data.get("issue"), worktree)
            return self.fresh(harness, text, data, worktree), harness
        harness = resume["harness"]
        if str(resume.get("prompt", "")).startswith("-"):
            raise Refused(DASH)
        if resume["mode"] == "resume":
            _devloop("pause", "--clear", "--repo", str(worktree), cwd=worktree, common=self.common)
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

    def record(self, out: IO[str], line: bytes, known: list[str | None]) -> None:
        text = line.decode(errors="replace")
        if not text.strip():
            return
        record = events.stamp(text, time.time())
        out.write(record)
        out.flush()
        session = events.session_of(json.loads(record)["e"])
        if session is not None and not (isinstance(session, str) and runs.SESSION_RE.fullmatch(session)):
            self.refuse("refused: bad session")
        elif session and session != known[0]:
            known[0] = session
            try:
                self.save(session=session)
            except runs.BadRecord:
                self.refuse("refused: bad record")

    def refuse(self, reason: str) -> None:
        if self.refusal is None:
            self.refusal, self.cancelled = reason, True
            if self.child is not None:
                self.child.send_signal(signal.SIGINT)

    def read_events(self, proc: subprocess.Popen, known: list[str | None], stop: threading.Event) -> None:
        source, rest = proc.stdout.fileno(), b""
        fd = os.open(self.folder / "events.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as out:
            while not stop.is_set():
                if not select.select([source], [], [], READ_TICK_SECONDS)[0]:
                    continue
                chunk = os.read(source, 65536)
                if not chunk:
                    break
                *lines, rest = (rest + chunk).split(b"\n")
                for line in lines:
                    self.record(out, line, known)
            self.record(out, rest, known)

    def drop_temp(self) -> None:
        if self.temp.is_symlink() or not self.temp.is_dir():
            self.temp.unlink(missing_ok=True)
        else:
            open_up(self.temp)
            shutil.rmtree(self.temp, ignore_errors=True)

    def close_route(self) -> None:
        if self.route is not None:
            self.route.stop()
            self.route.join()
            self.route = None

    def start_child(self, argv: list[str], worktree: Path, known: list[str | None],
                    harness: str) -> tuple[subprocess.Popen, threading.Thread, threading.Event]:
        (self.folder / "last.md").unlink(missing_ok=True)
        self.drop_temp()
        self.temp.mkdir(mode=0o700, parents=True)
        os.chmod(self.temp, 0o700)
        err = os.open(self.folder / "stderr.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        env = child.session_env(os.environ, self.temp)
        try:
            if harness == "codex" and route.wanted(os.environ):
                self.route = route.Route(self.main, worktree, env)
                env = {**env, KEY: self.route.value}
            proc = subprocess.Popen(argv, cwd=worktree, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=err)
        except OSError:
            self.close_route()
            self.drop_temp()
            raise
        finally:
            os.close(err)
        self.child = proc
        stop = threading.Event()
        reader = threading.Thread(target=self.read_events, args=(proc, known, stop), daemon=True)
        reader.start()
        stamp = runs.now_iso()
        with self.guard, runs.locked(self.common):
            current = runs.read(self.folder) or {}
            runs.update(self.folder, child_pid=proc.pid, child_started=stamp, state="running",
                        started=current.get("started") or stamp)
        return proc, reader, stop

    def wait(self, proc: subprocess.Popen, timeout: float | None, first_start: float, poll_pr: Callable[[], None]) -> bool:
        escalation = [signal.SIGINT, signal.SIGTERM, signal.SIGKILL]
        timed_out, signalled_at, last_pr = False, 0.0, time.monotonic()
        cancel_at, cancel_steps = None, [(CANCEL_TERM_SECONDS, signal.SIGTERM), (CANCEL_KILL_SECONDS, signal.SIGKILL)]
        while True:
            try:
                proc.wait(timeout=POLL_SECONDS)
                return timed_out
            except subprocess.TimeoutExpired:
                pass
            now = time.monotonic()
            if self.cancelled and cancel_at is None:
                cancel_at = now
            if cancel_at is not None and cancel_steps and now - cancel_at > cancel_steps[0][0]:
                cancel_at = now
                proc.send_signal(cancel_steps.pop(0)[1])
            due = (not timed_out and timeout is not None and now - first_start > timeout * 60) or (
                timed_out and escalation and now - signalled_at > STOP_GRACE_SECONDS)
            if due and not self.cancelled:
                timed_out, signalled_at = True, now
                proc.send_signal(escalation.pop(0))
            if self.route is not None and (self.cancelled or timed_out):
                self.route.stop()
            if now - last_pr >= PR_POLL_SECONDS:
                last_pr = now
                poll_pr()

    def poll_pr(self, branch: str) -> None:
        pr, _ = _pr(self.main, branch)
        if pr:
            self.save(pr=pr.get("url"))

    def child_loop(self, data: dict, worktree: Path, branch: str) -> tuple[int | None, bool, str]:
        exit_code, timed_out, harness = None, False, data["harness"]
        try:
            launch = None if self.cancelled else self.first_argv(data, worktree)
        except Refused as exc:
            self.refusal, launch = str(exc), None
        first_start = None
        known: list[str | None] = [data.get("session")]
        while launch is not None:
            argv, harness = launch
            if self.cancelled:
                break
            try:
                proc, reader, stop = self.start_child(argv, worktree, known, harness)
            except OSError as exc:
                print(f"child start failed: {exc}", file=sys.stderr)
                return None, timed_out, harness
            first_start = first_start if first_start is not None else time.monotonic()
            timed_out = self.wait(proc, data.get("timeout"), first_start, lambda: self.poll_pr(branch))
            self.close_route()
            reader.join(READER_GRACE_SECONDS)
            stop.set()
            reader.join()
            proc.stdout.close()
            self.drop_temp()
            with contextlib.suppress(FileNotFoundError):
                os.chmod(self.folder / "last.md", 0o600)
            exit_code, launch = proc.returncode, None
            nudge = self.folder / "nudge.json"
            if nudge.exists():
                text = nudge.read_text()
                nudge.unlink()
                if not self.cancelled and not timed_out:
                    message = json.loads(text)["message"]
                    try:
                        if str(message).startswith("-"):
                            raise Refused(DASH)
                        launch = self.nudge_argv(message, data, worktree, harness), harness
                    except Refused as exc:
                        self.refusal = str(exc)
        return exit_code, timed_out, harness

    def end(self, worktree: Path, branch: str, exit_code: int | None, timed_out: bool, harness: str) -> str:
        if self.refusal is not None:
            outcome, report = {"result": "failed", "pr": None, "reasons": []}, self.refusal
        else:
            outcome = result_of(self.main, self.common, worktree, branch, exit_code, self.cancelled, timed_out)
            report = events.last_message(events.read(self.folder / "events.jsonl"),
                                         self.folder / "last.md" if harness == "codex" else None)
        session = (runs.read(self.folder) or {}).get("session")
        transcript = autonomy.find_transcript(session, harness, os.environ, Path.home()) if session else None
        with contextlib.suppress(runs.BadRecord):
            self.save(ended=runs.now_iso(), exit=exit_code, report=report, transcript=transcript, state="ended",
                      **outcome)
        result = self.result = outcome["result"]
        if result == "merged":
            _devloop("cleanup", "--branch", branch, "--repo", str(self.main), cwd=self.main, common=self.common)
        elif result != "pr-waiting" and worktree.is_dir():
            self.pause_note(worktree, branch, harness, result, session, transcript)
        return result

    def pause_note(self, worktree: Path, branch: str, harness: str, result: str, session: str | None,
                   transcript: str | None) -> None:
        data = runs.read(self.folder) or {}
        extra = [*(["--session", session] if session else []), *(["--transcript", transcript] if transcript else [])]
        if data:
            extra += ["--open", child.resume_brief(data["kind"], data["target"], self.run, data.get("issue"))]
        _devloop("pause", "--repo", str(worktree), "--feature", feature_slug(self.main, branch.rsplit("/", 1)[-1]),
                 "--harness", harness, *extra, "--intent", f"build run {self.run} ended: {result}",
                 "--next", f"devloop build resume {self.run}", cwd=worktree, common=self.common)

    def life(self) -> str:
        with runs.locked(self.common):
            data = runs.read(self.folder) or {}
            if not data.get("worktree"):
                try:
                    data = runs.update(self.folder, **prepare.prepare(self.main, data))
                except prepare.PrepError as exc:
                    keep = {} if exc.issue is None else {"issue": exc.issue}
                    runs.update(self.folder, state="ended", ended=runs.now_iso(), exit=None, result="failed",
                                report=str(exc), pr=None, reasons=[], **keep)
                    return "failed"
        worktree, branch = Path(data["worktree"]), data["branch"]
        exit_code, timed_out, harness = self.child_loop(data, worktree, branch)
        return self.end(worktree, branch, exit_code, timed_out, harness)

    def give_up(self, exc: Exception) -> str:
        try:
            if self.child is not None and self.child.poll() is None:
                self.child.kill()
                self.child.wait(timeout=5)
            self.close_route()
            self.drop_temp()
            if self.result is not None:
                return self.result
            data = self.save(state="ended", ended=runs.now_iso(), exit=None, result="failed",
                             report=f"supervisor error: {exc}")
        except Exception:
            traceback.print_exc()
            return "failed"
        try:
            if data.get("worktree") and Path(data["worktree"]).is_dir():
                self.pause_note(Path(data["worktree"]), data["branch"], data["harness"], "failed", data.get("session"),
                                None)
        except Exception:
            traceback.print_exc()
        return "failed"


def cmd_supervise(args: argparse.Namespace) -> int:
    paths = runs.repo_paths(Path(args.repo))
    if paths is None:
        print(json.dumps({"error": f"not a git repository: {args.repo}"}))
        return 1
    main, common = paths
    sup = _Supervisor(main, common, args.run_id)
    if runs.read(sup.folder) is None:
        print(json.dumps({"error": "unknown-run", "run": args.run_id}))
        return 1
    signal.signal(signal.SIGINT, sup.on_signal)
    signal.signal(signal.SIGTERM, sup.on_signal)
    try:
        result = sup.life()
    except Exception as exc:
        traceback.print_exc()
        result = sup.give_up(exc)
    queue.promote(main, common, os.environ)
    print(json.dumps({"run": args.run_id, "result": result}))
    return 0
