"""The copy rule of `search-wall`: a command that reads a folder above the held-out suite with all its files (`cp -r`, `tar c`, `diff -r`)."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator

from seal.folders import absolute, braces, expand, places
from seal.search import parse_options, walk, worst
from seal.suite_collect import LAUNCHERS, text_commands
from seal.suite_run import LEVELS, READERS, carrier, command_strings, peeled

EXCLUDED = "acceptance"
NO_FLAGS: frozenset[str] = frozenset()
RECURSIVE = {"-r", "-R", "-a", "--recursive", "--archive"}
TARGET = {"-t", "--target-directory"}
RSYNC_LONG = ("--exclude", "--include", "--filter", "--exclude-from", "--include-from", "--rsh")
RSYNC_RULES = {"-f", "-F", "-C", "--cvs-exclude", "--include", "--filter", "--exclude-from", "--include-from"}
TAR_VALUED = "fbCTXI"
TAR_LONG = ("--file", "--directory", "--cd", "--exclude")
TAR_READS = {"-c", "-r", "-u", "--create", "--append", "--update"}


def diff_roots(args: list[str]) -> list[str]:
    options, operands, _ = parse_options(args, "xXIFULWCSD", ("--exclude", "--exclude-from", "--label", "--starting-file"), NO_FLAGS)
    recursive = {"-r", "--recursive"} & {name for name, _ in options}
    return operands if recursive and not {("-x", EXCLUDED), ("--exclude", EXCLUDED)} & set(options) else []


def without_target(operands: list[str]) -> list[str]:
    return [alt for operand in operands for alt in braces(operand) or [operand, operand]][:-1]


def copy_roots(args: list[str], always: bool) -> list[str]:
    options, operands, _ = parse_options(args, "t", ("--target-directory",), NO_FLAGS)
    names = {name for name, _ in options}
    if not (always or names & RECURSIVE):
        return []
    return operands if names & TARGET else without_target(operands)


def rsync_roots(args: list[str]) -> list[str]:
    options, operands, _ = parse_options(args, "efBTM", RSYNC_LONG, NO_FLAGS)
    names = {name for name, _ in options}
    excluded = ("--exclude", EXCLUDED) in options and not names & RSYNC_RULES
    return without_target(operands) if names & (RECURSIVE - {"-R"}) and not excluded else []


def tar_words(args: list[str]) -> Iterator[tuple[str, str]]:
    if args and not args[0].startswith("-"):
        letters, args = args[0], args[1:]
        for letter in letters:
            valued = letter in TAR_VALUED and args
            yield "-" + letter, args[0] if valued else ""
            args = args[1:] if valued else args
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if arg.startswith("--") and len(arg) > 2:
            name, eq, value = arg.partition("=")
            if not eq and name in TAR_LONG and i < len(args):
                value, i = args[i], i + 1
            yield name, value
        elif arg.startswith("-") and len(arg) > 1 and arg != "--":
            for k, letter in enumerate(arg[1:], 2):
                value = arg[k:] if letter in TAR_VALUED else ""
                if letter in TAR_VALUED and not value and i < len(args):
                    value, i = args[i], i + 1
                yield "-" + letter, value
                if letter in TAR_VALUED:
                    break
        elif arg != "--":
            yield "", arg


def joined(base: str, path: str) -> str:
    return path if not base or path.startswith(("/", "~", "$PWD", "$HOME", "${PWD}", "${HOME}")) else f"{base}/{path}"


def tar_roots(args: list[str]) -> list[str]:
    words = list(tar_words(args))
    if not TAR_READS & {name for name, _ in words}:
        return []
    base, roots = "", []
    for name, value in words:
        if name in ("-C", "--directory", "--cd"):
            base = joined(base, value)
        elif (name, value) == ("--exclude", EXCLUDED) and not roots:
            return []
        elif not name:
            roots.append(joined(base, value))
    return roots


def zip_roots(args: list[str]) -> list[str]:
    options, operands, _ = parse_options(args, "bt", ("--temp-path",), NO_FLAGS)
    names = {name for name, _ in options}
    if names & {"-R", "--recurse-patterns"}:
        return [".", *operands]
    return operands if names & {"-r", "--recurse-paths"} else []


COPIERS = {"diff": diff_roots, "cp": lambda args: copy_roots(args, False), "scp": lambda args: copy_roots(args, False),
           "mv": lambda args: copy_roots(args, True), "ditto": lambda args: copy_roots(args, True), "rsync": rsync_roots,
           "tar": tar_roots, "bsdtar": tar_roots, "gtar": tar_roots, "zip": zip_roots}


def copied(words: list[str], folder: str, home: str, tops: list[tuple[str, str]]) -> bool:
    k = next((k for k, word in enumerate(words) if posixpath.basename(word) in COPIERS), None)
    if k is None:
        return False
    roots = COPIERS[posixpath.basename(words[k])](words[k + 1:])
    for where in places(folder, tops):
        texts = [expand(root, where, home) for root in roots]
        texts = [text for text in texts if not re.search(r"[$`]", absolute(text, where, home))]
        if any(worst(texts, where, home, suite) != "none" for _, suite in tops):
            return True
    return False


def copies_suite(command: str, folder: str, home: str, tops: list[tuple[str, str]], level: int = 0) -> bool:
    """True when a command in `command`, or in a command string of it, copies, archives or compares a folder that holds the held-out suite."""
    assigned: list[tuple[str, str]] = []
    try:
        commands = walk(command, folder, home, assigned) if level <= LEVELS else None
    except ValueError:
        commands = None
    if commands is None:
        return any(copied(words, folder, home, tops) for words in text_commands(command)
                   if posixpath.basename(words[0]) in (*COPIERS, *LAUNCHERS))
    for words, where in commands:
        inner = peeled(words)
        name = posixpath.basename(inner[0]) if inner else ""
        if carrier(words) or (name in READERS and name != "diff"):
            continue
        if copied(inner, where, home, tops) or any(copies_suite(text, where, home, tops, level + 1) for text in command_strings(words)):
            return True
    return any(copies_suite(value, where, home, tops, level + 1) for value, where in assigned if command_strings([value]))
