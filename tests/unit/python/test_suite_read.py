#!/usr/bin/env python3
"""Tests for the main-session read rule of `search-wall` (`seal.suite_read`, D3)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from test_devloop import put
from test_search_wall import HELD, search_repo

from seal.search import suites  # noqa: E402
from seal.suite_read import read_denied  # noqa: E402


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
                        "cat tests/*/test_x.py", f"grep -n make {HELD}/test_x.py", f"python3 {HELD}/test_x.py",
                        f"cp {HELD}/test_x.py /tmp/x", f"cat {HELD}", "cat tests/{unit,acceptance}/test_x.py",
                        f"sed -n 1p {HELD}/test_x.py", f"awk 1 {HELD}/test_x.py", f"rg make {HELD}", f"find {HELD}"):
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

    def test_heredoc_substitution_and_comment_rules(self) -> None:
        self.assertTrue(self.bash(f"cat <<X\n$(cat {HELD}/test_x.py)\nX"))
        self.assertFalse(self.bash(f"cat > notes.md <<'EOF'\ncat {HELD}/test_x.py\nEOF"))
        self.assertTrue(self.bash(f'ls "$(cat {HELD}/test_x.py)"'))
        self.assertTrue(self.bash(f'ls "`cat {HELD}/test_x.py`"'))
        self.assertTrue(self.bash(f"true #'\ncat {HELD}/test_x.py\n#'"))
        self.assertTrue(self.bash(f"echo $(date)#; cat {HELD}/test_x.py"))
        self.assertFalse(self.bash("echo $(date)#; cat src/app.py"))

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
                        "cat src/app.py", "cat scripts/acceptance.sh", f"cat {HELD}/new_test.py",
                        f"sed 's|{HELD}|x|' docs/plan.md", f"python3 -c 'open(\"{HELD}/test_x.py\")'",
                        f"cat $D/{HELD}/test_x.py", "cat 'x"):
            with self.subTest(command=command):
                self.assertFalse(self.bash(command))
        for tool, tool_input in (("Grep", {"pattern": f"{HELD}/", "path": "docs/plan.md"}),
                                 ("Read", {"file_path": "src/app.py"}), ("Glob", {"pattern": "**/*.py"})):
            with self.subTest(tool=tool):
                self.assertFalse(self.call(tool, tool_input))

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
