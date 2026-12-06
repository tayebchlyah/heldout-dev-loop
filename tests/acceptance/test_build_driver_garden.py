#!/usr/bin/env python3
"""Held-out acceptance test of the build driver garden line (spec: 20261206 Build Driver, issue #413): F6.

Seam 2 of the spec: `garden-plan write` and `items` (`recommend.build`) with the Garden Plan fixtures
(`garden_plan_support.py`), and the kit text files, read as text. Checks hold booleans only: no kit text is printed.

Fixture choices the spec leaves open:
- The four proposal points of O24 are named by `Stage 1`, `Stage 2`, `/garden` and `report` in `build.md`.
- The Child section of O28 is the `build.md` heading that holds `Child`, up to the next heading of its level or
  higher; it names `Build run:`, the issue, the worktree and the claim.
"""

from __future__ import annotations

import re
import unittest

from garden_plan_support import GardenCase, judgment, new_slice
from release_security_audit_support import REPO_ROOT

BUILD_LINE = "python3 .agents/skills/dev-loop/scripts/devloop.py build start G1 G2"
BUILD_MD = REPO_ROOT / "skill" / "references" / "build.md"
SKILL_MD = REPO_ROOT / "skill" / "SKILL.md"
BUILDING_MD = REPO_ROOT / "skill" / "references" / "building.md"
GARDEN_MD = REPO_ROOT / "skills" / "garden" / "SKILL.md"
PARSER = "- 2026-11-10 (review wave): the parser swallows the timeout error"
COLOUR = "- 2026-11-14 (cleanup): rename the colour helper"


def section(text: str, word: str) -> str:
    lines = text.splitlines()
    heads = [n for n, line in enumerate(lines) if re.match(rf"#+ .*\b{word}\b", line)]
    if not heads:
        return ""
    level = len(lines[heads[0]]) - len(lines[heads[0]].lstrip("#"))
    out = []
    for line in lines[heads[0] + 1:]:
        found = re.match(r"(#+) ", line)
        if found and len(found.group(1)) <= level:
            break
        out.append(line)
    return "\n".join(out)


class GardenLineTest(GardenCase):
    longMessage = False
    maxDiff = 0

    def test_flow6_garden_line(self) -> None:
        """F6: `garden-plan write` gives `recommend.build`; the kit text names the build. O23, O24, O28."""
        with self.subTest(oracle=23, case="two startable Track S slices"):
            g = self.garden([PARSER, COLOUR])
            a, c = g.ids("timeout error", "colour helper")
            out = self.ok(g.write(judgment({a: ("fix", "P1"), c: ("fix", "P2")},
                                           [new_slice("new-a", "Parser", [a], ["src/parser.py"]),
                                            new_slice("new-c", "Colour", [c], ["src/colour.py"])])))
            recommend = out.get("recommend") or {}
            self.assertEqual(recommend.get("build"), BUILD_LINE, msg=f"write recommend: {recommend}")
            self.assertEqual(recommend.get("mode"), "new-sessions", msg=f"write mode: {recommend}")
            for sid in ("G1", "G2"):
                self.assertTrue([line for line in recommend.get("lines") or []
                                 if re.search(rf"/garden {sid}\b", str(line))], msg=f"no /garden {sid} line")
            items = g.items().get("recommend") or {}
            self.assertEqual(items.get("build"), BUILD_LINE, msg=f"items recommend: {items}")
        with self.subTest(oracle=23, case="one startable slice"):
            g = self.garden([PARSER, COLOUR])
            a, c = g.ids("timeout error", "colour helper")
            out = self.ok(g.write(judgment({a: ("fix", "P1"), c: ("keep", "P4")},
                                           [new_slice("new-a", "Parser", [a], ["src/parser.py"])])))
            recommend = out.get("recommend") or {}
            self.assertIn("build", recommend, msg=f"no build key: {recommend}")
            self.assertIsNone(recommend.get("build"), msg=f"build line for one slice: {recommend}")

        build = BUILD_MD.read_text() if BUILD_MD.is_file() else ""
        with self.subTest(oracle=24, file="build.md"):
            self.assertTrue(build, msg="no skill/references/build.md")
            for name in ("devloop build start", "watch", "nudge", "resume", "Stage 1", "Stage 2", "/garden",
                         "report", "claude -p", "codex exec"):
                self.assertIn(name, build, msg=f"build.md does not name {name}")
        with self.subTest(oracle=24, file="SKILL.md"):
            self.assertIn("references/build.md", SKILL_MD.read_text(), msg="SKILL.md does not point to build.md")
        with self.subTest(oracle=24, file="building.md"):
            building = BUILDING_MD.read_text()
            self.assertTrue("$TMPDIR" in building and "mktemp" in building, msg="no $TMPDIR mktemp rule")
        garden = GARDEN_MD.read_text()
        with self.subTest(oracle=24, file="garden SKILL.md"):
            self.assertIn("recommend.build", garden, msg="garden skill does not name recommend.build")
        with self.subTest(oracle=28):
            child = section(build, "Child")
            self.assertTrue(child, msg="no Child section in build.md")
            for name in ("Build run:", "issue", "worktree", "claim"):
                self.assertIn(name, child, msg=f"Child section does not name {name}")
            self.assertIn("Build run:", garden, msg="garden skill does not name Build run:")


if __name__ == "__main__":
    unittest.main()
