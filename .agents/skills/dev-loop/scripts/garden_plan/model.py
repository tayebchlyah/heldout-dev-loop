"""Plan state of `garden-plan`: the judgment check, slice ids, frozen slices, status changes.

Public API: `VERDICTS`, `TIERS`, `TRACKS`, `empty`, `frozen`, `apply`, `set_status`.
"""

from __future__ import annotations

import copy
import re

VERDICTS = ("encode", "fix", "keep", "drop")
TIERS = ("P0", "P1", "P2", "P3", "P4")
TRACKS = ("S", "M")
STATUS_RE = re.compile(r"in progress( https://\S+)?")


def empty() -> dict:
    return {"run": None, "next": 1, "items": {}, "slices": []}


def frozen(slice: dict) -> bool:
    return slice["status"].startswith("in progress")


def _dedupe(ids: list[str]) -> list[str]:
    return list(dict.fromkeys(ids))


def _cycle(edges: dict[str, list[str]]) -> list[str] | None:
    done: set[str] = set()

    def visit(node: str, path: list[str]) -> list[str] | None:
        if node in path:
            return path[path.index(node):]
        if node in done:
            return None
        for nxt in edges.get(node, []):
            found = visit(nxt, path + [node])
            if found:
                return found
        done.add(node)
        return None

    for node in edges:
        found = visit(node, [])
        if found:
            return found
    return None


def _check(state: dict, judgment: dict, items: list[dict]) -> dict | None:
    inbox = {item["id"]: item["source"] for item in items}
    stored = {s["id"]: s for s in state["slices"]}
    locked = {sid: s for sid, s in stored.items() if frozen(s)}
    locked_items = {i for s in locked.values() for i in s["items"]}
    named = judgment.get("items", {})
    listed = judgment.get("slices", [])
    keys = {s["key"] for s in listed}
    removed_items = {i for sid, s in stored.items() if sid not in locked and sid not in keys for i in s["items"]}

    missing = [i for i in inbox if i not in locked_items and i not in named and (i not in state["items"] or i in removed_items)]
    if missing:
        return {"error": "untriaged", "ids": missing}
    unknown = _dedupe([i for i in [*named, *(i for s in listed for i in s["items"])] if i not in inbox and i not in locked_items])
    if unknown:
        return {"error": "unknown-item", "ids": unknown}
    for s in listed:
        if s["key"] not in stored and not s["key"].startswith("new-"):
            return {"error": "unknown-slice", "slice": s["key"]}
    for n, s in enumerate(listed):
        if s["key"] in (t["key"] for t in listed[:n]):
            return {"error": "duplicate-slice", "slice": s["key"]}
    for s in listed:
        if not s["items"]:
            return {"error": "empty-slice", "slice": s["key"]}
    for s in listed:
        old = locked.get(s["key"])
        if old and (s["items"], s["files"], s["depends_on"], s["track"]) != (old["items"], old["files"], old["depends_on"], old["track"]):
            return {"error": "frozen-changed", "slice": s["key"]}
    touched = _dedupe([i for i in [*named, *(i for s in listed if s["key"] not in locked for i in s["items"])] if i in locked_items])
    if touched:
        return {"error": "frozen-item", "ids": touched}

    todo = [s for s in listed if s["key"] not in locked]
    sliced = [i for s in todo for i in s["items"]]
    for i, e in named.items():
        if e.get("verdict") not in VERDICTS:
            return {"error": "bad-verdict", "id": i}
    for i, e in named.items():
        if e.get("tier") not in TIERS:
            return {"error": "bad-tier", "id": i}
    for s in todo:
        if s["track"] not in TRACKS:
            return {"error": "bad-track", "slice": s["key"]}
    effective = {i: named.get(i, state["items"].get(i)) for i in inbox if i not in locked_items}
    for i, e in effective.items():
        if e["verdict"] == "drop" and inbox[i] == "deferred":
            return {"error": "deferred-drop", "id": i}
    for s in todo:
        if not s["files"]:
            return {"error": "no-files", "slice": s["key"]}
    for s in todo:
        bad = [d for d in s["depends_on"] if d not in keys and d not in locked]
        if bad:
            return {"error": "unknown-dependency", "slice": s["key"], "depends_on": bad}
    for i in sliced:
        if sliced.count(i) > 1:
            return {"error": "double-slice", "id": i}
    unsliced = [i for i, e in effective.items() if e["verdict"] in ("encode", "fix") and i not in sliced]
    if unsliced:
        return {"error": "unsliced", "ids": unsliced}
    for i in sliced:
        if effective[i]["verdict"] == "drop":
            return {"error": "drop-sliced", "id": i}
    for i in sliced:
        if effective[i]["verdict"] == "keep" and effective[i]["tier"] in ("P3", "P4"):
            return {"error": "keep-low-tier", "id": i}
    edges = {s["key"]: s["depends_on"] for s in todo}
    edges.update({sid: s["depends_on"] for sid, s in locked.items()})
    found = _cycle(edges)
    if found:
        return {"error": "cycle", "slices": found}
    return None


def apply(state: dict, judgment: dict, items: list[dict]) -> tuple[dict | None, dict | None]:
    error = _check(state, judgment, items)
    if error:
        return None, error
    named = judgment.get("items", {})
    new = copy.deepcopy(state)
    new["items"] = {}
    for item in items:
        entry = named.get(item["id"], state["items"].get(item["id"]))
        if entry is not None:
            new["items"][item["id"]] = {k: entry[k] for k in ("verdict", "tier", "reason")}
    locked = [s for s in new["slices"] if frozen(s)]
    for s in locked:
        for i in s["items"]:
            if i in state["items"]:
                new["items"].setdefault(i, state["items"][i])
    locked_ids = {s["id"] for s in locked}
    todo = [s for s in judgment.get("slices", []) if s["key"] not in locked_ids]
    ids: dict[str, str] = {}
    for s in todo:
        if s["key"].startswith("new-"):
            ids[s["key"]] = f"G{new['next']}"
            new["next"] += 1
        else:
            ids[s["key"]] = s["key"]
    new["slices"] = locked + [
        {
            "id": ids[s["key"]],
            "title": s["title"],
            "items": list(s["items"]),
            "files": list(s["files"]),
            "depends_on": [ids.get(d, d) for d in s["depends_on"]],
            "track": s["track"],
            "status": "todo",
        }
        for s in todo
    ]
    return new, None


def set_status(state: dict, slice_id: str, status: str) -> dict | None:
    target = next((s for s in state["slices"] if s["id"] == slice_id), None)
    if target is None:
        return {"error": "unknown-slice"}
    if status == "todo":
        allowed = target["status"] == "in progress"
    elif status == "in progress":
        allowed = target["status"] in ("todo", "in progress")
    else:
        allowed = bool(STATUS_RE.fullmatch(status)) and (target["status"] == "todo" or frozen(target))
    if not allowed:
        return {"error": "bad-status"}
    target["status"] = status
    return None
