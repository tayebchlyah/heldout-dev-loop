#!/usr/bin/env python3
"""Held-out acceptance tests of Garden Plan (spec: Garden Plan, issue #410): the flows and the kit text.

One test per `## Acceptance flows` item (F1 to F3), plus the kit text lines O20 and O21. The other oracle lines:
`test_garden_plan_write.py` and `test_garden_plan_sync.py`. Fixtures: `garden_plan_support.py`. F3 runs the
merge bookkeeping on the Gardener Encode log (`Check`, `Proof: red at`) and the `run` row Retro Due reads.

Fixture choices the spec leaves open:
- The agent's judgment of the weekly run: the parser finding `fix` `P1`, the print finding `encode` `P3`, the
  docs finding `fix` `P2` in a slice that depends on the parser slice, the colour finding `keep` `P4`, a group
  finding `drop`, the Deferred item `keep` `P4`.
- The slice session claims the `encode` slice; its PR body has the `Garden-Item:` line of D13.
"""

from __future__ import annotations

import re
import unittest

from garden_plan_support import GardenCase, PLAN_NAME, STATE_NAME, judgment, new_slice, slice_id
from release_security_audit_support import REPO_ROOT

PARSER = "- 2026-11-10 (review wave): the parser swallows the timeout error"
PRINT = "- 2026-11-12 (review wave): no check stops a bare print in the kit scripts"
COLOUR = "- 2026-11-14 (cleanup): rename the colour helper"
GROUP = "- 2026-11-15, x review wave:"
DOCS = "  - the docs table repeats the flag names"
STALE = "  - the old export flag is still parsed"
DEFERRED = ["- Split the widget cache", "- Rename the parser module",
            "  - Ruling 2026-12-01: fix #7 rename it in the next cycle"]
PR = "https://github.com/o/r/pull/12"


def cell(row: dict, name: str) -> str:
    return str(row.get(name, "")).replace("`", "").strip()


