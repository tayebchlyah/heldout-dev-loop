#!/usr/bin/env python3
"""Held-out oracle tests for the six-phase audit on the new skill version (spec: Unit Review Release Audit, O24 to
O26). Fixtures: `audit_run_tools_support.py`, whose skill folder has the layout of upstream commit ff8913c: one
promotion block in `SKILL.md`, and the shared rules in `prompt-parts.md`.

Fixture choices the spec leaves open:
- A run with a sandbox: `security_audit.images` in the committed `dev-loop.json`, and a `docker` stub that exits 0.
- "That line before the ledger, candidate or record text": the first line equal to the marker comes before the coverage
  id (critic), the candidate title (verifier) and the record title (recheck). A hunter brief only holds the line.
"""

from __future__ import annotations

import json
import os
import unittest

from audit_run_tools_support import (AuditCase, AuditRun, candidate, check_of, DATA_RULE, entry, hunter_result,
                                     needs_validation, PROMOTION_FENCE, SECRET_RULE, snapshot, unit_out,
                                     verifier_result, write_skill)
from release_security_audit_support import BASE_CONFIG, put

MARKER = "=== AUDIT DATA ==="
TITLE = "Upload join may leave the media root"


class SixPhaseBriefTests(AuditCase):

    def assert_rules(self, text: str, data: str | None) -> None:
        self.assertIn(DATA_RULE.replace("{{MARKER}}", MARKER), text)
        self.assertIn(SECRET_RULE, text)
        self.assertNotIn("{{", text)
        lines = text.splitlines()
        self.assertIn(MARKER, lines)
        if data is not None:
            first = [i for i, line in enumerate(lines) if data in line]
            self.assertTrue(first, f"{data!r} is not in the brief")
            self.assertLess(lines.index(MARKER), first[0], "the data comes before the marker line")

    def test_o24_o25_each_brief_without_a_sandbox(self) -> None:
        """O25 for the four kinds, and O24: no promotion fence in a hunter or verifier brief."""
        run = self.start()
        (unit,) = run.add(entry("upload"))
        h01 = run.hunter(unit)
        hunter = run.prompt(h01)
        self.assert_rules(hunter, None)
        self.assertNotIn(PROMOTION_FENCE, hunter)
        record = needs_validation("fp-one", TITLE)
        run.finish(h01, hunter_result([unit_out(unit, "candidate", [check_of(h01, ["src/upload.py"])], fps=("fp-one",))],
                                      candidates=(candidate(record),)))
        self.assert_rules(run.prompt(run.brief("critic")), unit)
        v01 = run.brief("verifier", "--fingerprint", "fp-one")
        verifier = run.prompt(v01)
        self.assert_rules(verifier, TITLE)
        self.assertNotIn(PROMOTION_FENCE, verifier)
        run.finish(v01, verifier_result(record, v01, "src/upload.py"))
        self.assert_rules(run.prompt(run.brief("recheck", "--fingerprint", "fp-one")), TITLE)

    def sandbox_run(self) -> AuditRun:
        r = self.repo()
        stub = r.root / "docker-stub" / "docker"
        put(stub, "#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
        r.env["PATH"] = f"{stub.parent}{os.pathsep}{r.env['PATH']}"
        config = {**BASE_CONFIG, "security_audit": {"images": {"audit": "acme-audit:1"}}}
        r.commit({"dev-loop.json": json.dumps(config, indent=2) + "\n"}, "Name the audit image")
        run = self.start(r=r)
        self.assertIs(run.plan["sandbox"]["engine"], True, run.plan)
        return run

    def test_o24_hunter_brief_with_a_sandbox_and_a_missing_part(self) -> None:
        """O24: the promotion fence of `SKILL.md`; O25: a missing rule is `skill-changed`, nothing written."""
        run = self.sandbox_run()
        one, two = run.add(entry("app"), entry("auth"))
        for part in (DATA_RULE, SECRET_RULE):
            with self.subTest(missing=part[:12]):
                name = "DATA_RULE" if part is DATA_RULE else "SECRET_RULE"
                write_skill(run.repo.skill, drop=(f"prompt-parts.md:## {name}\n\n{part}\n\n",))
                before = snapshot(run.path)
                payload = run.fails("skill-changed", "brief", "--kind", "hunter", "--units", one)
                self.assertTrue(str(payload.get("file")).endswith("prompt-parts.md"), payload)
                self.assert_same(before, run.path)
        write_skill(run.repo.skill)
        self.assertIn(PROMOTION_FENCE, run.prompt(run.hunter(two)))

    def test_o26_seed_ignores_a_unit_run(self) -> None:
        r = self.prior_repo(("b.py",))
        unit = r.notes / "Security Audit" / "Run 2"
        put(unit / "run-metadata.json", json.dumps({"source_ref": {"commit": r.C}, "profile": "unit",
                                                    "scope_paths": [], "run_status": "complete"}) + "\n")
        put(unit / "report" / "baseline.json", json.dumps({"version": 1, "commit": r.C, "files": {}, "findings": []}))
        run = self.plan(r)
        self.assertEqual(run.plan["run"], "Run 3", run.plan)
        self.assertEqual(run.ok("seed").get("prior"), "Run 1")


if __name__ == "__main__":
    unittest.main()
