#!/usr/bin/env python3
"""Held-out oracle tests of `garden-plan slice` and `garden-plan sync` (spec: Garden Plan, issue #410).

One test per `## Acceptance oracle` line (O<n>) of the slice status and the merge bookkeeping: O8, O14 to O19.
Fixtures: `garden_plan_support.py` (the stub `gh` answers `gh pr view` from a JSON file).

Fixture choices the spec leaves open:
- A log cell is compared with its backticks removed.
- O18 "the PR merged": the adopted slice's PR merges with a `Garden-Item:` line for each item; a second case
  has the prefix PR already merged at the first `sync`, its body with no such line (D15: each item delivered).
"""

from __future__ import annotations

import unittest

from garden_plan_support import GardenCase, PR_URL, judgment, new_slice, slice_id, todays
from release_security_audit_support import record_line

PARSER = "2026-11-10 (review wave): the parser swallows the timeout error"
DOCS = "2026-11-12 (review wave): the docs table repeats the flag names"
COLOUR = "2026-11-14 (cleanup): rename the colour helper"
PRINT = "2026-11-16 (review wave): no check stops a bare print in the kit scripts"
SECURITY = "- 2026-11-01 (security, needs-validation, Run 9): session token in the debug log. Fingerprint `f-a`."
IN_PROGRESS = f"in progress {PR_URL}"


def cell(row: dict, name: str) -> str:
    return str(row.get(name, "")).replace("`", "").strip()


class SliceStatusTests(GardenCase):

    def two_slices(self):
        g = self.garden(["- " + PARSER, "- " + DOCS, "- " + COLOUR])
        a, b, c = g.ids("timeout error", "flag names", "colour helper")
        self.ok(g.write(judgment({a: ("fix", "P1"), b: ("fix", "P1"), c: ("fix", "P2")},
                                 [new_slice("new-one", "One", [a, b], ["a.py", "b.py"]),
                                  new_slice("new-two", "Two", [c], ["c.py"])])))
        return g, (a, b, c), g.slice_of("One"), g.slice_of("Two")

    def test_o14_claimed_slice_is_frozen(self) -> None:
        g, (a, b, c), g1, g2 = self.two_slices()
        before = {slice_id(row["Slice"]): row for row in g.plan_rows()}
        out = self.ok(g.run("slice", g1, "--status", IN_PROGRESS))
        self.assertEqual((out.get("slice") or {}).get("status"), IN_PROGRESS, out)
        after = {slice_id(row["Slice"]): row for row in g.plan_rows()}
        self.assertEqual(set(after), set(before))
        self.assertEqual(after[g2]["_line"], before[g2]["_line"])
        self.assertEqual(after[g1]["Status"], IN_PROGRESS)
        self.assertEqual({k: v for k, v in after[g1].items() if k not in ("Status", "_line")},
                         {k: v for k, v in before[g1].items() if k not in ("Status", "_line")})
        with self.subTest(error="frozen-changed"):
            payload = self.fails(g.write(judgment({}, [new_slice(g1, "One", [a], ["a.py", "b.py"]),
                                                       new_slice(g2, "Two", [c], ["c.py"])])), "frozen-changed")
            self.assertEqual(payload.get("slice"), g1, payload)
        with self.subTest(error="frozen-item"):
            self.fails(g.write(judgment({a: ("fix", "P2")}, [new_slice(g2, "Two", [c], ["c.py"])])), "frozen-item")

    def test_o14a_claim_given_back(self) -> None:
        g, _, g1, g2 = self.two_slices()
        self.ok(g.run("slice", g2, "--status", "in progress"))
        self.assertEqual((self.ok(g.run("slice", g2)).get("slice") or {}).get("status"), "in progress")
        self.ok(g.run("slice", g2, "--status", "todo"))
        self.assertEqual((self.ok(g.run("slice", g2)).get("slice") or {}).get("status"), "todo")
        self.ok(g.run("slice", g1, "--status", IN_PROGRESS))
        self.fails(g.run("slice", g1, "--status", "todo"), "bad-status")
        self.assertEqual((self.ok(g.run("slice", g1)).get("slice") or {}).get("status"), IN_PROGRESS)


