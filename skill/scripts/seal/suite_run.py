"""The held-out suite run match of `search-wall`: the mapped acceptance commands, `devloop.py acceptance`, `scripts/acceptance.sh`."""

from __future__ import annotations

import json
import posixpath
import re
import shlex
from pathlib import Path

from notes_path import main_ref
from seal import run_git
from seal.search import ASSIGNMENT, absolute, norm, shell_tokens, simple_commands, strip_heredocs, walk

MAPPED_KEYS = ("acceptance", "acceptance_failed")
ENV_FLAGS = ("-i", "-0", "--ignore-environment", "--null")
ENV_VALUED = ("-u", "--unset", "-C", "--chdir")
ENV_SPLIT = ("-S", "--split-string")
SHELL_VALUED = ("-o", "-O", "+o", "+O", "--rcfile", "--init-file")
PYTHONS = ("python", "python3")


def mapped_argvs(top: Path) -> list[list[str]]:
    """The last simple command of `commands.acceptance` and `commands.acceptance_failed` of `dev-loop.json` at the main ref."""
    ref = main_ref(top)
    if ref is None:
        return []
    blob = run_git(top, "cat-file", "blob", f"{ref}:dev-loop.json")
    if blob.returncode != 0:
        return []
    try:
        commands = json.loads(blob.stdout).get("commands")
    except (ValueError, AttributeError):
        return []
    if not isinstance(commands, dict):
        return []
    argvs: list[list[str]] = []
    for key in MAPPED_KEYS:
        value = commands.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        try:
            items = [item for item in simple_commands(shell_tokens(strip_heredocs(value))) if isinstance(item, tuple)]
        except ValueError:
            continue
        words = list(items[-1][0]) if items else []
        while words and ASSIGNMENT.match(words[0]):
            words = words[1:]
        if words:
            argvs.append(words)
    return argvs


def split_value(value: str) -> list[str]:
    try:
        return shlex.split(value)
    except ValueError:
        return value.split()


def drop_env(words: list[str]) -> list[str]:
    rest = words[1:]
    while rest:
        word = rest[0]
        if word in ENV_FLAGS:
            rest = rest[1:]
        elif word in ENV_VALUED:
            rest = rest[2:]
        elif word.startswith(("--unset=", "--chdir=")) or (re.match(r"-[uC].", word)):
            rest = rest[1:]
        elif word in ENV_SPLIT:
            rest = split_value(rest[1] if len(rest) > 1 else "") + rest[2:]
        elif word.startswith("--split-string=") or re.match(r"-S.", word):
            rest = split_value(word.split("=", 1)[1] if word.startswith("--") else word[2:]) + rest[1:]
        elif ASSIGNMENT.match(word):
            rest = rest[1:]
        else:
            break
    return rest


def shell_operand(words: list[str]) -> tuple[str | None, list[str]]:
    rest = words[1:]
    while rest and rest[0].startswith(("-", "+")) and rest[0] != "--":
        if rest[0] in SHELL_VALUED:
            rest = rest[2:]
        elif re.match(r"-[A-Za-z]*c", rest[0]):
            return (rest[1] if len(rest) > 1 else ""), []
        else:
            rest = rest[1:]
    if rest and rest[0] == "--":
        rest = rest[1:]
    return None, rest


def drop_make_dirs(words: list[str]) -> list[str]:
    kept = [words[0]]
    i = 1
    while i < len(words):
        if words[i] == "-C":
            i += 2
        else:
            kept.append(words[i])
            i += 1
    return kept


def logged_argv(words: list[str]) -> list[str] | None:
    for i, word in enumerate(words[:3]):
        if posixpath.basename(word) == "devloop.py" and words[i + 1:i + 2] == ["logged"]:
            rest = words[i + 2:]
            return rest[rest.index("--") + 1:] if "--" in rest else []
    return None


def peel(words: list[str]) -> tuple[list[str], str | None]:
    while words:
        inner = logged_argv(words)
        name = posixpath.basename(words[0])
        if inner is not None:
            words = inner
        elif name == "env":
            words = drop_env(words)
        elif name in ("bash", "sh"):
            script, rest = shell_operand(words)
            if script is not None:
                return words, script
            words = rest
        elif name == "make":
            return drop_make_dirs(words), None
        else:
            break
    return words, None


def is_run(words: list[str], folder: str, home: str, top: str | None, argvs: list[list[str]]) -> bool:
    words, script = peel(words)
    if script is not None:
        return suite_run(script, folder, home, top, argvs)
    if not words:
        return False
    if any(argv and words[:len(argv)] == argv for argv in (peel(mapped)[0] for mapped in argvs)):
        return True
    if (len(words) > 2 and posixpath.basename(words[0]) in PYTHONS and posixpath.basename(words[1]) == "devloop.py"
            and words[2] == "acceptance"):
        return True
    if top is None or re.search(r"[$`]", words[0]):
        return False
    return norm(absolute(words[0], folder, home)) == norm(f"{top}/scripts/acceptance.sh")


def suite_run(command: str, folder: str, home: str, top: str | None, argvs: list[list[str]]) -> bool:
    """True when a simple command of `command` runs the held-out suite; an unparseable command is no run."""
    try:
        commands = walk(command, folder, home)
    except ValueError:
        return False
    return any(is_run(words, where, home, top, argvs) for words, where in commands)
