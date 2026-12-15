"""Run folders and run state of `devloop build`: one folder per run under `<common git dir>/dev-loop-host/builds/<run>/`.

Public API: `RUN_RE`, `WINDOW_SECONDS`, `repo_paths`, `host`, `root`, `folder`, `locked`, `allocate`, `create`, `read`, `write`,
`update`, `all_runs`, `now_iso`, `parse_iso`, `alive`, `is_supervisor`, `effective`, `idle_minutes`, `state_at`,
`shown_state`, `in_window`.
"""

from __future__ import annotations

import calendar
import contextlib
import fcntl
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Iterator

from build_run import events

RUN_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
WINDOW_SECONDS = 24 * 3600
ISO = "%Y-%m-%dT%H:%M:%SZ"


def _git(cwd: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    except OSError:
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def repo_paths(repo: Path) -> tuple[Path, Path] | None:
    listing = _git(repo, "worktree", "list", "--porcelain")
    common = _git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not listing or not common or not listing.startswith("worktree "):
        return None
    return Path(listing.splitlines()[0][len("worktree "):]), Path(common)


def host(common: Path) -> Path:
    return common / "dev-loop-host"


def root(common: Path) -> Path:
    return host(common) / "builds"


def _make_root(common: Path) -> None:
    for path in (host(common), root(common)):
        path.mkdir(exist_ok=True)
        os.chmod(path, 0o700)


def folder(common: Path, run: str) -> Path:
    if not RUN_RE.fullmatch(run):
        raise ValueError(f"bad run id: {run!r}")
    return root(common) / run


@contextlib.contextmanager
def locked(common: Path) -> Iterator[None]:
    _make_root(common)
    fd = os.open(root(common) / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def allocate(common: Path, main: Path, base: str) -> str:
    candidate, n = base, 1
    while folder(common, candidate).exists() or (main / ".claude" / "worktrees" / candidate).exists():
        n += 1
        candidate = f"{base}-{n}"
    return candidate


def now_iso() -> str:
    return time.strftime(ISO, time.gmtime())


def parse_iso(text: str) -> float:
    return float(calendar.timegm(time.strptime(text, ISO)))


def write(path: Path, data: dict) -> None:
    target = path / "run.json"
    temp = path / f".run.json.{os.getpid()}"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(json.dumps(data, indent=2) + "\n")
    os.replace(temp, target)


def read(path: Path) -> dict | None:
    try:
        data = json.loads((path / "run.json").read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def update(path: Path, **fields: object) -> dict:
    data = {**(read(path) or {}), **fields}
    write(path, data)
    return data


def create(common: Path, run: str, data: dict) -> Path:
    path = folder(common, run)
    _make_root(common)
    path.mkdir(exist_ok=True)
    os.chmod(path, 0o700)
    write(path, {**data, "run": run, "created": now_iso(), "seq": time.time_ns()})
    return path


def all_runs(common: Path) -> list[tuple[Path, dict]]:
    found = []
    for path in sorted(root(common).glob("*")) if root(common).is_dir() else []:
        data = read(path) if path.is_dir() else None
        if data is not None:
            found.append((path, data))
    return sorted(found, key=lambda item: (item[1].get("created", ""), item[1].get("seq", 0), item[0].name))


def alive(pid: int | None) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def is_supervisor(pid: int | None, run: str) -> bool:
    if not alive(pid):
        return False
    try:
        if os.getpgid(pid) != pid:
            return False
        done = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
    except OSError:
        return False
    tokens = done.stdout.split()
    return any(tokens[i:i + 3] == ["build", "_supervise", run] for i in range(len(tokens)))


def effective(data: dict) -> dict:
    shown = dict(data)
    pid = data.get("supervisor_pid")
    if data.get("state") == "running" and pid is not None and not data.get("ended") and not alive(pid):
        shown.update(state="ended", result="failed", report=f"supervisor {pid} gone")
    return shown


def _newest_mtime(path: Path) -> float | None:
    newest = None
    for top, _, names in os.walk(path):
        for name in names:
            try:
                mtime = os.stat(os.path.join(top, name)).st_mtime
            except OSError:
                continue
            newest = mtime if newest is None else max(newest, mtime)
    return newest


def idle_minutes(path: Path, data: dict, now: float) -> float | None:
    shown = effective(data)
    if shown.get("state") != "running":
        return None
    stamps = []
    if data.get("child_started"):
        stamps.append(parse_iso(data["child_started"]))
    stamps.append(events.last_tool_time(events.read(path / "events.jsonl")))
    if data.get("worktree"):
        git_dir = _git(Path(data["worktree"]), "rev-parse", "--absolute-git-dir")
        stamps.append(_newest_mtime(Path(git_dir) / "dev-loop" / "logs") if git_dir else None)
    known = [s for s in stamps if s is not None]
    return round(max(0.0, now - max(known)) / 60, 1) if known else None


def state_at(data: dict, idle: float | None) -> str:
    state = effective(data).get("state", "queued")
    if state != "running":
        return state
    stall = data.get("stall")
    return "stalled" if idle is not None and stall is not None and idle >= stall else "running"


def shown_state(path: Path, data: dict, now: float) -> str:
    return state_at(data, idle_minutes(path, data, now))


def in_window(data: dict, now: float) -> bool:
    shown = effective(data)
    if shown.get("state") != "ended" or not shown.get("ended"):
        return True
    return now - parse_iso(shown["ended"]) < WINDOW_SECONDS
