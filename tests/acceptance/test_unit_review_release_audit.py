#!/usr/bin/env python3
"""Held-out oracle tests for `release-plan --mode unit` and the three acceptance flows (spec: Unit Review Release
Audit). Fixtures and their choices: `unit_review_release_audit_support.py`. `O<n>` is an oracle line, `F<n>` a flow.

- F1 proves O2, O8 and O30b, F2 proves O5 (baseline found), O16 and O18, F3 proves O12, O15 and O21.
- O1 and O19 share one six-phase run: `release-plan` with no `--mode`, then its record.
- "every other key as before" (O1) is the key list of `reference/cli/release-plan.md` before this feature.
"""

from __future__ import annotations

import hashlib
import json
import shlex
import shutil
import stat
import subprocess
import unittest
from pathlib import Path

from release_security_audit_support import (FINDINGS, note_text, put, reasons_named, record_line,
                                            REPORT, todays)
from unit_review_release_audit_support import (APP, F1, F2, F3, F4, finding, flags, KIT_EXCLUDE,
                                               KIT_SCRIPT, KIT_SKILL, owner_fact, primitive, UnitCase, variant_gap)

PHASE_KEYS = {"run", "output", "head", "first", "profile", "budget", "scope", "base", "exclude", "prior_runs", "sandbox",
              "skill"}
COPIED = ("final.json", "FINAL-REPORT.md", "plan/plan.json", "report/findings.json", "report/baseline.json",
          "report/report.md", "report/cross-unit.json")
OTHER = "def shade(name):\n    return name.lower()\n"


