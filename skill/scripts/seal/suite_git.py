"""The git content rule of `search-wall`: a git command that prints the held-out suite (`git diff`, `git show`, `git log -p`)."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator
from pathlib import Path

from seal import ACCEPTANCE_DIR, run_git
from seal.folders import absolute, expand, git_top, places
from seal.search import git_call, is_pathspec, parse_options, pathspec_scope, walk, worst
from seal.suite_collect import text_commands
from seal.suite_run import CARRIERS, LEVELS, READERS, carrier, command_strings, peeled

DIFFS = ("diff", "difftool", "range-diff")
WITH_PATCH = ("log", "whatchanged", "reflog", "diff-tree", "diff-index", "diff-files", "stash show", "stash list")
PATCH = frozenset(("-p", "-U", "-c", "--unified", "--cc", "--dd", "--remerge-diff", "--binary", "--patch-with-stat", "--patch-with-raw"))
NAMES_ONLY = frozenset("""--stat --numstat --shortstat --dirstat --cumulative --dirstat-by-file --summary --name-only
    --name-status --raw --compact-summary --quiet --no-patch -s""".split())
VALUED = tuple("""--since --until --after --before --author --committer --grep --max-count --skip --output --diff-filter
    --word-diff-regex --src-prefix --dst-prefix --line-prefix --inter-hunk-context --date --output-directory --tool
    --skip-to --rotate-to --decorate-refs --decorate-refs-exclude --glob --exclude""".split())
FLAGS = NAMES_ONLY | frozenset("""--cached --staged --no-index --merge-base --stdout --exit-code --check --color --color-words
    --word-diff --text --binary --full-index --function-context --textconv --ignore-all-space --ignore-space-change
    --ignore-space-at-eol --ignore-blank-lines --minimal --patience --histogram --find-renames --find-copies
    --find-copies-harder --relative --follow --graph --decorate --oneline --all --branches --tags --remotes --reverse --merges
    --first-parent --abbrev --abbrev-commit --pickaxe-all --pickaxe-regex --full-diff --cc --dd --remerge-diff --patch
    --patch-with-stat --patch-with-raw --unified --ext-diff --pretty --format""".split())
CHANGING = frozenset("reset stash checkout switch restore cherry-pick revert merge pull rebase apply am read-tree rm mv".split())
BLOB = re.compile(r"(?!:[/!^(])(?:[^:{]|\{[^}]*\})*:(?:[0-3]:)?(.+)", re.S)
CURRENT = {"HEAD", "@"}
TEXT_HEREDOC = re.compile(r"""^((?!.*(?:\||>\())(?:(?:[^\n'"#]|"[^"\n]*"|'[^'\n]*')*[;&])?[ \t]*(?:cat|tee|git[ \t]+commit)(?!\S)"""
                          r"""[^\n(<`\\;&]*<<[ \t]*(['"])([A-Za-z_]\w*)\2[^\n(<`\\]*)\n(?:.*\n)*?\3$""", re.M)


def patch_shown(name: str, options: set[str]) -> bool:
    patch = bool(options & PATCH) or any(option.startswith("--pat") for option in options)
    if name == "format-patch":
        return "--stdout" in options
    if name in WITH_PATCH:
        return patch or ("-v" if name == "stash show" else "-u") in options
    return patch or "-u" in options or not options & NAMES_ONLY


def suite_unchanged(folder: str) -> bool:
    top = git_top(folder)
    if top is None:
        return False
    status = run_git(Path(top), "status", "--porcelain", "--untracked-files=all", "--", ACCEPTANCE_DIR)
    return status.returncode == 0 and not status.stdout.strip()


def git_prints(args: list[str], folder: str, home: str, tops: list[tuple[str, str]], changed: bool) -> bool:
    folder, words = git_call(args, folder, home)
    name = " ".join(words[:2]) if words[:1] == ["stash"] else "".join(words[:1])
    if name in ("blame", "annotate"):
        return any(worst([word], where, home, suite) == "inside" for where in places(folder, tops)
                   for word in (expand(word, where, home) for word in words[1:] if not word.startswith("-"))
                   if not re.search(r"[$`]", word) for _, suite in tops)
    if name not in (*DIFFS, *WITH_PATCH, "show", "format-patch", "cat-file"):
        return False
    flags = FLAGS - {"--cc"} if name == "format-patch" else FLAGS
    options, operands, split = parse_options(words[name.count(" ") + 1:], "SGOLnUloI", VALUED, flags)
    names = {option for option, _ in options}
    return any(prints_at(name, options, names, operands, split, where, home, tops, changed) for where in places(folder, tops))


def prints_at(name: str, options: list[tuple[str, str | None]], names: set[str], operands: list[str], split: int | None,
              folder: str, home: str, tops: list[tuple[str, str]], changed: bool) -> bool:
    top = git_top(folder) or folder
    if "--no-index" in names:
        specs, revs = operands, []
    elif split is not None:
        specs, revs = operands[split:], operands[:split]
    else:
        specs = [operand for operand in operands if is_pathspec(operand, folder, home)]
        revs = [operand for operand in operands if operand not in specs]
    blobs = [found.group(1) for found in map(BLOB.fullmatch, revs) if found]
    blobs += [(value or "").rsplit(":", 1)[-1] for option, value in options if option == "-L" and name == "log"]
    blobs = [absolute(expand(blob, folder, home), folder if blob.startswith(("./", "../")) else top, home) for blob in blobs]
    named = [worst([blob], folder, home, suite) for blob in blobs if not re.search(r"[$`]", blob) for _, suite in tops]
    if "inside" in named:
        return True
    if name == "cat-file" or not patch_shown(name, names):
        return False
    positive, excluded = pathspec_scope(specs, folder, home, tops)
    if "?" in names and split is None:
        positive = []
    if blobs and all(BLOB.fullmatch(rev) for rev in revs):
        return name in DIFFS and "ancestor" in named
    if name == "diff" and set(revs) <= CURRENT and "--no-index" not in names and not changed and suite_unchanged(folder):
        return False
    return any(worst([root], folder, home, suite) != "none" and not excluded(root, suite)
               for root in positive or [top] for _, suite in tops)


def git_calls(command: str, folder: str, home: str, level: int = 0) -> Iterator[tuple[list[str], str]]:
    assigned: list[tuple[str, str]] = []
    try:
        commands = walk(command, folder, home, assigned) if level <= LEVELS else None
    except ValueError:
        commands = None
    if commands is None:
        yield from ((words[1:], folder) for words in text_commands(TEXT_HEREDOC.sub(r"\1", command)) if posixpath.basename(words[0]) == "git")
        return
    for value, where in assigned:
        if command_strings([value]):
            yield from git_calls(value, where, home, level + 1)
    for words, where in commands:
        inner = peeled(words)
        k = next((k for k, word in enumerate(inner) if posixpath.basename(word) == "git"), None)
        reader = bool(inner) and k != 0 and posixpath.basename(inner[0]) in (*READERS, *CARRIERS)
        if k is not None and not reader:
            yield inner[k + 1:], where
        if not (carrier(words) or reader):
            for text in command_strings(words):
                yield from git_calls(text, where, home, level + 1)


def prints_suite(command: str, folder: str, home: str, tops: list[tuple[str, str]]) -> bool:
    """True when a git command in `command`, or in a command string of it, prints the content of the held-out suite."""
    changed = False
    for args, where in git_calls(command, folder, home):
        if git_prints(args, where, home, tops, changed):
            return True
        words = git_call(args, where, home)[1]
        changed = changed or bool(CHANGING & set(words[:1])) and words[:2] not in (["stash", "list"], ["stash", "show"])
    return False
