#!/usr/bin/env python3
"""Held-out oracle tests of `garden-plan items` and `garden-plan write` (spec: Garden Plan, issue #410).

One test per `## Acceptance oracle` line (O<n>) of the inbox read, the validation, the waves, the recommendation
and the note and log writes: O1 to O7 and O9 to O13. The sync and slice lines: `test_garden_plan_sync.py`. The
flows and the kit text: `test_garden_plan.py`. Fixtures: `garden_plan_support.py`.

Fixture choices the spec leaves open:
- An item date is the `YYYY-MM-DD` that starts its line.
- `group` and `text` are compared with the leading `- ` removed.
- O11: the item count of the run row is the count of items the run triaged; every item of that run is new, so
  the two readings agree.
"""

from __future__ import annotations

import re
import unittest

from garden_plan_support import (GardenCase, LOG_HEADER, PLAN_HEADER, PLAN_NAME, STATE_NAME, expected_id, judgment,
                                 new_slice, slice_id, todays)
from release_security_audit_support import note_text

PARSER = "2026-11-10 (review wave): the parser swallows the timeout error"
DOCS = "2026-11-12 (review wave): the docs table repeats the flag names"
COLOUR = "2026-11-14 (cleanup): rename the colour helper"
PRINT = "2026-11-16 (review wave): no check stops a bare print in the kit scripts"
CACHE = "2026-11-18 (cleanup): the cache module has two names"


def bare(text: object) -> str:
    return str(text or "").strip().removeprefix("- ").strip()


class InboxTests(GardenCase):

    def test_o01_items_of_a_fresh_inbox(self) -> None:
        g = self.garden(["- " + PARSER, "- " + DOCS, "- " + COLOUR],
                        ["- Split the widget cache", "- Rename the parser module", "  - Ruling 2026-12-01: accept x"])
        payload = g.items()
        items = payload.get("items") or []
        self.assertEqual(len(items), 4, payload)
        self.assertEqual(payload.get("new"), 4, payload)
        for item in items:
            with self.subTest(item=item.get("text")):
                self.assertIsNone(item.get("known"), item)
        self.assertEqual(sorted(i.get("source") for i in items), ["deferred", "gardener", "gardener", "gardener"])
        self.assertFalse([i for i in items if "Rename the parser module" in str(i.get("text"))], items)

    def test_o02_item_ids(self) -> None:
        line = "the parser swallows the timeout error"
        g = self.garden(["- " + line])
        plain = g.item(line)
        with self.subTest(case="D2 hash"):
            self.assertEqual(plain.get("id"), expected_id(line), plain)
        with self.subTest(case="prefix"):
            g.write_note(note_text(None, [], ["- fix (2026-11-15): " + line]))
            prefixed = g.item(line)
            self.assertEqual(prefixed.get("id"), plain.get("id"), prefixed)
            self.assertEqual((prefixed.get("prefix") or {}).get("verdict"), "fix", prefixed)
        with self.subTest(case="equal lines"):
            g.write_note(note_text(None, [], ["- " + line, "- " + COLOUR, "- " + line]))
            ids = [i.get("id") for i in g.items().get("items") or [] if line in str(i.get("text"))]
            self.assertEqual(ids, [plain.get("id"), f"{plain.get('id')}-2"])

    def test_o03_deferred_items_by_last_ruling(self) -> None:
        g = self.garden([], ["- Pin the cache size", "  - Ruling 2026-12-01: waive v3.2.0 x",
                             "- Rename the parser module",
                             "- Drop the legacy flag", "  - Ruling 2026-12-01: fix #7 remove it in the next cycle"])
        payload = g.items()
        texts = [str(i.get("text")) for i in payload.get("items") or []]
        with self.subTest(case="waive"):
            self.assertTrue([t for t in texts if "Pin the cache size" in t], payload)
        with self.subTest(case="not the security format"):
            self.assertTrue([t for t in texts if "Rename the parser module" in t], payload)
        with self.subTest(case="fix #7"):
            self.assertFalse([t for t in texts if "Drop the legacy flag" in t], payload)
            rulings = payload.get("fix_rulings") or []
            self.assertEqual(len(rulings), 1, payload)
            self.assertIn("Drop the legacy flag", str(rulings[0].get("text")), rulings)
            self.assertEqual(rulings[0].get("issue"), 7, rulings)
            self.assertRegex(str(rulings[0].get("id")), r"^g-[0-9a-f]{12}$")

    def test_o03a_group_line_and_its_findings(self) -> None:
        group = "- 2026-11-15, x review wave:"
        g = self.garden([group, "  - the parser swallows the timeout error", "  - the docs table repeats the flag names",
                         "- " + COLOUR])
        payload = g.items()
        found = [i for i in payload.get("items") or [] if bare(i.get("group")) == bare(group)]
        self.assertEqual(len(found), 2, payload)
        self.assertEqual({bare(i.get("text")) for i in found},
                         {"the parser swallows the timeout error", "the docs table repeats the flag names"})
        colour = g.item("rename the colour helper", payload)
        self.assertIsNone(colour.get("group"), colour)
        self.ok(g.write(judgment({found[0]["id"]: ("drop", "P4"), found[1]["id"]: ("drop", "P4"),
                                  colour["id"]: ("keep", "P4")})))
        self.assertEqual(g.gardener(), ["- " + COLOUR])


