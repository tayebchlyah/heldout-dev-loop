"""`<git-common-dir>/dev-loop/board-state.json`: the board state of one repo (Board Robustness D1, D2, D8)."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import stat
from collections.abc import Iterator
from pathlib import Path

from . import store

NAME = "board-state.json"
# #239: every file the board keeps in the state folder; none is ever opened through a link.
FILES = ("board.lock", "board-claims.json", "board-features.json", NAME, "board-events.jsonl")
SESSIONS = 50  # D12: the most sessions the map keeps.
AGENT_IDLE_MINUTES = 30  # A subagent with no transcript activity for this long no longer runs: a killed one fires no SubagentStop.
# The note fields the entry holds itself; `digest` covers the others.
HELD = ("stage_times", "tasks", "assumptions_baseline", "shipped_at", "head", "backfilled", "waiting", "updated")


def digest(fields: dict) -> str:
    """D1: sha256 hex of the JSON (sorted keys) of the note fields the entry does not hold."""
    rest = {k: v for k, v in fields.items() if k not in HELD and k not in ("shipped_kept", "issue", "pr", "repo")}
    tasks = fields.get("tasks")
    if isinstance(tasks, list):  # The entry holds the task times; the titles and states go into the digest.
        rest["tasks"] = [{k: v for k, v in t.items() if k not in ("started", "done")} if isinstance(t, dict) else t
                         for t in tasks]
    return hashlib.sha256(json.dumps(rest, sort_keys=True).encode()).hexdigest()


def unsafe(folder: Path) -> str | None:
    """#239: `state-link` when the state folder or one of its FILES is a link, `state-owner` when the folder is not
    a folder this user owns, else None (a missing folder too)."""
    try:
        info = os.lstat(folder)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode):
        return "state-link"
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        return "state-owner"
    return "state-link" if any((folder / name).is_symlink() for name in FILES) else None


def open_dir(folder: Path) -> tuple[int | None, str | None]:
    """#239: (descriptor, None) of the state folder, opened once with no link follow; every state file operation goes
    relative to it. A refusal: (None, `state-link`) for a link, (None, `state-owner`) for a non-folder or a folder
    this user does not own. A missing folder raises FileNotFoundError."""
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            return None, "state-link" if os.path.islink(folder) else "state-owner"
        raise
    if os.fstat(fd).st_uid != os.getuid():
        os.close(fd)
        return None, "state-owner"
    return fd, None


@contextlib.contextmanager
def _opened(folder: Path, fd: int | None) -> Iterator[int]:
    if fd is not None:
        yield fd
        return
    own, reason = open_dir(folder)
    if own is None:
        raise store.LinkError(f"{folder}: {reason}")
    try:
        yield own
    finally:
        os.close(own)


def load(folder: Path, fd: int | None = None) -> dict:
    """The saved state over the default, read relative to the folder descriptor `fd` (else the folder, opened with no
    link follow). A missing, unreadable, linked or non-object file gives the default."""
    data: dict = {"features": {}, "sessions": {}, "last_run": None}
    try:
        with _opened(folder, fd) as opened:
            text = store.read_regular(opened, NAME)
        saved = json.loads(text) if text is not None else None
    except (OSError, store.LinkError, ValueError):
        return data
    if not isinstance(saved, dict):
        return data
    data.update(saved)
    if not isinstance(data["features"], dict):
        data["features"] = {}
    if not isinstance(data["sessions"], dict):
        data["sessions"] = {}
    return data


def save(folder: Path, data: dict, fd: int | None = None) -> None:
    with _opened(folder, fd) as opened:
        store.write_in(opened, NAME, json.dumps(data, indent=1) + "\n")


def save_last_run(folder: Path, at: str, skipped: list[dict]) -> None:
    """D5: save `last_run` only, every other key kept. The caller holds the lock or needs none. An unsafe folder
    (#239) gets nothing. A git folder that is gone is not made again: FileNotFoundError (#463)."""
    if unsafe(folder):
        return
    folder.mkdir(exist_ok=True)
    with contextlib.suppress(store.LinkError), _opened(folder, None) as opened:
        data = load(folder, opened)
        data["last_run"] = {"at": at, "skipped": skipped}
        save(folder, data, opened)


def map_session(data: dict, session: object, slug: str, now: str) -> None:
    """D12: map `session` to `slug`, seen at `now`. A non-string or empty session is ignored. The 50 sessions with the
    highest `last_seen` stay."""
    if not isinstance(session, str) or not session:
        return
    sessions = data["sessions"]
    old = sessions.get(session)
    agents = old.get("agents") if isinstance(old, dict) else None
    sessions[session] = {"feature": slug, "last_seen": now, **({"agents": agents} if agents else {})}
    trim(sessions)


def trim(sessions: dict) -> None:
    while len(sessions) > SESSIONS:
        del sessions[min(sessions, key=lambda s: str(sessions[s].get("last_seen")) if isinstance(sessions[s], dict) else "")]


def agent_started(data: dict, session: object, agent: object, now: str, stamp: float,
                  transcript_path: object = None) -> None:
    """Record subagent `agent` of `session` as running since `stamp` (epoch), with its transcript, which Claude writes
    at `<dirname(transcript_path)>/<session>/subagents/agent-<agent>.jsonl`. A non-string or empty id is ignored."""
    if not isinstance(session, str) or not session or not isinstance(agent, str) or not agent:
        return
    item = data["sessions"].get(session)
    item = item if isinstance(item, dict) else {}
    agents = item.get("agents") if isinstance(item.get("agents"), dict) else {}
    log = None
    if isinstance(transcript_path, str) and transcript_path:
        log = str(Path(transcript_path).parent / session / "subagents" / f"agent-{agent}.jsonl")
    data["sessions"][session] = {**item, "last_seen": now, "agents": {**agents, agent: {"at": stamp, "transcript": log}}}
    trim(data["sessions"])


def agent_stopped(data: dict, session: object, agent: object) -> None:
    """Drop subagent `agent` of `session`. A None `agent` changes nothing."""
    item = data["sessions"].get(session) if isinstance(session, str) else None
    if not isinstance(item, dict) or not isinstance(item.get("agents"), dict) or not isinstance(agent, str):
        return
    item["agents"].pop(agent, None)
    if not item["agents"]:
        del item["agents"]


def running_agents(data: dict, session: object, now: float) -> list[str]:
    """The subagents of `session` whose last activity (the later of the start and the transcript mtime, epoch) is
    less than AGENT_IDLE_MINUTES before `now`."""
    item = data["sessions"].get(session) if isinstance(session, str) else None
    agents = item.get("agents") if isinstance(item, dict) else None
    if not isinstance(agents, dict):
        return []
    running = []
    for agent, info in agents.items():
        if not isinstance(info, dict) or not isinstance(info.get("at"), (int, float)):
            continue
        last = info["at"]
        try:
            if isinstance(info.get("transcript"), str):
                last = max(last, os.stat(info["transcript"]).st_mtime)
        except OSError:
            pass
        if now - last < AGENT_IDLE_MINUTES * 60:
            running.append(agent)
    return running


def feature_of(data: dict, session: object) -> str | None:
    """D12: the feature `session` is mapped to, else None."""
    item = data["sessions"].get(session) if isinstance(session, str) else None
    feature = item.get("feature") if isinstance(item, dict) else None
    return feature if isinstance(feature, str) and feature else None


def session_of(data: dict, slug: str) -> str | None:
    """D9 (a): the session mapped to `slug` with the highest `last_seen`, else None."""
    mapped = [(str(v.get("last_seen")), s) for s, v in data["sessions"].items()
              if isinstance(v, dict) and v.get("feature") == slug]
    return max(mapped)[1] if mapped else None


def entry(data: dict, slug: str) -> dict:
    """The state entry of `slug`, created empty."""
    if not isinstance(data["features"].get(slug), dict):
        data["features"][slug] = {}
    return data["features"][slug]


def seed(entry: dict, note: dict) -> None:
    """D2: copy the values the state keeps from an own note that parses. D8: backfilled when its lowest stage is 5+."""
    times = note.get("stage_times")
    if isinstance(times, dict):
        entry["stage_times"] = dict(times)
    tasks = note.get("tasks")
    if isinstance(tasks, list):
        entry["tasks"] = {str(t["n"]): {k: t[k] for k in ("started", "done") if t.get(k)}
                          for t in tasks if isinstance(t, dict) and isinstance(t.get("n"), int)
                          and (t.get("started") or t.get("done"))}
    if isinstance(note.get("assumptions_baseline"), list):
        entry["assumptions_baseline"] = list(note["assumptions_baseline"])
    for key in ("shipped_at", "head", "waiting", "updated"):
        if isinstance(note.get(key), str):
            entry[key] = note[key]
    entry["fields_digest"] = digest(note)
    stages = [int(k) for k in entry.get("stage_times", {}) if str(k).isdigit()]
    entry["backfilled"] = bool(stages) and min(stages) >= 5
