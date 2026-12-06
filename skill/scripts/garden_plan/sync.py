"""`devloop.py garden-plan sync`: bookkeeping of the slice PRs and the old-prefix PRs of the inbox.

Public API: `GARDEN_ITEM_RE`, `delivered`, `cmd_sync`. Contract: `reference/cli/garden-plan.md`.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
from datetime import date
from pathlib import Path

import ci
from garden_plan import inbox, layout, model, store
from garden_plan.cli import load, locked, run
from garden_plan.store import Fail

GARDEN_ITEM_RE = re.compile(r"^Garden-Item: (g-[0-9a-f]{12}(?:-\d+)?)(?: Check: (.+?) Proof: (.+?))?[ \t]*$", re.M)


def delivered(body: str) -> dict[str, dict]:
    found = GARDEN_ITEM_RE.finditer(body.replace("\r\n", "\n"))
    return {m.group(1): {"check": m.group(2), "proof": m.group(3)} for m in found}


def _view(url: str) -> dict:
    done = ci.gh("pr", "view", url, "--json", "state,body,files")
    try:
        data = json.loads(done.stdout) if done.returncode == 0 else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or "state" not in data:
        raise Fail({"error": "gh-failed", "url": url})
    return data


def _slice_url(slice: dict) -> str | None:
    match = model.STATUS_RE.fullmatch(slice["status"])
    return match.group(1).strip() if match and match.group(1) else None


def _sync(repo: Path, args: argparse.Namespace) -> tuple[dict, int]:
    today = date.today().isoformat()
    with locked(repo):
        notes, note, text, state, parsed, by_id = load(repo)
        new = copy.deepcopy(state)
        in_slice = {i for s in state["slices"] for i in s["items"]}
        old: dict[str, list[dict]] = {}
        for item in parsed["items"]:
            url = item["prefix"] and item["prefix"]["pr"]
            if url and item["id"] not in in_slice:
                old.setdefault(url, []).append(item)
        urls = list(dict.fromkeys([u for s in state["slices"] if (u := _slice_url(s))] + list(old)))
        views = {url: _view(url) for url in urls}

        rows: list[str] = []
        cut: set[str] = set()
        out: dict[str, list] = {"merged": [], "reopened": [], "returned": [], "adopted": []}
        notes_text = text

        def land(item: dict, verdict: str, check: str, proof: str, url: str) -> None:
            nonlocal notes_text
            if item["source"] == "deferred":
                notes_text = inbox.add_ruling(notes_text, item["id"], f"  - Ruling {today}: close fixed by {url}")
            else:
                rows.append(store.log_row(today, f"{item['id']}: {item['body']}", verdict, check, proof))
                cut.add(item["id"])

        for s in state["slices"]:
            url = _slice_url(s)
            data = views.get(url) if url else None
            if data is None:
                continue
            if data["state"] == "CLOSED":
                next(x for x in new["slices"] if x["id"] == s["id"])["status"] = "todo"
                out["reopened"].append(s["id"])
            elif data["state"] == "MERGED":
                lines = delivered(data.get("body") or "")
                for i in s["items"]:
                    entry = new["items"].pop(i, None)
                    if i not in by_id or entry is None:
                        continue
                    line = lines.get(i)
                    verdict = entry["verdict"]
                    prefix = by_id[i]["prefix"]
                    if not line and prefix and prefix["pr"] == url:
                        land(by_id[i], prefix["verdict"], "", url, url)
                    elif line and (verdict != "encode" or (line["check"] and line["proof"])):
                        check, proof = (line["check"], line["proof"]) if verdict == "encode" else ("", url)
                        land(by_id[i], verdict, check, proof, url)
                    else:
                        out["returned"].append(i)
                        new["items"][i] = {**entry, "verdict": "keep" if verdict == "encode" else verdict}
                out["merged"].append(s["id"])
        gone = set(out["merged"])
        new["slices"] = [s for s in new["slices"] if s["id"] not in gone]
        for s in new["slices"]:
            s["depends_on"] = [d for d in s["depends_on"] if d not in gone]

        for url, items in old.items():
            status = views[url]["state"]
            if status == "MERGED":
                for item in items:
                    land(item, item["prefix"]["verdict"], "", url, url)
                    new["items"].pop(item["id"], None)
            elif status == "OPEN":
                sid = f"G{new['next']}"
                new["next"] += 1
                new["slices"].append({
                    "id": sid, "title": f"adopted {url}", "items": [i["id"] for i in items],
                    "files": [f["path"] for f in views[url].get("files") or []], "depends_on": [],
                    "track": "S", "status": f"in progress {url}",
                })
                for item in items:
                    new["items"][item["id"]] = {"verdict": item["prefix"]["verdict"], "tier": "P4", "reason": f"adopted from {url}"}
                out["adopted"].append(sid)

        payload = {**out, "claimed": [s["id"] for s in state["slices"] if s["status"] == "in progress"], "log_rows": len(rows)}
        if new == state and notes_text == text and not rows:
            return payload, 0
        if cut:
            notes_text = inbox.remove(notes_text, cut)
        remaining = {i["id"]: i for i in inbox.parse(notes_text)["items"]}
        laid = layout.plan(new, remaining)
        store.save(
            notes, note,
            notes_text if notes_text != text else None,
            store.append_rows(store.read(notes / store.LOG), rows) if rows else None,
            new,
            layout.render(new, remaining, laid),
        )
    return payload, 0


def cmd_sync(args: argparse.Namespace) -> int:
    return run(args, _sync)
