"""Kit text contract of the parallel build procedure."""

from __future__ import annotations

import re
import unittest

from test_devloop import REPO_ROOT, SKILL_ROOT


BUILD_PHRASES = [
    "JSON `route` `supervisor`",
    "is an environment failure: a stop item, never a test failure",
    "goes to a Claude child",
    "devloop build start",
    "build watch",
    "build nudge",
    "build resume",
    "Stage 1 end",
    "Stage 2 end",
    "recommend.build",
    "Delivery report end",
    "never a hand-run `claude -p` or `codex exec`",
    "require_escalated",
    "## Child",
    "A prompt with a `Build run:` line, or a pause note whose `open` has one, is a build child.",
    "opens no issue, makes no worktree and claims nothing",
    "never end a turn while a subagent or background run is live",
    "`Agent` call with `run_in_background: false`",
    "a `Monitor` until-loop",
    "never runs `cleanup` and never tells the user to run it",
    "The kit comes from `main`",
    "loads the kit installed on `main`, never a user-level or caller copy",
]


class BuildTextTests(unittest.TestCase):
    def test_build_reference_holds_the_procedure(self) -> None:
        text = (SKILL_ROOT / "references" / "build.md").read_text()
        for phrase in BUILD_PHRASES:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)

    def test_skill_md_points_to_build_reference_in_one_short_line(self) -> None:
        text = (SKILL_ROOT / "SKILL.md").read_text()
        self.assertLess(len(text.encode()), 40000)
        lines = [line for line in text.splitlines() if "references/build.md" in line]
        self.assertEqual(len(lines), 1)
        self.assertIn("Build run:", lines[0])
        self.assertLessEqual(len(lines[0].encode()), 170)

    def test_release_md_names_the_build_kit_rule(self) -> None:
        text = (REPO_ROOT / "reference" / "release.md").read_text()
        self.assertIn("a planned `devloop build` that needs kit source after the last tag gives `rc: now`", text)

    def test_building_md_has_the_temp_file_rule(self) -> None:
        lines = (SKILL_ROOT / "references" / "building.md").read_text().splitlines()
        self.assertTrue(any("`$TMPDIR`" in line and "`mktemp`" in line for line in lines))

    def test_garden_skill_names_the_build_hooks(self) -> None:
        text = (REPO_ROOT / "skills" / "garden" / "SKILL.md").read_text()
        self.assertIn("recommend.build", text)
        self.assertIn("Build run:", text)

    def test_build_text_names_no_issue(self) -> None:
        for path in [SKILL_ROOT / "references" / "build.md", REPO_ROOT / "skills" / "garden" / "SKILL.md"]:
            with self.subTest(path=path.name):
                self.assertIsNone(re.search(r"#\d+", path.read_text()))


if __name__ == "__main__":
    unittest.main()
