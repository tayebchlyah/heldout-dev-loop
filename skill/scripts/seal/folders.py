"""The one folder and path resolution of the `search-wall` rules: paths, moved folders, and the checkouts a call names."""

from __future__ import annotations

import glob
import os
import posixpath
import re
from collections.abc import Iterable
from pathlib import Path

from seal import ACCEPTANCE_DIR

WILD = re.compile(r"[*?\[{]")
BRACE_CAP = 256
UNKNOWN_DIR = "$"


def norm(path: str, fold: bool = True) -> str:
    path = os.path.realpath(re.sub(r"/+", "/", path))
    path = path[len("/private"):] if path.startswith("/private/") else path
    return path.lower() if fold else path


def absolute(text: str, folder: str, home: str) -> str:
    if text == "~" or text.startswith("~/"):
        text = home + text[1:]
    return text if text.startswith("/") else f"{folder}/{text}"


def expand(text: str, folder: str, home: str) -> str:
    text = re.sub(r"\$PWD(?![A-Za-z0-9_])|\$\{PWD\}", lambda _: folder, text)
    return re.sub(r"\$HOME(?![A-Za-z0-9_])|\$\{HOME\}", lambda _: home, text)


def inside(path: str, suite: str) -> bool:
    return path == suite or path.startswith(suite + "/")


def ancestor(path: str, suite: str) -> bool:
    return path == "/" or suite.startswith(path + "/")


def braces(text: str) -> list[str] | None:
    texts = [text]
    while True:
        grown, done = [], True
        for item in texts:
            found = re.search(r"\{([^{}]*,[^{}]*)\}", item)
            if found:
                done = False
                grown += [item[:found.start()] + part + item[found.end():] for part in found.group(1).split(",")]
            else:
                grown.append(item)
        if len(grown) > BRACE_CAP:
            return None
        if done:
            return grown
        texts = grown


def moved(folder: str, target: str, home: str) -> tuple[list[str], bool]:
    """The folders a `cd` to `target` can reach, and whether it can fail (the shell then stays in `folder`)."""
    alts = braces(absolute(expand(target, folder, home), folder, home))
    if alts is None or any(re.search(r"[$`]", alt) for alt in alts):
        return [UNKNOWN_DIR], True
    found: list[str] = []
    for alt in alts:
        matches = glob.glob(alt) if WILD.search(alt) and not os.path.lexists(alt) else []
        found += [posixpath.normpath(path) for path in matches if os.path.isdir(path)] or [posixpath.normpath(alt)]
    return found, len(found) != 1 or not os.path.isdir(found[0])


def is_git_top(path: str) -> bool:
    git = os.path.join(path, ".git")
    return os.path.isfile(git) or all(os.path.exists(os.path.join(git, name)) for name in ("HEAD", "objects", "refs"))


def git_top(path: str) -> str | None:
    path = os.path.realpath(path)
    while not is_git_top(path):
        if path == "/":
            return None
        path = posixpath.dirname(path)
    return path


def holds_nested(path: str, suite: str) -> bool:
    """True when `path` is a git top and `suite` belongs to another checkout below it."""
    real = os.path.realpath(path)
    return is_git_top(real) and norm(f"{real}/{ACCEPTANCE_DIR}") != suite


def common_dir(top: str) -> str:
    """The git folder that all worktrees of the repository share."""
    git = Path(top) / ".git"
    try:
        if git.is_file():
            git = Path(top, git.read_text().removeprefix("gitdir:").strip())
            git = git / (git / "commondir").read_text().strip()
    except (OSError, UnicodeError):
        pass
    return os.path.realpath(git)


def worktrees(common: str) -> list[str]:
    found = [posixpath.dirname(common)] if posixpath.basename(common) == ".git" else []
    for entry in glob.glob(f"{glob.escape(common)}/worktrees/*/gitdir"):
        try:
            found.append(os.path.realpath(posixpath.dirname(os.path.join(posixpath.dirname(entry), Path(entry).read_text().strip()))))
        except (OSError, UnicodeError):
            continue
    return found


def checkouts(paths: Iterable[str]) -> list[str]:
    """The git top of each path, and each worktree of those repositories below a path that is no git top itself."""
    tops: dict[str, None] = {}
    above: list[str] = []
    for path in dict.fromkeys(paths):
        try:
            real = os.path.realpath(path)
        except ValueError:
            continue
        top = git_top(real)
        if top is not None:
            tops[top] = None
        if real != top and os.path.isdir(real):
            above.append(real)
    linked = [tree for common in dict.fromkeys(map(common_dir, tops)) for tree in worktrees(common)] if above else []
    tops.update(dict.fromkeys(tree for tree in linked if any(ancestor(path, tree) for path in above)))
    return list(tops)


def holds_suite(top: str) -> bool:
    return os.path.isdir(f"{top}/{ACCEPTANCE_DIR}")


def suites_of(tops: Iterable[str], linked: bool = False) -> list[tuple[str, str]]:
    """The folded top and suite folder of each checkout that holds `dev-loop.json` and the held-out suite; `linked`: or whose repository has a worktree with the suite."""
    return list(dict.fromkeys((norm(top), norm(f"{top}/{ACCEPTANCE_DIR}")) for top in tops if os.path.isfile(f"{top}/dev-loop.json")
                              and (holds_suite(top) or linked and any(map(holds_suite, worktrees(common_dir(top)))))))


def suites(dirs: Iterable[str]) -> list[tuple[str, str]]:
    return suites_of(checkouts(dirs))


def real_case(path: str) -> str:
    real = ""
    for part in path.split("/")[1:]:
        try:
            names = os.listdir(real or "/")
        except OSError:
            names = []
        real += "/" + next((name for name in names if name.lower() == part.lower()), part)
    return real


def places(folder: str, tops: list[tuple[str, str]]) -> list[str]:
    """`folder`, or the top of each suite when the folder is unknown."""
    return [real_case(top) for top, _ in tops] if folder == UNKNOWN_DIR else [folder]
