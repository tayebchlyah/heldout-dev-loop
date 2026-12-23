#!/usr/bin/env python3
"""Held-out oracle tests for the pin, the setup checks, the merge rule and the texts (spec: Unit Review Release Audit,
O27 to O31).

Seams: `check_setup.py` as a process on one installed scratch project, `devloop.py merge-check` on scratch worktrees
(`Project` of `merge_check_binding_support.py`), and the text of the kit source, `upstream.json` and `reference/`.

Fixture choices the spec leaves open:
- "In this order" (O27): each name is found after the one before it; an earlier mention elsewhere does not count.
- The real skill folder of the new pin is looked for at the paths of `skill_folders`; none has the pinned tree (CI): that
  test skips, and `test_o29_pin_in_each_file_and_the_report_on_another_tree` still proves the pin.
- "Names" in O31 is a literal match of the word in the file.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from merge_check_binding_support import config_text, Project
from release_security_audit_support import AUDIT_SKILL, base_env, CHECKER, INSTALLER, put, REPO_ROOT

COMMIT = "ff8913c"
OLD_COMMIT = "c1c8a8c1471069fb0e188eeaff69b8e8db6564a8"
TREE = "bf3bd9717224b862e74f370be9d34b163c6e3d67"
PINNED = ("skill/scripts/security_skill.py", "upstream.json", "reference/kit.md", "reference/cli/audit-run.md",
          "README.md", "docs/usage.md")
ORDER = (r"--mode unit", r"planner", r"run-agents\.cjs", r"--self-test", r"--no-chrome --setting-sources project",
         r"require_escalated", r"terminal", r"--read\b", r"merge-units\.cjs", r"second check", r"cross-unit\.cjs",
         r"second check", r"chain", r"--known", r"final-report\.cjs", r"release-record")


def skill_folders() -> list[Path]:
    home = Path.home()
    return [home / ".agents" / "skills" / "security-audit", home / ".claude" / "skills" / "security-audit",
            home / "security-audit-skill" / "dev-loop" / "skill-ff8913c"]


def assert_names(case: unittest.TestCase, name: str, *words: str, absent: bool = False) -> None:
    """A file of this repo holds each word (`absent`: none of them); a failure never prints the file."""
    text = (REPO_ROOT / name).read_text()
    for word in words:
        with case.subTest(file=name, word=word):
            case.assertTrue((word in text) != absent, f"{name} {'still names' if absent else 'does not name'} {word}")


class SetupTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        cls.home, notes = cls.root / "home", cls.root / "notes"
        cls.project = cls.root / "fresh-project"
        for folder in (cls.home, notes, cls.project, cls.root / "tmp"):
            folder.mkdir()
        cls.env = base_env(cls.home, cls.root / "tmp")
        cls.run_ok(["git", "init", "-q"], cls.project)
        cls.run_ok(["node", str(INSTALLER), "init", "--yes", "--harness=claude", f"--notes={notes}"], cls.project)
        cls.skill = cls.home / ".claude" / "skills" / "security-audit"

    @classmethod
    def run_ok(cls, args: list[str], cwd: Path, env: dict[str, str] | None = None) -> str:
        result = subprocess.run(args, cwd=cwd, env={**cls.env, **(env or {})}, capture_output=True, text=True, timeout=120)
        if result.returncode != 0:
            raise AssertionError(f"{args[:2]} failed: {result.stdout}{result.stderr}")
        return result.stdout.strip()

    def tree_of(self, folder: Path) -> str:
        with tempfile.TemporaryDirectory(dir=self.root) as scratch:
            self.run_ok(["git", "init", "-q", scratch], self.root)
            env = {"GIT_DIR": f"{scratch}/.git", "GIT_WORK_TREE": str(folder)}
            self.run_ok(["git", "add", "-A", "-f", "."], folder, env)
            return self.run_ok(["git", "write-tree"], folder, env)

    def checker(self) -> tuple[int, list[str]]:
        result = subprocess.run([sys.executable, str(CHECKER), "--harness", "claude", "--home", str(self.home), "--repo",
                                 str(self.project)], env=self.env, capture_output=True, text=True, timeout=120)
        return result.returncode, (result.stdout + result.stderr).splitlines()

    def install(self, source: Path | None) -> None:
        shutil.rmtree(self.skill, ignore_errors=True)
        if source is not None:
            shutil.copytree(source, self.skill, symlinks=True)
        else:
            put(self.skill / "SKILL.md", "---\nname: security-audit\ndescription: Audit a codebase.\n---\n\n# Audit\n")
            put(self.skill / "VALIDATION-AND-REPORTING.md", "# Phase 3: Independently validate every candidate\n")

    def test_o29_pin_in_each_file_and_the_report_on_another_tree(self) -> None:
        sources = json.loads((REPO_ROOT / "upstream.json").read_text())["sources"]
        pin = next(s for s in sources if s["name"] == "security-audit")
        self.assertTrue(pin["pin"].startswith(COMMIT), pin)
        self.assertEqual((pin["version"], pin["tree"], "ignored" in pin), (pin["pin"], TREE, False))
        for name in PINNED:
            assert_names(self, name, pin["pin"])
            assert_names(self, name, OLD_COMMIT, absent=True)
        for name in ("skill/scripts/security_skill.py", "reference/kit.md"):
            assert_names(self, name, TREE)
        self.install(None)
        _, lines = self.checker()
        found = [x for x in lines if f"is tree {self.tree_of(self.skill)}" in x and "security-audit" in x]
        self.assertTrue(found, lines)
        self.assertIn(f"npx skills add https://github.com/cloudflare/security-audit-skill/tree/{pin['pin']} ", found[0])

    def test_o29_the_real_skill_of_the_pin_is_accepted(self) -> None:
        real = next((f for f in skill_folders() if (f / "unit-review").is_dir() and self.tree_of(f) == TREE), None)
        if real is None:
            self.skipTest("no security-audit skill folder with the pinned tree on this machine")
        self.install(real)
        _, lines = self.checker()
        self.assertEqual([x for x in lines if "security-audit" in x], [])

    def test_o30_audit_exempt_must_be_a_list_of_names(self) -> None:
        path = self.project / "dev-loop.json"
        kept = path.read_text()
        self.addCleanup(path.write_text, kept)
        for value, bad in (("vendor", True), ([""], True), (["vendor/*"], False)):
            with self.subTest(value=value):
                path.write_text(json.dumps({**json.loads(kept), "audit_exempt": value}, indent=2) + "\n")
                code, lines = self.checker()
                self.assertEqual(bool([x for x in lines if "audit_exempt" in x]), bad, lines)
                if bad:
                    self.assertNotEqual(code, 0)


class MergeRuleTests(unittest.TestCase):

    def assert_human(self, project: Project, branch: str, value: list[str]) -> None:
        wt = project.worktree(branch)
        sha = project.commit(wt, {"dev-loop.json": config_text(audit_exempt=value)}, "Exempt files")
        project.review(wt, sha, "S")
        code, out = project.merge_check(wt)
        self.assertEqual((code, out.get("merge")), (0, "human"), out)
        self.assertTrue([r for r in out["reasons"] if "audit_exempt" in json.dumps(r)], out)

    def test_o30a_a_change_of_audit_exempt_waits_for_the_owner(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        project = Project(Path(tmp.name).resolve())
        with self.subTest(case="adds"):
            self.assert_human(project, "fix/adds", ["vendor/*"])
        project.advance_main({"dev-loop.json": config_text(audit_exempt=["vendor/*"])}, "Exempt the vendored files")
        with self.subTest(case="changes"):
            self.assert_human(project, "fix/changes", ["vendor/*", "src/*"])
        assert_names(self, "reference/cli/merge-check.md", "audit_exempt")


class TextTests(unittest.TestCase):

    def sentence(self, text: str, *patterns: str) -> None:
        """One paragraph or list item of the text holds every pattern."""
        parts = re.split(r"\n\s*\n|\n(?=\s*(?:[-*]|\d+\.) )", text)
        self.assertTrue([p for p in parts if all(re.search(x, p, re.I | re.S) for x in patterns)],
                        f"no paragraph or item holds all of {patterns}")

    def test_o27_release_audit_skill(self) -> None:
        text = AUDIT_SKILL.read_text()
        at = 0
        for name in ORDER:
            found = re.compile(name, re.I).search(text, at)
            self.assertIsNotNone(found, f"{name!r} is not after the name before it")
            at = found.end()
        self.sentence(text, r"--self-test", r"\b5\b", r"\bstop")
        self.sentence(text, r"\b10\b", r"\bmerge")
        self.sentence(text, r"\bfailed\b[^.]*\bunit|\bunit[^.]*\bfail", r"\bagain\b")
        self.sentence(text, r"variant search", r"\bgap", r"\bnever\b[^.]*\bedit")
        assert_names(self, "skills/release-audit/SKILL.md", "--mode phases", "audit-run seed")

    def test_o28_o31_reference_texts(self) -> None:
        assert_names(self, "reference/cli/release-plan.md", "--mode", "baseline", "threat_model", "planner", "old-skill")
        assert_names(self, "reference/cli/release-record.md", "unreviewed", "not_reviewed", "allowed_gaps",
                     "audit_exempt")
        assert_names(self, "docs/configuration.md", "audit_exempt")
        self.sentence((REPO_ROOT / "reference" / "release.md").read_text(), r"\bunit\b", r"kit source",
                      r"skills/release-audit/SKILL\.md")
        tracked = subprocess.run(["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, text=True, check=True)
        self.assertEqual([p for p in tracked.stdout.split("\0") if os.path.basename(p).upper() == "THREAT-MODEL.MD"], [])


if __name__ == "__main__":
    unittest.main()
