"""Layout of the garden plan: rank, waves, startable slices, recommendation, slice view, plan note.

Public API: `shares`, `plan`, `recommend`, `view`, `cell`, `render`.
"""

from __future__ import annotations

from garden_plan.model import TIERS, frozen

BUILD = "python3 .agents/skills/dev-loop/scripts/devloop.py build start "
HEADER = "| Slice | Tier | Track | Items | Files | Wave | Depends on | Status |"


def shares(a: list[str], b: list[str]) -> bool:
    return any(x == y or (x.endswith("/") and y.startswith(x)) or (y.endswith("/") and x.startswith(y)) for x in a for y in b)


def _tier(state: dict, slice: dict) -> str:
    known = [TIERS.index(state["items"][i]["tier"]) for i in slice["items"] if i in state["items"]]
    return TIERS[min(known)] if known else "P4"


def _rank(state: dict, items: dict[str, dict], slice: dict) -> tuple:
    dates = [items[i]["date"] for i in slice["items"] if i in items and items[i]["date"]]
    return TIERS.index(_tier(state, slice)), (0, min(dates)) if dates else (1, ""), int(slice["id"][1:])


def plan(state: dict, items: dict[str, dict]) -> dict:
    ranked = sorted(state["slices"], key=lambda s: _rank(state, items, s))
    waves = {s["id"]: 1 for s in ranked if frozen(s)}
    placed = [s for s in ranked if frozen(s)]
    known = {s["id"] for s in ranked}
    pending = [s for s in ranked if not frozen(s)]
    while True:
        ready = next((s for s in pending if all(d in waves for d in s["depends_on"] if d in known)), None)
        if ready is None:
            break
        wave = max((waves[d] for d in ready["depends_on"] if d in known), default=0) + 1
        while any(waves[p["id"]] == wave and shares(p["files"], ready["files"]) for p in placed):
            wave += 1
        waves[ready["id"]] = wave
        placed.append(ready)
        pending.remove(ready)
    return {
        "order": [s["id"] for s in ranked],
        "waves": waves,
        "count": max(waves.values(), default=0),
        "startable": [s["id"] for s in ranked if s["status"] == "todo" and waves.get(s["id"]) == 1],
        "tiers": {s["id"]: _tier(state, s) for s in ranked},
    }


def recommend(startable: list[str], new: int, tracks: dict[str, str]) -> dict:
    if not startable:
        mode = "none"
    elif len(startable) == 1 and new <= 20:
        mode = "same-session"
    else:
        mode = "new-sessions"
    small = [s for s in startable if tracks.get(s) == "S"]
    build = BUILD + " ".join(small) if len(small) >= 2 else None
    return {"mode": mode, "slices": list(startable), "lines": [f"/garden {s}" for s in startable], "build": build}


def view(state: dict, items: dict[str, dict], laid: dict, slice_id: str) -> dict:
    target = next(s for s in state["slices"] if s["id"] == slice_id)
    return {
        "id": slice_id,
        "title": target["title"],
        "tier": laid["tiers"][slice_id],
        "track": target["track"],
        "wave": laid["waves"].get(slice_id),
        "status": target["status"],
        "files": target["files"],
        "depends_on": target["depends_on"],
        "items": [
            {
                "id": i,
                "source": items[i]["source"] if i in items else None,
                **{k: state["items"][i][k] for k in ("verdict", "tier", "reason")},
                "text": items[i]["full"] if i in items else None,
            }
            for i in target["items"]
        ],
    }


def cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def render(state: dict, items: dict[str, dict], laid: dict) -> str:
    by_id = {s["id"]: s for s in state["slices"]}
    lines = [
        "---",
        "type: note",
        "status: generated",
        "tags: [dev-loop, gardener]",
        f"date: {state['run']}",
        "---",
        "",
        "# Gardener Plan",
        "",
        "Written by devloop.py garden-plan from Gardener Plan.json: a hand edit is lost on the next write.",
        "",
        HEADER,
        "| " + " | ".join(["---"] * 8) + " |",
    ]
    for sid in laid["order"]:
        s = by_id[sid]
        cells = [
            f"{sid} {s['title']}",
            laid["tiers"][sid],
            s["track"],
            ", ".join(s["items"]),
            ", ".join(s["files"]),
            str(laid["waves"].get(sid, "")),
            ", ".join(s["depends_on"]),
            s["status"],
        ]
        lines.append("| " + " | ".join(cell(c) for c in cells) + " |")
    lines += ["", "## Start", ""]
    lines += [f"`/garden {sid}` (Codex `$garden {sid}`)" for sid in laid["startable"]]
    lines += ["", "## Items"]
    for sid in laid["order"]:
        lines += ["", f"### {sid}"]
        for i in by_id[sid]["items"]:
            entry = state["items"][i]
            body = " ".join(items[i]["body"].split()) if i in items else "(no longer in the inbox)"
            lines.append(f"- {i} ({entry['verdict']}, {entry['tier']}): {body}")
    return "\n".join(lines) + "\n"
