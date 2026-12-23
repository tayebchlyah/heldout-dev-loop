#!/usr/bin/env python3
"""Tests for `release-plan --mode unit`: keys, planner line, baseline, threat model copy, work folder."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import stat
import subprocess
import sys
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import support  # noqa: E402, F401

import release  # noqa: E402
import size  # noqa: E402
from release_unit_fixtures import KIT_FILE, UnitCase  # noqa: E402

PHASES_KEYS = {"run", "output", "head", "first", "profile", "budget", "scope", "base", "exclude", "prior_runs",
               "sandbox", "skill"}


class UnitPlanTest(UnitCase):
    def plan(self, env: dict | None = None) -> tuple[dict, int]:
        import release_unit_plan

        values = {"XDG_CACHE_HOME": str(self.cache), "DEVLOOP_TEST_SECURITY_AUDIT_DIR": str(self.skill), **(env or {})}
        with unittest.mock.patch.dict(os.environ, values), \
                unittest.mock.patch.object(release, "docker_up", return_value=False):
            return release_unit_plan.plan(self.repo, self.notes, "claude")

    def values(self, out: dict, option: str) -> list[str]:
        words = shlex.split(out["planner"])
        return [words[i + 1] for i, word in enumerate(words) if word == option]

    def work(self, cache: Path, n: int = 1) -> Path:
        key = hashlib.sha256(str(self.repo).encode()).hexdigest()[:12]
        return cache / "dev-loop" / "audit" / key / f"Run {n}"

    def run_folder(self, n: int, status: str, profile: str | None, baseline: bool = True) -> Path:
        run = self.notes / "Security Audit" / f"Run {n}"
        (run / "report").mkdir(parents=True)
        (run / "run-metadata.json").write_text(json.dumps({"run_status": status, "profile": profile}))
        if baseline:
            (run / "report" / "baseline.json").write_text("{}")
        return run / "report" / "baseline.json"

    def test_phases_stays_the_default(self) -> None:
        out, code = self.cli("release-plan")
        self.assertEqual((code, out["mode"]), (0, "phases"))
        self.assertEqual(set(out) - {"mode"}, PHASES_KEYS)
        self.assertEqual((out["profile"], out["budget"]), ("quick", 100))

    def test_unit_plan(self) -> None:
        out, code = self.cli("release-plan", "--mode", "unit")
        self.assertEqual(code, 0, out)
        audits = self.notes / "Security Audit"
        work = self.work(self.cache)
        expected = {"mode": "unit", "run": "Run 1", "output": str(audits / "Run 1"), "head": self.git("rev-parse", "HEAD"),
                    "first": True, "profile": "unit", "budget": None, "scope": "whole", "base": None,
                    "exclude": [".agents", "tests"], "kit_not_verified": [KIT_FILE], "prior_runs": [], "skill": str(self.skill), "work": str(work),
                    "threat_model": None, "baseline": None}
        self.assertEqual({k: out[k] for k in expected}, expected)
        self.assertEqual(set(out), set(expected) | {"sandbox", "planner"})
        self.assertEqual(set(out["sandbox"]), {"engine", "images", "runner"})
        self.assertEqual(json.loads((audits / "Run 1" / "plan.json").read_text()), out)
        words = shlex.split(out["planner"])
        self.assertEqual(words[:7], ["node", str(self.skill / "unit-review/plan-units.cjs"), "--repo", str(self.repo),
                                     "--out", str(work / "plan"), "--skip-symlinks"])
        self.assertEqual(self.values(out, "--scope"), [".dev-loop", "README.md", "src"])
        self.assertEqual(self.values(out, "--exclude"), [".agents", "tests"])
        self.assertNotIn("--baseline", out["planner"])
        self.assertNotIn("--threat-model", out["planner"])
        self.assertEqual(stat.S_IMODE(work.stat().st_mode), 0o700)
        self.assertFalse((work / "context").exists())

    def test_agent_text_reaches_the_planner(self) -> None:
        names = ["claude/agents/\u00e9 'x\u2028.md", "kit/SKILL.md", "kit/references/a.md"]
        self.commit(dict.fromkeys([*names, "docs/usage.md"], "a\n"))
        packet = self.skill / "diff-review" / "build-packet.cjs"
        packet.parent.mkdir()
        packet.write_text("module.exports = { ALWAYS_REVIEW: /SKILL/, classify: () => ({ role: 'low' }) };")
        (self.skill / "unit-review" / "plan-units.cjs").write_text(
            "const { ALWAYS_REVIEW, classify } = require('../diff-review/build-packet.cjs');\n"
            "console.log(JSON.stringify(JSON.parse(process.env.NAMES).map((path) =>"
            " [path, classify({ path }).role, ALWAYS_REVIEW.test(path)])));")
        link = self.root / "linked skill"
        link.symlink_to(self.skill)

        def run(planner: str) -> subprocess.CompletedProcess:
            return subprocess.run(shlex.split(planner), capture_output=True, text=True,
                                  env={**os.environ, "NAMES": json.dumps([*names, "docs/usage.md", "SKILL"])})

        for skill in (self.skill, link):
            with self.subTest(skill=skill.name):
                out, code = self.plan({"DEVLOOP_TEST_SECURITY_AUDIT_DIR": str(skill)})
                self.assertEqual(code, 0, out)
                done = run(out["planner"])
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(json.loads(done.stdout), [*([name, "review", True] for name in names),
                                                           ["docs/usage.md", "low", False], ["SKILL", "low", True]])
        packet.write_text("module.exports = { classify: () => ({}) };")
        done = run(out["planner"])
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("another file classifier", done.stderr)

    def test_baseline_rows(self) -> None:
        first = self.run_folder(1, "complete", "unit")
        self.run_folder(2, "complete", "standard")
        out, _ = self.plan()
        self.assertEqual((out["run"], out["baseline"]), ("Run 3", str(first)))
        self.assertEqual(shlex.split(out["planner"])[-3:], ["--baseline", str(first), "--stale-only"])
        metadata = first.parent.parent / "run-metadata.json"
        rows = {
            "incomplete": lambda: metadata.write_text(json.dumps({"run_status": "incomplete", "profile": "unit"})),
            "unreadable": lambda: metadata.write_text("{"),
            "no baseline": lambda: (metadata.write_text(json.dumps({"run_status": "complete", "profile": "unit"})),
                                    first.unlink()),
        }
        for name, change in rows.items():
            with self.subTest(name):
                change()
                out, _ = self.plan()
                self.assertIsNone(out["baseline"])
                self.assertNotIn("--stale-only", out["planner"])

    def test_threat_model_copy(self) -> None:
        source = self.notes / "Security Audit" / "THREAT-MODEL.md"
        source.parent.mkdir()
        source.write_bytes(b"# model\r\n\xff\n")
        out, code = self.plan()
        self.assertEqual(code, 0, out)
        context = Path(out["work"]) / "context"
        self.assertEqual(out["threat_model"], str(context / "THREAT-MODEL.md"))
        self.assertEqual([p.name for p in context.iterdir()], ["THREAT-MODEL.md"])
        self.assertEqual((context / "THREAT-MODEL.md").read_bytes(), source.read_bytes())
        self.assertEqual(self.values(out, "--threat-model"), [out["threat_model"]])

    def test_refusals_create_nothing(self) -> None:
        audits = self.notes / "Security Audit"
        for option in (("--profile", "deep"), ("--budget", "5")):
            with self.subTest(option=option):
                self.assertEqual(self.cli("release-plan", "--mode", "unit", *option),
                                 ({"error": "--mode unit takes no --profile or --budget"}, 2))
        planner = self.skill / "unit-review" / "plan-units.cjs"
        planner.unlink()
        self.assertEqual(self.plan(), ({"error": "old-skill", "skill": str(self.skill)}, 1))
        planner.write_text("")
        blocked = self.root / "file"
        blocked.write_text("")
        out, code = self.plan({"XDG_CACHE_HOME": str(blocked)})
        self.assertEqual((out, code), ({"error": f"cannot create {self.work(blocked)}: NotADirectoryError"}, 1))
        self.assertFalse(audits.exists())
        self.assertFalse(self.cache.exists())
        work = self.work(self.cache)
        work.mkdir(parents=True)
        self.assertEqual(self.plan(), ({"error": "run-folder-exists", "output": str(work)}, 1))
        self.assertFalse(audits.exists())
        work.rmdir()
        audits.mkdir()
        (audits / "Run 1").write_text("")
        self.assertEqual(self.plan(), ({"error": "run-folder-exists", "output": str(audits / "Run 1")}, 1))
        self.assertFalse(work.exists())
        (audits / "Run 1").unlink()
        audits.chmod(0o500)
        self.addCleanup(audits.chmod, 0o700)
        error = f"cannot create {audits / 'Run 1'}: PermissionError"
        self.assertEqual(self.plan(), ({"error": error}, 1))
        self.assertFalse(work.exists())
        audits.chmod(0o700)
        with unittest.mock.patch.object(size, "tree", side_effect=size.GitError("git failed")):
            self.assertEqual(self.plan(), ({"error": "git failed"}, 1))
        model = audits / "THREAT-MODEL.md"
        model.write_text("")
        model.chmod(0)
        self.assertEqual(self.plan(), ({"error": "cannot read THREAT-MODEL.md: PermissionError"}, 1))
        self.assertEqual([p.name for p in audits.iterdir()], ["THREAT-MODEL.md"])
        self.assertFalse(work.exists())
        model.chmod(0o600)
        rows = {"write_bytes": work / "context" / "THREAT-MODEL.md", "write_text": audits / "Run 1" / "plan.json"}
        for method, path in rows.items():
            with self.subTest(method), unittest.mock.patch.object(Path, method, side_effect=PermissionError):
                self.assertEqual(self.plan(), ({"error": f"cannot write {path}: PermissionError"}, 1))
                self.assertEqual([p.name for p in audits.iterdir()], ["THREAT-MODEL.md"])
                self.assertFalse(work.exists())

    def test_cache_folder_rows(self) -> None:
        home = self.root / "home"
        for n, value in enumerate(("", "rel"), start=1):
            with self.subTest(value=value):
                out, code = self.plan({"XDG_CACHE_HOME": value, "HOME": str(home)})
                self.assertEqual(code, 0, out)
                self.assertEqual(out["work"], str(self.work(home / ".cache", n)))

    def test_require_sandbox_makes_no_check(self) -> None:
        out, code = self.cli("release-plan", "--mode", "unit", "--require-sandbox")
        self.assertEqual((code, out["sandbox"]["images"]), (0, {}))


if __name__ == "__main__":
    unittest.main()
