#!/usr/bin/env python3
"""Held-out oracle tests for the re-time key, this repo's re-time script and the kit text
(spec: Time Ratchet Load Noise): the oracle lines no flow holds.

O17: the `check_setup.py --harness claude` process of the kit source on the Stack Model setup project. O18:
`scripts/retime.sh` of this repo, run as the gate runs `commands.gate_retime` (`sh -c` in the repo top). O19: the
kit source text.

Fixture choices the spec leaves open:
- O17: each case commits `dev-loop.json` with the key added to its commands on `main`; "fails as an unknown key":
  exit 1 and an output line with `unknown commands key` that names `gate_retimes`.
- O18: one real skill suite id and one real node id of this repo, both quick. A JUnit case's id parts: its
  `classname` and `name` (and, for a node case, a `file` attribute that ends with the file name when present). The
  environment is the caller's with no `DEVLOOP_*` variable but the two the spec names.
- O19: the section `Time ratchet` is the text from a heading line that names it to the next heading of the same or a
  higher level. "Names the stop item": a sentence that holds both `stop item` and a form of `change`. "`flaky` as an
  Attention item": a sentence that holds both. SKILL.md "points to it": its `## 5` section names `tests.md` and
  `Time ratchet`. The merge-base size of `skill/SKILL.md` is 39,992 bytes (the spec framing, a fixed number so the
  check holds after the merge).
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from stack_model_support import REPO_ROOT, SetupProject, commit_all

UNKNOWN = "unknown commands key"
SKILL = REPO_ROOT / "skill" / "SKILL.md"
TESTS_MD = REPO_ROOT / "skill" / "references" / "tests.md"
RETIME = REPO_ROOT / "scripts" / "retime.sh"
MERGE_BASE_SKILL_BYTES = 39992
SKILL_ID = ("test_notes_path.NotesPathTests::test_main_prints_path_and_exits_zero",
            "test_notes_path.NotesPathTests", "test_main_prints_path_and_exits_zero")
NODE_ID = ("tests/unit/node/args.test.mjs::test::each command is parsed", "test", "each command is parsed")


def heading_section(text: str, title: str) -> str:
    lines = text.splitlines()
    for start, line in enumerate(lines):
        match = re.match(r"^(#+)\s+(.*)$", line)
        if match and re.search(rf"(?i)\b{re.escape(title)}\b", match.group(2)):
            level = len(match.group(1))
            end = start + 1
            while end < len(lines):
                other = re.match(r"^(#+)\s", lines[end])
                if other and len(other.group(1)) <= level:
                    break
                end += 1
            return "\n".join(lines[start:end])
    raise AssertionError(f"no heading names {title}")


def numbered_section(text: str, number: int) -> str:
    match = re.search(rf"^## {number} .*?(?=^## |\Z)", text, re.M | re.S)
    assert match, f"no `## {number}` section"
    return match.group(0)


def sentences(text: str) -> list[str]:
    found = []
    for paragraph in re.split(r"\n\s*\n", text):
        found += re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", paragraph))
    return found


class GateRetimeKeyTests(SetupProject):

    def apply(self, key: str) -> tuple[int, str]:
        commands = {**self.base["commands"], key: "sh scripts/retime.sh"}
        self.write_config(self.config_with(commands=commands))
        commit_all(self.project, self.env, f"Map {key}")
        return self.check()

    def test_o17_slow_check_setup_accepts_gate_retime(self) -> None:
        """O17."""
        with self.subTest(oracle=17, key="gate_retime"):
            code, output = self.apply("gate_retime")
            self.assertEqual([line for line in output.splitlines() if UNKNOWN in line], [], output)
            self.assertEqual(code, 0, output)
        with self.subTest(oracle=17, key="gate_retimes"):
            code, output = self.apply("gate_retimes")
            self.assertEqual(code, 1, output)
            self.assertTrue([line for line in output.splitlines() if UNKNOWN in line and "gate_retimes" in line],
                            output)


class RetimeScriptTests(unittest.TestCase):

    def cases(self, folder: Path) -> list[ET.Element]:
        found = []
        for path in sorted(folder.rglob("*.xml")):
            found += list(ET.parse(path).getroot().iter("testcase"))
        return found

    def test_o18_slow_retime_script_runs_one_id(self) -> None:
        """O18."""
        base = {key: value for key, value in os.environ.items() if not key.startswith("DEVLOOP")}
        for test_id, classname, name in (SKILL_ID, NODE_ID):
            with self.subTest(oracle=18, id=test_id), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp) / "report"
                folder.mkdir()
                env = {**base, "DEVLOOP_TEST_IDS": test_id, "DEVLOOP_REPORT_DIR": str(folder)}
                result = subprocess.run(["sh", "-c", f"sh '{RETIME}'"], cwd=REPO_ROOT, env=env,
                                        capture_output=True, text=True, timeout=300)
                self.assertEqual(result.returncode, 0, result.stdout[-1500:] + result.stderr[-1500:])
                cases = self.cases(folder)
                self.assertEqual(len(cases), 1, [case.attrib for case in cases])
                case = cases[0]
                self.assertEqual(case.get("name"), name, case.attrib)
                self.assertEqual(case.get("classname"), classname, case.attrib)
                if case.get("file"):
                    self.assertTrue(case.get("file").endswith("args.test.mjs"), case.attrib)


class KitTextTests(unittest.TestCase):

    def test_o19_time_ratchet_text_moves_to_tests_md(self) -> None:
        """O19."""
        part = heading_section(TESTS_MD.read_text(), "Time ratchet")
        said = sentences(part)
        with self.subTest(oracle=19, needle="gate_retime"):
            self.assertTrue("gate_retime" in part, "the Time ratchet section names no gate_retime")
        with self.subTest(oracle=19, needle="stop item"):
            self.assertTrue([s for s in said if re.search(r"(?i)stop item", s) and re.search(r"(?i)\bchang", s)],
                            "no Time ratchet sentence names the stop item for red ids that change")
        with self.subTest(oracle=19, needle="slow-marked"):
            self.assertTrue("slow-marked" in part, "the Time ratchet section names no slow-marked reason")
        with self.subTest(oracle=19, needle="flaky"):
            self.assertTrue([s for s in said if re.search(r"\bflaky\b", s) and re.search(r"\bAttention\b", s)],
                            "no Time ratchet sentence names flaky as an Attention item")

        skill = SKILL.read_text()
        stage5 = numbered_section(skill, 5)
        with self.subTest(oracle=19, file="SKILL.md", case="pointer"):
            self.assertTrue("tests.md" in stage5 and re.search(r"(?i)time ratchet", stage5),
                            "the ## 5 section does not point to the tests.md Time ratchet section")
        with self.subTest(oracle=19, file="SKILL.md", case="no Test-Time"):
            self.assertFalse("Test-Time" in stage5, "the ## 5 section still holds a Test-Time sentence")
        with self.subTest(oracle=19, file="SKILL.md", case="smaller"):
            self.assertLess(len(SKILL.read_bytes()), MERGE_BASE_SKILL_BYTES)


if __name__ == "__main__":
    unittest.main()
