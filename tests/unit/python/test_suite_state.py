#!/usr/bin/env python3
"""Tests for the suite state behind a plain `git diff` (`seal.suite_state`, #472): the same answer as git, no program of the repo."""

from __future__ import annotations

import os
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path

from test_devloop import git, put
from test_search_wall import HELD

from seal.folders import suites  # noqa: E402
from seal.suite_git import prints_suite  # noqa: E402

TEST = f"{HELD}/test_x.py"
SUB = f"{HELD}/sub"


def new_time(path: Path) -> None:
    os.utime(path, (2_000_000_000, 2_000_000_000))


def linked(source: Path, target: Path) -> None:
    source.rename(target)
    source.symlink_to(target)


def attribute(top: Path, line: str) -> None:
    put(top / ".gitattributes", line + "\n")
    git(top, "add", ".gitattributes")
    git(top, "commit", "-q", "-m", "attributes")
    new_time(top / TEST)


def checkout_again(top: Path) -> None:
    (top / TEST).unlink()
    git(top, "checkout", "--", TEST)
    new_time(top / TEST)


def driver(top: Path, command: str) -> None:
    put(top / ".git" / "info" / "attributes", f"{HELD}/* filter=x\n")
    git(top, "config", "filter.x.clean", command)
    new_time(top / TEST)


def ignored_link(top: Path) -> None:
    linked(top / SUB, top.parent / "sub")
    put(top / ".git" / "info" / "exclude", "sub\n")


def submodule(top: Path) -> None:
    fixture = top / HELD / "fixture"
    fixture.mkdir()
    git(fixture, "init", "-q")
    git(fixture, "commit", "-q", "--allow-empty", "-m", "init")
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "fixture")


def fifo_for(path: Path) -> None:
    path.unlink()
    os.mkfifo(path)


def replaced_commit(top: Path) -> None:
    git(top, "commit", "-q", "--allow-empty", "-m", "next")
    git(top, "replace", "HEAD", "HEAD~1")


class SuiteStateTests(unittest.TestCase):
    def check(self, want: bool, change: Callable[[Path], object], text: bytes = b"one\ntwo\n", held: str = HELD,
              object_format: str = "sha1", folder: str = "") -> None:
        with tempfile.TemporaryDirectory() as tmp:
            top = Path(tmp).resolve() / "repo"
            for name, data in {"dev-loop.json": b"{}", f"{held}/test_x.py": text, f"{held}/sub/a.py": b"a\n", "src/a.py": b"a\n"}.items():
                (top / name).parent.mkdir(parents=True, exist_ok=True)
                (top / name).write_bytes(data)
            git(top, "init", "-q", "-b", "main", f"--object-format={object_format}")
            git(top, "config", "core.autocrlf", "false")
            git(top, "add", "-A")
            git(top, "commit", "-q", "-m", "init")
            change(top)
            self.assertEqual(prints_suite("git diff", str(top / folder), "/nonexistent", suites([str(top)])), want)
            self.assertFalse((top.parent / "ran").exists())

    def test_a_suite_that_git_shows_as_changed_slow(self) -> None:
        for name, change, options in [
            ("changed", lambda top: put(top / TEST, "x"), {}),
            ("gone", lambda top: (top / TEST).unlink(), {}),
            ("executable", lambda top: (top / TEST).chmod(0o755), {}),
            ("a link", lambda top: linked(top / TEST, top.parent / "moved.py"), {}),
            ("a fifo", lambda top: fifo_for(top / TEST), {}),
            ("an ignored link for a folder", ignored_link, {}),
            ("text would change the line ends", lambda top: attribute(top, "* text"), {"text": b"one\r\ntwo\r\n"}),
            ("ident would change a line", lambda top: attribute(top, "* ident"), {"text": b"$Id: abc $\n"}),
            ("a filter of the repo", lambda top: driver(top, "sed s/one/other/"), {}),
            ("the index has another case", lambda top: put(top / TEST, "x"), {"held": "Tests/acceptance"}),
            ("a submodule", submodule, {}),
            ("a replaced commit", replaced_commit, {}),
            ("the index is a fifo", lambda top: fifo_for(top / ".git" / "index"), {}),
            ("a folder .git that is no repo", lambda top: (put(top / TEST, "x"), (top / "src" / ".git").mkdir()), {"folder": "src"}),
        ]:
            with self.subTest(name):
                if name == "the index has another case" and not Path(__file__.upper()).exists():
                    continue
                self.check(True, change, **options)

    def test_a_suite_that_git_shows_as_unchanged_slow(self) -> None:
        for name, change, options in [
            ("clean", lambda top: None, {}),
            ("new time", lambda top: new_time(top / TEST), {}),
            ("sha256", lambda top: new_time(top / TEST), {"object_format": "sha256"}),
            ("line ends of the checkout", lambda top: (attribute(top, "*.py text eol=crlf"), checkout_again(top)), {}),
            ("autocrlf", lambda top: (git(top, "config", "core.autocrlf", "true"), checkout_again(top)), {}),
            ("a filter with no driver", lambda top: attribute(top, "* filter=none"), {}),
            ("a sparse checkout", lambda top: git(top, "sparse-checkout", "set", "--no-cone", "/src/"), {}),
        ]:
            with self.subTest(name):
                self.check(False, change, **options)

    def test_no_program_of_the_repo_runs(self) -> None:
        def programs(top: Path) -> None:
            program = top.parent / "program"
            put(program, f"#!/bin/sh\ntouch '{top.parent}/ran'\ncat\n")
            program.chmod(0o755)
            driver(top, str(program))
            for key in ("filter.x.process", "filter.x.smudge", "core.fsmonitor", "diff.external", "core.pager"):
                git(top, "config", key, str(program))

        self.check(True, programs)


if __name__ == "__main__":
    unittest.main()
