#!/usr/bin/env python3
"""Tests for the audit texts: both modes of `release-audit`, the `audit-run` contract, the release and `AGENTS.md` lines."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from support import ROOT  # noqa: E402

STEPS = ["seed", "units --add", "brief", "check", "promote", "fold", "status", "findings", "report"]
UNIT_ORDER = ["--mode unit", "planner", "run-agents.cjs", "--self-test", "--no-chrome --setting-sources project",
              "require_escalated", "--read", "merge-units.cjs", "second check", "cross-unit.cjs", "its second check",
              "--chains", "--known W/report/cross-unit.json", "final-report.cjs", "release-record"]


class AuditTextTests(unittest.TestCase):
    def test_release_audit_step_4(self) -> None:
        text = (ROOT / "skills" / "release-audit" / "SKILL.md").read_text()
        step4 = text.split("\n4. ")[1].split("\n5. ")[0]
        at = [step4.index(f"audit-run {step}") for step in STEPS]
        self.assertEqual(at, sorted(at))
        for phrase in ["`architecture.md`", "`context.md`", "one agent per brief", "prompt", "after each agent notification",
                       "runs `check` before it hands back"]:
            self.assertIn(phrase, step4, phrase)
        self.assertNotIn(chr(0x2014), text)

    def test_unit_steps_in_order(self) -> None:
        text = (ROOT / "skills" / "release-audit" / "SKILL.md").read_text()
        unit = text.split("\n## Unit review\n")[1].split("\n## Six-phase audit")[0]
        at = [unit.index(name) for name in UNIT_ORDER]
        self.assertEqual(at, sorted(at))
        for phrase in ["exit 5", "Exit 10", "normal terminal", "The variant search did not run:", "Never edit",
                       "go straight to U9", "ps -axww -o pid= -o command=", "-e 'run-agents.cjs --harness'",
                       "-e 'Your task is the file `W/'", "only the `planner` line", "also when its `work` folder is gone",
                       "Close each other gap with the step it names, never edit it away, then run U8 again."]:
            self.assertIn(phrase, unit, phrase)
        self.assertNotIn("pgrep", unit)
        self.assertIn("scripts/notes_path.py", text.split("\n## Unit review\n")[0])
        self.assertLess(text.index("--mode unit"), text.index("release-record"))

    def test_six_phase_steps_stay_under_their_mode(self) -> None:
        text = (ROOT / "skills" / "release-audit" / "SKILL.md").read_text()
        before, phases = text.split("\n## Six-phase audit (--mode phases)\n")
        for n in range(1, 8):
            self.assertNotIn(f"\n{n}. ", before)
            self.assertIn(f"\n{n}. ", phases)
        self.assertIn("--mode phases", phases.split("\n1. ")[1].split("\n2. ")[0])
        self.assertIn("`/release-audit --mode phases`", phases.split("\n5. ")[1].split("\n6. ")[0])

    def test_mode_argument_and_carried_rulings(self) -> None:
        text = (ROOT / "skills" / "release-audit" / "SKILL.md").read_text()
        mode = text.split("\nMode. ")[1].split("\n\n")[0]
        for phrase in ['Only `--mode phases` selects section "Six-phase audit"',
                       "`--profile`, `--budget` or `--no-sandbox` without `--mode phases`", "stop, start nothing"]:
            self.assertIn(phrase, mode, phrase)
        self.assertNotIn("--mode phases --mode", text)
        self.assertNotIn("/release-audit --no-sandbox", (ROOT / "docs" / "configuration.md").read_text() + text)
        self.assertIn("(an `accept` or `close` ruling carried forward)", text)

    def test_release_steps_name_the_kit_source_run(self) -> None:
        text = (ROOT / "reference" / "release.md").read_text()
        section = text.split("\n## First unit audit\n")[1].split("\n## ")[0]
        for name in ["skill/scripts/devloop.py", "skills/release-audit/SKILL.md", "skills/release/SKILL.md"]:
            self.assertIn(name, section, name)

    def test_no_threat_model_is_tracked(self) -> None:
        out = subprocess.run(["git", "ls-files", "*THREAT-MODEL.md"], cwd=ROOT, capture_output=True, text=True, check=True)
        self.assertEqual(out.stdout, "")

    def test_contract_names_every_step_and_error(self) -> None:
        text = (ROOT / "reference" / "cli" / "audit-run.md").read_text()
        for name in ["seed", "units", "brief", "check", "promote", "fold", "findings", "report", "status", "bad-run",
                     "not-seeded", "no-plan", "already-seeded", "invalid", "duplicate", "not-planned", "unknown-unit",
                     "carried", "unknown-fingerprint", "no-architecture", "no-context", "skill-changed", "missing",
                     "unpromoted", "already-folded", "collision", "ledger-invalid", "open", "invalid-run", "not-closed"]:
            self.assertIn(f"`{name}`", text, name)
        source = next(s for s in json.loads((ROOT / "upstream.json").read_text())["sources"] if s["name"] == "security-audit")
        self.assertIn("reference/cli/audit-run.md", source["local"])
        self.assertIn(source["version"], text)

    def test_agents_md_lines(self) -> None:
        agents = (ROOT / "AGENTS.md").read_text()
        self.assertIn("`reference/cli/audit-run.md`", agents)
        self.assertIn("`skill/scripts/audit/`", agents)


if __name__ == "__main__":
    unittest.main()
