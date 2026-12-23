#!/usr/bin/env python3
"""Tests for the `search-wall` git content rule (`seal.suite_git`)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from test_devloop import git, put
from test_search_wall import HELD, search_repo

from seal.folders import suites  # noqa: E402
from seal.suite_git import prints_suite  # noqa: E402

OUT = f"':!{HELD}'"


class SuiteGitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.top = search_repo(Path(tmp.name).resolve() / "repo", cli=None)
        git(cls.top, "add", "-A")
        git(cls.top, "commit", "-q", "-m", "init")
        cls.tops = suites([str(cls.top)])

    def check(self, commands: tuple[str, ...], expected: bool, folder: str = "") -> None:
        for command in commands:
            with self.subTest(command=command, folder=folder):
                self.assertEqual(prints_suite(command, str(self.top / folder), "/nonexistent", self.tops), expected)

    def test_a_command_that_prints_the_suite(self) -> None:
        self.check(("git diff main...HEAD", "git diff main", "git show", "git show HEAD", "git log -p -1", "git log -u", "git log --patch",
                    "git log --stat -p", "git log -U5", "git format-patch --stdout main", "git stash show -p", "git diff-tree -p HEAD",
                    "git diff main -- tests", "git diff main -- .", "git diff main -- '*.py'", "git diff main 'tests/*.py'",
                    f"git show HEAD:{HELD}/test_x.py", f"git show --stat HEAD:{HELD}/test_x.py", f"git cat-file -p HEAD:{HELD}/test_x.py",
                    f"git log -L1,5:{HELD}/test_x.py", "git diff HEAD~1:tests HEAD:tests", "git show ':/fix the bug'",
                    "git --no-pager diff main", "git -C src diff main", "cd src && git diff main", "cd $X && git diff main",
                    "git diff main -- $F", "timeout 5 git diff main", "bash -c 'git diff main'", "echo hi | xargs git show",
                    "git diff main | head", "git diff main -- . ':!src'", f"git diff main -- . ':(exclude,glob){HELD}/*'",
                    "git diff --no-index src tests", "git diff main && echo \"it's", "GIT_PAGER=cat git show HEAD",
                    f"git diff main -- . ':!TESTS/ACCEPTANCE'"), True)

    def test_a_command_that_leaves_the_suite_out(self) -> None:
        self.check((f"git diff main...HEAD -- . {OUT}", f"git diff main . {OUT}", f"git show HEAD -- . {OUT}", f"git log -p -- {OUT}",
                    f"git diff main -- . ':(exclude){HELD}'", f"git diff main -- . ':!{HELD}/**'", f"git diff main -- . ':!{HELD}/'",
                    "git diff main -- . ':!tests'", "git diff main -- src", "git diff main -- src README.md", "git show HEAD -- 'src/*.py'",
                    "git diff main README.md", "git diff --stat main", "git diff --name-only main...HEAD", "git diff --name-status main",
                    "git show --stat HEAD", "git show -s --format=%B HEAD", "git log --oneline -5", "git log -1 --stat", "git log -S make",
                    "git show HEAD:src/app.py", "git show HEAD:./README.md", "git show HEAD:tests", "git cat-file -p HEAD",
                    "git log -L1,2:src/app.py", "git stash show", "git stash show -u", "git stash list", "git format-patch -1", "git status",
                    "git diff HEAD:README.md HEAD:src/app.py", "git commit -m 'git show HEAD'", "echo git diff main",
                    "grep -n 'git diff' README.md", "man git diff", f"cd $X && git diff main -- . {OUT}", "cd $X && git diff main -- src",
                    "git diff --no-index src README.md", "git diff main -- src && echo \"it's"), False)
        self.check(("git diff main -- .", f"git diff main -- . {OUT}", "git show HEAD:./app.py"), False, "src")

    def test_a_plain_diff_follows_the_state_of_the_suite(self) -> None:
        plain = ("git diff", "git diff --cached", "git diff --staged", "git diff HEAD", "git add -A && git diff --cached")
        self.check(plain, False)
        path = self.top / HELD / "test_x.py"
        text = path.read_text()
        self.addCleanup(path.write_text, text)
        put(path, "changed\n")
        self.check(plain, True)
        self.check((f"git diff -- . {OUT}", "git diff src", "git diff --stat"), False)
        path.write_text(text)
        self.check(('git diff > "$T/p.diff"; echo "it\'s\necho "', "git diff main -- src >x; wc x; echo 'a"), False)


if __name__ == "__main__":
    unittest.main()
