"""The copy rule of `search-wall`: a command that reads a folder above the held-out suite with all its files (`cp -r`, `tar c`, `diff -r`)."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Callable, Iterator
from fnmatch import fnmatchcase
from typing import NamedTuple

from seal.folders import absolute, braces, expand, norm, places
from seal.search import parse_options, walk, worst
from seal.suite_collect import text_commands
from seal.suite_run import LEVELS, carrier, command_strings, peeled

RECURSIVE = {"-r", "-R", "-a", "--recursive", "--archive"}
TARGET = {"-t", "--target-directory"}
TAR_VALUED = "fbCTXI"
TAR_LONG = ("--file", "--directory", "--cd", "--exclude")
FILE = "\x01"


class Copy(NamedTuple):
    folder: str
    root: str
    excluded: Callable[[str], bool]


def chain(printed: str, depth: int) -> list[str]:
    parts = printed.split("/")
    return ["/".join(parts[:k]) for k in range(len(parts) - depth + 1, len(parts) + 1)]


def tails(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[k:]) for k in range(len(parts))]


def whole(pattern: str) -> str:
    return re.sub(r"(/\*+|/)$", "", pattern)


def no_exclusion(rel: str) -> bool:
    return False


def options_of(args: list[str], short: str, long: tuple[str, ...]) -> tuple[list[tuple[str, str]], list[str]]:
    options, operands, _ = parse_options(args, short, long, frozenset())
    return [(name, value or "") for name, value in options], operands


def diff_copies(args: list[str], folder: str) -> Iterator[Copy]:
    options, operands = options_of(args, "xXIFULWCSD", ("--exclude", "--exclude-from", "--label", "--starting-file"))
    if {"-r", "--recursive"} & {name for name, _ in options}:
        skipped = [value for name, value in options if name in ("-x", "--exclude")]
        for root in operands:
            yield Copy(folder, root, lambda rel: any(fnmatchcase(part, value) for value in skipped for part in rel.split("/")))


def copy_sources(args: list[str], folder: str, always: bool) -> Iterator[Copy]:
    options, operands = options_of(args, "t", ("--target-directory",))
    names = {name for name, _ in options}
    if always or names & RECURSIVE:
        for root in operands if names & TARGET else operands[:-1]:
            yield Copy(folder, root, no_exclusion)


def rsync_excludes(value: str, rel: str, root: str) -> bool:
    name = "" if root.endswith("/") or root in (".", "..") else posixpath.basename(root) + "/"
    paths = chain(name + rel, len(rel.split("/")))
    value = whole(value)
    if value.startswith("/"):
        return any(fnmatchcase(path, value[1:]) for path in paths)
    return any(fnmatchcase(tail, value) for path in paths for tail in tails(path))


def rsync_copies(args: list[str], folder: str) -> Iterator[Copy]:
    options, operands = options_of(args, "efBTM", ("--exclude", "--include", "--filter", "--rsh"))
    if not {name for name, _ in options} & RECURSIVE:
        return
    skipped: list[str] = []
    for name, value in options:
        rule = re.fullmatch(r"(?:-|exclude)[ _](.+)", value) if name in ("-f", "--filter") else None
        if name == "--exclude" or rule:
            skipped.append(rule.group(1) if rule else value)
        elif name in ("--include", "--include-from", "-f", "--filter", "-F"):
            break
    for root in operands[:-1] or operands:
        yield Copy(folder, root, lambda rel, root=root: any(rsync_excludes(value, rel, root) for value in skipped))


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


def tar_copies(args: list[str], folder: str, home: str) -> Iterator[Copy]:
    words = list(tar_words(args))
    if not {"-c", "-r", "-u", "--create", "--append", "--update"} & {name for name, _ in words}:
        return
    skipped = [whole(value) for name, value in words if name == "--exclude"]
    for name, value in words:
        if name in ("-C", "--directory", "--cd"):
            folder = absolute(expand(value, folder, home), folder, home)
        elif not name:
            yield Copy(folder, value, lambda rel, root=value: any(
                fnmatchcase(tail, pattern) for pattern in skipped
                for path in chain(f"{root.rstrip('/')}/{rel}", len(rel.split("/"))) for tail in tails(path)))


def zip_copies(args: list[str], folder: str) -> Iterator[Copy]:
    cut = next((k for k, arg in enumerate(args) if arg in ("-x", "--exclude")), len(args))
    options, operands = options_of(args[:cut], "bt", ("--temp-path",))
    if {name for name, _ in options} & {"-r", "-R", "--recurse-paths", "--recurse-patterns"}:
        skipped = args[cut + 1:]
        for root in operands[1:]:
            yield Copy(folder, root, lambda rel, root=root: any(
                fnmatchcase(posixpath.normpath(f"{root}/{rel}/{FILE}").lstrip("/"), value) for value in skipped))


def copies(words: list[str], folder: str, home: str) -> Iterator[Copy]:
    for k, word in enumerate(words):
        name, args = posixpath.basename(word), words[k + 1:]
        if name == "diff":
            yield from diff_copies(args, folder)
        elif name in ("cp", "scp", "mv", "ditto"):
            yield from copy_sources(args, folder, name in ("mv", "ditto"))
        elif name == "rsync":
            yield from rsync_copies(args, folder)
        elif name in ("tar", "bsdtar", "gtar"):
            yield from tar_copies(args, folder, home)
        elif name == "zip":
            yield from zip_copies(args, folder)


def reaches(copy: Copy, home: str, tops: list[tuple[str, str]]) -> bool:
    for where in places(copy.folder, tops):
        root = expand(copy.root, where, home)
        if re.search(r"[$`]", absolute(root, where, home)):
            continue
        for _, suite in tops:
            kind = worst([root], where, home, suite)
            if kind == "none":
                continue
            for alt in braces(root) or [root]:
                base = norm(absolute(alt, where, home)).rstrip("/")
                if not suite.startswith(base + "/") or not copy.excluded(suite[len(base) + 1:]):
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
        return any(reaches(copy, home, tops) for words in text_commands(command) for copy in copies(words, folder, home))
    for words, where in commands:
        if carrier(words):
            continue
        if any(reaches(copy, home, tops) for copy in copies(peeled(words), where, home)):
            return True
        if any(copies_suite(text, where, home, tops, level + 1) for text in command_strings(words)):
            return True
    return any(copies_suite(value, where, home, tops, level + 1) for value, where in assigned if command_strings([value]))
