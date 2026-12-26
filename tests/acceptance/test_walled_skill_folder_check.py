#!/usr/bin/env python3
"""Held-out oracle tests for the folder compare of a walled project skill (spec: Walled Skill Folder Check).

One test per `## Acceptance flows` item (F<n>); each docstring names the `## Acceptance oracle` lines (O<n>) it
checks. `test_o14_kit_text` checks the text line, which no flow names. Every name in the scratch repos is invented.

Seam: the hook `deny-acceptance-to-subagents.sh` fed PreToolUse JSON on stdin (exit code and stderr), on the scratch
repo of `test_walled_project_skills.py`. F3 combines the folder compare with the scan of that earlier feature.

Fixture choices the spec leaves open:
- The files that a link of O6 and O7 names are outside the skill folder, so that the link is the only difference.
- The `.gitignore` of O4 is at the top of the repository, for the same reason.
- The other target of O8 reaches the same file by another link text (D1: the same link text).
"""

from __future__ import annotations

import os
import shutil
import threading
import time
import unittest
from pathlib import Path

from test_walled_project_skills import DIFFERS, LINK, NAME, PLAIN, SHELL, SKILL_PATH, SkillWallRepo, skill_text
from tool_walls_support import REPO_ROOT, git, near

FOLDER = f".claude/skills/{NAME}"
TARGET_FOLDER = f".agents/skills/{NAME}"
REFERENCE = "references/x.md"
REFERENCE_TEXT = b"# Pools\n\nOne pool per service.\n"
CHANGED = REFERENCE_TEXT + b"x"

# O11, O12.
SCAN_TEXT = "@keyframes fade {}\n!`date`\ncontext: fork\n"

# O13.
FIFO_SECONDS = 5


def under(folder: str, skill: bytes = PLAIN, reference: bytes = REFERENCE_TEXT) -> dict[str, bytes]:
    """The 3 skill files, by path under `folder`."""
    return {f"{folder}/SKILL.md": skill, f"{folder}/{REFERENCE}": reference,
            f"{folder}/scripts/run.py": b"print('replica')\n"}


def release_reader(fifo: Path) -> None:
    """Give an end of file to a process that opened `fifo`, so that no blocked process outlives the test."""
    os.close(os.open(fifo, os.O_RDWR | os.O_NONBLOCK))


