#!/usr/bin/env python3
"""Tests for the main-session read rule of `search-wall` (`seal.suite_read`, D3)."""

from __future__ import annotations

import shlex
import tempfile
import time
import unittest
from pathlib import Path

from test_devloop import put
from test_search_wall import HELD, search_repo

from seal.folders import suites  # noqa: E402
from seal.suite_read import read_denied  # noqa: E402
from seal.suite_run import LEVELS  # noqa: E402

D = "python3 .agents/skills/dev-loop/scripts/devloop.py"
T = f"{HELD}/test_x.py"


class SuiteReadTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.top = search_repo(self.tmp / "repo")
        put(self.top / "scripts/acceptance.sh", "#!/bin/sh\n")
        put(self.top / "docs/plan.md", "# plan\n")
        self.tops = suites([str(self.top)])

    def call(self, tool: str, tool_input: dict, home: str = "/nonexistent", tops: list | None = None) -> bool:
        return read_denied(tool, tool_input, str(self.top), home, self.tops if tops is None else tops)

    def bash(self, command: str, home: str = "/nonexistent") -> bool:
        results = {self.call(tool, {"command": command}, home) for tool in ("Bash", "Monitor")}
        self.assertEqual(len(results), 1, command)
        return results.pop()

    def test_read_set_is_denied(self) -> None:
        for tool, tool_input in (("Read", {"file_path": f"{HELD}/test_x.py"}),
                                 ("Read", {"file_path": f"{self.top}/{HELD}/test_x.py"}),
                                 ("Grep", {"pattern": "make", "path": HELD}), ("Glob", {"pattern": f"{HELD}/*.py"})):
            with self.subTest(tool=tool, tool_input=tool_input):
                self.assertTrue(self.call(tool, tool_input))
        for command in (f"cat {HELD}/test_x.py", f"head -5 {HELD}/test_x.py", "cd tests && cat acceptance/test_x.py",
                        "cat tests/*/test_x.py", "wc -l **/*.py", "cat tests/**", "cat **/acceptance/./test_x.py", f"grep -n make {HELD}/test_x.py", f"python3 {HELD}/test_x.py",
                        f"cp {HELD}/test_x.py /tmp/x", f"cat {HELD}", "cat tests/{unit,acceptance}/test_x.py",
                        f"sed -n 1p {HELD}/test_x.py", f"awk 1 {HELD}/test_x.py", f"rg make {HELD}", f"find {HELD}",
                        f"csh <<'X'\ncat {HELD}/test_x.py\nX",
                        f'ls "$(cat {HELD}/test_x.py)"', f'ls "`cat {HELD}/test_x.py`"',
                        f"true #'\ncat {HELD}/test_x.py\n#'", f"echo $(date)#; cat {HELD}/test_x.py"):
            with self.subTest(command=command):
                self.assertTrue(self.bash(command))
        self.assertTrue(self.bash(f"less ~/repo/{HELD}/test_x.py", home=str(self.tmp)))

    def test_any_command_word_is_a_read_operand(self) -> None:
        for command in (f"cd {HELD} && python3 -m unittest test_x", f"cd {HELD} && python3 -m unittest",
                        "python3 -m unittest tests.acceptance.test_x", f"wc -l {HELD}/test_x.py", f"nl {HELD}/test_x.py",
                        f"tac {HELD}/test_x.py", f"diff {HELD}/test_x.py /dev/null", f"tar cf - {HELD}",
                        f"timeout 5 cat {HELD}/test_x.py", f"command cat {HELD}/test_x.py", f"ls {HELD}",
                        f"git diff origin/main -- {HELD}", f"cd {HELD} && echo hi"):
            with self.subTest(command=command):
                self.assertTrue(self.bash(command))

    def test_unreadable_command_with_a_suite_path_is_a_read(self) -> None:
        for command, expected in ((f'cat {HELD}/test_x.py\necho "', True), (f'echo "\ncat {self.top}/{HELD}/x', True),
                                  ('cat src/app.py\necho "', False)):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command), expected)

    def test_open_gaps_fail_closed(self) -> None:
        many = "{,}" * 9
        for command in (f"cat {HELD}/{many}test_x.py", f'cd "$(git rev-parse --show-toplevel)" && cat {HELD}/test_x.py',
                        f"cat $PWD/{HELD}/test_x.py", f"cat ${{PWD}}/{HELD}/test_x.py", f"cd tests && cat $PWD/acceptance/test_x.py"):
            with self.subTest(command=command):
                self.assertTrue(self.bash(command))
        for var in ("$HOME", "${HOME}"):
            with self.subTest(var=var):
                self.assertTrue(self.bash(f"cat {var}/repo/{HELD}/test_x.py", home=str(self.tmp)))
        for command in (f"cat $PWDX/{HELD}/test_x.py", f"cat $HOMEDIR/repo/{HELD}/test_x.py", f"cat `pwd`/{HELD}/test_x.py",
                        f'cd "$(git rev-parse --show-toplevel)" && cat src/app.py'):
            with self.subTest(command=command):
                self.assertFalse(self.bash(command, home=str(self.tmp)))

    def test_other_text_is_no_read(self) -> None:
        for command in (f'git commit -m "fix {HELD}/test_x.py name"', f"echo {HELD}", f"grep -n {HELD}/ docs/plan.md",
                        "cat src/app.py", "wc -l src/**/*.py", "ls **/*.md", "cat scripts/acceptance.sh", f"cat {HELD}/new_test.py",
                        f"sed 's|{HELD}|x|' docs/plan.md", f"python3 -c 'open(\"{HELD}/test_x.py\")'",
                        f"cat $D/{HELD}/test_x.py", "cat 'x", f"cat > notes.md <<'EOF'\ncat {HELD}/test_x.py\nEOF"):
            with self.subTest(command=command):
                self.assertFalse(self.bash(command))
        for tool, tool_input in (("Grep", {"pattern": f"{HELD}/", "path": "docs/plan.md"}),
                                 ("Read", {"file_path": "src/app.py"}), ("Glob", {"pattern": "**/*.py"})):
            with self.subTest(tool=tool):
                self.assertFalse(self.call(tool, tool_input))

    def test_a_wildcard_of_a_git_call_is_a_pathspec(self) -> None:
        for command, expected in ((f"git diff main -- '**/*.py' ':!{HELD}'", False), ("git diff --stat main -- '**/*.py'", False),
                                  ("git ls-files '**/*.py'", False), ("env X=1 git ls-files 'tests/*'", False),
                                  (f"git diff main -- {HELD}", True), ("git diff main -- tests/{unit,acceptance}", True)):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command), expected)

    def test_exclusion_forms_are_no_read(self) -> None:
        for command in (f"find . -path ./{HELD} -prune -o -name '*.py' -print", f"find . -not -path '*/{HELD}/*' -name '*.py'",
                        f"rg -g '!{HELD}/**' make", "grep -rn --exclude-dir=acceptance make .",
                        f"git grep make -- . ':!{HELD}'"):
            with self.subTest(command=command):
                self.assertFalse(self.bash(command))

    def test_python_script_argv_is_no_read(self) -> None:
        devloop = "python3 .agents/skills/dev-loop/scripts/devloop.py"
        for command, expected in ((f'{devloop} decide --kind discovery --what "{HELD}/test_x.py is slow" --why x --evidence y', False),
                                  (f"python3 -c 'print(1)'", False), (f"python3 -m {HELD}", True),
                                  (f"python3 -m pytest {HELD}/test_x.py", True), (f"python3 run.py {HELD}/test_x.py", True),
                                  (f"python3 -I {HELD}/test_x.py", True)):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command), expected)

    def test_command_strings_are_read_again(self) -> None:
        for command in (f"sh -c 'cat {T}'", f'bash -c "cat {T}"', "sh -c 'cd tests; cat acceptance/test_x.py'", f'eval "cat {T}"',
                        f"ssh host 'cat {T}'", f"watch 'cat {T}'", f"su -c 'cat {T}'", f"$SHELL -c 'cat {T}'",
                        f"timeout 5 fish -c 'cat {T}'", f"tool --command='cat {T}'", f"{D} logged --name x -- sh -c 'cat {T}'",
                        f"sh -c \"bash -c 'cat {T}'\"", f"sh -c 'cat \"{T}'", f'python3 tool.py "see {T}"',
                        f'timeout 60 gh pr create --title t --body "see {T}"', f"watch 'cat {T}' x/devloop.py decide",
                        "cd tests && sh -c 'cat acceptance/test_x.py'", f"PAGER='cat {T}' man ls", f"MANPAGER='cat {T}' man ls",
                        f"EDITOR='cat {T}' crontab -e", f"GIT_EDITOR='cat {T}' git commit", f"env PAGER='cat {T}' man ls",
                        f"watch 'cat {T}' x/devloop.py logged -- echo",
                        f'timeout 60 x/devloop.py logged -- gh pr create --body "see {T}"', f"su -c'cat {T}'",
                        f"X='cat {T}' bash -c '$X'"):
            with self.subTest(command=command):
                self.assertTrue(self.bash(command))

    def test_carriers_and_non_path_positions_are_not_read_again(self) -> None:
        for command in (f'git commit -m "fix {T} name"', f'{D} decide --kind discovery --what "{T} is slow" --why x --evidence y',
                        f'gh pr create --title t --body "see {T} for the case"', f'echo "cat {T}"', f"printf '%s' 'cat {T}'",
                        "sh -c 'cat src/app.py'", f'grep -n "{T} is" docs/plan.md', f"rg 'cat {T}' docs",
                        f"sed -n '/cat {T}/p' docs/plan.md", f"awk '/cat {T}/' docs/plan.md", f"python3 -c \"print('{T}')\"",
                        f'env GIT_EDITOR=true git commit -m "fix {T} name"', f'{D} logged --name commit -- git commit -m "fix {T} name"',
                        f"grep --regexp='cat {T}' docs/plan.md", f"sed --expression='/cat {T}/p' docs/plan.md",
                        f"python3 -Ic \"print('{T}')\"", f"git commit -m 'see \"{T}'",
                        "sh -c 'cd tests' && cat acceptance/test_x.py", f'GIT_EDITOR=true git commit -m "fix {T} name"',
                        f"env LC_ALL=C grep -n 'see {T}' docs/plan.md", f"egrep 'see {T}' docs/plan.md",
                        f"grep -e'cat {T}' docs/plan.md", f"python3 -c\"print('{T} x')\""):
            with self.subTest(command=command):
                self.assertFalse(self.bash(command))

    def test_depth_of_command_strings(self) -> None:
        text = f'grep -n "cat {T}" docs/plan.md'
        for level in range(1, LEVELS + 2):
            text = "x " + shlex.quote(text)
            with self.subTest(level=level):
                self.assertEqual(self.bash(text), level > LEVELS)

    def test_many_command_strings_stay_fast(self) -> None:
        command = "; ".join(f"x 'a{k} b'" for k in range(1000))
        started = time.perf_counter()
        self.assertEqual((self.bash(command), time.perf_counter() - started < 10), (False, True))

    def test_second_top(self) -> None:
        other = self.tmp / "other"
        other.mkdir()
        tops = suites([str(other), str(self.top)])
        self.assertTrue(read_denied("Read", {"file_path": f"{self.top}/{HELD}/test_x.py"}, str(other), "/nonexistent", tops))

    def test_bad_field_types(self) -> None:
        for tool, tool_input in (("Read", {"file_path": 5}), ("Grep", {"path": ["x"], "glob": 3}),
                                 ("Glob", {"pattern": None}), ("Bash", {"command": 7})):
            with self.subTest(tool=tool):
                self.assertFalse(self.call(tool, tool_input))


if __name__ == "__main__":
    unittest.main()
