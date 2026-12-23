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
                                                 "category": None, "verdict": "needs-validation", "low": False})
        self.assertEqual(result["findings"][0]["verdict"], "confirmed")
        self.assertEqual(set(result["files"]), {*REQUIRED, "report/cross-unit.json"})
        self.assertEqual(result["files"]["report/report.md"], b"# Report\n")
        self.reports([], "report/chains/cross-unit.json")
        self.assertIn("report/chains/cross-unit.json", self.check(run)["files"])
        (self.work / "report" / "cross-unit.json").unlink()
        (self.work / "report" / "chains" / "cross-unit.json").unlink()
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
        for name in ("report/findings.json", "report/cross-unit.json", "report/chains/cross-unit.json"):
            report ={"commit": head, "findings": [{"id": "X-9", "file": "src/app.py"}]}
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

    def reports(self, records: list[dict], name: str = "report/cross-unit.json") -> None:
        self.put(name, json.dumps({"commit": self.plan["head"], "findings": records}))

    def test_joined_id_rows(self):
        run = self.unit_run()

        def record(ident: str, line: int = 10, verdict: str | None = "unclear", title: str = "SQL injection in query",
                   category: str = "injection", file: str = "src/app.py") -> dict:
            return {"id": ident, "file": file, "line": line, "title": title, "category": category,
                    "check": verdict and {"verdict": verdict}}

        def lost(**changes) -> dict:
            return record("X-9", **changes)

        def kept(**changes) -> dict:
            return record("C-1", **changes)

        also = {"findings": [finding("C-1", also=["C-1 (chain step)"])]}
        prim = {"primitives": [{"id": "C-1"}]}
        refuted = {"refuted": [{"id": "C-1"}]}
        yes, no = "confirmed", "refuted"
        other = "Open redirect of the login page"
        rows = [
            (also, [lost(), kept(line=13)], True),
            (also, [lost(line=60, verdict=yes), kept()], False),
            (refuted, [lost(line=60, verdict=yes), kept(verdict=no)], False),
            (also, [lost(verdict=yes), kept(line=12, verdict=yes, title=other)], False),
            (also, [lost(verdict=yes), kept(line=90, verdict=yes, category="x")], True),
            (also, [lost(verdict=yes), kept()], False),
            (refuted, [lost(), kept(verdict=no)], False),
            (refuted, [lost(verdict="not-security"), kept(verdict=no)], True),
            (prim, [lost(), kept(verdict="primitive")], True),
            (prim, [lost(verdict=yes), kept(verdict="primitive")], False),
            (also, [lost(), kept(file="README.md")], False),
            (also, [lost(), kept(category="x", title="Injection of SQL in the user query")], True),
            (also, [lost(), kept(category="x", title=other)], False),
            (also, [lost(), kept(line=25, title="SQL injection in the query builder")], True),
            (also, [lost(), kept(line=26, title="SQL injection in the query builder")], False),
            (also, [lost(), kept(line=20, category="x", title="SQL injection in the query builder")], False),
            (also, [{"id": "X-9", "file": "src/app.py"}, {"id": "C-1", "file": "src/app.py"}], True),
            (also, [lost(line=10), record("B-1", line=13, title="Path traversal"),
                    kept(line=16, title=other)], True),
            ({"findings": [finding("C-1")]}, [lost(), kept()], False),
            (also, [lost()], False),
        ]
        for final, records, accepted in rows:
            with self.subTest(final=final, records=records):
                self.write_run(final)
                self.reports([item for item in records if item["id"] != "X-9"], "report/findings.json")
                self.reports([item for item in records if item["id"] == "X-9"])
                result = self.check(run)
                if accepted:
                    self.assertNotIn("error", result, result)
                    continue
                self.assertEqual(result.get("error"), "invalid-run", result)
                self.assertIn("X-9", result["tail"])

    def test_report_field_rows(self):
        run = self.unit_run()
        good = {"id": "F-1", "file": "src/app.py"}
        for bad in ({"line": "10"}, {"line": True}, {"category": 1}, {"title": []}, {"check": "confirmed"},
                    {"check": {"verdict": 1}}):
            with self.subTest(bad=bad):
                self.write_run({"findings": [finding()]})
                self.reports([{**good, **bad}])
                result = self.check(run)
                self.assertEqual(result.get("error"), "invalid-run", result)
                self.assertIn("report/cross-unit.json", result["tail"])

    def test_rejected_rows(self):
        run = self.unit_run()
        head = self.plan["head"]
        for name in ("report/findings.json", "report/cross-unit.json", "report/chains/cross-unit.json"):
            rows = [({}, None), ({"summary": {}}, None), ({"summary": {"rejected": 0}}, None),
                    ({"summary": {"rejected": 2}}, "run-incomplete"), ({"summary": []}, "invalid-run"),
                    ({"summary": {"rejected": "1"}}, "invalid-run"), ({"summary": {"rejected": True}}, "invalid-run")]
            for extra, error in rows:
                with self.subTest(name=name, extra=extra):
                    self.write_run()
                    self.put(name, json.dumps({"commit": head, "findings": [], **extra}))
                    result = self.check(run)
                    self.assertEqual(result.get("error"), error, result)
                    if error == "run-incomplete":
                        self.assertEqual(result["gaps"], [f"Findings rejected by the output contract in {name}: 2."])
                    if error:
                        self.assertIn(name, result.get("tail") or result["gaps"][0])
            (self.work / name).unlink()

    def test_subfolder_of_the_repo(self):
        run = self.unit_run()
        self.repo = self.repo / "src"
        result = self.check(run)
        self.assertNotIn("error", result, result)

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
        self.commit({"guide/notes.md": "do\n"})
        run = self.unit_run()
        base = json.loads((self.work / "report" / "baseline.json").read_text())["files"]

        def without(path: str) -> dict:
            return {"files": {p: v for p, v in base.items() if p != path}}

        def skipped(reason: str, count: int) -> dict:
            return {"skipped": {reason: {"count": count, "files": ["other.md"]}}}

        in_units = {"files": {"guide/notes.md": {}}, **skipped("not code", 2)}
        rows = [
            (None, without("src/app.py"), ["src/app.py"]),
            (None, {"files": {**base, "src/app.py": {"blob": "a" * 40}}}, ["src/app.py"]),
            ({"skipped": {"generated": {"count": 1, "files": ["src/app.py"]}}}, without("src/app.py"), ["src/app.py"]),
            (None, without("README.md"), []),
            (skipped("not code", 2), without("guide/notes.md"), []),
            (skipped("not code", 1), without("guide/notes.md"), ["guide/notes.md"]),
            (skipped("generated", 2), without("guide/notes.md"), ["guide/notes.md"]),
            (in_units, without("guide/notes.md"), ["guide/notes.md"]),
        ]
        for plan, baseline, paths in rows:
            with self.subTest(plan=plan, paths=paths):
                self.write_run(plan=plan, baseline=baseline)
                result = self.check(run)
                if paths:
                    self.assertEqual(result, {"error": "unreviewed", "paths": paths})
                    continue
                self.assertNotIn("error", result, result)
        self.write_run(plan=skipped("not code", 2), baseline=without("guide/notes.md"))
        self.assertEqual(self.check(run)["not_reviewed"], ["guide/notes.md"])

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