class SkillFolderTests(SkillWallRepo):
    def assert_differs(self, oracle: str, cwd: Path | None = None, **case: str) -> None:
        with self.subTest(oracle=oracle, **case):
            self.assert_reason(self.skill(cwd=cwd), DIFFERS)

    def test_f1_an_equal_folder_opens_to_the_implementer(self) -> None:
        """O1, O5, O8, O9, O11, the allow cases: equal files, a Python cache and a `.DS_Store`, an equal link inside
        the folder, a linked folder, and a reference file with text that the scan of `SKILL.md` refuses."""
        skill = self.repo / FOLDER

        self.land(files=under(FOLDER))
        with self.subTest(oracle="O1"):
            self.assert_open(self.skill())

        self.write(skill, {"scripts/__pycache__/run.cpython-313.pyc": b"\x00cache", ".DS_Store": b"\x00store"})
        with self.subTest(oracle="O5"):
            self.assert_open(self.skill())

        self.land(files=under(FOLDER), links={f"{FOLDER}/references/z.md": "x.md"})
        with self.subTest(oracle="O8", link="the same"):
            self.assertTrue((skill / "references" / "z.md").is_symlink())
            self.assert_open(self.skill())

        self.land(files=under(TARGET_FOLDER), links=LINK)
        with self.subTest(oracle="O9", files="equal"):
            self.assertTrue(skill.is_symlink())
            self.assert_open(self.skill())

        self.land(files=under(FOLDER, reference=SCAN_TEXT.encode()))
        with self.subTest(oracle="O11"):
            self.assert_open(self.skill())

    def test_f2_a_changed_folder_is_denied(self) -> None:
        """O2 to O4, O6, O7, O8 with another target, O9 with a changed file, O10, O13: `SKILL.md` stays equal, and
        one other path of the folder differs in one checkout."""
        skill = self.repo / FOLDER

        # O2.
        self.land(files=under(FOLDER))
        self.write(skill, {REFERENCE: CHANGED})
        self.assert_differs("O2", edit="not committed")
        git(self.repo, "commit", "-q", "-am", "Edit the reference on the branch")
        self.assert_differs("O2", edit="committed")

        # O3.
        self.land(files=under(FOLDER))
        (skill / REFERENCE).unlink()
        self.assert_differs("O3")

        # O4.
        self.land(files=under(FOLDER))
        self.write(skill, {"references/y.md": b"# Added\n"})
        self.assert_differs("O4", file="untracked")
        self.write(self.repo, {".gitignore": b"y.md\n"})
        self.assertEqual(git(self.repo, "check-ignore", f"{FOLDER}/references/y.md"), f"{FOLDER}/references/y.md")
        self.assert_differs("O4", file="ignored")

        # O6.
        same = self.root / "same-files"
        self.write(same, {"x.md": REFERENCE_TEXT})
        self.land(files=under(FOLDER))
        (skill / REFERENCE).unlink()
        (skill / REFERENCE).symlink_to(same / "x.md")
        self.assertEqual((skill / REFERENCE).read_bytes(), REFERENCE_TEXT)
        self.assert_differs("O6")

        # O7.
        self.land(files=under(FOLDER))
        shutil.rmtree(skill / "references")
        (skill / "references").symlink_to(same)
        self.assertEqual((skill / REFERENCE).read_bytes(), REFERENCE_TEXT)
        self.assert_differs("O7")

        # O8.
        self.land(files=under(FOLDER), links={f"{FOLDER}/references/z.md": "x.md"})
        (skill / "references" / "z.md").unlink()
        (skill / "references" / "z.md").symlink_to("../references/x.md")
        self.assert_differs("O8", link="another target")

        # O9.
        self.land(files=under(TARGET_FOLDER), links=LINK)
        self.write(self.repo / TARGET_FOLDER, {REFERENCE: CHANGED})
        self.assert_differs("O9", file="changed under the link target")

        # O10.
        self.land(files=under(FOLDER))
        worktree = self.linked()
        self.write(skill, {REFERENCE: CHANGED})
        self.assert_differs("O10", cwd=worktree, changed="main worktree")
        self.write(skill, {REFERENCE: REFERENCE_TEXT})
        self.write(worktree / FOLDER, {REFERENCE: CHANGED})
        self.assert_differs("O10", cwd=worktree, changed="linked worktree")

        # O13, last: `git clean` in `land` keeps a FIFO.
        self.land(files=under(FOLDER))
        (skill / REFERENCE).unlink()
        os.mkfifo(skill / REFERENCE)
        release = threading.Timer(FIFO_SECONDS, release_reader, [skill / REFERENCE])
        release.start()
        self.addCleanup(release.join)
        self.addCleanup(release.cancel)
        start = time.monotonic()
        result = self.skill()
        seconds = time.monotonic() - start
        with self.subTest(oracle="O13"):
            self.assert_reason(result, DIFFERS)
            self.assertLess(seconds, FIFO_SECONDS)

    def test_f3_the_scan_of_skill_md_stays(self) -> None:
        """O12: the text of O11 in `SKILL.md`, with every file equal, gives the scan reason."""
        self.land(files=under(FOLDER, skill=skill_text(body=SCAN_TEXT)))
        self.assertIn(SCAN_TEXT, (self.repo / SKILL_PATH).read_text())
        result = self.skill()
        with self.subTest(oracle="O12"):
            self.assert_reason(result, SHELL)
            self.assertNotIn(DIFFERS, result.stderr)


class KitTextTests(unittest.TestCase):
    def test_o14_kit_text(self) -> None:
        """O14: the contract file and the configuration guide name the compare of the full folder, and the contract
        file limits the scan to `SKILL.md`."""
        contract = REPO_ROOT / "reference" / "cli" / "skill-wall.md"
        guide = REPO_ROOT / "docs" / "configuration.md"
        words = r"(?:\s+[\w`'.<>/*-]+){0,6}\s+`?"
        full_folder = rf"\b(?:full|whole|entire){words}folder|\b(?:each|every|all){words}files?{words}folder"
        compared = r"\bcompar|\bsame\b|\bequal|\bdiffer|\bidentical\b|\bmatch"
        for path in (contract, guide):
            text = " ".join(path.read_text().split())
            with self.subTest(oracle="O14", file=path.name, says="the full folder is compared"):
                self.assertTrue(near(full_folder, compared, 200).search(text))
        only_skill_md = (r"\b(?:only|just)\b[^.]{0,60}SKILL\.md|SKILL\.md`?[^.]{0,30}\b(?:only|alone)\b"
                         r"|\bno other file|\bnot\b[^.]{0,40}\bother files?\b|\bother files?\b[^.]{0,40}\bnot\b")
        with self.subTest(oracle="O14", file=contract.name, says="the scan reads only SKILL.md"):
            text = " ".join(contract.read_text().split())
            self.assertTrue(near(r"\bscan", only_skill_md, 80).search(text))


if __name__ == "__main__":
    unittest.main()
