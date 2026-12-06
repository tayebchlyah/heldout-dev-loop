"""Preparation of a build run: issue, branch, worktree and slice claim.

Public API: `PrepError`, `branch_name`, `run_base`, `slice_view`, `create_issue`, `prepare`.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

DEVLOOP = Path(__file__).resolve().parent.parent / "devloop.py"


class PrepError(Exception):
    pass


def run_base(kind: str, issue: int | None, slug: str) -> str:
    return f"{issue}-{slug}" if issue is not None else slug


def branch_name(kind: str, issue: int | None, slug: str) -> str:
    return ("feat/" if kind == "spec" else "fix/") + run_base(kind, issue, slug)


def _run(argv: list[str], cwd: Path) -> str:
    done = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if done.returncode:
        first = next((line for line in done.stderr.splitlines() if line.strip()), "")
        if not first:
            try:
                first = str(json.loads(done.stdout)["error"])
            except (ValueError, KeyError, TypeError):
                pass
        raise PrepError(first or f"exit {done.returncode}")
    return done.stdout


def _garden(main: Path, *args: str) -> dict:
    out = _run([sys.executable, str(DEVLOOP), "garden-plan", "slice", *args, "--repo", str(main)], main)
    return json.loads(out)["slice"]


def slice_view(main: Path, slice_id: str) -> dict:
    return _garden(main, slice_id)


def create_issue(main: Path, view: dict) -> int:
    lines = [f"Garden slice {view['id']}: {view['title']}", "", "Items:"]
    lines += [f"- {item['id']}: {item['text'].splitlines()[0] if item['text'] else ''}" for item in view["items"]]
    lines += ["", "Files: " + ", ".join(view["files"])]
    out = _run(["gh", "issue", "create", "--title", view["title"], "--body", "\n".join(lines)], main)
    try:
        return int(out.strip().rsplit("/", 1)[-1])
    except ValueError:
        raise PrepError(out.strip()) from None


def prepare(main: Path, data: dict) -> dict:
    kind, issue = data["kind"], data["issue"]
    if kind == "slice" and issue is None and not data["no_issue"]:
        issue = create_issue(main, slice_view(main, data["target"]))
    branch = branch_name(kind, issue, data["slug"])
    tree = main / ".claude" / "worktrees" / data["run"]
    _run(["git", "fetch", "origin"], main)
    _run(["git", "branch", "--no-track", branch, "origin/main"], main)
    _run(["git", "config", f"branch.{branch}.remote", "origin"], main)
    _run(["git", "config", f"branch.{branch}.merge", f"refs/heads/{branch}"], main)
    _run(["git", "worktree", "add", str(tree), branch], main)
    if kind == "slice":
        _garden(main, data["target"], "--status", "in progress")
    return {"issue": issue, "branch": branch, "worktree": str(tree)}
