#!/usr/bin/env python3
"""Resolve the notes folder for a repo from env or the main worktree files."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Mapping


class NotesPathError(Exception):
    pass


class NotesInRepo(NotesPathError):
    def __init__(self, message: str, path: Path) -> None:
        super().__init__(message)
        self.path = path


class TrackedLocalFile(NotesPathError):
    """The main worktree `dev-loop.local.json` is tracked by git: a branch could change it."""


GIT_ENV_PINS = {"GIT_NO_REPLACE_OBJECTS": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1"}
GIT_CONFIG_PINS = (("core.fsmonitor", "false"), ("log.showSignature", "false"), ("diff.autoRefreshIndex", "false"))


def pinned_env(env: Mapping[str, str]) -> dict[str, str]:
    out = {**env, **GIT_ENV_PINS}
    raw = out.get("GIT_CONFIG_COUNT", "")
    count = int(raw) if raw.isdigit() else 0
    for index, (key, value) in enumerate(GIT_CONFIG_PINS, count):
        out[f"GIT_CONFIG_KEY_{index}"] = key
        out[f"GIT_CONFIG_VALUE_{index}"] = value
    out["GIT_CONFIG_COUNT"] = str(count + len(GIT_CONFIG_PINS))
    return out


def run_git(repo: Path, *args: str) -> subprocess.CompletedProcess[bytes] | None:
    try:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, env=pinned_env(os.environ))
    except OSError:
        return None


def git_path(repo: Path, *args: str) -> Path | None:
    result = run_git(repo, *args)
    if result is None:
        return None
    out = result.stdout.decode(errors="replace").strip()
    return Path(out) if result.returncode == 0 and out else None


def git_dirs(repo: Path) -> tuple[str, str, str] | None:
    result = run_git(repo, "rev-parse", "--path-format=absolute", "--absolute-git-dir", "--git-common-dir",
                     "--show-toplevel")
    if result is None or result.returncode != 0:
        return None
    parts = result.stdout.decode(errors="replace").rstrip("\n").split("\n")
    if len(parts) != 3:
        common = "\n".join(parts[1:])
        raise NotesPathError(f"worktree redirect: {os.path.realpath(repo)} (git dir {parts[0]}, common {common})")
    git_dir, common, top = (os.path.realpath(line) for line in parts)
    return git_dir, common, top


def redirect(dirs: tuple[str, str, str] | None, env: Mapping[str, str]) -> tuple[str, str, str] | None:
    if dirs is None:
        return None
    git_dir, common, top = dirs
    expect = env.get("DEVLOOP_EXPECT_COMMON")
    redirected = bool(expect) and os.path.realpath(expect) != common
    if git_dir != common and (os.path.dirname(os.path.dirname(git_dir)) != common or Path(common).is_relative_to(top)):
        redirected = True
    return (top, git_dir, common) if redirected else None


def linked_tops(common: Path) -> list[str]:
    tops = []
    for entry in sorted((common / "worktrees").glob("*/gitdir")):
        try:
            gitfile = entry.read_text().strip()
        except OSError:
            continue
        if gitfile:
            tops.append(os.path.realpath(entry.parent / Path(gitfile).parent))
    return tops


def gitfile_into_worktrees(folder: Path, common: Path) -> bool:
    gitfile = folder / ".git"
    if not gitfile.is_file():
        return False
    try:
        first = gitfile.read_text().partition("\n")[0]
    except (OSError, ValueError):
        return False
    if not first.startswith("gitdir:"):
        return False
    target = os.path.realpath(folder / first[len("gitdir:"):].strip())
    return Path(target).is_relative_to(Path(os.path.realpath(common)) / "worktrees")


def writable_by_child(path: Path, dirs: tuple[str, str, str] | None) -> bool:
    if dirs is None:
        return False
    real = Path(os.path.realpath(path))
    git_dir, common, top = dirs
    folders = [common, *linked_tops(Path(common))]
    if git_dir != common:
        folders.append(top)
    if any(real.is_relative_to(folder) for folder in folders):
        return True
    return any(gitfile_into_worktrees(folder, Path(common)) for folder in [real, *real.parents])


def expand(value: str, base: Path, home: Path) -> Path:
    if value == "~" or value.startswith("~/"):
        return home / value[2:]
    path = Path(value)
    return path if path.is_absolute() else base / path


def notes_value(text: str | bytes, label: str) -> str | None:
    try:
        value = json.loads(text).get("notes")
    except (ValueError, AttributeError) as exc:
        raise NotesPathError(f"invalid {label}: {exc}") from exc
    return value if isinstance(value, str) and value else None


def read_notes(file: Path) -> str | None:
    if not file.is_file():
        return None
    try:
        text = file.read_text()
    except OSError as exc:
        raise NotesPathError(f"invalid {file}: {exc}") from exc
    return notes_value(text, str(file))


def main_ref(repo: Path) -> str | None:
    for ref in ("refs/remotes/origin/main", "refs/heads/main"):
        probe = run_git(repo, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}")
        if probe is None:
            return None
        if probe.returncode == 0:
            return ref
    return None


def read_main_ref_notes(repo: Path) -> tuple[str, str] | None:
    ref = main_ref(repo)
    if not ref:
        return None
    label = f"{ref}:dev-loop.json"
    shown = run_git(repo, "show", label)
    if shown is None:
        return None
    value = notes_value(shown.stdout, label) if shown.returncode == 0 else None
    return (value, label) if value else None


def worktrees(repo: Path) -> tuple[Path, Path]:
    """The worktree of repo and the main worktree."""
    worktree = git_path(repo, "rev-parse", "--show-toplevel") or repo
    common = git_path(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return worktree, common.parent if common else worktree


def tracked(main: Path) -> bool:
    result = run_git(main, "ls-files", "--error-unmatch", "dev-loop.local.json")
    return result is not None and result.returncode == 0


def resolve(repo: Path, env: Mapping[str, str], home: Path) -> Path:
    """`DEV_LOOP_NOTES` (relative to the repo worktree), else `dev-loop.local.json` read from disk in the main
    worktree (no `notes` key or an empty one: falls through), then `notes` in `dev-loop.json` read from the main
    ref, never from disk: a branch checked out in the main worktree cannot change it. No main ref or no file on
    it: no notes key. A file that is not a JSON object fails. A feature worktree's own files are never read.
    A redirected linked worktree fails, and so does a notes folder inside the git folder or a linked worktree."""
    dirs = git_dirs(repo)
    refused = redirect(dirs, env)
    if refused:
        top, git_dir, common = refused
        raise NotesPathError(f"worktree redirect: {top} (git dir {git_dir}, common {common})")
    worktree, main = worktrees(repo)
    found: tuple[str, Path, str] | None = None
    if env.get("DEV_LOOP_NOTES"):
        found = (env["DEV_LOOP_NOTES"], worktree, "DEV_LOOP_NOTES")
    elif tracked(main):
        raise TrackedLocalFile(f"{main / 'dev-loop.local.json'} is tracked by git: run git rm --cached dev-loop.local.json")
    if not found:
        value = read_notes(main / "dev-loop.local.json")
        if value:
            found = (value, main, str(main / "dev-loop.local.json"))
    if not found:
        shared = read_main_ref_notes(repo)
        if shared:
            found = (shared[0], main, shared[1])
    if not found:
        raise NotesPathError(f'no notes path for {repo}. Write {{"notes": "<path>"}} to {main / "dev-loop.local.json"}')
    path, source = expand(found[0], found[1], home), found[2]
    if not path.is_dir():
        if source.startswith("refs/"):
            fix = f"Change notes in dev-loop.json on main, or write {main / 'dev-loop.local.json'}"
        else:
            fix = f"Create it or change {'DEV_LOOP_NOTES' if source == 'DEV_LOOP_NOTES' else f'the path in {source}'}"
        raise NotesPathError(f"notes folder does not exist: {path} (from {source}). {fix}")
    if writable_by_child(path, dirs):
        raise NotesInRepo(f"notes folder is inside a git folder or a linked worktree: {path} (from {source})", path)
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".")
    args = parser.parse_args()
    try:
        print(resolve(Path(args.repo).resolve(), os.environ, Path.home()))
    except NotesPathError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