class GardenPlanFlowTests(GardenCase):

    def weekly_run(self):
        """F1: `sync`, `items`, the judgment file, `write`, the recommendation."""
        g = self.garden([PARSER, PRINT, COLOUR, GROUP, DOCS, STALE], DEFERRED)
        out = self.ok(g.run("sync"))
        for key in ("merged", "reopened", "returned", "adopted", "claimed"):
            self.assertEqual(out.get(key), [], out)
        self.assertEqual(out.get("log_rows"), 0, out)
        found = g.items()
        self.assertEqual(found.get("new"), 6, found)
        self.assertEqual([r.get("issue") for r in found.get("fix_rulings") or []], [7], found)
        ids = {n: g.item(n, found)["id"] for n in ("timeout error", "bare print", "colour helper", "flag names",
                                                   "export flag", "widget cache")}
        data = judgment({ids["timeout error"]: ("fix", "P1"), ids["bare print"]: ("encode", "P3"),
                         ids["colour helper"]: ("keep", "P4"), ids["flag names"]: ("fix", "P2"),
                         ids["export flag"]: ("drop", "P4"), ids["widget cache"]: ("keep", "P4")},
                        [new_slice("new-parser", "Parser timeout", [ids["timeout error"]], ["src/parser.py"]),
                         new_slice("new-print", "Print guard", [ids["bare print"]], ["tests/unit/test_rules.py"]),
                         new_slice("new-docs", "Docs flags", [ids["flag names"]], ["docs/flags.md"],
                                   depends_on=["new-parser"], track="M")])
        out = self.ok(g.write(data))
        slices = {title: g.slice_of(title) for title in ("Parser timeout", "Print guard", "Docs flags")}
        return g, ids, slices, out

    def slice_session(self):
        """F2: `slice <id>`, the claim, the PR URL."""
        g, ids, slices, _ = self.weekly_run()
        sid = slices["Print guard"]
        found = self.ok(g.run("slice", sid)).get("slice") or {}
        self.assertEqual((found.get("id"), found.get("title"), found.get("status")), (sid, "Print guard", "todo"))
        self.assertEqual((found.get("tier"), found.get("track"), found.get("wave")), ("P3", "S", 1), found)
        self.assertEqual(found.get("files"), ["tests/unit/test_rules.py"], found)
        self.assertIn("no check stops a bare print in the kit scripts", str(found.get("items")), found)
        claim = self.ok(g.run("slice", sid, "--status", "in progress")).get("slice") or {}
        self.assertEqual(claim.get("status"), "in progress", claim)
        opened = self.ok(g.run("slice", sid, "--status", f"in progress {PR}")).get("slice") or {}
        self.assertEqual(opened.get("status"), f"in progress {PR}", opened)
        return g, ids, slices

    def test_f1_weekly_run(self) -> None:
        g, ids, slices, out = self.weekly_run()
        parser, printer, docs = slices["Parser timeout"], slices["Print guard"], slices["Docs flags"]
        self.assertEqual(out.get("waves"), 2, out)
        self.assertEqual(sorted(out.get("startable") or []), sorted([parser, printer]), out)
        recommend = out.get("recommend") or {}
        self.assertEqual(recommend.get("mode"), "new-sessions", out)
        for sid in (parser, printer):
            self.assertTrue([line for line in recommend.get("lines") or [] if re.search(rf"/garden {sid}\b", line)],
                            recommend)
        self.assertTrue((g.notes / STATE_NAME).is_file())
        rows = [slice_id(row["Slice"]) for row in g.plan_rows()]
        self.assertEqual(sorted(rows), sorted([parser, docs, printer]), (g.notes / PLAN_NAME).read_text())
        self.assertEqual(g.plan()["Docs flags"].get("wave"), 2)
        self.assertEqual(g.gardener(), [PARSER, PRINT, COLOUR, GROUP, DOCS])
        log = g.log_rows()
        self.assertEqual([cell(row, "Verdict") for row in log], ["drop", "run"], log)
        self.assertTrue(cell(log[-1], "Item").startswith("6 items: 1 encode, 2 fix, 2 keep, 1 drop;"), log)

    def test_f2_slice_session(self) -> None:
        g, _, slices = self.slice_session()
        statuses = {slice_id(row["Slice"]): row["Status"] for row in g.plan_rows()}
        self.assertEqual(statuses.get(slices["Print guard"]), f"in progress {PR}", statuses)
        self.assertEqual(statuses.get(slices["Parser timeout"]), "todo", statuses)

    def test_f3_next_run_after_the_merge(self) -> None:
        g, ids, slices = self.slice_session()
        printer, parser, docs = slices["Print guard"], slices["Parser timeout"], slices["Docs flags"]
        rows = len(g.log_rows())
        g.pr(PR, "MERGED", "Adds the bare print guard.\n\n"
                           f"Garden-Item: {ids['bare print']} Check: test_no_bare_print Proof: red at 1a2b3c4\n",
             ["tests/unit/test_rules.py", "skill/scripts/x.py"])
        out = self.ok(g.run("sync"))
        self.assertEqual(out.get("merged"), [printer], out)
        self.assertEqual(out.get("log_rows"), 1, out)
        self.assertNotIn(PRINT, g.gardener())
        added = g.log_rows()[rows:]
        self.assertEqual([(cell(r, "Verdict"), cell(r, "Check"), cell(r, "Proof")) for r in added],
                         [("encode", "test_no_bare_print", "red at 1a2b3c4")], added)
        self.assertEqual(g.items().get("new"), 0)
        again = self.ok(g.write(judgment({}, [
            new_slice(parser, "Parser timeout", [ids["timeout error"]], ["src/parser.py"]),
            new_slice(docs, "Docs flags", [ids["flag names"]], ["docs/flags.md"], depends_on=[parser], track="M")])))
        self.assertEqual(again.get("startable"), [parser], again)
        self.assertEqual((again.get("recommend") or {}).get("mode"), "same-session", again)
        self.assertEqual([slice_id(row["Slice"]) for row in g.plan_rows()], [parser, docs])
        self.assertEqual([cell(r, "Verdict") for r in g.log_rows()].count("run"), 2)


class KitTextTests(unittest.TestCase):

    def test_o20_garden_skill_text(self) -> None:
        text = (REPO_ROOT / "skills" / "garden" / "SKILL.md").read_text()
        for name in ("garden-plan sync", "garden-plan items", "garden-plan write", "garden-plan slice",
                     "P0", "P1", "P2", "P3", "P4", "same-session", "new-sessions", "Garden-Item:", "Proof: red at"):
            with self.subTest(name=name):
                self.assertIn(name, text)
        with self.subTest(name="/garden <id>"):
            self.assertRegex(text, r"/garden <[^>]*\bid>")
        with self.subTest(name="no at most 3"):
            self.assertNotRegex(text, re.compile(r"\bat most 3\b", re.I))

    def test_o21_reference_agents_and_deferred(self) -> None:
        self.assertTrue((REPO_ROOT / "reference" / "cli" / "garden-plan.md").is_file())
        self.assertIn("reference/cli/garden-plan.md", (REPO_ROOT / "AGENTS.md").read_text())
        self.assertIn("close fixed by", (REPO_ROOT / "skill" / "references" / "deferred.md").read_text())


if __name__ == "__main__":
    unittest.main()