class ValidationTests(GardenCase):

    def test_o04_untriaged_item_writes_nothing(self) -> None:
        g = self.garden(["- " + PARSER, "- " + DOCS, "- " + COLOUR, "- " + PRINT])
        a, b, c, d = g.ids("timeout error", "flag names", "colour helper", "bare print")
        before = g.snapshot()
        payload = self.fails(g.write(judgment({a: ("keep", "P4"), b: ("keep", "P4"), c: ("keep", "P4")})),
                             "untriaged")
        self.assertEqual(payload.get("ids"), [d], payload)
        self.assertEqual(g.snapshot(), before)

    def test_o05_judgment_errors(self) -> None:
        g = self.garden(["- " + PARSER, "- " + DOCS, "- " + COLOUR, "- " + PRINT], ["- Rename the parser module"])
        a, b, k, e, d = g.ids("timeout error", "flag names", "colour helper", "bare print", "parser module")
        before = g.snapshot()

        def base() -> tuple[dict, list[dict]]:
            items = {a: ("fix", "P1"), b: ("fix", "P2"), k: ("keep", "P4"), e: ("encode", "P3"), d: ("keep", "P4")}
            slices = [new_slice("new-a", "Parser timeout", [a], ["src/parser.py"]),
                      new_slice("new-b", "Docs flags", [b], ["docs/flags.md"]),
                      new_slice("new-e", "Print guard", [e], ["tests/unit/test_rules.py"])]
            return items, slices

        items, slices = base()
        with self.subTest(error="unsliced"):
            self.fails(g.write(judgment(items, slices[:2])), "unsliced")
        items, slices = base()
        items[k] = ("keep", "P3")
        with self.subTest(error="keep-low-tier"):
            self.fails(g.write(judgment(items, slices + [new_slice("new-k", "Colour", [k], ["src/colour.py"])])),
                       "keep-low-tier")
        items, slices = base()
        items[d] = ("drop", "P4")
        with self.subTest(error="deferred-drop"):
            self.fails(g.write(judgment(items, slices)), "deferred-drop")
        items, slices = base()
        slices[0]["depends_on"], slices[1]["depends_on"] = ["new-b"], ["new-a"]
        with self.subTest(error="cycle"):
            payload = self.fails(g.write(judgment(items, slices)), "cycle")
            self.assertIn("slices", payload)
        with self.subTest(case="nothing written"):
            self.assertEqual(g.snapshot(), before)
        with self.subTest(case="the base judgment is valid"):
            self.ok(g.write(judgment(*base())))


