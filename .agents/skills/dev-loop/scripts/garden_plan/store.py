"""Notes files of `garden-plan`: locate, read with the iCloud check, state load, log rows, ordered save.

Public API: `Fail`, `PLAN_JSON`, `PLAN_MD`, `locate`, `read`, `load_state`, `log_row`, `append_rows`, `save`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from autonomy import write_atomic
from garden_plan import layout, model
from notes_path import NotesPathError, resolve
from release import project_note
from retro import LOG, cells

PLAN_JSON = "Gardener Plan.json"
PLAN_MD = "Gardener Plan.md"
LOG_HEADER = ["| Date | Item | Verdict | Check | Proof |", "| --- | --- | --- | --- | --- |"]
LOG_START = ["---", "type: note", "status: generated", "tags: [dev-loop, gardener]", "---", "", "# Gardener Log", ""]


class Fail(Exception):
    def __init__(self, payload: dict) -> None:
        super().__init__(payload.get("error"))
        self.payload = payload


def _placeholder(path: Path) -> Path | None:
    stub = path.parent / f".{path.name}.icloud"
    return stub if stub.exists() else None


def locate(repo: Path) -> tuple[Path, Path]:
    try:
        notes = resolve(repo, os.environ, Path.home())
    except NotesPathError:
        raise Fail({"error": "notes path unresolved"}) from None
    note = project_note(notes)
    if note is None:
        for name in ("Project Note.md", f"{notes.name}.md"):
            stub = _placeholder(notes / name)
            if stub:
                raise Fail({"error": "placeholder", "file": str(stub)})
        raise Fail({"error": "no-project-note"})
    return notes, note


def read(path: Path) -> str | None:
    if path.exists():
        return path.read_bytes().decode("utf-8")
    stub = _placeholder(path)
    if stub:
        raise Fail({"error": "placeholder", "file": str(stub)})
    return None


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(x, str) for x in value)


def _shaped(state: object) -> bool:
    if not isinstance(state, dict):
        return False
    named, listed = state.get("items"), state.get("slices")
    return (
        isinstance(state.get("next"), int)
        and isinstance(named, dict)
        and all(isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("verdict", "tier", "reason")) for e in named.values())
        and isinstance(listed, list)
        and all(
            isinstance(s, dict)
            and all(isinstance(s.get(k), str) for k in ("id", "title", "track", "status"))
            and all(_strings(s.get(k)) for k in ("items", "files", "depends_on"))
            for s in listed
        )
    )


def load_state(notes: Path) -> dict:
    try:
        text = read(notes / PLAN_JSON)
        state = None if text is None else json.loads(text)
    except ValueError:
        raise Fail({"error": "bad-state"}) from None
    if text is None:
        return model.empty()
    if not _shaped(state):
        raise Fail({"error": "bad-state"})
    return state


def log_row(day: str, item: str, verdict: str, check: str = "", proof: str = "") -> str:
    return "|" + "".join(f" {c} |" if c else " |" for c in (layout.cell(x) for x in (day, item, verdict, check, proof)))


def append_rows(log: str | None, rows: list[str]) -> str:
    if log is None:
        return "\n".join([*LOG_START, *LOG_HEADER, *rows]) + "\n"
    lines = log.split("\n")
    last = None
    for n, line in enumerate(lines):
        if last is None and line.lstrip().startswith("|"):
            header = cells(line)
            if "Date" in header and "Verdict" in header:
                last = n
                while last + 1 < len(lines) and lines[last + 1].lstrip().startswith("|"):
                    last += 1
    if last is None:
        return log + ("" if log.endswith("\n") else "\n") + "\n".join([*LOG_HEADER, *rows]) + "\n"
    lines[last + 1:last + 1] = rows
    return "\n".join(lines)


def save(notes: Path, note: Path, note_text: str | None, log_text: str | None, state: dict, plan_md: str) -> None:
    if note_text is not None:
        write_atomic(note, note_text)
    if log_text is not None:
        write_atomic(notes / LOG, log_text)
    write_atomic(notes / PLAN_JSON, json.dumps(state, indent=2) + "\n")
    write_atomic(notes / PLAN_MD, plan_md)
