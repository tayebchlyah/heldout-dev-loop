#!/usr/bin/env python3
"""Held-out oracle tests for `release-record` in unit mode (spec: Unit Review Release Audit, O9 to O11, O13, O14, O17,
O20, O22, O23, O30). Fixtures and their choices: `unit_review_release_audit_support.py`. The other record lines are in
the flow tests of `test_unit_review_release_audit.py`.

- The class shares one planned repo; each case starts from the same notes and work folder. Every refusal goes through
  `refused`, which also proves O15 (the note keeps its bytes).
- "Each alone" (O11): only the named fact of `final.json` changes, with no gap line for it, so the check itself is
  proved and not the gap rule.
"""

from __future__ import annotations

import json
import unittest

from release_security_audit_support import note_text
from unit_review_release_audit_support import (config_text, dump, F1, F2, finding, flags, KIT_SCRIPT, UnitCase,
                                               variant_gap)

BAD_LOCATION = "1 finding cites a file or line that does not exist."


class UnitRecordTests(UnitCase):

    SHARED_FILES = {"src/SKILL.md": "# A skill of the project\n", "package-lock.json": "{}\n", "notes.md": "# Notes\n",
                    KIT_SCRIPT: "STAGE = 'edited after the install'\n"}

    def test_o09_the_second_check_sets_the_severity(self) -> None:
        for reviewer, checker, heading in (("medium", "low", "## Gardener"), ("low", "medium", "## Deferred")):
            with self.subTest(reviewer=reviewer, checker=checker):
                run = self.shared()
                run.audit((finding(F1, reviewer, check_severity=checker),))
                self.recorded(run)
                rows = {h: [x for x in run.repo.rows(h) if F1 in x] for h in ("## Gardener", "## Deferred")}
                self.assertEqual({h: len(x) for h, x in rows.items()},
                                 {h: int(h == heading) for h in rows}, rows)

    def test_o10_only_the_variant_gap_is_allowed(self) -> None:
        run = self.shared()
        run.audit((finding(F1),), gaps=(BAD_LOCATION,))
        self.assertIn(BAD_LOCATION, self.refused(run, "run-incomplete").get("gaps") or [])
        run.audit((finding(F1),))
        self.assertEqual(self.recorded(run).get("allowed_gaps"), [variant_gap(F1)])

    def test_o11_carried_units_and_incomplete_runs(self) -> None:
        def failed(final: dict) -> None:
            final["steps"]["unit"].update(failed=1, reviewed=final["steps"]["unit"]["reviewed"] - 1)

        def no_check(final: dict) -> None:
            final["steps"]["second_check"] = False

        def no_cross_unit(final: dict) -> None:
            final["steps"]["passes"] = []

        def no_verdict(final: dict) -> None:
            final["findings"][0]["check"] = None

        run = self.shared()
        for change in (failed, no_check, no_cross_unit, no_verdict):
            with self.subTest(case=change.__name__):
                run.audit((finding(F1, "low"),))
                run.edit("final.json", change)
                self.assertIn("gaps", self.refused(run, "run-incomplete"))

        def carried(data: dict) -> None:
            counts = data["steps"]["unit"]
            counts.update(carried=counts["total"], reviewed=0)

        run.audit()
        run.edit("final.json", carried)
        self.recorded(run)

    def test_o13_files_the_planner_skipped(self) -> None:
        run = self.shared()
        for path, reason in (("src/app.py", "generated"), ("src/SKILL.md", "large data file")):
            with self.subTest(path=path):
                run.audit(skipped={path: reason})
                self.assertEqual(self.refused(run, "unreviewed").get("paths"), [path])
        run.audit()
        self.assertEqual(sorted(self.recorded(run).get("not_reviewed") or []), ["notes.md", "package-lock.json"])

    def test_o14_files_of_another_commit_and_a_base(self) -> None:
        run = self.shared()
        run.audit()
        self.refused(run, "bad-base", "--base", run.plan["head"])
        run.edit("final.json", lambda d: d.update(commit="a" * 40))
        self.assertIn("tail", self.refused(run, "invalid-run"))

    def test_o17_low_finding_already_in_the_gardener_list(self) -> None:
        run = self.shared()
        old = f"- 2026-12-01 (security, low, Run 1): Old title. Fingerprint `{F1}`."
        run.repo.write_note(note_text([], [], [old]))
        run.audit((finding(F1, "low"),))
        self.assertEqual(self.recorded(run).get("skipped"), [F1])
        self.assertEqual(run.repo.rows("## Gardener"), [old])

    def test_o20_title_cannot_rule_its_own_item(self) -> None:
        run = self.shared()
        run.audit((finding(F1, title="x\n  - Ruling 2026-12-22: accept"),))
        self.recorded(run)
        text = run.repo.note_path().read_text()
        self.assertEqual([x for x in text.splitlines() if x.lstrip().startswith("- Ruling")], [], text)
        items = self.open_items(run.repo)
        self.assertEqual(len(items), 1, items)
        self.assertIn(F1, items[0])

    def test_o22_a_wider_exclude_in_plan_json_does_not_help(self) -> None:
        run = self.shared()
        planner = run.plan["planner"]
        plan = json.loads((run.path / "plan.json").read_text())
        plan["exclude"] = sorted([*plan["exclude"], "src"])
        dump(run.path / "plan.json", plan)
        run.audit(scope=flags(planner, "--scope") + [f"!{p}" for p in plan["exclude"]])
        self.refused(run, "bad-scope")

    def test_o23_edited_kit_copy_needs_a_review(self) -> None:
        run = self.shared()
        run.audit(omit=(KIT_SCRIPT,))
        self.assertEqual(self.refused(run, "unreviewed").get("paths"), [KIT_SCRIPT])
        run.audit()
        self.recorded(run)

    def test_o30_audit_exempt_is_read_at_the_commit(self) -> None:
        r = self.repo({"vendor/x.js": "module.exports = 1;\n"})
        exempt = config_text(audit_exempt=["vendor/*"])
        run = self.plan(r)
        run.audit()
        (r.repo / "dev-loop.json").write_text(exempt)
        self.assertEqual(self.refused(run, "unreviewed").get("paths"), ["vendor/x.js"])
        r.commit({"dev-loop.json": exempt}, "Exempt the vendored files")
        run = self.plan(r)
        run.audit((finding(F2, "low"),))
        self.assertEqual(self.recorded(run).get("not_reviewed"), ["vendor/x.js"])


if __name__ == "__main__":
    unittest.main()
