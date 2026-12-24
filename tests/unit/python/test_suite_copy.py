#!/usr/bin/env python3
"""Tests for the copy rule of `search-wall` (`seal.suite_copy`): a recursive copy, archive or diff of a folder above the suite."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from test_search_wall import ALLOW, HELD, payload, search_repo

from seal.folders import suites  # noqa: E402
from seal.suite_copy import copies_suite  # noqa: E402
from seal.suite_wall import COPY_BLOCK, decide  # noqa: E402


class SuiteCopyTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = search_repo(Path(tmp.name).resolve() / "repo")
        self.other = search_repo(Path(tmp.name).resolve() / "other")
        self.tops = suites([str(self.top), str(self.other)])

    def check(self, expected: bool, *commands: str) -> None:
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(copies_suite(command, str(self.top), "/nonexistent", self.tops), expected)

    def test_a_folder_above_the_suite_is_copied(self) -> None:
        self.check(True, f"diff -ru {self.other}/tests tests", "diff --recursive tests /tmp/x", "diff -U3 -r . /tmp/x",
                   "cp -r tests /tmp/x", "cp -a . /tmp/x", "cp -Rp ./ /tmp/x", "cp --archive tests /tmp/x",
                   "cp -r -t /tmp/x tests", "cp -r --target-directory=/tmp/x tests", "cp -r src tests /tmp/x",
                   "cp -r * /tmp/x", "cp -r tes* /tmp/x", "cp -r $PWD /tmp/x", "cp -r $PWD/tests /tmp/x",
                   "mv tests /tmp/x", "scp -r tests host:/tmp", "rsync -a ./ /tmp/x", "rsync -av tests host:x",
                   "rsync --recursive tests /tmp/x", "tar cf - tests", "tar -czf /tmp/x.tgz .", "tar -cf /tmp/x -C tests .",
                   "tar cfC /tmp/x tests .", f"tar --create --file=/tmp/x --directory={self.other} tests",
                   "bsdtar -cf - tests", "gtar -cf - tests", "zip -r /tmp/x.zip tests", "zip -qr /tmp/x.zip .",
                   "ditto tests /tmp/x")

    def test_any_position_and_command_string(self) -> None:
        self.check(True, "timeout 5 cp -r tests /tmp/x", "sudo tar cf - tests", "tar cf - tests | tar xf - -C /tmp/x",
                   "cd tests && cp -r . /tmp/x", "cd src; cp -r ../tests /tmp/x", "sh -c 'cp -r tests /tmp/x'",
                   "echo x && (cd tests && tar cf - .)", "X='tar cf - tests' sh", 'ls "$(tar cf - tests)"',
                   'cd "$(git rev-parse --show-toplevel)" && cp -r tests /tmp/x')

    def test_other_folders_and_other_forms_pass(self) -> None:
        self.check(False, "cp -r src /tmp/x", "cp -r tests/unit /tmp/x", "cp -r /tmp/fixtures tests", "cp -r src/ .",
                   "rsync -a /tmp/x/ tests/", "mv /tmp/x tests", "mv tests/unit/a tests/unit/b", "cp tests /tmp/x",
                   f"diff -ru {self.other}/src src", "diff README.md src/app.py", "tar xf x.tgz", "tar -xzf x.tgz -C .",
                   "tar tf x.tgz", "tar -cf /tmp/x -C src .", "zip x.zip README.md", "unzip x.zip", "cp -r $SRC /tmp/x",
                   "git commit -m 'cp -r tests'", "git add tar tests", "echo cp -r tests /tmp/x", "grep -n tar README.md",
                   "npm test", "ls tests")

    def test_the_one_exclusion_form_passes(self) -> None:
        self.check(False, f"diff -ru -x acceptance {self.other}/tests tests", "diff -r --exclude=acceptance . /tmp/x",
                   "rsync -a --exclude=acceptance ./ /tmp/x", "rsync -a ./ /tmp/x --exclude=.git --exclude=acceptance",
                   "rsync -a --exclude=acceptance ./* /tmp/x", "tar cf - --exclude=acceptance .", "tar --exclude=acceptance -cf - tests",
                   "tar czf /tmp/x.tgz --exclude=acceptance *")

    def test_another_or_an_unsure_exclusion_is_denied(self) -> None:
        self.check(True, f"diff -r -x '*.pyc' {self.other}/tests tests", f"diff -r -x {HELD} . /tmp/x",
                   "rsync -a --exclude node_modules ./ /tmp/x", "rsync -a --exclude='/*acceptance' ./ /tmp/x",
                   f"rsync -a --exclude={HELD} tests/ /tmp/x", "rsync -a --include='*/' --exclude=acceptance ./ /tmp/x",
                   "rsync -a --exclude-from=f --exclude=acceptance ./ /tmp/x", "rsync -a -f '+ *' --exclude=acceptance ./ /tmp/x",
                   "tar cf - --exclude=.git .", "tar cf - . --exclude=acceptance", "tar cf - --exclude=acceptance/ .",
                   "zip -r /tmp/x.zip . -x acceptance", f"zip -r /tmp/x.zip . -x '{HELD}/*'", "cp -r --exclude=acceptance tests /tmp/x")

    def test_operands_are_read_as_the_tool_reads_them(self) -> None:
        self.check(True, "cp -r tests{,.bak}", "mv tests{,.old}", "cp -r {tests,/tmp/x}", "zip -x '*.pyc' -r /tmp/x.zip .",
                   "zip -r /tmp/x.zip src -x '*.pyc' -r tests", "zip -r -x '*.pyc' @ /tmp/x.zip .", "zip -R /tmp/x.zip '*.py'",
                   'cd "$(git rev-parse --show-toplevel)" && tar cf - -C tests .', f"tar -C{self.other} -cf - .",
                   f"tar -cf - -C {self.other} -C tests .", "cp -r " + "{a,b}" * 9 + " tests /tmp/x")
        self.check(False, "cp -r src{,.bak}", "rsync -R tests/ /tmp/x")

    def test_a_copy_command_in_text_or_a_search_is_no_copy(self) -> None:
        self.check(False, "grep -rn --exclude-dir=acceptance tar src tests", "grep -n 'cp -r tests /tmp' docs/x.md", "ls -d mv tests src",
                   "git commit -F - <<'EOF'\nThe wall denies cp -r . /tmp/x now\nEOF", "git commit -F - <<'EOF'\n- deny cp -r tests /tmp/x\nEOF")
        self.check(True, "csh <<'X'\ncp -r tests /tmp/x\nX", "csh <<'X'\nsudo cp -r tests /tmp/x\nX")

    def test_a_long_command_stays_fast(self) -> None:
        start = time.monotonic()
        for command in ("x " + "cp -r " * 1300, "rsync -a --exclude a . " * 300 + "--exclude acceptance /tmp/x", "; ".join(["tar cf - src"] * 1300)):
            copies_suite(command, str(self.top), "/nonexistent", self.tops)
        self.assertLess(time.monotonic() - start, 5)

    def test_the_wall_blocks_every_walled_caller(self) -> None:
        for agent, command, expected in (("implementer", "cp -r tests /tmp/x", {"deny": True, "reason": COPY_BLOCK}),
                                         ("general-purpose", "tar cf - .", {"deny": True, "reason": COPY_BLOCK}),
                                         ("implementer", "cp -r src /tmp/x", ALLOW),
                                         ("spec-tester", "cp -r tests /tmp/x", ALLOW)):
            with self.subTest(agent=agent, command=command):
                call = payload(self.top, "Bash", {"command": command}, agent_id="a", agent_type=agent)
                self.assertEqual(decide(call, {}), expected)


if __name__ == "__main__":
    unittest.main()
