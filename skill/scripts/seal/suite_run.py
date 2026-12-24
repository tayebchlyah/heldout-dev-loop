"""The held-out suite run match of `search-wall`: the mapped acceptance commands, `devloop.py acceptance`, `scripts/acceptance.sh`."""

from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
from pathlib import Path

from notes_path import main_ref
from seal import run_git
from seal.folders import UNKNOWN_DIR, absolute, expand, norm
from seal.search import ASSIGNMENT, walk

MAPPED_KEYS = ("acceptance", "acceptance_failed")
ENV_FLAGS = ("-i", "-0", "--ignore-environment", "--null")
ENV_VALUED = ("-u", "--unset", "-C", "--chdir")
ENV_SPLIT = ("-S", "--split-string")
SHELL_VALUED = ("-o", "-O", "+o", "+O", "--rcfile", "--init-file")
SHELLS = ("bash", "sh", "zsh")
READERS = ("cat", "head", "tail", "less", "more", "bat", "grep", "rg", "sed", "awk", "wc", "ls", "diff", "git", "chmod", "shellcheck")
CARRIERS = ("git", "gh", "echo", "printf")
LEVELS = 4
INTERPRETER = re.compile(r"python[\d.]*|node|ruby|perl|zsh")
ACCEPTANCE_SCRIPT = "scripts/acceptance.sh"
Item = tuple[str | None, frozenset[str]]


def mapped_argvs(top: Path) -> list[list[str]]:
    """The last simple command of `commands.acceptance` and `commands.acceptance_failed` of `dev-loop.json` at the main ref, a file it names after a `cd` as a path from `top`."""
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
            commands_found = walk(value, str(top), "")
        except ValueError:
            continue
        if commands_found:
            words = commands_found[-1][0]
            folders = [where for found, where in commands_found if found is words and where != str(top)]
            argvs.append([next((posixpath.relpath(f"{where}/{word}", top) for where in folders
                                if not word.startswith("/") and os.path.isfile(f"{where}/{word}")), word) for word in words])
    return argvs


def path_keys(script: str, home: str, tops: list[str]) -> frozenset[str]:
    return frozenset((f"{UNKNOWN_DIR}/{posixpath.basename(script).lower()}",
                      *(norm(absolute(expand(script, top, home), top, home)) for top in tops)))


def path_key(word: str, folder: str, home: str) -> str | None:
    word = expand(word, folder, home)
    if re.search(r"[$`]", word):
        return None
    path = absolute(word, folder, home)
    if folder == UNKNOWN_DIR and not path.startswith("/"):
        return f"{UNKNOWN_DIR}/{posixpath.basename(word).lower()}"
    return norm(path)


def run_items(argvs: list[list[str]], home: str, tops: list[str]) -> list[list[Item]]:
    found: list[list[Item]] = []
    for argv in argvs:
        items: list[Item] = [(word, path_keys(word, home, tops) if any(
            os.path.isfile(absolute(expand(word, top, home), top, home)) for top in tops) else frozenset()) for word in peel(argv)[0]]
        script = next((k for k, (word, _) in enumerate(items) if k and word and not word.startswith("-")), 0)
        if script and items[script][1] and INTERPRETER.fullmatch(posixpath.basename(items[0][0] or "")):
            items = items[script:]
        if items:
            found.append(items)
    return [*found, [(None, path_keys(ACCEPTANCE_SCRIPT, home, tops))]]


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


def in_order(items: list[Item], words: list[tuple[str, str | None]]) -> bool:
    it = iter(words)
    return all(any(word == literal or key in keys for word, key in it) for literal, keys in items)


def devloop_acceptance(words: list[str]) -> bool:
    for i, word in enumerate(words):
        if posixpath.basename(word) == "devloop.py":
            if next((w for w in words[i + 1:] if not w.startswith("-")), None) == "acceptance":
                return True
    return False


def command_strings(words: list[str]) -> list[str]:
    """Each word of a simple command, the value of a `--name=value` or `NAME=value` word, and each suffix of a `-abc` word after leading option letters, that holds a blank, a tab, a newline or `;|&()`."""
    found: list[str] = []
    for word in words:
        if (word.startswith("--") or ASSIGNMENT.match(word)) and "=" in word:
            word = word.split("=", 1)[1]
        letters = re.match(r"-[A-Za-z]+", word)
        found.append(word)
        if letters:
            found.extend(word[k:] for k in range(2, letters.end() + 1))
    return [value for value in found if re.search(r"[ \t\n;|&()]", value)]


