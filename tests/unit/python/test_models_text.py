"""Kit text of the `models` key: the SKILL.md hand-off lines, the moved map trigger, the harness routes, the guide."""

from __future__ import annotations

import unittest

from support import ROOT, SKILL
from test_skill_text import REFERENCES, stage_text


class HandOffTextTests(unittest.TestCase):
    def test_stage_2_hand_off_lines(self) -> None:
        stage = stage_text(2)
        for value in ["`/effort <delivery effort>`", "`/compact`", "`/model <delivery model>`", "`Start Delivery of <slug>`",
                      "own code block", "after the compaction", "devloop.py models",
                      "only when the `delivery` model is set and differs from the `shaping` model"]:
            with self.subTest(value=value):
                self.assertIn(value, stage)
        self.assertNotIn("`/effort medium`", stage)

    def test_stage_1_track_s_and_start_lines(self) -> None:
        stage = stage_text(1)
        for value in ["`/effort <delivery effort>`", "`Accept Track S`", "`/model <shaping model>`"]:
            with self.subTest(value=value):
                self.assertIn(value, stage)
        self.assertNotIn("`/effort medium`", stage)

    def test_map_trigger_moved_and_size(self) -> None:
        maps = (REFERENCES / "maps.md").read_text()
        for value in ["## Map trigger", "two of these four signals", "`$NOTES/Maps/<Effort Title>/handoff.md` (dated",
                      "chart the map from"]:
            with self.subTest(value=value):
                self.assertIn(value, maps)
        self.assertIn("section Map trigger", stage_text(1))
        self.assertLessEqual(len(SKILL.read_bytes()), 40000)


if __name__ == "__main__":
    unittest.main()
