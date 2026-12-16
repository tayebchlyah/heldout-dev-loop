"""Time ratchet of `gate --summary` and `acceptance`: test times against the local record of an ancestor tree."""

from __future__ import annotations

import json
import math
import re
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from autonomy import write_atomic
from devloop import git
from gate import case_id, junit_cases
from merge_check import read_config

DEFAULTS = {
    "gate": {"unmarked": 2, "marked": 10, "max": 30, "growth": 0.03},
    "acceptance": {"unmarked": 10, "marked": 30, "max": 60},
}
KEEP = 50
LOOKBACK = 200
MIN_SHARED = 10
SHARED_FLOOR = 0.1
GROWTH_RATIO = 1.5
GROWTH_FLOOR = 10
NEAR = 0.75
SLOW = re.compile(r"(?<![a-z])slow(?![a-z])", re.IGNORECASE)


def skipped(reason: str, ok: bool = True) -> dict:
    return {"ok": ok, "state": "skipped" if ok else "error", "reason": reason, "baseline": None, "factor": None,
            "red": [], "attention": [], "waived": [], "growth": None, "record": None, "near": [], "cached": [],
            "retime": {"state": "none", "items": []}}


def limits(top: Path, main_ref: str, kind: str) -> dict | None:
    value = (read_config(top, main_ref) or {}).get("test_time", {})
    if value is False:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"test_time in dev-loop.json at {main_ref} must be an object or false")
    for part, numbers in value.items():
        if part not in DEFAULTS:
            raise ValueError(f"test_time.{part} is not a known key")
        if not isinstance(numbers, dict):
            raise ValueError(f"test_time.{part} must be an object")
        for name, number in numbers.items():
            if name not in DEFAULTS[part]:
                raise ValueError(f"test_time.{part}.{name} is not a known key")
            if (isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number)
                    or number <= 0):
                raise ValueError(f"test_time.{part}.{name} must be a positive number")
    return {**DEFAULTS[kind], **value.get(kind, {})}


def cached_packages(log: Path | None) -> list[str]:
    try:
        lines = log.read_text(errors="replace").splitlines() if log else []
    except OSError:
        return []
    found = set()
    for line in lines:
        words = line.split()
        found.update(words[n - 1] for n, word in enumerate(words) if word == "(cached)" and n > 0)
    return sorted(found)


def cached_classnames(report_dir: Path, cached: Sequence[str]) -> dict[str, str]:
    classnames = {case.get("classname") or "" for path in sorted(report_dir.glob("*.xml")) for case in junit_cases(path) or []}
    found = {}
    for name in cached:
        matches = [c for c in classnames if c == name or c.endswith(f"/{name}")]
        if matches:
            found[name] = min(matches, key=lambda c: (len(c), c))
    return found


def read_times(top: Path, report_dir: Path, cached: Sequence[str] = ()) -> tuple[dict[str, float], list[str]]:
    times: dict[str, float] = {}
    skips: set[str] = set()
    dropped = set(cached_classnames(report_dir, cached).values())
    for path in sorted(report_dir.glob("*.xml")):
        for case in junit_cases(path) or []:
            classname = case.get("classname") or ""
            if case.find("skipped") is not None or classname in dropped:
                skips.add(case_id(case, top))
                continue
            try:
                seconds = float(case.get("time") or 0)
            except ValueError:
                seconds = 0.0
            seconds = seconds if math.isfinite(seconds) and seconds > 0 else 0.0
            cid = case_id(case, top)
            times[cid] = max(seconds, times.get(cid, 0.0))
    return times, sorted(skips - times.keys())


