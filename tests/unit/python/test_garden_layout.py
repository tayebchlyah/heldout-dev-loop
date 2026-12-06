"""Tests for garden_plan/layout.py: rank, waves, shared files, startable, recommendation, plan note."""

from __future__ import annotations

import re
import unittest

import support  # noqa: F401
from garden_plan import layout

HEADER = "| Slice | Tier | Track | Items | Files | Wave | Depends on | Status |"


def sl(sid: str, items: list[str], files: list[str], depends_on: list[str] | None = None, status: str = "todo", title: str | None = None) -> dict:
    return {"id": sid, "title": title or sid.lower(), "items": items, "files": files, "depends_on": depends_on or [], "track": "S", "status": status}


def world(slices: list[dict], tiers: dict[str, str], dates: dict[str, str | None] | None = None, body: str = "b") -> tuple[dict, dict]:
    state = {"run": "2026-12-06", "next": 99, "slices": slices, "items": {i: {"verdict": "encode", "tier": t, "reason": "r"} for i, t in tiers.items()}}
    items = {i: {"id": i, "source": "gardener", "date": (dates or {}).get(i), "body": body, "full": f"- {i} full"} for i in tiers}
    return state, items


class GardenLayoutTests(unittest.TestCase):
    def test_shared_file_waves(self) -> None:
        state, items = world([sl("G1", ["a"], ["a.py"]), sl("G2", ["b"], ["a.py"]), sl("G3", ["c"], ["c.py"])], {"a": "P1", "b": "P2", "c": "P2"})
        laid = layout.plan(state, items)
        self.assertEqual(laid["waves"], {"G1": 1, "G2": 2, "G3": 1})
        self.assertEqual(laid["startable"], ["G1", "G3"])
        self.assertEqual(laid["count"], 2)
        self.assertTrue(layout.shares(["scripts/"], ["scripts/x.sh"]))
        self.assertTrue(layout.shares(["scripts/x.sh"], ["scripts/"]))
        self.assertFalse(layout.shares(["scripts/x.sh"], ["scripts/y.sh"]))
        self.assertFalse(layout.shares(["a"], ["b/"]))

    def test_dependency_after_merge(self) -> None:
        state, items = world([sl("G1", ["a"], ["a.py"]), sl("G2", ["b"], ["b.py"], ["G1"])], {"a": "P1", "b": "P1"})
        laid = layout.plan(state, items)
        self.assertEqual(laid["waves"], {"G1": 1, "G2": 2})
        self.assertEqual(laid["startable"], ["G1"])
        state, items = world([sl("G2", ["b"], ["b.py"])], {"b": "P1"})
        laid = layout.plan(state, items)
        self.assertEqual(laid["waves"], {"G2": 1})
        self.assertEqual(laid["startable"], ["G2"])

    def test_in_progress_first_and_rank(self) -> None:
        slices = [
            sl("G1", ["a"], ["a.py"], status="in progress"),
            sl("G2", ["b"], ["a.py"]),
            sl("G3", ["c"], ["c.py"]),
            sl("G4", ["d"], ["d.py"]),
            sl("G5", ["e"], ["e.py"]),
            sl("G6", ["f"], ["f.py"]),
        ]
        tiers = {"a": "P4", "b": "P1", "c": "P1", "d": "P1", "e": "P0", "f": "P1"}
        dates = {"a": "2026-01-01", "b": "2026-03-01", "c": "2026-02-01", "d": None, "e": "2026-12-01", "f": "2026-02-01"}
        laid = layout.plan(*world(slices, tiers, dates))
        self.assertEqual(laid["order"], ["G5", "G3", "G6", "G2", "G4", "G1"])
        self.assertEqual(laid["waves"]["G1"], 1)
        self.assertEqual(laid["waves"]["G2"], 2)
        self.assertNotIn("G1", laid["startable"])
        self.assertEqual(laid["tiers"]["G1"], "P4")
        self.assertEqual(laid["startable"], ["G5", "G3", "G6", "G4"])
        self.assertEqual(layout.plan(*world([], {}))["count"], 0)

    def test_recommend(self) -> None:
        tracks = {"G1": "S", "G2": "S"}
        self.assertEqual(
            layout.recommend(["G1"], 20, tracks), {"mode": "same-session", "slices": ["G1"], "lines": ["/garden G1"], "build": None}
        )
        self.assertEqual(layout.recommend(["G1"], 21, tracks)["mode"], "new-sessions")
        two = layout.recommend(["G1", "G2"], 0, tracks)
        self.assertEqual((two["mode"], two["lines"]), ("new-sessions", ["/garden G1", "/garden G2"]))
        self.assertEqual(layout.recommend([], 0, {}), {"mode": "none", "slices": [], "lines": [], "build": None})

    def test_recommend_build_lists_startable_track_s_slices(self) -> None:
        line = "python3 .agents/skills/dev-loop/scripts/devloop.py build start "
        self.assertEqual(layout.recommend(["G1", "G2", "G3"], 0, {"G1": "S", "G2": "M", "G3": "S"})["build"], line + "G1 G3")
        self.assertIsNone(layout.recommend(["G1", "G2"], 0, {"G1": "S", "G2": "M"})["build"])

    def test_render_table(self) -> None:
        state, items = world([sl("G1", ["a"], ["a.py"], title="first"), sl("G2", ["b"], ["a.py"], ["G1"], title="second")], {"a": "P2", "b": "P0"})
        text = layout.render(state, items, layout.plan(state, items))
        self.assertEqual(text.splitlines().count(HEADER), 1)
        self.assertTrue(text.startswith("---\ntype: note\nstatus: generated\ntags: [dev-loop, gardener]\ndate: 2026-12-06\n---\n"))
        rows = [line for line in text.splitlines() if line.startswith("| G")]
        self.assertEqual([r.split("|")[1].strip() for r in rows], ["G2 second", "G1 first"])
        self.assertIn("`/garden G1` (Codex `$garden G1`)", text)
        self.assertIn("### G1\n- a (encode, P2): b", text)

    def test_cell_keeps_one_line(self) -> None:
        self.assertEqual(layout.cell("a\n b\t|c\r\n"), "a b \\|c")

    def test_render_escapes_pipes(self) -> None:
        state, items = world([sl("G1", ["a"], ["a|b.py"], title="a | b")], {"a": "P1"}, body="a | b")
        text = layout.render(state, items, layout.plan(state, items))
        rows = [line for line in text.splitlines() if line.startswith("| G")]
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(re.findall(r"(?<!\\)\|", rows[0])), 9)
        view = layout.view(state, items, layout.plan(state, items), "G1")
        self.assertEqual((view["wave"], view["tier"], view["items"][0]["text"]), (1, "P1", "- a full"))
        del items["a"]
        self.assertIsNone(layout.view(state, items, layout.plan(state, items), "G1")["items"][0]["text"])


if __name__ == "__main__":
    unittest.main()
