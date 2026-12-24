"""`devloop.py search-wall`: the one decider of the held-out suite run, read, git content, collect, copy and search rules for a hook call (#421)."""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path

from autonomy import checked_out_branch, is_feature_worktree
from devloop import emit, git
from seal.folders import UNKNOWN_DIR, WILD, absolute, braces, checkouts, common_dir, expand, suites_of
from seal.search import SEARCH_BLOCK_MESSAGE, search_denied, walk
from seal.suite_collect import collects_suite
from seal.suite_copy import copies_suite
from seal.suite_git import prints_suite
from seal.suite_read import read_denied, tool_words
from seal.suite_run import LEVELS, command_strings, mapped_argvs, suite_run

READ_BLOCK = ("Blocked: held-out suite. In a feature worktree the main session reads tests/acceptance only after the first "
              "Stage 6 review table (review-save). Build from the spec, not the tests.")
SUBAGENT_READ_BLOCK = ("Blocked: held-out suite. Subagents cannot read tests/acceptance. Name the source or unit test files you "
                       "need (cat src/<file>, tests/unit/<file>).")
GIT_BLOCK = ("Blocked: this git command prints the held-out suite tests/acceptance. From the repo top, leave the suite out "
             "(git diff <range> -- . ':!tests/acceptance', the same pathspec for git show and git log -p), "
             "or print names only (--stat, --name-only).")
MAIN_RUN_BLOCK = ("Blocked: held-out suite run. In a feature worktree the main session runs the suite only after the first "
                  "Stage 6 review table (review-save).")
SUBAGENT_RUN_BLOCK = ("Blocked: held-out suite run. Only the controller runs the acceptance suite, at Stage 6. "
                      "Stop and report the run you need.")
COLLECT_BLOCK = ("Blocked: this test run collects the held-out suite tests/acceptance. Run it again with the unit test folder "
                 "named right after the runner (pytest tests/unit, python3 -m unittest discover -s tests/unit, "
                 "vitest run tests/unit, go test ./internal/...).")
COPY_BLOCK = ("Blocked: this command reads a folder above the held-out suite tests/acceptance with all its files. Name the folders "
              "you need (cp -r src, diff -r src <folder>), or leave the suite out with this form only: --exclude=acceptance "
              "(rsync, diff -r, tar before the first folder).")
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


def command_paths(command: str, folder: str, home: str, level: int = 0) -> Iterator[str]:
    assigned: list[tuple[str, str]] = []
    try:
        commands = walk(command, folder, home, assigned) if level <= LEVELS else None
    except ValueError:
        commands = None
    if commands is None:
        commands = [([word for word in re.split(r"[\s;|&()<>'\"`]+", command) if "/" in word], folder)]
    for words, where in commands:
        if where != UNKNOWN_DIR:
            yield where
        for word in [*words, *(word[len(found.group()):] for word in words if (found := re.match(r"-[A-Za-z]+(?=[/~$.])", word)))]:
            word = expand(word.split("=", 1)[1] if "=" in word else word, where, home)
            for path in braces(absolute(word, where, home)) or []:
                if path.startswith("/") and not re.search(r"[$`]", path):
                    yield posixpath.dirname(WILD.split(path)[0]) if WILD.search(path) else path
        for text in command_strings(words):
            yield from command_paths(text, where, home, level + 1)
    for value, where in assigned:
        path = absolute(expand(value, where, home), where, home)
        if not re.search(r"[$`]", path):
            yield path
        if command_strings([value]):
            yield from command_paths(value, where, home, level + 1)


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
    home, folder = env.get("HOME", "/"), dirs[0]
    command = tool_input.get("command") if tool in ("Bash", "Monitor") else None
    named = (command_paths(command, folder, home) if isinstance(command, str)
             else (absolute(word, folder, home) for word in tool_words(tool, tool_input, folder)))
    checked_out = checkouts([*dirs, *named])
    tops = suites_of(checked_out)
    if isinstance(command, str):
        repos = {common_dir(top): top for top in reversed(checked_out)}
        argvs = [argv for top in repos.values() for argv in mapped_argvs(Path(top))]
        if suite_run(command, folder, home, checked_out, argvs):
            return block(SUBAGENT_RUN_BLOCK if agent_id else MAIN_RUN_BLOCK)
    if not agent_id and tops and read_denied(tool, tool_input, folder, home, tops):
        return block(READ_BLOCK)
    if isinstance(command, str):
        if not agent_id or hook.get("agent_type") == "implementer":
            linked = suites_of(checked_out, linked=True)
            if linked and prints_suite(command, folder, home, linked):
                return block(GIT_BLOCK)
        if tops and collects_suite(command, folder, home, tops):
            return block(COLLECT_BLOCK)
        if tops and copies_suite(command, folder, home, tops):
            return block(COPY_BLOCK)
    if tool != "Read" and tops and search_denied(tool, tool_input, folder, home, tops):
        return block(SEARCH_BLOCK_MESSAGE)
    if agent_id and tops and read_denied(tool, tool_input, folder, home, tops, text=False):
        return block(SUBAGENT_READ_BLOCK)
    return ALLOW


def cmd_search_wall(args: argparse.Namespace) -> int:
    try:
        hook = json.loads(sys.stdin.read())
    except ValueError:
        hook = None
    return emit(decide(hook, os.environ), 0)