class SyncTests(GardenCase):

    def claimed(self, verdicts: dict[str, tuple[str, str]]):
        """G `One` holds the `encode` and `fix` items of `verdicts` (needle to verdict and tier), claimed with
        `PR_URL`."""
        g = self.garden(["- " + PARSER, "- " + PRINT, "- " + COLOUR])
        ids = dict(zip(verdicts, g.ids(*verdicts)))
        held = [ids[n] for n, (verdict, _) in verdicts.items() if verdict in ("encode", "fix")]
        self.ok(g.write(judgment({ids[n]: v for n, v in verdicts.items()},
                                 [new_slice("new-one", "One", held, ["src/parser.py"])])))
        g1 = g.slice_of("One")
        self.ok(g.run("slice", g1, "--status", IN_PROGRESS))
        return g, ids, g1

    def test_o08_dependency_merged_frees_the_slice(self) -> None:
        g = self.garden(["- " + PARSER, "- " + DOCS])
        a, b = g.ids("timeout error", "flag names")
        self.ok(g.write(judgment({a: ("fix", "P1"), b: ("fix", "P2")},
                                 [new_slice("new-a", "A", [a], ["a.py"]),
                                  new_slice("new-b", "B", [b], ["b.py"], depends_on=["new-a"])])))
        ga, gb = g.slice_of("A"), g.slice_of("B")
        self.assertEqual(g.plan()["B"].get("wave"), 2)
        self.ok(g.run("slice", ga, "--status", IN_PROGRESS))
        g.pr(PR_URL, "MERGED", f"Fixes the parser.\n\nGarden-Item: {a}\n", ["a.py"])
        out = self.ok(g.run("sync"))
        self.assertEqual(out.get("merged"), [ga], out)
        found = self.ok(g.run("slice", gb)).get("slice") or {}
        self.assertEqual((found.get("wave"), found.get("status")), (1, "todo"), found)

    def test_o15_merged_slice_delivers_its_items(self) -> None:
        g, ids, g1 = self.claimed({"bare print": ("encode", "P3"), "timeout error": ("fix", "P1"),
                                   "colour helper": ("keep", "P4")})
        e, f = ids["bare print"], ids["timeout error"]
        rows = len(g.log_rows())
        g.pr(PR_URL, "MERGED", f"Adds the guard.\n\nGarden-Item: {e} Check: test_x Proof: red at abc123\n"
                               f"Garden-Item: {f}\n", ["src/parser.py"])
        out = self.ok(g.run("sync"))
        self.assertEqual(out.get("merged"), [g1], out)
        self.assertEqual(out.get("log_rows"), 2, out)
        self.assertEqual(g.gardener(), ["- " + COLOUR])
        added = g.log_rows()[rows:]
        encode = [r for r in added if cell(r, "Verdict") == "encode"]
        fix = [r for r in added if cell(r, "Verdict") == "fix"]
        self.assertEqual([(cell(r, "Check"), cell(r, "Proof")) for r in encode], [("test_x", "red at abc123")], added)
        self.assertEqual([cell(r, "Proof") for r in fix], [PR_URL], added)
        self.fails(g.run("slice", g1), "unknown-slice")
        self.assertNotIn(g1, [s.get("id") for s in g.items().get("plan") or []])

    def test_o15a_item_with_no_line_goes_back(self) -> None:
        g, ids, g1 = self.claimed({"bare print": ("encode", "P3"), "timeout error": ("fix", "P1"),
                                   "colour helper": ("keep", "P4")})
        e, f = ids["bare print"], ids["timeout error"]
        g.pr(PR_URL, "MERGED", f"Fixes the parser.\n\nGarden-Item: {f}\n", ["src/parser.py"])
        out = self.ok(g.run("sync"))
        self.assertEqual(out.get("returned"), [e], out)
        self.assertIn("- " + PRINT, g.gardener())
        self.assertNotIn("- " + PARSER, g.gardener())
        known = g.item("bare print").get("known") or {}
        self.assertEqual(known.get("verdict"), "keep", known)

    def test_o16_delivered_deferred_item_is_ruled_closed(self) -> None:
        g = self.garden(["- " + COLOUR], [SECURITY], [record_line(1, "0" * 40)])
        r = g.r
        r.tag("v1.0.0", r.A)
        r.run_folder(1, r.A)
        g.write_note(g.note().replace("0" * 40, r.A))
        code, payload = r.devloop("release-check", "--tag", "v1.0.0")
        self.assertEqual((code, payload.get("ok")), (1, False), payload)
        d, c = g.ids("session token", "colour helper")
        self.ok(g.write(judgment({d: ("fix", "P0"), c: ("keep", "P4")},
                                 [new_slice("new-token", "Token", [d], ["src/app.py"])])))
        g1 = g.slice_of("Token")
        self.ok(g.run("slice", g1, "--status", IN_PROGRESS))
        g.pr(PR_URL, "MERGED", f"Drops the token from the log.\n\nGarden-Item: {d}\n", ["src/app.py"])
        self.ok(g.run("sync"))
        deferred = g.deferred()
        self.assertEqual(deferred[0], SECURITY, deferred)
        self.assertIn(deferred[-1], {f"  - Ruling {day}: close fixed by {PR_URL}" for day in todays()}, deferred)
        code, payload = r.devloop("release-check", "--tag", "v1.0.0")
        self.assertEqual((code, payload.get("ok")), (0, True), payload)

    def test_o17_closed_pr_gives_the_slice_back(self) -> None:
        g, ids, g1 = self.claimed({"bare print": ("encode", "P3"), "timeout error": ("fix", "P1"),
                                   "colour helper": ("keep", "P4")})
        before = g.gardener()
        g.pr(PR_URL, "CLOSED", "Abandoned.", ["src/parser.py"])
        out = self.ok(g.run("sync"))
        self.assertEqual(out.get("reopened"), [g1], out)
        self.assertEqual((self.ok(g.run("slice", g1)).get("slice") or {}).get("status"), "todo")
        self.assertEqual(g.gardener(), before)

    def test_o18_old_prefix_pr_is_adopted_then_delivered(self) -> None:
        url = "https://github.com/o/r/pull/351"
        lines = [f"- fix (2026-11-15, {url}): the parser swallows the timeout error",
                 f"- fix (2026-11-15, {url}): the docs table repeats the flag names", "- " + COLOUR]
        files = ["src/parser.py", "docs/flags.md"]
        with self.subTest(case="open, then merged"):
            g = self.garden(lines)
            a, b = g.ids("timeout error", "flag names")
            g.pr(url, "OPEN", "Fixes two findings.", files)
            out = self.ok(g.run("sync"))
            adopted = out.get("adopted") or []
            self.assertEqual(len(adopted), 1, out)
            found = self.ok(g.run("slice", adopted[0])).get("slice") or {}
            self.assertEqual(found.get("status"), f"in progress {url}", found)
            self.assertEqual(sorted(found.get("files") or []), sorted(files), found)
            held = str(found.get("items"))
            self.assertIn("the parser swallows the timeout error", held)
            self.assertIn("the docs table repeats the flag names", held)
            self.assertNotIn("rename the colour helper", held)
            rows = len(g.log_rows())
            g.pr(url, "MERGED", f"Fixes two findings.\n\nGarden-Item: {a}\nGarden-Item: {b}\n", files)
            out = self.ok(g.run("sync"))
            self.assertEqual(out.get("merged"), adopted, out)
            self.assertEqual(g.gardener(), ["- " + COLOUR])
            self.assertEqual(len(g.log_rows()) - rows, 2)
        with self.subTest(case="already merged"):
            g = self.garden(lines)
            g.pr(url, "MERGED", "Fixes two findings.", files)
            out = self.ok(g.run("sync"))
            self.assertEqual(out.get("adopted"), [], out)
            self.assertEqual(g.gardener(), ["- " + COLOUR])
            self.assertEqual(len(g.log_rows()), 2)

    def test_o19_gh_failure_writes_nothing(self) -> None:
        g, _, _ = self.claimed({"bare print": ("encode", "P3"), "timeout error": ("fix", "P1"),
                                "colour helper": ("keep", "P4")})
        g.pr(PR_URL, "MERGED", "x", ["src/parser.py"])
        g.gh_fails()
        before = g.snapshot()
        payload = self.fails(g.run("sync"), "gh-failed")
        self.assertEqual(payload.get("url"), PR_URL, payload)
        self.assertEqual(g.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