class PlanTests(GardenCase):

    def test_o06_plan_note_ranked(self) -> None:
        g = self.garden(["- 2026-11-20 (review wave): alpha finding", "- 2026-11-25 (review wave): beta finding",
                         "- 2026-11-10 (review wave): gamma finding", "- 2026-11-05 (review wave): delta finding"])
        a, b, c, d = g.ids("alpha", "beta", "gamma", "delta")
        self.ok(g.write(judgment({a: ("fix", "P2"), b: ("fix", "P1"), c: ("fix", "P2"), d: ("encode", "P3")},
                                 [new_slice("new-a", "Alpha", [a], ["a.py"]), new_slice("new-b", "Beta", [b], ["b.py"]),
                                  new_slice("new-c", "Gamma", [c], ["c.py"]),
                                  new_slice("new-d", "Delta", [d], ["d.py"])])))
        self.assertTrue((g.notes / STATE_NAME).is_file())
        text = (g.notes / PLAN_NAME).read_text()
        self.assertIn(PLAN_HEADER, [line.strip() for line in text.splitlines()])
        ids = {title: g.slice_of(title) for title in ("Alpha", "Beta", "Gamma", "Delta")}
        rows = [slice_id(row["Slice"]) for row in g.plan_rows()]
        self.assertEqual(rows, [ids["Beta"], ids["Gamma"], ids["Alpha"], ids["Delta"]], text)

    def test_o07_waves_by_shared_file(self) -> None:
        with self.subTest(case="A and B share a.py"):
            g = self.garden(["- " + PARSER, "- " + DOCS])
            a, b = g.ids("timeout error", "flag names")
            payload = self.ok(g.write(judgment({a: ("fix", "P1"), b: ("fix", "P2")},
                                               [new_slice("new-a", "A", [a], ["a.py"]),
                                                new_slice("new-b", "B", [b], ["a.py"])])))
            plan = g.plan()
            self.assertEqual((plan["A"].get("wave"), plan["B"].get("wave")), (1, 2), plan)
            self.assertEqual(payload.get("startable"), [plan["A"]["id"]], payload)
            self.assertEqual(payload.get("waves"), 2, payload)
        with self.subTest(case="A and C share no file"):
            g = self.garden(["- " + PARSER, "- " + COLOUR])
            a, c = g.ids("timeout error", "colour helper")
            payload = self.ok(g.write(judgment({a: ("fix", "P1"), c: ("fix", "P2")},
                                               [new_slice("new-a", "A", [a], ["a.py"]),
                                                new_slice("new-c", "C", [c], ["c.py"])])))
            plan = g.plan()
            self.assertEqual((plan["A"].get("wave"), plan["C"].get("wave")), (1, 1), plan)
            self.assertEqual(sorted(payload.get("startable") or []), sorted([plan["A"]["id"], plan["C"]["id"]]))

    def test_o09_recommendation(self) -> None:
        with self.subTest(case="one startable slice, 20 new items"):
            lines = [f"- 2026-11-{n:02d} (cleanup): finding number {n}" for n in range(1, 21)]
            g = self.garden(lines)
            payload = g.items()
            self.assertEqual(payload.get("new"), 20, payload)
            ids = [i["id"] for i in payload.get("items") or []]
            data = judgment({i: ("keep", "P4") for i in ids[1:]} | {ids[0]: ("fix", "P1")},
                            [new_slice("new-a", "A", [ids[0]], ["a.py"])])
            out = self.ok(g.write(data))
            self.assertEqual((out.get("recommend") or {}).get("mode"), "same-session", out)
        with self.subTest(case="two startable slices"):
            g = self.garden(["- " + PARSER, "- " + COLOUR])
            a, c = g.ids("timeout error", "colour helper")
            out = self.ok(g.write(judgment({a: ("fix", "P1"), c: ("fix", "P2")},
                                           [new_slice("new-a", "A", [a], ["a.py"]),
                                            new_slice("new-c", "C", [c], ["c.py"])])))
            recommend = out.get("recommend") or {}
            self.assertEqual(recommend.get("mode"), "new-sessions", out)
            starts = [g.slice_of("A"), g.slice_of("C")]
            self.assertEqual(sorted(recommend.get("slices") or []), sorted(starts), out)
            for sid in starts:
                self.assertTrue([line for line in recommend.get("lines") or []
                                 if re.search(rf"/garden {sid}\b", str(line))], recommend)


