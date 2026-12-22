"""`devloop.py search-wall`: the one decider of the held-out suite run, read and search rules for a hook call (#421)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from autonomy import checked_out_branch, is_feature_worktree
from devloop import emit, git
from seal.search import SEARCH_BLOCK_MESSAGE, search_denied, suites
from seal.suite_collect import collects_suite
from seal.suite_read import read_denied
from seal.suite_run import mapped_argvs, suite_run

READ_BLOCK = ("Blocked: held-out suite. In a feature worktree the main session reads tests/acceptance only after the first "
              "Stage 6 review table (review-save). Build from the spec, not the tests.")
MAIN_RUN_BLOCK = ("Blocked: held-out suite run. In a feature worktree the main session runs the suite only after the first "
                  "Stage 6 review table (review-save).")
SUBAGENT_RUN_BLOCK = ("Blocked: held-out suite run. Only the controller runs the acceptance suite, at Stage 6. "
                      "Stop and report the run you need.")
COLLECT_BLOCK = ("Blocked: this test run collects the held-out suite tests/acceptance. Run it again with the unit test folder "
                 "named right after the runner (pytest tests/unit, python3 -m unittest discover -s tests/unit, "
                 "vitest run tests/unit, go test ./internal/...).")
NOT_OBJECT = "Blocked: guard error: hook input is not a JSON object"
TESTERS = ("spec-tester", "spec_tester")
ALLOW = {"deny": False, "reason": None}


def block(reason: str) -> dict:
    return {"deny": True, "reason": reason}


def walled(cwd: Path) -> bool:
    branch = checked_out_branch(cwd)
    return is_feature_worktree(cwd) and bool(branch) and branch.split("/")[0].lower() != "release"


def opened(cwd: Path) -> bool:
    git_dir = git(cwd, "rev-parse", "--absolute-git-dir")
    if git_dir is None:
        return False
    try:
        return any(item.name.endswith(".md") and item.is_file() and not item.is_symlink()
                   for item in (Path(git_dir) / "dev-loop" / "review").iterdir())
    except OSError:
        return False


def decide(hook: object, env: Mapping[str, str]) -> dict:
    if not isinstance(hook, dict):
        return block(NOT_OBJECT)
    tool, tool_input, agent_id = hook.get("tool_name"), hook.get("tool_input"), hook.get("agent_id")
    if (tool not in ("Read", "Grep", "Glob", "Bash", "Monitor") or not isinstance(tool_input, dict)
            or (agent_id and hook.get("agent_type") in TESTERS)):
        return ALLOW
    cwd = hook.get("cwd")
    dirs = [folder for folder in (cwd, env.get("CLAUDE_PROJECT_DIR")) if isinstance(folder, str) and folder]
    if not dirs:
        return ALLOW
    if not agent_id and not (isinstance(cwd, str) and cwd and walled(Path(cwd)) and not opened(Path(cwd))):
        return ALLOW
    tops, home, folder = suites(dirs), env.get("HOME", "/"), dirs[0]
    command = tool_input.get("command") if tool in ("Bash", "Monitor") else None
    top = git(Path(folder), "rev-parse", "--show-toplevel")
    if isinstance(command, str) and suite_run(command, folder, home, top, mapped_argvs(Path(top)) if top else []):
        return block(SUBAGENT_RUN_BLOCK if agent_id else MAIN_RUN_BLOCK)
    if not agent_id and tops and read_denied(tool, tool_input, folder, home, tops):
        return block(READ_BLOCK)
    if isinstance(command, str) and tops and collects_suite(command, folder, home, tops):
        return block(COLLECT_BLOCK)
    if tool != "Read" and tops and search_denied(tool, tool_input, folder, home, tops):
        return block(SEARCH_BLOCK_MESSAGE)
    return ALLOW


def cmd_search_wall(args: argparse.Namespace) -> int:
    try:
        hook = json.loads(sys.stdin.read())
    except ValueError:
        hook = None
    return emit(decide(hook, os.environ), 0)
