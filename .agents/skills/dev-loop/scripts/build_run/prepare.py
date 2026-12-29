"""Preparation of a build run: issue, branch, worktree and slice claim.

Public API: `PrepError`, `branch_name`, `run_base`, `slice_view`, `create_issue`, `prepare`.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from garden_plan.inbox import DATE_RE, PREFIX_RE
from release_rulings import CHECKBOX_RE

DEVLOOP = Path(__file__).resolve().parent.parent / "devloop.py"
SECURITY_ITEM = re.compile(rf"^{DATE_RE.pattern}\s+\(security")


class PrepError(Exception):
    issue: int | None = None


def run_base(issue: int | None, slug: str) -> str:
    return f"{issue}-{slug}" if issue is not None else slug


def branch_name(kind: str, issue: int | None, slug: str) -> str:
    return ("feat/" if kind == "spec" else "fix/") + run_base(issue, slug)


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


def _security_item(text: str | None) -> bool:
    body = (text or "").lstrip().removeprefix("- ").strip()
    body = PREFIX_RE.sub("", CHECKBOX_RE.sub("", body))
    return SECURITY_ITEM.match(body) is not None


def create_issue(main: Path, view: dict) -> int:
    if view["tier"] == "P0" or any(_security_item(item["text"]) for item in view["items"]):
        title = f"Garden slice {view['id']}: security hardening"
        lines = [title]
    else:
        title = view["title"]
        lines = [f"Garden slice {view['id']}: {title}", "", "Items:"]
        lines += [f"- {item['id']}: {item['text'].splitlines()[0] if item['text'] else ''}" for item in view["items"]]
    lines += ["", "Files: " + ", ".join(view["files"])]
    out = _run(["gh", "issue", "create", "--title", title, "--body", "\n".join(lines)], main)
    try:
        return int(out.strip().rsplit("/", 1)[-1])
    except ValueError:
        raise PrepError(out.strip()) from None


def _undo(main: Path, branch: str | None, tree: Path | None) -> list[str]:
    steps = ([["git", "worktree", "remove", "--force", str(tree)]] if tree else [])
    steps += [["git", "branch", "-D", branch]] if branch else []
    failed = []
    for argv in steps:
        try:
            _run(argv, main)
        except PrepError as exc:
            failed.append(f"rollback {' '.join(argv[:3])} failed: {exc}")
    return failed


def prepare(main: Path, data: dict) -> dict:
    kind, issue = data["kind"], data["issue"]
    made_issue = None
    made_branch = made_tree = None
    tree = main / ".claude" / "worktrees" / data["run"]
    try:
        if kind == "slice" and issue is None and not data["no_issue"]:
            issue = made_issue = create_issue(main, slice_view(main, data["target"]))
        branch = branch_name(kind, issue, data["slug"])
        _run(["git", "fetch", "origin"], main)
        _run(["git", "branch", "--no-track", branch, "refs/remotes/origin/main"], main)
        made_branch = branch
        _run(["git", "config", f"branch.{branch}.remote", "origin"], main)
        _run(["git", "config", f"branch.{branch}.merge", f"refs/heads/{branch}"], main)
        _run(["git", "worktree", "add", str(tree), branch], main)
        made_tree = tree
        if kind == "slice":
            _garden(main, data["target"], "--status", "in progress")
    except PrepError as exc:
        parts = [str(exc), *_undo(main, made_branch, made_tree)]
        if made_issue is not None:
            parts.append(f"issue #{made_issue} was created: retry with --issue {data['target']}={made_issue}")
        error = PrepError("; ".join(parts))
        error.issue = made_issue
        raise error from exc
    return {"issue": issue, "branch": branch, "worktree": str(tree)}
