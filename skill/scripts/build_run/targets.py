"""Targets of `devloop build start`: syntax, resolution to units, refusal of a busy unit.

Public API: `BadTarget`, `parse`, `slice_slug`, `resolve`, `run_busy`, `busy`.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import devloop
from build_run import runs
from garden_plan import store

TARGET_RE = re.compile(r"G[0-9]+|[a-z0-9][a-z0-9-]*")
SLICE_RE = re.compile(r"G[0-9]+")
HARNESSES = ("claude", "codex")
SLUG_LIMIT = 40


class BadTarget(Exception):
    def __init__(self, target: str, why: str) -> None:
        super().__init__(f"{target}: {why}")
        self.payload = {"error": "bad-target", "target": target, "why": why}


def parse(raw: str) -> tuple[str, str | None]:
    name, sep, harness = raw.partition(":")
    if not TARGET_RE.fullmatch(name):
        raise BadTarget(raw, "pattern")
    if sep and harness not in HARNESSES:
        raise BadTarget(raw, "harness")
    return name, harness if sep else None


def slice_slug(title: str, slice_id: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:SLUG_LIMIT].rstrip("-")
    return slug or slice_id.lower()


def _slices(notes: Path) -> dict[str, dict]:
    try:
        return {s["id"]: s for s in store.load_state(notes)["slices"]}
    except store.Fail:
        return {}


def _slice_unit(target: str, harness: str, found: dict, issues: dict[str, int], named: set[str]) -> dict:
    if found["status"] != "todo":
        raise BadTarget(target, "not-todo")
    if found["track"] != "S":
        raise BadTarget(target, "track")
    if any(dep not in named for dep in found["depends_on"]):
        raise BadTarget(target, "depends-on")
    return {"target": target, "kind": "slice", "slug": slice_slug(found["title"], target), "harness": harness,
            "issue": issues.get(target), "depends_on": list(found["depends_on"]), "title": found["title"]}


def _spec_unit(notes: Path, target: str, harness: str, issues: dict[str, int], no_issue: bool) -> dict:
    path = next((p for slug, p in devloop.specs(notes) if slug == target), None)
    if path is None:
        raise BadTarget(target, "unknown")
    fields = devloop.frontmatter(path)
    if fields.get("review_status") != "approved":
        raise BadTarget(target, "not-approved")
    if fields.get("shipped"):
        raise BadTarget(target, "shipped")
    issue = issues.get(target)
    if issue is None and fields.get("issue", "").isdigit():
        issue = int(fields["issue"])
    if issue is None and not no_issue:
        raise BadTarget(target, "no-issue")
    return {"target": target, "kind": "spec", "slug": target, "harness": harness, "issue": issue, "depends_on": [],
            "title": target}


def resolve(main: Path, notes: Path, named: list[tuple[str, str]], issues: dict[str, int], no_issue: bool) -> list[dict]:
    names = [target for target, _ in named]
    for target in names:
        if names.count(target) > 1:
            raise BadTarget(target, "duplicate")
    slices = _slices(notes)
    units = []
    for target, harness in named:
        if SLICE_RE.fullmatch(target):
            if target not in slices:
                raise BadTarget(target, "unknown")
            units.append(_slice_unit(target, harness, slices[target], issues, set(names)))
        else:
            units.append(_spec_unit(notes, target, harness, issues, no_issue))
    return units


def _worktrees(main: Path) -> list[tuple[str, str]]:
    done = subprocess.run(["git", "-C", str(main), "worktree", "list", "--porcelain"], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL)
    found, path = [], ""
    for line in done.stdout.splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line.startswith("branch refs/heads/"):
            found.append((path, line[len("branch refs/heads/"):]))
    return found


def run_busy(common: Path, names: list[str]) -> dict | None:
    every = runs.all_runs(common)
    for target in names:
        mine = [data for _, data in every if data.get("target") == target]
        for data in mine:
            if runs.effective(data).get("state") in ("queued", "running"):
                return {"error": "busy", "target": target, "run": data["run"]}
        if mine and mine[-1].get("worktree") and runs.effective(mine[-1]).get("result") != "merged":
            return {"error": "busy", "target": target, "run": mine[-1]["run"]}
    return None


def busy(main: Path, common: Path, units: list[dict]) -> dict | None:
    taken = run_busy(common, [unit["target"] for unit in units])
    if taken:
        return taken
    owned = {str(Path(data["worktree"]).resolve()) for _, data in runs.all_runs(common) if data.get("worktree")}
    trees = _worktrees(main)
    for unit in units:
        pattern = re.compile(rf"(\d+-)?{re.escape(unit['slug'])}")
        for path, branch in trees:
            if pattern.fullmatch(branch.rsplit("/", 1)[-1]) and str(Path(path).resolve()) not in owned:
                return {"error": "busy", "target": unit["target"], "run": None}
    return None
