"""`devloop build start`: checks every target, then under the builds lock makes the runs, prepares and starts the
immediate ones and queues the rest (reference/cli/build.md, `build start`).

Public API: `cmd_start`.
"""

from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

import autonomy
import models
import notes_path
from build_run import child, prepare, queue, runs, targets
from devloop import emit

ISSUE_RE = re.compile(r"([^=]+)=([0-9]+)")


def _usage(args: argparse.Namespace, named: list[tuple[str, str | None]]) -> tuple[str | None, dict[str, int]]:
    caller = child.caller_harness(os.environ)
    if any(not (h or args.harness or caller) for _, h in named):
        return "no harness: give <target>:<harness>, --harness, or run inside a harness session", {}
    names = {target for target, _ in named}
    issues = {}
    for raw in args.issue:
        match = ISSUE_RE.fullmatch(raw)
        if not match or match[1] not in names:
            return f"--issue {raw}: want <target>=<n> for a target of the call", {}
        issues[match[1]] = int(match[2])
    if issues and args.no_issue:
        return "--issue and --no-issue exclude each other", {}
    for option in ("model", "effort"):
        if getattr(args, option) is not None and not runs.option_free(getattr(args, option)):
            return f"--{option} {getattr(args, option)!r}: no whitespace, no leading dash", {}
    return None, issues


def _record(args: argparse.Namespace, unit: dict, issue: int | None, role: dict) -> dict:
    model = args.model if args.model is not None else role["model"]
    effort = args.effort if args.effort is not None else role["effort"]
    return {
        "state": "queued", "child_started": None, "jobs": args.jobs, "timeout": args.timeout, "stall": args.stall,
        "no_issue": args.no_issue, "depends_on": [], "resume": None, "target": unit["target"], "kind": unit["kind"],
        "slug": unit["slug"], "harness": unit["harness"], "issue": issue, "branch": None, "worktree": None,
        "model": model, "effort": effort, "account": child.account(unit["harness"], os.environ),
        "caller_session": autonomy.session_id(os.environ)[0], "supervisor_pid": None, "child_pid": None, "session": None,
        "title": unit["title"],
    }


def _fail(folder: Path, error: str) -> None:
    runs.update(folder, state="ended", ended=runs.now_iso(), exit=None, result="failed", report=error, pr=None, reasons=[])


def _issue(main: Path, target: str) -> tuple[int | None, str | None]:
    try:
        return prepare.create_issue(main, prepare.slice_view(main, target)), None
    except prepare.PrepError as exc:
        return None, str(exc)
    except Exception as exc:
        return None, f"start error: {exc}"


def _ready(main: Path, folder: Path, data: dict, jobs: int) -> str | None:
    try:
        runs.update(folder, **prepare.prepare(main, data))
    except prepare.PrepError as exc:
        if exc.issue is not None:
            runs.update(folder, issue=exc.issue)
        return str(exc)
    try:
        pid = queue.spawn(main, folder, data["run"], child.child_env(os.environ, folder, jobs))
    except OSError as exc:
        return f"supervisor start failed: {exc}"
    runs.update(folder, state="running", supervisor_pid=pid)
    return None


def _launch(main: Path, common: Path, args: argparse.Namespace, unit: dict, live: int, ids: dict[str, str],
            role: dict) -> dict:
    queued = bool(unit["depends_on"]) or live >= args.jobs
    issue, error = unit["issue"], None
    if not queued and unit["kind"] == "slice" and issue is None and not args.no_issue:
        issue, error = _issue(main, unit["target"])
    data = _record(args, unit, issue, role)
    run = runs.allocate(common, main, prepare.run_base(issue, unit["slug"]))
    folder = runs.create(common, run, data)
    ids[unit["target"]] = run
    if not queued and error is None:
        try:
            error = _ready(main, folder, {**data, "run": run}, args.jobs)
        except Exception as exc:
            error = f"start error: {exc}"
    if error is not None:
        _fail(folder, error)
    data = runs.read(folder) or data
    state = "queued" if queued else "failed" if error is not None else "starting"
    entry = {key: data[key] for key in ("target", "harness", "issue", "branch", "worktree", "account")}
    return {"run": run, **entry, "state": state, **({"error": error} if error is not None else {})}


def cmd_start(args: argparse.Namespace) -> int:
    paths = runs.repo_paths(Path(args.repo))
    if paths is None:
        return emit({"error": f"not a git repository: {args.repo}"}, 1)
    main, common = paths
    try:
        named = [targets.parse(raw) for raw in args.targets]
        seen = [target for target, _ in named]
        dup = next((target for target in seen if seen.count(target) > 1), None)
        if dup is not None:
            raise targets.BadTarget(dup, "duplicate")
    except targets.BadTarget as exc:
        return emit(exc.payload, 1)
    usage, issues = _usage(args, named)
    if usage:
        return emit({"error": usage}, 2)
    taken = targets.run_busy(common, seen)
    if taken:
        return emit(taken, 1)
    caller = child.caller_harness(os.environ)
    named = [(target, h or args.harness or caller) for target, h in named]
    try:
        notes = notes_path.resolve(Path(args.repo), os.environ, Path.home())
        units = targets.resolve(main, notes, named, issues, args.no_issue)
    except notes_path.NotesPathError as exc:
        return emit({"error": str(exc)}, 1)
    except targets.BadTarget as exc:
        return emit(targets.run_busy(common, seen) or exc.payload, 1)
    taken = targets.busy(main, common, units)
    if taken:
        return emit(taken, 1)
    for harness in dict.fromkeys(unit["harness"] for unit in units):
        lines = child.setup_failures(main, harness)
        if lines is not None:
            return emit({"error": "check-setup-failed", "harness": harness, "lines": lines}, 1)
    try:
        roles = {h: models.resolve(main, h)["build"] for h in dict.fromkeys(unit["harness"] for unit in units)}
    except models.BadConfig as exc:
        return emit({"error": "bad-config", "file": exc.file, "detail": exc.detail}, 1)
    with runs.locked(common):
        taken = targets.busy(main, common, units)
        if taken:
            return emit(taken, 1)
        ids: dict[str, str] = {}
        made = []
        for unit in units:
            live = sum(1 for _, data in runs.all_runs(common) if runs.effective(data).get("state") == "running")
            made.append(_launch(main, common, args, unit, live, ids, roles[unit["harness"]]))
        for unit, entry in zip(units, made):
            if unit["depends_on"]:
                runs.update(runs.folder(common, entry["run"]), depends_on=[ids[dep] for dep in unit["depends_on"]])
    queue.promote(main, common, os.environ)
    return emit({"runs": made}, 0)