def store(top: Path, kind: str) -> Path:
    common = git(top, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(common or top / ".git") / "dev-loop" / "test-times" / kind


def load(path: Path) -> dict | None:
    try:
        record = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or not all(isinstance(record.get(k), str) for k in ("tree", "head", "at")):
        return None
    times = record.get("times")
    if not isinstance(times, dict) or not all(
            isinstance(t, (int, float)) and not isinstance(t, bool) and math.isfinite(t) for t in times.values()):
        return None
    skips = record.get("skipped", [])
    if not isinstance(skips, list) or not all(isinstance(i, str) for i in skips):
        return None
    return record


def lookup(top: Path, kind: str, main_ref: str, head: str = "HEAD") -> dict | None:
    base = git(top, "merge-base", head, main_ref)
    trees = git(top, "log", "--first-parent", f"-n{LOOKBACK}", "--format=%T", base) if base else None
    folder = store(top, kind)
    for tree in (trees or "").split():
        record = load(folder / f"{tree}.json")
        if record:
            return record
    return None


def slow_marked(top: Path, main_ref: str, head: str) -> list[str]:
    """Slow-marked ids of the gate record of the `head` tree that the baseline record does not hold; [] when either
    record is missing or `test_time` is off or invalid at `main_ref`."""
    try:
        if limits(top, main_ref, "gate") is None:
            return []
    except ValueError:
        return []
    tree = git(top, "rev-parse", f"{head}^{{tree}}")
    record = load(store(top, "gate") / f"{tree}.json") if tree else None
    base = lookup(top, "gate", main_ref, head)
    if record is None or base is None:
        return []
    known = set(base["times"]) | set(base.get("skipped", []))
    return sorted(i for i in set(record["times"]) | set(record.get("skipped", [])) if SLOW.search(i) and i not in known)


def waivers(repo: Path, main_ref: str, head: str) -> list[dict]:
    out = git(repo, "log", "--reverse", "--format=%H%x00%(trailers:key=Test-Time,valueonly)%x1e", f"{main_ref}..{head}")
    found = []
    for entry in (out or "").split("\x1e"):
        sha, _, values = entry.strip().partition("\0")
        reason = next((line.strip() for line in values.splitlines() if line.strip()), "")
        if sha and reason:
            found.append({"commit": sha, "reason": reason})
    return found


def load_factor(times: dict[str, float], baseline: dict[str, float]) -> float:
    ratios = [times[i] / baseline[i] for i in times if baseline.get(i, 0) >= SHARED_FLOOR]
    return max(1.0, statistics.median(ratios)) if len(ratios) >= MIN_SHARED else 1.0


def new_rule(cid: str, seconds: float, limit: dict) -> tuple[str, float] | None:
    if seconds > limit["max"]:
        return "max", limit["max"]
    rule = "marked" if SLOW.search(cid) else "unmarked"
    return (rule, limit[rule]) if seconds > limit[rule] else None


def grown(seconds: float, baseline: float) -> bool:
    return seconds >= GROWTH_RATIO * baseline and seconds >= baseline + 5


def leaves(ids: set[str]) -> set[str]:
    parents = {"/".join(i.split("/")[:n]) for i in ids for n in range(1, i.count("/") + 1)}
    return ids - parents


def kept(times: dict[str, float], factor: float, retimed: dict[str, float | None] | None) -> dict[str, float]:
    norm = {i: t / factor for i, t in sorted(times.items())}
    for cid, t in (retimed or {}).items():
        if t is not None and cid in norm:
            norm[cid] = min(norm[cid], t)
    return norm


def check(kind: str, top: Path, report_dir: Path, main_ref: str | None, log: Path | None = None,
          retimed: dict[str, float | None] | None = None) -> dict:
    """The `ratchet` payload of a `kind` run (`gate` or `acceptance`) whose JUnit files are in `report_dir`."""
    if main_ref is None:
        return skipped("no-main-ref")
    try:
        limit = limits(top, main_ref, kind)
    except ValueError as exc:
        return skipped(str(exc), ok=False)
    if limit is None:
        return skipped("off")
    cached = sorted(cached_classnames(report_dir, cached_packages(log))) if kind == "gate" else []
    times, run_skipped = read_times(top, report_dir, cached)
    if not times:
        return skipped("no-junit")
    payload = {**skipped(""), "reason": None, "cached": cached}
    record = lookup(top, kind, main_ref)
    if record is None:
        payload["state"] = "no-baseline"
        payload["attention"] = [{"id": i, "seconds": round(t, 1), "rule": "max", "limit": limit["max"]}
                                for i, t in sorted(times.items()) if t > limit["max"]]
        return payload
    base = {i: float(t) for i, t in record["times"].items()}
    base_skipped = set(record.get("skipped", [])) - base.keys()
    factor = load_factor(times, base)
    head = git(top, "rev-parse", "HEAD") or ""
    found = waivers(top, main_ref, head)
    waiver = found[-1]["reason"] if found else None
    norm = kept(times, factor, retimed)
    payload.update(state="checked", baseline={k: record[k] for k in ("tree", "head", "at")}, factor=round(factor, 3))
    for cid, t in norm.items():
        old = base.get(cid)
        if cid in base_skipped:
            if t > limit["max"]:
                payload["attention"].append({"id": cid, "seconds": round(t, 1), "rule": "max", "limit": limit["max"]})
            continue
        if kind == "gate":
            hit = new_rule(cid, t, limit) if old is None else (
                ("max", limit["max"]) if grown(t, old) and t > limit["max"] else None)
            if hit:
                payload["red"].append({"id": cid, "seconds": round(t, 1),
                                       "baseline": None if old is None else round(old, 1), "rule": hit[0],
                                       "limit": hit[1]})
            elif old is None:
                rule = "marked" if SLOW.search(cid) else "unmarked"
                if t > NEAR * limit[rule]:
                    payload["near"].append({"id": cid, "seconds": round(t, 1), "rule": rule, "limit": limit[rule]})
            continue
        if old is not None and grown(t, old):
            if waiver:
                payload["waived"].append({"id": cid, "seconds": round(t, 1), "baseline": round(old, 1), "reason": waiver})
            else:
                payload["red"].append({"id": cid, "seconds": round(t, 1), "baseline": round(old, 1), "rule": "grown",
                                       "limit": round(GROWTH_RATIO * old, 1)})
        hit = ("max", limit["max"]) if t > limit["max"] else new_rule(cid, t, limit) if old is None else None
        if hit:
            payload["attention"].append({"id": cid, "seconds": round(t, 1), "rule": hit[0], "limit": hit[1]})
    run_leaves = leaves(set(norm) | set(run_skipped))
    record_leaves = leaves(set(base) | base_skipped)
    delta = sum(t for i, t in norm.items() if i in run_leaves and i not in base and i not in base_skipped)
    delta += sum(t - base[i] for i, t in norm.items() if i in run_leaves and i in base and grown(t, base[i]))
    delta -= sum(t for i, t in base.items() if i in record_leaves and i not in run_leaves and i not in run_skipped)
    total = sum(t for i, t in base.items() if i in record_leaves and i not in run_skipped)
    share = delta / total if total else 0.0
    if kind == "gate":
        ok = not (share > limit["growth"] and delta > GROWTH_FLOOR)
        payload["growth"] = {"share": round(share, 3), "limit": limit["growth"], "ok": ok,
                             "waived": waiver if not ok else None}
        payload["ok"] = not payload["red"] and (ok or waiver is not None)
    else:
        payload["growth"] = {"share": round(share, 3), "limit": None, "ok": True, "waived": None}
        payload["ok"] = not payload["red"]
    if not payload["ok"]:
        payload["reason"] = "red" if payload["red"] else "growth"
    return payload


def clean(top: Path) -> bool:
    """No change, staged or not, and no untracked file outside `.gitignore`."""
    return git(top, "status", "--porcelain") == ""


def write_record(kind: str, top: Path, report_dir: Path, factor: float = 1.0,
                 cached: Sequence[str] = (), retimed: dict[str, float | None] | None = None) -> str | None:
    """Write the times of this run, divided by `factor`, and its skipped ids as the record of the HEAD tree,
    keep the newest 50 of `kind`; its path, or None."""
    raw, skips = read_times(top, report_dir, cached)
    times = kept(raw, factor, retimed)
    tree, head = git(top, "rev-parse", "HEAD^{tree}"), git(top, "rev-parse", "HEAD")
    if not times or not tree or not head:
        return None
    folder = store(top, kind)
    path = folder / f"{tree}.json"
    at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_atomic(path, json.dumps({"tree": tree, "head": head, "at": at, "times": times, "skipped": skips},
                                  sort_keys=True) + "\n")
    stamped = []
    for p in folder.glob("*.json"):
        try:
            stamped.append((p.stat().st_mtime_ns, p.name, p))
        except FileNotFoundError:
            continue
    for _, _, stale in sorted(stamped)[:-KEEP]:
        stale.unlink(missing_ok=True)
    return str(path)
