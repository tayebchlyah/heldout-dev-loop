#!/usr/bin/env python3
"""Tests for the check of a finished unit run: files, commits, gaps, scope, coverage, finding severity."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import support  # noqa: E402, F401

from release_unit_fixtures import GAP, KIT_FILE, UnitCase, finding  # noqa: E402

REQUIRED = ("final.json", "FINAL-REPORT.md", "plan/plan.json", "report/findings.json", "report/baseline.json",
            "report/report.md")


class UnitCheckTest(UnitCase):
    def check(self, run: Path, base: str | None = None) -> dict:
        import release_unit_check

        return release_unit_check.check(self.repo, run, base)

    def steps(self, **changes) -> dict:
        return {"steps": {"unit": {"total": 2, "reviewed": 2, "carried": 0, "failed": 0}, "second_check": True,
                          "passes": ["round1"], **changes}}

    def units(self, **counts) -> dict:
        return self.steps(unit={"total": 2, "reviewed": 2, "carried": 0, "failed": 0, **counts})

    def test_valid_run(self):
        run = self.unit_run({"findings": [finding(), finding("F-2", verdict="unclear")],
                             "primitives": [{}], "open": [{}, {}]})
        result = self.check(run)
        self.assertNotIn("error", result, result)
        self.assertEqual(result["sha"], self.git("rev-parse", "HEAD"))
        self.assertEqual(result["exclude"], self.plan["exclude"])
        self.assertEqual(result["hardening"], 3)
        self.assertEqual(result["allowed_gaps"], [])
        self.assertEqual(result["not_reviewed"], [])
        self.assertEqual(result["findings"][1], {"fingerprint": "F-2", "title": "Injection", "file": "src/app.py",
                                                 "verdict": "needs-validation", "low": False})
        self.assertEqual(result["findings"][0]["verdict"], "confirmed")
        self.assertEqual(set(result["files"]), {*REQUIRED, "report/cross-unit.json"})
        self.assertEqual(result["files"]["report/report.md"], b"# Report\n")
        (self.work / "report" / "cross-unit.json").unlink()
        self.assertEqual(set(self.check(run)["files"]), set(REQUIRED))

    def test_incomplete_rows(self):
        run = self.unit_run()
        nothing = ["cross-unit pass (no prompt)"]
        rows = [
            ({"gaps": [GAP]}, None),
            ({"gaps": [GAP, "The second check did not run."]}, ["The second check did not run."]),
            (self.units(total=2, reviewed=0, carried=2), None),
            (self.units(failed=1), ["failed"]),
            (self.units(reviewed=1), ["1 of 2"]),
            (self.steps(second_check=False), ["second check"]),
            ({**self.steps(second_check=False), "gaps": ["The second check did not run."]}, ["second check"]),
            ({**self.steps(passes=[]), "gaps": ["The cross-unit pass did not run."]}, ["cross-unit"]),
            (self.steps(passes=[]), ["cross-unit"]),
            (self.steps(passes=[], nothing_to_do=nothing), None),
            (self.steps(passes=[], nothing_to_do=["cross-unit pass, round 2 (no prompt)"]), ["cross-unit"]),
            ({"findings": [finding(check=None)]}, ["F-1"]),
            ({"findings": [finding(verdict="refuted")]}, ["F-1"]),
        ]
        for final, words in rows:
            with self.subTest(final=final):
                self.write_run(final)
                result = self.check(run)
                if words is None:
                    self.assertNotIn("error", result, result)
                    self.assertEqual(result["allowed_gaps"], final.get("gaps", []))
                    continue
                self.assertEqual(result["error"], "run-incomplete", result)
                self.assertEqual(len(result["gaps"]), len(words), result)
                for word, gap in zip(words, result["gaps"]):
                    self.assertIn(word, gap)

    def test_invalid_rows(self):
        run = self.unit_run()
        head = self.plan["head"]
        meta = run / "plan.json"
        planned = meta.read_text()
        merged = json.dumps({"commit": head, "runs": [], "findings": [], "gaps": []})
        rows = [(name, lambda name=name: (self.work / name).unlink()) for name in REQUIRED]
        rows += [
            ("final.json", lambda: self.put("final.json", "[]")),
            ("final.json", lambda: self.put("final.json", merged)),
            ("final.json", lambda: self.put("final.json", "[" * 100000)),
            ("final.json", lambda: self.put("final.json", b'{"a": "\xff"}')),
            ("final.json", lambda: self.write_run({"commit": "a" * 40})),
            ("final.json", lambda: self.write_run({"commit": "HEAD"})),
            ("final.json", lambda: self.write_run({"gaps": "x"})),
            ("final.json", lambda: self.write_run({"findings": [finding("F 1`")]})),
            ("final.json", lambda: self.write_run({"findings": [finding("F-1\n")]})),
            ("final.json: finding id F-1 twice", lambda: self.write_run({"findings": [finding(), finding()]})),
            ("final.json", lambda: self.write_run({"findings": [finding(title="\ud800")]})),
            ("final.json", lambda: self.write_run(self.units(total=True))),
            ("final.json", lambda: self.write_run(self.units(failed=1, reviewed=10 ** 4299 * 9,
                                                             carried=10 ** 4299 * 9))),
            ("plan/plan.json", lambda: self.write_run(plan={"skipped": {"doc": {"count": True, "files": []}}})),
            ("plan/plan.json", lambda: self.write_run(plan={"files": []})),
            ("report/baseline.json", lambda: self.write_run(baseline={"commit": "b" * 40})),
            ("report/baseline.json", lambda: self.write_run(baseline={"files": {"src/app.py": {"blob": 1}}})),
            ("report/cross-unit.json", lambda: self.put("report/cross-unit.json", "1")),
            ("report/report.md", lambda: self.link("report/report.md", meta)),
            ("plan.json", lambda: meta.write_text(json.dumps({"head": head, "work": "work"}))),
            ("report/findings.json", lambda: self.link_folder(self.work / "report")),
            ("a" * 40, lambda: self.unknown_commit(meta)),
        ]
        for row, (name, breaks) in enumerate(rows):
            with self.subTest(row=row, name=name):
                meta.write_text(planned)
                if (self.work / "report").is_symlink():
                    (self.work / "report").unlink()
                    (self.work / "report.kept").rename(self.work / "report")
                (self.work / "report" / "report.md").unlink(missing_ok=True)
                self.write_run()
                breaks()
                result = self.check(run)
                self.assertEqual(result.get("error"), "invalid-run", result)
                self.assertIn(name, result["tail"])

    def link(self, name: str, target: Path) -> None:
        (self.work / name).unlink()
        (self.work / name).symlink_to(target)

    def link_folder(self, folder: Path) -> None:
        kept = folder.with_name(folder.name + ".kept")
        folder.rename(kept)
        folder.symlink_to(kept)

    def unknown_commit(self, meta: Path) -> None:
        unknown = "a" * 40
        meta.write_text(json.dumps({**json.loads(meta.read_text()), "head": unknown}))
        for name in ("final.json", "plan/plan.json", "report/findings.json", "report/cross-unit.json",
                     "report/baseline.json"):
            doc = json.loads((self.work / name).read_text())
            self.put(name, json.dumps({**doc, "commit": unknown}))

    def test_linked_parent(self):
        run = self.unit_run()
        linked = {}
        for name, folder in (("run", run), ("work", self.work)):
            (self.root / name).symlink_to(folder.parent)
            linked[name] = self.root / name / folder.name
        meta = run / "plan.json"
        meta.write_text(json.dumps({**json.loads(meta.read_text()), "work": str(linked["work"])}))
        result = self.check(linked["run"])
        self.assertNotIn("error", result, result)

    def test_kept_id_rows(self):
        run = self.unit_run()
        head = self.plan["head"]
        kept = [{"findings": [finding("X-9")]}, {"primitives": [{"id": "X-9"}]}, {"refuted": [{"id": "X-9"}]},
                {"findings": [finding(also=["X-9 (chain step)"])]}]
        dropped = [{}, {"open": [{"id": "X-9"}]}, {"findings": [finding(also=["F-2 (X-9)"])]}]
        for name in ("report/findings.json", "report/cross-unit.json"):
            report = {"commit": head, "findings": [{"id": "X-9", "file": "src/app.py"}]}
            rows = [(final, report, None) for final in kept]
            rows += [(final, report, "final.json") for final in dropped]
            rows += [(kept[0], broken, name) for broken in
                     ({}, {**report, "commit": "a" * 40}, {"commit": head}, {**report, "findings": {}},
                      {**report, "findings": ["X-9"]}, {**report, "findings": [{"id": 9, "file": "src/app.py"}]},
                      {**report, "findings": [{"id": "X-9"}]})]
            for final, doc, named in rows:
                with self.subTest(name=name, final=final, doc=doc):
                    self.write_run(final)
                    self.put(name, json.dumps(doc))
                    result = self.check(run)
                    if named is None:
                        self.assertNotIn("error", result, result)
                        continue
                    self.assertEqual(result.get("error"), "invalid-run", result)
                    self.assertIn(named, result["tail"])
        for final in ({"refuted": {}}, {"findings": [finding(also="F-2")]}):
            with self.subTest(final=final):
                self.write_run(final)
                result = self.check(run)
                self.assertEqual(result.get("error"), "invalid-run", result)
                self.assertIn("final.json", result["tail"])

    def test_joined_id_rows(self):
        run = self.unit_run()
        overwritten = {"findings": [finding(also=["F-1 (chain step)"])]}
        record = {"id": "R-1", "file": "src/app.py"}
        rows = [(overwritten, "src/app.py", True), ({"refuted": [record]}, "src/app.py", True),
                ({"primitives": [record]}, "src/app.py", True), (overwritten, "README.md", False),
                ({"refuted": [record]}, "README.md", False), ({"findings": [finding()]}, "src/app.py", False)]
        for final, file, accepted in rows:
            with self.subTest(final=final, file=file):
                self.write_run(final)
                self.put("report/cross-unit.json",
                         json.dumps({"commit": self.plan["head"], "findings": [{"id": "X-9", "file": file}]}))
                result = self.check(run)
                if accepted:
                    self.assertNotIn("error", result, result)
                    continue
                self.assertEqual(result.get("error"), "invalid-run", result)
                self.assertIn("X-9", result["tail"])

    def test_scope_rows(self):
        run = self.unit_run()
        scope = json.loads((self.work / "plan" / "plan.json").read_text())["scope"]
        meta = run / "plan.json"
        meta.write_text(json.dumps({**json.loads(meta.read_text()), "exclude": [*self.plan["exclude"], "src"]}))
        for found, ok in ((["src/app.py"], False), ([*scope, "!src"], False), (scope[::-1], True)):
            with self.subTest(found=found):
                self.write_run(plan={"scope": found})
                result = self.check(run)
                if ok:
                    self.assertNotIn("error", result, result)
                    continue
                self.assertEqual(result, {"error": "bad-scope", "expected": sorted(scope), "found": sorted(found)})

    def test_unreviewed_rows(self):
        self.commit({".claude/notes.md": "do\n"})
        run = self.unit_run()
        base = json.loads((self.work / "report" / "baseline.json").read_text())["files"]

        def without(path: str) -> dict:
            return {"files": {p: v for p, v in base.items() if p != path}}

        def skipped(reason: str, count: int) -> dict:
            return {"skipped": {reason: {"count": count, "files": ["other.md"]}}}

        in_units = {"files": {".claude/notes.md": {}}, **skipped("not code", 2)}
        rows = [
            (None, without("src/app.py"), ["src/app.py"]),
            (None, {"files": {**base, "src/app.py": {"blob": "a" * 40}}}, ["src/app.py"]),
            ({"skipped": {"generated": {"count": 1, "files": ["src/app.py"]}}}, without("src/app.py"), ["src/app.py"]),
            (None, without("README.md"), []),
            (skipped("not code", 2), without(".claude/notes.md"), []),
            (skipped("not code", 1), without(".claude/notes.md"), [".claude/notes.md"]),
            (skipped("generated", 2), without(".claude/notes.md"), [".claude/notes.md"]),
            (in_units, without(".claude/notes.md"), [".claude/notes.md"]),
        ]
        for plan, baseline, paths in rows:
            with self.subTest(plan=plan, paths=paths):
                self.write_run(plan=plan, baseline=baseline)
                result = self.check(run)
                if paths:
                    self.assertEqual(result, {"error": "unreviewed", "paths": paths})
                    continue
                self.assertNotIn("error", result, result)
        self.write_run(plan=skipped("not code", 2), baseline=without(".claude/notes.md"))
        self.assertEqual(self.check(run)["not_reviewed"], [".claude/notes.md"])

    def test_edited_kit_copy_is_unreviewed(self):
        self.commit({KIT_FILE: "edited\n"})
        run = self.unit_run()
        base = json.loads((self.work / "report" / "baseline.json").read_text())["files"]
        self.write_run(baseline={"files": {p: v for p, v in base.items() if p != KIT_FILE}})
        self.assertEqual(self.check(run), {"error": "unreviewed", "paths": [KIT_FILE]})

    def test_order_and_severity(self):
        run = self.unit_run({"commit": "x"})
        self.assertEqual(self.check(run, "a" * 40), {"error": "bad-base"})
        rows = [("medium", "low", True), ("low", "medium", False), ("none", None, False),
                ("informational", "none", True), ("low", "none", True)]
        for severity, checked, low in rows:
            with self.subTest(severity=severity, checked=checked):
                check = {"verdict": "confirmed", "severity": checked}
                self.write_run({"findings": [finding(severity=severity, check=check)]})
                self.assertEqual(self.check(run)["findings"][0]["low"], low)


if __name__ == "__main__":
    unittest.main()