class UnitPlanTests(UnitCase):

    def test_o01_o19_no_mode_is_the_six_phase_audit_as_before(self) -> None:
        r = self.repo()
        for name in ("validate-findings.cjs", "validate-coverage-ledger.cjs"):
            put(r.skill / name, "process.exit(0)\n")
        code, plan = r.devloop("release-plan")
        self.assertEqual(code, 0, plan)
        plan.pop("_stderr")
        self.assertEqual(plan.get("mode"), "phases", plan)
        self.assertEqual(set(plan), PHASE_KEYS | {"mode"})
        self.assertEqual((plan["run"], plan["first"], plan["profile"], plan["budget"], plan["scope"], plan["base"],
                          plan["exclude"], plan["prior_runs"]), ("Run 1", True, "quick", 100, "whole", None, [], []))
        run = Path(plan["output"])
        self.assertEqual(json.loads((run / "plan.json").read_text()), plan)
        put(run / "run-metadata.json", json.dumps({"source_ref": {"commit": plan["head"]}, "profile": "quick",
                                                   "scope_paths": [], "run_status": "complete"}))
        put(run / "findings.json", json.dumps(FINDINGS))
        put(run / "coverage-ledger.json", "{}\n")
        put(run / "REPORT.md", REPORT)
        code, payload = r.devloop("release-record", "--run", str(run))
        self.assertEqual(code, 0, payload)
        self.assertIn(r.rows("## Release audits")[-1],
                      [record_line(1, plan["head"], date=d, confirmed=1, needs=2, hardening=3) for d in todays()])
        self.assertEqual(len(payload.get("deferred") or []), 3, payload)

    def test_o03_edited_kit_copy_and_project_skill_stay_in_scope(self) -> None:
        r = self.repo()
        r.commit({KIT_SCRIPT: "STAGE = 'edited'\n", ".agents/skills/mine/SKILL.md": "# mine\n"}, "Edit a kit copy")
        self.assertEqual(self.plan(r).plan["exclude"], [KIT_SKILL, ".claude", ".dev-loop/hooks", "tests"])

    def test_o04_planner_names_each_top_level_entry_and_each_large_file(self) -> None:
        r = self.repo({"src/big.json": json.dumps({"rows": ["x" * 98] * 400})[:39998] + "\n\n"})
        self.assertEqual((r.repo / "src" / "big.json").stat().st_size, 40000)
        plan = self.plan(r).plan
        words = shlex.split(plan["planner"])
        self.assertEqual(words[:2], ["node", str(r.skill / "unit-review" / "plan-units.cjs")])
        self.assertEqual((flags(plan["planner"], "--repo"), flags(plan["planner"], "--out")),
                         ([str(r.repo)], [str(Path(plan["work"]) / "plan")]))
        self.assertIn("--skip-symlinks", words)
        self.assertEqual(sorted(flags(plan["planner"], "--scope")),
                         [".dev-loop", "README.md", "dev-loop.json", "src", "src/big.json"])
        self.assertEqual(flags(plan["planner"], "--exclude"), plan["exclude"])
        self.assertNotIn("--baseline", words)
        self.assertNotIn("--stale-only", words)

    def test_o05_baseline_is_the_newest_complete_unit_run(self) -> None:
        r = self.repo()
        first = r.old_run(1, "unit")
        r.old_run(2, "standard")
        plan = self.plan(r).plan
        baseline = str(first / "report" / "baseline.json")
        self.assertEqual((plan["run"], plan["baseline"]), ("Run 3", baseline), plan)
        self.assertEqual(flags(plan["planner"], "--baseline"), [baseline])
        self.assertIn("--stale-only", shlex.split(plan["planner"]))
        r.old_run(1, "unit", status="incomplete")
        plan = self.plan(r).plan
        self.assertIsNone(plan["baseline"], plan)
        self.assertNotIn("--stale-only", shlex.split(plan["planner"]))

    def test_o06_old_skill_and_options_of_the_other_mode(self) -> None:
        r = self.repo()
        for option in (("--profile", "deep"), ("--budget", "5")):
            with self.subTest(option=option):
                code, payload = r.devloop("release-plan", "--mode", "unit", *option)
                self.assertEqual(code, 2, payload)
                self.assertNotIn("invalid choice", payload["_stderr"])
                self.assertNotIn("unrecognized arguments", payload["_stderr"])
        (r.skill / "unit-review" / "plan-units.cjs").unlink()
        code, payload = r.devloop("release-plan", "--mode", "unit")
        self.assertEqual((code, payload.get("error")), (1, "old-skill"), payload)
        self.assertFalse((r.audits / "Run 1").exists(), "a run folder was created")
        self.assertEqual([p for p in r.cache.rglob("Run *")], [], "a work folder was created")

    def test_o07_folder_name_with_shell_text_is_one_word(self) -> None:
        name = "a b;touch x"
        planner = self.plan(self.repo({f"{name}/mod.py": "A = 1\n"})).plan["planner"]
        empty = self.root / "empty"
        empty.mkdir()
        shell = subprocess.run(["/bin/sh", "-c", f"printf '%s\\n' {planner}"], cwd=empty, capture_output=True, text=True)
        self.assertEqual(shell.returncode, 0, shell.stderr)
        words = shell.stdout.splitlines()
        self.assertIn(name, words)
        self.assertEqual(words[words.index(name) - 1], "--scope")
        self.assertEqual(list(empty.iterdir()), [], "the planner line ran a command of the folder name")

    def test_o28_threat_model_of_the_notes_is_copied(self) -> None:
        r = self.repo()
        source = r.audits / "THREAT-MODEL.md"
        put(source, "# Threat model\n\n- I1: only the owner writes.\r\n")
        plan = self.plan(r).plan
        copy = Path(plan["work"]) / "context" / "THREAT-MODEL.md"
        self.assertEqual(plan["threat_model"], str(copy))
        self.assertEqual(copy.read_bytes(), source.read_bytes())
        self.assertEqual([p.name for p in copy.parent.iterdir()], ["THREAT-MODEL.md"])
        self.assertEqual(flags(plan["planner"], "--threat-model"), [str(copy)])
        source.unlink()
        plan = self.plan(r).plan
        self.assertIsNone(plan["threat_model"], plan)
        self.assertNotIn("--threat-model", shlex.split(plan["planner"]))