def anchored_logged(words: list[str]) -> list[str] | None:
    i = 0
    if posixpath.basename(words[0]) in ("python", "python3"):
        i = next((k for k, word in enumerate(words) if k and not word.startswith("-")), len(words))
    if i < len(words) and posixpath.basename(words[i]) == "devloop.py" and words[i + 1:i + 2] == ["logged"]:
        rest = words[i + 2:]
        return rest[rest.index("--") + 1:] if "--" in rest else []
    return None


def peeled(words: list[str]) -> list[str]:
    """The words after each leading `NAME=value`, `env` with its options and anchored `devloop.py logged ... --`, removed repeatedly."""
    while words:
        inner = anchored_logged(words)
        if ASSIGNMENT.match(words[0]):
            words = words[1:]
        elif inner is not None:
            words = inner
        elif posixpath.basename(words[0]) == "env":
            words = drop_env(words)
        else:
            break
    return words


def carrier(words: list[str]) -> bool:
    """True when a simple command carries text: `git`, `gh`, `echo`, `printf`, or a `devloop.py` `decide` or `pause` call."""
    words = peeled(words)
    if not words:
        return False
    name = posixpath.basename(words[0])
    if name in CARRIERS:
        return True
    rest = words[1:]
    if name in ("python", "python3"):
        rest = [word for word in rest if not word.startswith("-")]
        if not rest:
            return False
        name, rest = posixpath.basename(rest[0]), rest[1:]
    subcommand = next((word for word in rest if not word.startswith("-")), None)
    return name == "devloop.py" and subcommand in ("decide", "pause")


def nested_run(words: list[str], folder: str, home: str, mapped: list[list[Item]], level: int) -> bool:
    for i, word in enumerate(words):
        name = posixpath.basename(word)
        if name in SHELLS:
            script = shell_operand(words[i:])[0]
            if script is not None and run_at(script, folder, home, mapped, level):
                return True
        elif name == "eval" and run_at(" ".join(words[i + 1:]), folder, home, mapped, level):
            return True
        elif name == "env" and is_run(drop_env(words[i:]), folder, home, mapped, level):
            return True
    return False


def is_run(words: list[str], folder: str, home: str, mapped: list[list[Item]], level: int) -> bool:
    if not words:
        return False
    if devloop_acceptance(words):
        return True
    if posixpath.basename(words[0]) in READERS:
        return False
    if nested_run(words, folder, home, mapped, level):
        return True
    keyed = [(word, path_key(word, folder, home)) for word in words]
    if any(in_order(items, keyed) for items in mapped):
        return True
    inner = peeled(words)
    if carrier(words) or (inner and posixpath.basename(inner[0]) in READERS):
        return False
    return any(run_at(text, folder, home, mapped, level + 1) for text in command_strings(words))


def run_at(command: str, folder: str, home: str, mapped: list[list[Item]], level: int) -> bool:
    if level > LEVELS:
        return text_run(command, mapped)
    assigned: list[tuple[str, str]] = []
    try:
        commands = walk(command, folder, home, assigned)
    except ValueError:
        return text_run(command, mapped)
    return (any(is_run(words, where, home, mapped, level) for words, where in commands)
            or any(run_at(value, where, home, mapped, level + 1) for value, where in assigned if command_strings([value])))


def suite_run(command: str, folder: str, home: str, tops: list[str], argvs: list[list[str]]) -> bool:
    """True when a simple command of `command`, or of a command string in it, runs the held-out suite; an unreadable command is a run when its text holds a run."""
    return run_at(command, folder, home, run_items(argvs, home, tops), 0)


def text_run(command: str, mapped: list[list[Item]]) -> bool:
    def holds(words: list[str]) -> bool:
        return bool(re.search(".*?".join(rf"(?<![\w-]){re.escape(word)}(?![\w-])" for word in words), command, re.S))

    return holds(["acceptance.sh"]) or holds(["devloop.py", "acceptance"]) or any(
        holds([posixpath.basename(word) if keys else word for word, keys in items if word is not None]) for items in mapped[:-1])
