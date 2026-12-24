#!/usr/bin/env python3
"""Tests for the copy rule of `search-wall` (`seal.suite_copy`): a recursive copy, archive or diff of a folder above the suite."""

from __future__ import annotations

import tempfile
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

    def test_an_exclusion_of_the_suite_passes(self) -> None:
        self.check(False, f"diff -ru -x acceptance {self.other}/tests tests", "diff -r --exclude=acceptance . /tmp/x",
                   "diff -r --exclude 'accept*' . /tmp/x", "rsync -a --exclude acceptance ./ /tmp/x",
                   f"rsync -a --exclude=/{HELD} ./ /tmp/x", f"rsync -a --exclude={HELD}/ . /tmp/x",
                   f"rsync -a --exclude=/{HELD} tests /tmp/x", f"rsync -a --filter='- {HELD}' ./ /tmp/x",
                   "tar cf - --exclude=acceptance .", f"tar cf - --exclude './{HELD}' .", f"tar --exclude={HELD} -cf - .",
                   "tar cf - --exclude='tests/*' .", f"zip -r /tmp/x.zip . -x '{HELD}/*'",
                   "zip -r /tmp/x.zip tests -x '*/acceptance/*'")

    def test_an_exclusion_of_something_else_does_not_pass(self) -> None:
        self.check(True, f"diff -r -x '*.pyc' {self.other}/tests tests", f"diff -r -x {HELD} . /tmp/x",
                   "rsync -a --exclude node_modules ./ /tmp/x", "rsync -a --exclude=/acceptance ./ /tmp/x",
                   "rsync -a --include='*/' --exclude=acceptance ./ /tmp/x", "tar cf - --exclude=.git .",
                   f"tar cf - --exclude=/{HELD} .", "zip -r /tmp/x.zip . -x acceptance", "zip -r /tmp/x.zip . -x '*.pyc'",
                   "cp -r --exclude=acceptance tests /tmp/x")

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