class NoteAndLogTests(GardenCase):

    def test_o10_drop_leaves_the_note_and_logs_a_row(self) -> None:
        g = self.garden(["- " + PARSER, "- " + DOCS, "  - seen in the widget export run", "- " + COLOUR],
                        ["- Rename the parser module"])
        original = g.note()
        a, b, c, d = g.ids("timeout error", "flag names", "colour helper", "parser module")
        rows = len(g.log_rows())
        self.ok(g.write(judgment({a: ("keep", "P4"), b: ("drop", "P4"), c: ("keep", "P4"), d: ("keep", "P4")})))
        block = "- " + DOCS + "\n  - seen in the widget export run\n"
        self.assertIn(block, original)
        self.assertEqual(g.note(), original.replace(block, "", 1))
        added = g.log_rows()[rows:]
        self.assertEqual([row.get("Verdict") for row in added if row.get("Verdict") != "run"], ["drop"], added)

    def test_o11_run_row_and_review_due(self) -> None:
        g = self.garden(["- " + PARSER, "- " + DOCS, "- " + COLOUR, "- " + PRINT])
        g.r.commit({"GLOSSARY.md": "# Acme widgets\n\n**Widget**:\nA thing the service makes.\n"}, "Glossary")
        code, status = g.r.devloop("status")
        self.assertEqual(code, 0, status)
        self.assertIsInstance(status.get("review_due"), dict, status)
        a, b, c, e = g.ids("timeout error", "flag names", "colour helper", "bare print")
        out = self.ok(g.write(judgment({a: ("fix", "P1"), b: ("keep", "P4"), c: ("drop", "P4"), e: ("encode", "P3")},
                                       [new_slice("new-a", "A", [a], ["a.py"]),
                                        new_slice("new-e", "E", [e], ["a.py"])])))
        self.assertEqual((out.get("waves"), len(out.get("startable") or [])), (2, 1), out)
        text = (g.notes / "Gardener Log.md").read_text()
        last = [line for line in text.splitlines() if line.strip()][-1].strip()
        expected = {f"| {day} | 4 items: 1 encode, 1 fix, 1 keep, 1 drop; plan: 2 slices, 2 waves, 1 startable "
                    "| run | | |" for day in todays()}
        self.assertIn(last, expected, text)
        self.assertEqual(len([r for r in g.log_rows() if r.get("Verdict") == "run"]), 1, text)
        self.assertIn(LOG_HEADER, text)
        code, status = g.r.devloop("status")
        self.assertEqual(code, 0, status)
        self.assertIsNone(status.get("review_due"), status)

    def test_o12_second_write_keeps_known_verdicts(self) -> None:
        g = self.garden(["- " + PARSER, "- " + COLOUR])
        a, c = g.ids("timeout error", "colour helper")
        self.ok(g.write(judgment({a: ("fix", "P1"), c: ("keep", "P4")},
                                 [new_slice("new-a", "Parser timeout", [a], ["src/parser.py"])])))
        g1 = g.slice_of("Parser timeout")
        g.write_note(note_text(None, [], ["- " + PARSER, "- " + COLOUR, "- " + CACHE]))
        payload = g.items()
        self.assertEqual(payload.get("new"), 1, payload)
        z = g.item("two names", payload)["id"]
        self.ok(g.write(judgment({z: ("keep", "P3")},
                                 [new_slice(g1, "Parser timeout", [a], ["src/parser.py"])])))
        payload = g.items()
        known = {i: (g.item(n, payload).get("known") or {}) for i, n in ((a, "timeout error"),
                                                                       (c, "colour helper"), (z, "two names"))}
        self.assertEqual((known[a].get("verdict"), known[a].get("tier"), known[a].get("slice")), ("fix", "P1", g1))
        self.assertEqual((known[c].get("verdict"), known[c].get("tier"), known[c].get("slice")), ("keep", "P4", None))
        self.assertEqual((known[z].get("verdict"), known[z].get("tier")), ("keep", "P3"))

    def test_o13_slice_numbers_never_used_again(self) -> None:
        g = self.garden(["- " + PARSER, "- " + DOCS, "- " + COLOUR])
        a, b, c = g.ids("timeout error", "flag names", "colour helper")
        self.ok(g.write(judgment({a: ("fix", "P1"), b: ("fix", "P2"), c: ("keep", "P4")},
                                 [new_slice("new-a", "A", [a], ["a.py"]), new_slice("new-b", "B", [b], ["b.py"])])))
        self.assertEqual(sorted(s["id"] for s in g.plan().values()), ["G1", "G2"])
        kept = g.slice_of("A")
        self.ok(g.write(judgment({b: ("keep", "P4"), c: ("fix", "P2")},
                                 [new_slice(kept, "A", [a], ["a.py"]), new_slice("new-c", "C", [c], ["c.py"])])))
        plan = g.plan()
        self.assertEqual(sorted(s["id"] for s in plan.values()), sorted([kept, "G3"]), plan)
        self.assertEqual(plan["C"]["id"], "G3", plan)


if __name__ == "__main__":
    unittest.main()
