"""Tests for garden_plan/model.py: judgment check errors, kept and new slice ids, frozen slices, status changes."""

from __future__ import annotations

import unittest

import support  # noqa: F401
from garden_plan import model

PR = "in progress https://github.com/o/r/pull/7"


def inbox(*ids: str, deferred: tuple[str, ...] = ()) -> list[dict]:
    return [{"id": i, "source": "deferred" if i in deferred else "gardener"} for i in ids]


def entry(verdict: str = "encode", tier: str = "P1") -> dict:
    return {"verdict": verdict, "tier": tier, "reason": "r"}


def sl(key: str, items: list[str], files: list[str] | None = None, depends_on: list[str] | None = None, track: str = "S") -> dict:
    return {"key": key, "title": key, "items": items, "files": files if files is not None else ["f.py"], "depends_on": depends_on or [], "track": track}


class GardenModelTests(unittest.TestCase):
    def test_untriaged_names_the_missing_new_item(self) -> None:
        ids = ["g-1", "g-2", "g-3", "g-4"]
        judgment = {"items": {i: entry() for i in ids[:3]}, "slices": [sl("new-a", ids[:3])]}
        self.assertEqual(model.apply(model.empty(), judgment, inbox(*ids)), (None, {"error": "untriaged", "ids": ["g-4"]}))

    def test_rule_errors(self) -> None:
        base = {"items": {"g-1": entry(), "g-2": entry()}, "slices": [sl("new-a", ["g-1", "g-2"])]}
        cases = {
            "unsliced": ({"items": {"g-1": entry()}, "slices": []}, {"error": "unsliced", "ids": ["g-1"]}),
            "keep-low-tier": ({"items": {"g-1": entry("keep", "P3")}, "slices": [sl("new-a", ["g-1"])]}, {"error": "keep-low-tier", "id": "g-1"}),
            "deferred-drop": ({"items": {"g-3": entry("drop")}, "slices": []}, {"error": "deferred-drop", "id": "g-3"}),
            "cycle": (
                {"items": {"g-1": entry(), "g-2": entry()}, "slices": [sl("new-a", ["g-1"], depends_on=["new-b"]), sl("new-b", ["g-2"], depends_on=["new-a"])]},
                {"error": "cycle", "slices": ["new-a", "new-b"]},
            ),
            "bad-verdict": ({"items": {"g-1": entry("zap")}, "slices": []}, {"error": "bad-verdict", "id": "g-1"}),
            "bad-tier": ({"items": {"g-1": entry("encode", "P9")}, "slices": [sl("new-a", ["g-1"])]}, {"error": "bad-tier", "id": "g-1"}),
            "bad-track": ({"items": {"g-1": entry()}, "slices": [sl("new-a", ["g-1"], track="L")]}, {"error": "bad-track", "slice": "new-a"}),
            "no-files": ({"items": {"g-1": entry()}, "slices": [sl("new-a", ["g-1"], files=[])]}, {"error": "no-files", "slice": "new-a"}),
            "double-slice": ({"items": {"g-1": entry()}, "slices": [sl("new-a", ["g-1"]), sl("new-b", ["g-1"])]}, {"error": "double-slice", "id": "g-1"}),
            "drop-sliced": ({"items": {"g-1": entry("drop")}, "slices": [sl("new-a", ["g-1"])]}, {"error": "drop-sliced", "id": "g-1"}),
            "duplicate-slice": (
                {"items": {"g-1": entry(), "g-2": entry()}, "slices": [sl("new-a", ["g-1"]), sl("new-a", ["g-2"])]},
                {"error": "duplicate-slice", "slice": "new-a"},
            ),
            "empty-slice": (
                {"items": {"g-1": entry()}, "slices": [sl("new-a", ["g-1"]), sl("new-b", [])]},
                {"error": "empty-slice", "slice": "new-b"},
            ),
            "unknown-item": ({"items": {"g-9": entry()}, "slices": []}, {"error": "unknown-item", "ids": ["g-9"]}),
            "unknown-dependency": (
                {"items": {"g-1": entry()}, "slices": [sl("new-a", ["g-1"], depends_on=["new-z"])]},
                {"error": "unknown-dependency", "slice": "new-a", "depends_on": ["new-z"]},
            ),
            "unknown-slice": ({"items": {"g-1": entry()}, "slices": [sl("G9", ["g-1"])]}, {"error": "unknown-slice", "slice": "G9"}),
        }
        self.assertEqual(model.apply(model.empty(), base, inbox("g-1", "g-2", "g-3", deferred=("g-3",)))[1], {"error": "untriaged", "ids": ["g-3"]})
        for name, (judgment, error) in cases.items():
            with self.subTest(name):
                known = {"items": {**judgment["items"], **({} if "g-3" in judgment["items"] else {"g-3": entry("keep", "P0")})}, "slices": judgment["slices"]}
                if "g-2" not in known["items"]:
                    known["items"]["g-2"] = entry("drop")
                if "g-1" not in known["items"]:
                    known["items"]["g-1"] = entry("drop")
                result = model.apply(model.empty(), known, inbox("g-1", "g-2", "g-3", deferred=("g-3",)))
                self.assertEqual(result, (None, error))

    def test_incremental_keeps_known_entries(self) -> None:
        first, _ = model.apply(model.empty(), {"items": {"g-1": entry("encode", "P0")}, "slices": [sl("new-a", ["g-1"])]}, inbox("g-1"))
        second, error = model.apply(first, {"items": {"g-2": entry("keep", "P2")}, "slices": [sl("G1", ["g-1"])]}, inbox("g-1", "g-2"))
        self.assertIsNone(error)
        self.assertEqual(second["items"]["g-1"], entry("encode", "P0"))
        self.assertEqual(set(second["items"]), {"g-1", "g-2"})

    def test_slice_ids_never_reused(self) -> None:
        first, _ = model.apply(model.empty(), {"items": {"g-1": entry(), "g-2": entry()}, "slices": [sl("new-a", ["g-1"]), sl("new-b", ["g-2"])]}, inbox("g-1", "g-2"))
        self.assertEqual([s["id"] for s in first["slices"]], ["G1", "G2"])
        second, error = model.apply(first, {"items": {"g-2": entry()}, "slices": [sl("G1", ["g-1"]), sl("new-c", ["g-2"])]}, inbox("g-1", "g-2"))
        self.assertIsNone(error)
        self.assertEqual([s["id"] for s in second["slices"]], ["G1", "G3"])
        self.assertEqual(second["next"], 4)

    def test_frozen_rules(self) -> None:
        state, _ = model.apply(model.empty(), {"items": {"g-1": entry(), "g-2": entry()}, "slices": [sl("new-a", ["g-1", "g-2"])]}, inbox("g-1", "g-2"))
        self.assertIsNone(model.set_status(state, "G1", PR))
        self.assertTrue(model.frozen(state["slices"][0]))
        shrunk = {"items": {}, "slices": [sl("G1", ["g-1"])]}
        self.assertEqual(model.apply(state, shrunk, inbox("g-1", "g-2")), (None, {"error": "frozen-changed", "slice": "G1"}))
        named = {"items": {"g-1": entry()}, "slices": []}
        self.assertEqual(model.apply(state, named, inbox("g-1", "g-2")), (None, {"error": "frozen-item", "ids": ["g-1"]}))
        same, error = model.apply(state, {"items": {}, "slices": [sl("G1", ["g-1", "g-2"])]}, inbox("g-1", "g-2"))
        self.assertIsNone(error)
        self.assertEqual(same["slices"], state["slices"])

    def test_frozen_item_cut_from_note_keeps_entry(self) -> None:
        state, _ = model.apply(model.empty(), {"items": {"g-1": entry(), "g-2": entry()}, "slices": [sl("new-a", ["g-1", "g-2"])]}, inbox("g-1", "g-2"))
        model.set_status(state, "G1", PR)
        again, error = model.apply(state, {"items": {}, "slices": [sl("G1", ["g-1", "g-2"])]}, inbox("g-2"))
        self.assertIsNone(error)
        self.assertEqual(again["items"], state["items"])

    def test_set_status(self) -> None:
        state, _ = model.apply(model.empty(), {"items": {"g-1": entry()}, "slices": [sl("new-a", ["g-1"])]}, inbox("g-1"))
        self.assertIsNone(model.set_status(state, "G1", "in progress"))
        self.assertIsNone(model.set_status(state, "G1", "todo"))
        self.assertEqual(state["slices"][0]["status"], "todo")
        model.set_status(state, "G1", PR)
        self.assertEqual(model.set_status(state, "G1", "todo"), {"error": "bad-status"})
        self.assertEqual(model.set_status(state, "G1", "in progress"), {"error": "bad-status"})
        self.assertEqual(state["slices"][0]["status"], PR)
        self.assertEqual(model.set_status(state, "G1", "done"), {"error": "bad-status"})
        self.assertEqual(model.set_status(state, "G9", "in progress"), {"error": "unknown-slice"})


if __name__ == "__main__":
    unittest.main()