class UnitFlowTests(UnitCase):

    def test_f1_first_unit_audit(self) -> None:
        """F1 (O2, O8, O30b): plan, a whole upstream run, record, check; the next plan needs no work folder."""
        r = self.repo()
        run = self.plan(r)
        plan = run.plan
        self.assertEqual((plan["profile"], plan["base"], plan["budget"], plan["scope"], plan["baseline"]),
                         ("unit", None, None, "whole", None), plan)
        self.assertEqual(plan["exclude"], KIT_EXCLUDE)
        key = hashlib.sha256(str(r.repo).encode()).hexdigest()[:12]
        self.assertEqual(run.work, r.cache / "dev-loop" / "audit" / key / "Run 1")
        self.assertEqual(stat.S_IMODE(run.work.stat().st_mode), 0o700)

        run.audit((finding(F1), finding(F2, "low"), finding(F3, "high", "unclear"), primitive(F4)),
                  facts=(owner_fact(1), owner_fact(2)))
        sources = {name: (run.work / name).read_bytes() for name in COPIED}
        payload = self.recorded(run)
        self.assertEqual(payload.get("allowed_gaps"), [variant_gap(F1)], payload)
        deferred = r.rows("## Deferred")
        self.assertEqual(len(deferred), 2, deferred)
        for fid, verdict in ((F1, "confirmed"), (F3, "needs-validation")):
            self.assertEqual(len([x for x in deferred if f"(security, {verdict}, Run 1): " in x and fid in x]), 1, deferred)
        gardener = r.rows("## Gardener")
        self.assertEqual(len(gardener), 2, gardener)
        self.assertEqual(len([x for x in gardener if "(security, low, Run 1): " in x and F2 in x]), 1, gardener)
        hardening = [x for x in gardener if "(security, hardening, Run 1): 3 " in x]
        self.assertEqual(len(hardening), 1, gardener)
        self.assertIn("FINAL-REPORT.md", hardening[0])
        record = r.rows("## Release audits")[-1]
        self.assertIn(f" Run 1 at {plan['head']}: ", record)
        self.assertTrue(record.endswith("hardening 3, profile unit, scope whole"), record)
        self.assertEqual(len(self.open_items(r)), 2)

        self.assertEqual({name: (run.path / name).read_bytes() for name in COPIED}, sources)
        meta = json.loads((run.path / "run-metadata.json").read_text())
        self.assertEqual((meta["source_ref"]["commit"], meta["profile"], meta["run_status"]),
                         (plan["head"], "unit", "complete"))
        shutil.rmtree(run.work)
        self.assertEqual(self.plan(r).plan["baseline"], str(run.path / "report" / "baseline.json"))

    def test_f2_next_audit_carries_the_old_rulings(self) -> None:
        """F2 (O5, O16, O18): an `accept` and a `close` on unchanged files carry; the changed file reopens."""
        r = self.repo({"src/shade.py": OTHER, "src/tone.py": OTHER})
        found = (finding(F1, file="src/shade.py"), finding(F2, file="src/tone.py"), finding(F3))
        run = self.plan(r)
        run.audit(found)
        self.recorded(run)
        rulings = {F1: "accept single owner.", F2: "close not a defect here.", F3: "accept single owner."}
        lines = []
        for line in r.note_path().read_text().splitlines():
            lines.append(line)
            lines += [f"  - Ruling {line[2:12]}: {text}" for fid, text in rulings.items()
                      if line.startswith("- ") and "(security, confirmed, Run 1)" in line and fid in line]
        r.write_note("\n".join(lines) + "\n")
        self.assertEqual(self.open_items(r), [])

        r.commit({"src/app.py": APP + "\n\ndef tint(theme):\n    return theme\n"}, "Change the app")
        _, check = r.devloop("release-check", "--sha", "HEAD")
        stale = reasons_named(check, "stale-audit")
        self.assertEqual([x.get("paths") for x in stale], [["src/app.py"]], check)

        run = self.plan(r)
        self.assertEqual(run.plan["baseline"], str(r.audits / "Run 1" / "report" / "baseline.json"))
        run.audit(found)
        counts = json.loads((run.work / "final.json").read_text())["steps"]["unit"]
        self.assertEqual(counts["reviewed"], 1, counts)
        payload = self.recorded(run)
        self.assertEqual(sorted((c["fingerprint"], c["from"]) for c in payload["carried"]),
                         [(F1, "Run 1"), (F2, "Run 1")], payload)
        self.assertEqual([x["fingerprint"] for x in payload["reopened"]], [F3], payload)
        lines = r.note_path().read_text().splitlines()
        for fid, word in ((F1, "accept"), (F2, "close")):
            at = [i for i, x in enumerate(lines) if "(security, confirmed, Run 2)" in x and fid in x]
            self.assertEqual(len(at), 1, lines)
            self.assertRegex(lines[at[0] + 1], rf"^  - Ruling \d{{4}}-\d\d-\d\d: {word} ")
        items = self.open_items(r)
        self.assertEqual(len(items), 1, items)
        self.assertIn(F3, items[0])

    def test_f3_refused_audit(self) -> None:
        """F3 (O12, O15, O21): a run that missed a code file is not recorded, and the release stays blocked."""
        r = self.repo()
        run = self.plan(r)
        with self.subTest(case="absent from the baseline"):
            run.audit(omit=("src/app.py",))
            self.assertEqual(self.refused(run, "unreviewed").get("paths"), ["src/app.py"])
        with self.subTest(case="another blob id"):
            run.audit()
            run.edit("report/baseline.json", lambda d: d["files"]["src/app.py"].update(blob="0" * 40))
            self.assertEqual(self.refused(run, "unreviewed").get("paths"), ["src/app.py"])
        with self.subTest(case="planned with the scope of one file"):
            run.audit(scope=["src/app.py"])
            self.refused(run, "bad-scope")
        self.assertEqual(r.note_path().read_text(), note_text([], [], []))
        code, check = r.devloop("release-check", "--sha", "HEAD")
        self.assertEqual(code, 1, check)
        self.assertEqual([x.get("reason") for x in check.get("reasons") or []], ["no-audit"], check)


if __name__ == "__main__":
    unittest.main()
