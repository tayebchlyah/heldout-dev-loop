"""`devloop build status`, `log` and `watch`: read-only views of the build runs (reference/cli/build.md).

Public API: `WATCH_SECONDS`, `row`, `changes`, `cmd_status`, `cmd_log`, `cmd_watch`.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import notes_path
import status
from build_run import events, runs
from devloop import emit

WATCH_SECONDS = 0.5
LIVE = ("running", "stalled")


def _notes(repo: Path) -> Path | None:
    try:
        return notes_path.resolve(repo, os.environ, Path.home())
    except notes_path.NotesPathError:
        return None


def _stage(main: Path, notes: Path | None, data: dict, state: str) -> int | str | None:
    if notes is None or state == "queued" or not data.get("branch"):
        return None
    try:
        slug = status.feature_slug(main, data["branch"].rsplit("/", 1)[-1])
        return status.detect_feature(main, slug, notes)["stage"]
    except Exception:
        return None


def row(main: Path, notes: Path | None, folder: Path, data: dict, now: float) -> dict:
    shown = runs.effective(data)
    idle = runs.idle_minutes(folder, data, now)
    state = runs.state_at(data, idle)
    return {
        "run": data.get("run", folder.name), "target": data.get("target"), "harness": data.get("harness"),
        "worktree": data.get("worktree"), "state": state, "stage": _stage(main, notes, data, state),
        "result": shown.get("result"), "report": shown.get("report"), "pr": shown.get("pr"),
        "reasons": shown.get("reasons"), "idle_minutes": idle,
        "session": data.get("session"), "account": data.get("account"),
    }


def changes(prev: dict | None, cur: dict, first: bool) -> list[dict]:
    state = cur["state"]
    before = "queued" if prev is None else prev["state"]
    head = {"run": cur["run"], "target": cur["target"]}
    found = []
    seen_ended = first and prev is None and state == "ended"
    if (state in LIVE and before in ("queued", "ended")) or (state == "ended" and before == "queued" and not seen_ended):
        found.append({"event": "started", **head, "harness": cur["harness"], "worktree": cur["worktree"]})
    if prev is not None and state in LIVE and before in LIVE:
        if prev["stage"] != cur["stage"]:
            found.append({"event": "stage", **head, "stage": cur["stage"]})
        if prev["pr"] != cur["pr"]:
            found.append({"event": "pr", **head, "pr": cur["pr"]})
    if state == "stalled" and before != "stalled":
        found.append({"event": "stalled", **head, "idle_minutes": cur["idle_minutes"]})
    if state == "ended" and before != "ended":
        found.append({"event": "ended", **head, **{k: cur[k] for k in ("result", "report", "pr", "reasons")}})
    return found


def _selected(common: Path, ids: list[str] | None) -> list[tuple[Path, dict]] | str:
    if not ids:
        return runs.all_runs(common)
    picked = []
    for run in ids:
        folder = runs.folder(common, run)
        data = runs.read(folder)
        if data is None:
            return run
        picked.append((folder, data))
    return picked


def _paths(args: argparse.Namespace) -> tuple[Path, Path] | None:
    return runs.repo_paths(Path(args.repo))


def cmd_status(args: argparse.Namespace) -> int:
    paths = _paths(args)
    if paths is None:
        return emit({"error": f"not a git repository: {args.repo}"}, 1)
    main, common = paths
    try:
        chosen = _selected(common, [args.run_id] if args.run_id else None)
    except ValueError as exc:
        return emit({"error": str(exc)}, 2)
    if isinstance(chosen, str):
        return emit({"error": "unknown-run", "run": chosen}, 1)
    now, notes = time.time(), _notes(Path(args.repo))
    if not args.run_id and not args.all:
        chosen = [(path, data) for path, data in chosen if runs.in_window(data, now)]
    return emit({"runs": [row(main, notes, path, data, now) for path, data in chosen]}, 0)


def cmd_log(args: argparse.Namespace) -> int:
    paths = _paths(args)
    if paths is None:
        return emit({"error": f"not a git repository: {args.repo}"}, 1)
    try:
        folder = runs.folder(paths[1], args.run_id)
    except ValueError as exc:
        return emit({"error": str(exc)}, 2)
    if runs.read(folder) is None:
        return emit({"error": "unknown-run", "run": args.run_id}, 1)
    return emit({"run": args.run_id, "lines": events.log_lines(events.read(folder / "events.jsonl"), args.lines)}, 0)


def cmd_watch(args: argparse.Namespace) -> int:
    paths = _paths(args)
    if paths is None:
        return emit({"error": f"not a git repository: {args.repo}"}, 1)
    main, common = paths
    try:
        chosen = _selected(common, args.run_id)
    except ValueError as exc:
        return emit({"error": str(exc)}, 2)
    if isinstance(chosen, str):
        return emit({"error": "unknown-run", "run": chosen}, 1)
    notes = _notes(Path(args.repo))
    seen: dict[str, dict] = {}
    first = True
    while True:
        now = time.time()
        current = chosen if first else _selected(common, args.run_id)
        present = set()
        for path, data in current if isinstance(current, list) else []:
            if not args.run_id and not runs.in_window(data, now):
                continue
            name = data.get("run", path.name)
            present.add(name)
            if name in seen and seen[name]["state"] == "ended" and runs.effective(data).get("state") == "ended":
                continue
            cur = row(main, notes, path, data, now)
            for event in changes(seen.get(name), cur, first):
                print(json.dumps(event), flush=True)
            seen[name] = cur
        for name in seen.keys() - present:
            seen[name] = {**seen[name], "state": "ended"}
        first = False
        if not any(r["state"] in ("queued", *LIVE) for r in seen.values()):
            return 0
        time.sleep(WATCH_SECONDS)
