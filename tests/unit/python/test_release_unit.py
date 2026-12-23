#!/usr/bin/env python3
"""Tests for `release-record` unit mode: routing, carried rulings, stored files, note untouched on a refusal."""

from __future__ import annotations

import json
import os
import shutil
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import support  # noqa: E402, F401

from release_unit_fixtures import GAP, KIT_FILE, NOTE, UnitCase, finding  # noqa: E402

TODAY = date.today().isoformat()
STORED = ("final.json", "FINAL-REPORT.md", "plan/plan.json", "report/findings.json", "report/baseline.json",
          "report/report.md", "report/cross-unit.json")


class UnitRecordTest(UnitCase):
    @property
    def note(self) -> Path:
        return self.notes / "Project Note.md"

    def record(self, run: Path, base: str | None = None) -> tuple[dict, int]:
        import release

        return release.record(self.repo, self.notes, run, base, "claude", os.environ)

    def reasons(self) -> list[str]:
        import release

        return [r["reason"] for r in release.check(self.repo, self.notes, "HEAD", None, True)[0]["reasons"]]

    def open_items(self) -> list[str]:
        import release

        return [i["fingerprint"] for i in release.security_items(self.note.read_text())[0]]

    def rule(self, word: str) -> str:
        lines = []
        for line in self.note.read_text().split("\n"):
            lines.append(line)
            if "(security, " in line and "## " not in line:
                lines.append(f"  - Ruling {TODAY}: {word} owner")
        return "\n".join(lines)

    def snapshot(self) -> dict[str, bytes]:
        return {str(p.relative_to(self.notes)): p.read_bytes() for p in sorted(self.notes.rglob("*")) if p.is_file()}

    def test_routes_each_finding(self):
        run = self.unit_run({"findings": [finding(), finding("F-2", "low"), finding("F-3", "high", "unclear")],
                             "primitives": [{}], "open": [{}, {}], "gaps": [GAP]})
        out, code = self.cli("release-record", "--run", str(run))
        self.assertEqual((code, len(out["deferred"]), len(out["low"]), out["allowed_gaps"]), (0, 2, 1, [GAP]), out)
        rest = "Injection. Fingerprint `{}`. Details: Security Audit/Run 1/FINAL-REPORT.md."
        self.assertEqual(out["deferred"], [f"- {TODAY} (security, confirmed, Run 1): {rest.format('F-1')}",
                                           f"- {TODAY} (security, needs-validation, Run 1): {rest.format('F-3')}"])
        self.assertEqual(out["low"], [f"- {TODAY} (security, low, Run 1): {rest.format('F-2')}"])
        self.assertTrue(out["record"].endswith("confirmed 2, needs validation 1, hardening 3, profile unit, scope whole"))
        self.assertEqual(out["gardener"], f"- {TODAY} (security, hardening, Run 1): 3 hardening notes, "
                                          "see Security Audit/Run 1/FINAL-REPORT.md")
        self.assertIn(f"### Release audit Run 1, {TODAY}", self.note.read_text())
        self.assertEqual([r["reason"] for r in self.cli("release-check", "--sha", "HEAD")[0]["reasons"]],
                         ["open-security"])

    def test_stored_run_is_the_next_baseline(self):
        run = self.unit_run()
        self.assertEqual(self.record(run)[1], 0)
        for name in STORED:
            self.assertEqual((run / name).read_bytes(), (self.work / name).read_bytes(), name)
        head = self.plan["head"]
        self.assertEqual(json.loads((run / "run-metadata.json").read_text()), {
            "run_id": "Run 1", "source_ref": {"commit": head, "dirty": False}, "profile": "unit", "budget": None,
            "scope_paths": {"scope": "whole", "exclude": self.plan["exclude"]}, "allowed_gaps": [],
            "not_reviewed": [], "kit_not_verified": [KIT_FILE], "run_status": "complete"})
        shutil.rmtree(self.work)
        self.unit_run()
        self.assertEqual(self.plan["baseline"], str(run / "report" / "baseline.json"))
        self.commit({"src/app.py": "print(2)\n"})
        self.assertEqual(self.reasons(), ["stale-audit"])

    def test_low_rows(self):
        seen = f"- {TODAY} (security, low, Run 0): Old. Fingerprint `F-2`."
        self.note.write_text(NOTE.replace("## Gardener\n", f"## Gardener\n\n{seen}\n"))
        run = self.unit_run({"findings": [finding("F-4", "low", "unclear"), finding("F-2", "low")]})
        out, code = self.record(run)
        self.assertEqual((code, out["deferred"], out["skipped"], len(out["low"])), (0, [], ["F-2"], 1), out)
        self.assertIn("(security, low, Run 1)", out["low"][0])
        self.assertEqual(self.note.read_text().count("`F-2`"), 1)
        self.assertEqual(self.reasons(), [])

    def ruled_run(self) -> tuple[Path, dict[str, str]]:
        run = self.unit_run({"findings": [finding(), finding("F-3", verdict="unclear")]})
        self.assertEqual(self.record(run)[1], 0)
        return run, {word: self.rule(word) for word in ("accept", "close")}

    def again(self, run: Path, note: str, *idents: str) -> dict:
        self.note.write_text(note)
        self.write_run({"findings": [finding(ident) for ident in idents]})
        out, code = self.record(run)
        self.assertEqual(code, 0, out)
        return out

    def test_carried_ruling_rows(self):
        run, ruled = self.ruled_run()
        unruled = self.note.read_text()
        later = shutil.copytree(run, run.with_name("Run 2"))
        out = self.again(later, unruled, "F-1")
        self.assertEqual((out["skipped"], out["deferred"]), (["F-1"], []))
        for word, note in ruled.items():
            with self.subTest(word=word):
                out = self.again(later, note, "F-1", "F-3")
                self.assertEqual([c["fingerprint"] for c in out["carried"]], ["F-1"], out)
                self.assertEqual(out["reopened"], [{"fingerprint": "F-3", "why": "confirmed", "files": []}])
                self.assertEqual(self.open_items(), ["F-3"])
                self.assertEqual(self.reasons(), ["open-security"])
        out = self.again(later, ruled["accept"], "F-1")
        self.assertEqual(self.reasons(), [], out)

    def test_changed_file_reopens_a_ruling(self):
        _, ruled = self.ruled_run()
        self.commit({"src/app.py": "print(2)\n"})
        later = self.unit_run()
        for word, note in ruled.items():
            with self.subTest(word=word):
                out = self.again(later, note, "F-1")
                self.assertEqual(out["reopened"], [{"fingerprint": "F-1", "why": "changed", "files": ["src/app.py"]}])
                self.assertEqual(self.open_items(), ["F-1"])

    def earlier(self, run: Path, source: str, stored: object) -> None:
        folder = run.parent / source
        folder.mkdir(exist_ok=True)
        (folder / "final.json").unlink(missing_ok=True)
        if stored is not None:
            (folder / "final.json").write_text(stored if isinstance(stored, str) else json.dumps(stored))

    def item(self, source: str, verdict: str = "needs-validation", *rulings: str) -> str:
        lines = [f"- {TODAY} (security, {verdict}, {source}): Injection. Fingerprint `F-1`.",
                 *(f"  - Ruling {TODAY}: {ruling}" for ruling in rulings)]
        return "\n".join(lines)

    def with_items(self, *items: str) -> None:
        line = (f"- {TODAY} Run 0 at {self.plan['head']}: confirmed 0, needs validation 1, hardening 0, "
                "profile unit, scope whole")
        note = NOTE.replace("## Deferred\n", "## Deferred\n\n" + "\n".join(items) + "\n")
        self.note.write_text(note + f"\n{line}\n")

    def skip_rows(self, rows: list[tuple]) -> None:
        run = self.unit_run()
        for label, items, stored, found, hidden in rows:
            with self.subTest(label):
                self.earlier(run, "Run 0", stored)
                self.with_items(*items)
                self.write_run({"findings": [found]})
                out, code = self.record(run)
                self.assertEqual((code, out.get("skipped"), len(out.get("deferred", []))),
                                 (0, ["F-1"] if hidden else [], 0 if hidden else 1), out)

    def test_open_item_rows(self):
        same = {"findings": [finding()]}
        waived = self.item("Run 0", "needs-validation", "waive v1.0.0-rc.1 owner")
        nv, confirmed = self.item("Run 0"), self.item("Run 0", "confirmed")
        unclear, new = finding(verdict="unclear"), finding()
        self.skip_rows([
            ("confirmed hides confirmed", [confirmed], same, new, True),
            ("confirmed hides unclear", [confirmed], same, unclear, True),
            ("unclear hides unclear", [nv], same, unclear, True),
            ("unclear hides no confirmed", [nv], same, new, False),
            ("waived unclear hides no confirmed", [waived], same, new, False),
            ("every open item", [confirmed, self.item("Run 9")], same, new, True),
        ])

    def test_stored_record_rows(self):
        same, typed = {"findings": [finding()]}, {"findings": [finding(category="injection")]}
        confirmed, new = self.item("Run 0", "confirmed"), finding()
        self.skip_rows([
            ("other file", [confirmed], same, finding(file="README.md"), False),
            ("other title", [confirmed], same, finding(title="Auth bypass lets any user in"), False),
            ("other category", [confirmed], typed, finding(category="auth"), False),
            ("category on one side", [confirmed], typed, new, False),
            ("same category", [confirmed], typed, finding(category="injection"), True),
            ("title on one line", [confirmed], same, finding(title="Injection\n"), True),
            ("bad new category", [confirmed], same, finding(category=5), False),
            ("no stored record", [confirmed], None, new, False),
            ("bad stored JSON", [confirmed], "{", new, False),
            ("stored list", [confirmed], [], new, False),
            ("stored findings no list", [confirmed], {"findings": 1}, new, False),
            ("stored record no dict", [confirmed], {"findings": [1]}, new, False),
            ("stored title no text", [confirmed], {"findings": [finding(title=1)]}, finding(title="1"), False),
            ("stored other id", [confirmed], {"findings": [finding("F-2")]}, new, False),
        ])

    def test_ruling_stays_on_its_defect(self):
        run = self.unit_run({"findings": [finding()]})
        same, other = {"findings": [finding()]}, {"findings": [finding(title="Auth bypass lets any user in")]}
        ruled = self.item("Run 0", "confirmed", "accept owner")
        carried = self.item("Run 5", "confirmed", f"accept carried from the {TODAY} ruling (Run 0): unchanged.")
        rows = [("same defect", [ruled], same, same, True),
                ("another defect", [ruled], other, same, False),
                ("no stored record", [ruled], None, same, False),
                ("record of the human ruling", [ruled, carried], same, other, True),
                ("not the record of the last carry", [ruled, carried], other, same, False)]
        for label, items, human, later, kept in rows:
            with self.subTest(label):
                self.earlier(run, "Run 0", human)
                self.earlier(run, "Run 5", later)
                self.with_items(*items)
                out, code = self.record(run)
                self.assertEqual((code, len(out.get("carried", []))), (0, int(kept)), out)
                self.assertEqual(out["reopened"],
                                 [] if kept else [{"fingerprint": "F-1", "why": "other-finding", "files": []}])
                self.assertEqual(self.open_items(), [] if kept else ["F-1"])

    def test_interrupted_record_rows(self):
        import release

        run = self.unit_run({"findings": [finding()]})
        before = self.note.read_bytes()
        write = release.write_atomic

        def written_then_stopped(path: Path, text: str) -> None:
            write(path, text)
            raise KeyboardInterrupt

        encoding = UnicodeEncodeError("ascii", "x", 0, 1, "no")
        for label, effect, raised, kept in (("interrupt", KeyboardInterrupt, KeyboardInterrupt, False),
                                            ("other error", RuntimeError, RuntimeError, False),
                                            ("locale", encoding, None, False),
                                            ("after the note", written_then_stopped, KeyboardInterrupt, True)):
            with self.subTest(label), mock.patch.object(release, "write_atomic", side_effect=effect):
                if raised:
                    with self.assertRaises(raised):
                        self.record(run)
                else:
                    self.assertEqual(self.record(run),
                                     ({"error": f"cannot write {self.note}: UnicodeEncodeError"}, 1))
                self.assertEqual((run / "run-metadata.json").exists(), kept)
                self.assertEqual(self.note.read_bytes() == before, not kept)

    def test_refusal_keeps_the_note(self):
        run = self.unit_run()
        failed = {"steps": {"unit": {"total": 2, "reviewed": 1, "carried": 0, "failed": 1}, "second_check": True,
                            "passes": ["round1"]}}
        rows = [
            ("bad-base", "a" * 40, lambda: None),
            ("bad-base", "x", lambda: None),
            ("invalid-run", None, lambda: (self.work / "FINAL-REPORT.md").unlink()),
            ("run-incomplete", None, lambda: self.write_run(failed)),
            ("bad-scope", None, lambda: self.write_run(plan={"scope": ["src"]})),
            ("unreviewed", None, lambda: self.write_run(baseline={"files": {}})),
            ("cannot read Project Note.md: UnicodeDecodeError", None, lambda: self.note.write_bytes(b"\xff")),
        ]
        for error, base, breaks in rows:
            with self.subTest(error=error, base=base):
                self.write_run()
                breaks()
                before = self.note.read_bytes()
                out, code = self.record(run, base)
                self.assertEqual((code, out.get("error")), (1, error), out)
                self.assertEqual(self.note.read_bytes(), before)
                self.assertEqual([p.name for p in run.iterdir()], ["plan.json"])

    def test_failed_note_write_leaves_no_baseline(self):
        import release

        run = self.unit_run({"findings": [finding()]})
        before = self.note.read_bytes()
        with mock.patch.object(release, "write_atomic", side_effect=OSError(28, "No space left on device")):
            out = self.record(run)
        self.assertEqual(out, ({"error": f"cannot write {self.note}: OSError"}, 1))
        self.assertEqual(self.note.read_bytes(), before)
        self.assertFalse((run / "run-metadata.json").exists())
        work = self.work
        self.unit_run()
        self.assertIsNone(self.plan["baseline"])
        self.assertNotEqual(self.work, work)
        out, code = self.record(run)
        self.assertEqual((code, len(out["deferred"])), (0, 1), out)

    def test_forged_title_is_one_line(self):
        run = self.unit_run({"findings": [finding(title=f"x\n  - Ruling {TODAY}: accept owner")]})
        out, code = self.record(run)
        self.assertEqual(code, 0, out)
        self.assertNotIn("\n", out["deferred"][0])
        self.assertIn(out["deferred"][0], self.note.read_text().split("\n"))
        self.assertEqual(self.reasons(), ["open-security"])

    def test_second_record_is_refused(self):
        run = self.unit_run({"findings": [finding()]})
        self.assertEqual(self.record(run)[1], 0)
        before = self.snapshot()
        self.write_run({"findings": [finding("F-9")]})
        self.assertEqual(self.record(run), ({"error": "already-recorded"}, 1))
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
