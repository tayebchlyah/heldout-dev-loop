"""`devloop build nudge`, `resume` and `stop`: control of the build runs (reference/cli/build.md).

Public API: `TERM_WAIT_SECONDS`, `cmd_nudge`, `cmd_resume`, `cmd_stop`.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import time
from pathlib import Path

import autonomy
import models
from build_run import child, queue, runs, supervise
from devloop import emit

TERM_WAIT_SECONDS = 10
POLL_SECONDS = 0.1


def _bad_message(message: str | None) -> bool:
    return message is not None and (not message or message.startswith("-"))


def _load(args: argparse.Namespace) -> tuple[Path, Path, Path, dict] | tuple[None, None, None, dict]:
    paths = runs.repo_paths(Path(args.repo))
    if paths is None:
        return None, None, None, {"error": f"not a git repository: {args.repo}"}
    main, common = paths
    folder = runs.folder(common, args.run_id)
    data = runs.read(folder)
    if data is None:
        return None, None, None, {"error": "unknown-run", "run": args.run_id}
    return main, common, folder, data


def cmd_nudge(args: argparse.Namespace) -> int:
    if _bad_message(args.message):
        return emit({"error": "bad-message"}, 2)
    main, common, folder, data = _load(args)
    if main is None:
        return emit(data, 1)
    with runs.locked(common):
        data = runs.read(folder) or {}
        refusal = None
        if runs.effective(data).get("state") != "running":
            refusal = "not-running"
        elif not data.get("session"):
            refusal = "no-session"
        elif not runs.is_supervisor(data.get("supervisor_pid"), args.run_id):
            refusal = "not-supervisor"
        elif not runs.alive(data.get("child_pid")):
            refusal = "not-running"
        if refusal:
            return emit({"error": refusal, "run": args.run_id}, 1)
        fd = os.open(folder / "nudge.json", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(json.dumps({"message": args.message}))
        try:
            os.kill(data["child_pid"], signal.SIGINT)
        except ProcessLookupError:
            pass
    return emit({"run": args.run_id, "state": "running"}, 0)


def _mode(data: dict, harness: str, account: str) -> str:
    same = harness == data.get("harness") and data.get("session")
    return "resume" if same and (harness == "claude" or data.get("account") == account) else "new"


def cmd_resume(args: argparse.Namespace) -> int:
    if _bad_message(args.message):
        return emit({"error": "bad-message"}, 2)
    main, common, folder, data = _load(args)
    if main is None:
        return emit(data, 1)
    if runs.effective(data).get("state") != "ended" or runs.is_supervisor(data.get("supervisor_pid"), args.run_id):
        return emit({"error": "not-ended", "run": args.run_id}, 1)
    if not data.get("worktree") or not Path(data["worktree"]).is_dir():
        return emit({"error": "no-worktree", "run": args.run_id}, 1)
    harness = args.harness or data["harness"]
    lines = child.setup_failures(main, harness)
    if lines is not None:
        return emit({"error": "check-setup-failed", "harness": harness, "lines": lines}, 1)
    account = child.account(harness, os.environ)
    mode = _mode(data, harness, account)
    if mode == "resume":
        prompt = args.message or "continue"
    else:
        prompt = child.continue_prompt(data["kind"], data.get("target"), harness, args.message)
    role = {}
    if harness != data["harness"]:
        try:
            build = models.resolve(main, harness)["build"]
        except models.BadConfig as exc:
            return emit({"error": "bad-config", "file": exc.file, "detail": exc.detail}, 1)
        role = {"model": build["model"], "effort": build["effort"]}
    session, _ = autonomy.session_id(os.environ)
    with runs.locked(common):
        current = runs.read(folder) or {}
        if runs.effective(current).get("state") != "ended" or runs.is_supervisor(current.get("supervisor_pid"), args.run_id):
            return emit({"error": "not-ended", "run": args.run_id}, 1)
        (folder / "nudge.json").unlink(missing_ok=True)
        runs.update(folder, harness=harness, account=account, caller_session=session,
                    resume={"harness": harness, "mode": mode, "prompt": prompt}, state="running", supervisor_pid=None,
                    ended=None, exit=None, result=None, report=None, reasons=None, child_pid=None, **role)
        try:
            pid = queue.spawn(main, folder, args.run_id, child.child_env(os.environ, folder, current["jobs"]))
        except Exception as exc:
            runs.write(folder, current)
            return emit({"error": f"resume error: {exc}", "run": args.run_id}, 1)
        runs.update(folder, supervisor_pid=pid)
    return emit({"run": args.run_id, "state": "running"}, 0)


def _cancel(folder: Path, report: str) -> None:
    runs.update(folder, state="ended", ended=runs.now_iso(), result="cancelled", report=report, pr=None, reasons=[])


def _state(common: Path, run: str) -> str:
    return runs.effective(runs.read(runs.folder(common, run)) or {}).get("state", "ended")


def _wait(common: Path, pending: list[str], seconds: float) -> list[str]:
    deadline = time.monotonic() + seconds
    while pending and time.monotonic() < deadline:
        pending = [run for run in pending if _state(common, run) != "ended"]
        if pending:
            time.sleep(POLL_SECONDS)
    return pending


def _signal_group(pid: int, signum: int) -> None:
    try:
        os.killpg(pid, signum)
    except ProcessLookupError:
        pass


def cmd_stop(args: argparse.Namespace) -> int:
    paths = runs.repo_paths(Path(args.repo))
    if paths is None:
        return emit({"error": f"not a git repository: {args.repo}"}, 1)
    main, common = paths
    if args.all:
        names = [data["run"] for _, data in runs.all_runs(common)]
    elif runs.read(runs.folder(common, args.run_id)) is None:
        return emit({"error": "unknown-run", "run": args.run_id}, 1)
    else:
        names = [args.run_id]
    touched: list[str] = []
    leaders: dict[str, int] = {}
    refused: dict[str, str] = {}
    with runs.locked(common):
        for name in names:
            folder = runs.folder(common, name)
            data = runs.read(folder) or {}
            if data.get("state") == "queued":
                _cancel(folder, "stopped while queued")
                touched.append(name)
        for name in names:
            folder = runs.folder(common, name)
            data = runs.read(folder) or {}
            pid = data.get("supervisor_pid")
            if data.get("state") != "running" or data.get("ended"):
                continue
            touched.append(name)
            if pid is not None and not runs.alive(pid):
                _cancel(folder, "supervisor gone")
            elif runs.is_supervisor(pid, name):
                leaders[name] = pid
            else:
                refused[name] = "not-supervisor"
    queue.promote(main, common, os.environ)
    for pid in leaders.values():
        _signal_group(pid, signal.SIGINT)
    pending = _wait(common, list(leaders), supervise.STOP_GRACE_SECONDS)
    for name in pending:
        _signal_group(leaders[name], signal.SIGTERM)
    pending = _wait(common, pending, TERM_WAIT_SECONDS)
    with runs.locked(common):
        for name, pid in leaders.items():
            folder = runs.folder(common, name)
            if not runs.alive(pid) and (runs.read(folder) or {}).get("state") != "ended":
                _cancel(folder, "supervisor gone")
    rows = [{"run": name, "state": _state(common, name),
             **({"error": refused[name]} if name in refused else {})} for name in dict.fromkeys(touched)]
    if args.all:
        return emit({"runs": rows}, 1 if refused else 0)
    if not touched:
        return emit({"run": args.run_id, "state": _state(common, args.run_id)}, 0)
    return emit(rows[0], 1 if refused else 0)
