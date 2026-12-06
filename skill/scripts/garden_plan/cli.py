"""`devloop.py garden-plan items`, `write` and `slice`: the weekly plan of the `## Gardener` and `## Deferred` items.

Public API: `cmd_items`, `cmd_write`, `cmd_slice`, `locked`, `load`, `run`. Contract: `reference/cli/garden-plan.md`.
"""

from __future__ import annotations

import argparse
import fcntl
import json
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from datetime import date
from pathlib import Path

from garden_plan import inbox, layout, model, store
from garden_plan.store import Fail
from release import note_lock

SLICE_LISTS = ("items", "files", "depends_on")
SLICE_STRINGS = ("key", "title", "track")
SLICE_KEYS = (*SLICE_STRINGS, *SLICE_LISTS)
ENTRY_KEYS = {"verdict", "tier", "reason"}


@contextmanager
def locked(repo: Path) -> Iterator[None]:
    with open(note_lock(repo), "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        yield


def _problem(data: object) -> str | None:
    if not isinstance(data, dict):
        return "not an object"
    named, listed = data.setdefault("items", {}), data.setdefault("slices", [])
    if not isinstance(named, dict) or not all(
        isinstance(e, dict) and ENTRY_KEYS <= e.keys() and all(isinstance(e[k], str) for k in ENTRY_KEYS) for e in named.values()
    ):
        return "items: each entry needs string verdict, tier and reason"
    if not isinstance(listed, list) or not all(
        isinstance(s, dict)
        and all(k in s for k in SLICE_KEYS)
        and all(isinstance(s[k], str) for k in SLICE_STRINGS)
        and all(isinstance(s[k], list) and all(isinstance(x, str) for x in s[k]) for k in SLICE_LISTS)
        for s in listed
    ):
        return "slices: each slice needs string key, title and track, and string lists items, files and depends_on"
    return None


def _read_input(path: str) -> tuple[dict | None, str | None]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"{path}: {type(exc).__name__}"
    problem = _problem(data)
    return (None, problem) if problem else (data, None)


def load(repo: Path) -> tuple[Path, Path, str, dict, dict, dict]:
    notes, note = store.locate(repo)
    text = store.read(note) or ""
    state = store.load_state(notes)
    parsed = inbox.parse(text)
    return notes, note, text, state, parsed, {i["id"]: i for i in parsed["items"]}


def run(args: argparse.Namespace, body: Callable[[Path, argparse.Namespace], tuple[dict, int]]) -> int:
    from devloop import emit

    try:
        payload, code = body(Path(args.repo).resolve(), args)
    except Fail as fail:
        return emit(fail.payload, 1)
    return emit(payload, code)


def _items(repo: Path, args: argparse.Namespace) -> tuple[dict, int]:
    _, _, _, state, parsed, by_id = load(repo)
    slice_of = {i: s["id"] for s in state["slices"] for i in s["items"]}
    listed = []
    for item in parsed["items"]:
        entry = state["items"].get(item["id"])
        known = {"verdict": entry["verdict"], "tier": entry["tier"], "slice": slice_of.get(item["id"])} if entry else None
        listed.append({
            "id": item["id"], "source": item["source"], "group": item["group"], "date": item["date"],
            "text": item["text"], "prefix": item["prefix"], "known": known,
        })
    laid = layout.plan(state, by_id)
    fresh = sum(1 for i in listed if i["known"] is None)
    return {
        "items": listed,
        "new": fresh,
        "recommend": layout.recommend(laid["startable"], fresh, {s["id"]: s["track"] for s in state["slices"]}),
        "fix_rulings": parsed["fix_rulings"],
        "plan": [layout.view(state, by_id, laid, sid) for sid in laid["order"]],
    }, 0


def _write(repo: Path, args: argparse.Namespace) -> tuple[dict, int]:
    judgment, problem = _read_input(args.input)
    if problem:
        return {"error": f"bad input: {problem}"}, 2
    with locked(repo):
        notes, note, text, state, parsed, by_id = load(repo)
        new, error = model.apply(state, judgment, parsed["items"])
        if error:
            raise Fail(error)
        today = date.today().isoformat()
        fresh = sum(1 for i in by_id if i not in state["items"])
        counts = Counter(e["verdict"] for e in new["items"].values())
        drops = [i for i in parsed["items"] if new["items"].get(i["id"], {}).get("verdict") == "drop"]
        rows = [store.log_row(today, f"{i['id']}: {i['body']}; reason: {new['items'][i['id']]['reason']}", "drop") for i in drops]
        for i in drops:
            del new["items"][i["id"]]
        new["run"] = today
        laid = layout.plan(new, by_id)
        rows.append(store.log_row(
            today,
            f"{len(by_id)} items: {counts['encode']} encode, {counts['fix']} fix, {counts['keep']} keep, {counts['drop']} drop; "
            f"plan: {len(new['slices'])} slices, {laid['count']} waves, {len(laid['startable'])} startable",
            "run",
        ))
        store.save(
            notes, note,
            inbox.remove(text, {i["id"] for i in drops}) if drops else None,
            store.append_rows(store.read(notes / store.LOG), rows),
            new,
            layout.render(new, by_id, laid),
        )
    return {
        "slices": [layout.view(new, by_id, laid, sid) for sid in laid["order"]],
        "waves": laid["count"],
        "startable": laid["startable"],
        "recommend": layout.recommend(laid["startable"], fresh, {s["id"]: s["track"] for s in new["slices"]}),
    }, 0


def _slice(repo: Path, args: argparse.Namespace) -> tuple[dict, int]:
    with locked(repo) if args.status is not None else nullcontext():
        notes, note, _, state, _, by_id = load(repo)
        if not any(s["id"] == args.id for s in state["slices"]):
            raise Fail({"error": "unknown-slice"})
        if args.status is not None:
            error = model.set_status(state, args.id, args.status)
            if error:
                raise Fail(error)
        laid = layout.plan(state, by_id)
        if args.status is not None:
            store.save(notes, note, None, None, state, layout.render(state, by_id, laid))
    return {"slice": layout.view(state, by_id, laid, args.id)}, 0


def cmd_items(args: argparse.Namespace) -> int:
    return run(args, _items)


def cmd_write(args: argparse.Namespace) -> int:
    return run(args, _write)


def cmd_slice(args: argparse.Namespace) -> int:
    return run(args, _slice)
