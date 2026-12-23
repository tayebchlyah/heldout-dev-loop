"""Fixtures of the unit audit tests: a repo with source, test, doc and kit copy files, and its notes folder."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import support

import release_scope
import size

GAP = "The variant search did not run: 1 finding needs it (UNIT-REVIEW.md, Variant search): F-1."
DEVLOOP = support.SKILL_ROOT / "scripts" / "devloop.py"
KIT_FILE = ".agents/skills/dev-loop/SKILL.md"
MANIFEST = ".dev-loop/MANIFEST.json"
NOTE = "# Demo\n\n## Deferred\n\n## Gardener\n\n## Release audits\n"


def manifest(files: dict[str, str]) -> str:
    return json.dumps({"version": "1.0.0", "files": files})


def sha256(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def finding(id: str = "F-1", severity: str = "medium", verdict: str = "confirmed", **extra) -> dict:
    return {"id": id, "title": "Injection", "file": "src/app.py", "severity": severity,
            "check": {"verdict": verdict}, **extra}


class UnitCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.notes = self.root / "Demo"
        self.notes.mkdir()
        (self.notes / "Project Note.md").write_text(NOTE)
        self.cache = self.root / "cache"
        self.skill = self.root / "skill"
        self.tracked: dict[str, tuple[dict, set[str]]] = {}
        (self.skill / "unit-review").mkdir(parents=True)
        (self.skill / "unit-review" / "plan-units.cjs").write_text("")
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@t")
        self.commit({"src/app.py": "print(1)\n", "tests/test_app.py": "pass\n", "README.md": "# Demo\n",
                     KIT_FILE: "kit\n", MANIFEST: manifest({KIT_FILE: sha256("kit\n")})})

    def cli(self, command: str, *args: str, env: dict | None = None) -> tuple[dict, int]:
        values = {**os.environ, "DEV_LOOP_NOTES": str(self.notes), "DEVLOOP_TEST_SECURITY_AUDIT_DIR": str(self.skill),
                  "XDG_CACHE_HOME": str(self.cache), **(env or {})}
        done = subprocess.run([sys.executable, str(DEVLOOP), command, "--repo", str(self.repo), *args],
                              capture_output=True, text=True, env=values)
        return json.loads(done.stdout), done.returncode

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files: dict[str, str | bytes | None]) -> str:
        for name, content in files.items():
            path = self.repo / name
            if content is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content if isinstance(content, bytes) else content.encode())
        if files:
            self.git("--literal-pathspecs", "add", "-A", "-f", "--", *files)
        self.git("commit", "-q", "--allow-empty", "-m", "c")
        return self.git("rev-parse", "HEAD")

    def entries(self, rev: str = "HEAD") -> dict:
        return size.tree(self.repo, rev)

    def unit_run(self, final: dict | None = None, plan: dict | None = None, baseline: dict | None = None) -> Path:
        self.plan, code = self.cli("release-plan", "--mode", "unit")
        self.assertEqual(code, 0, self.plan)
        self.work = Path(self.plan["work"])
        self.write_run(final, plan, baseline)
        return Path(self.plan["output"])

    def write_run(self, final: dict | None = None, plan: dict | None = None, baseline: dict | None = None) -> None:
        head = self.plan["head"]
        if head not in self.tracked:
            entries = self.entries(head)
            self.tracked[head] = entries, release_scope.split(self.repo, entries, release_scope.kit_copies(self.repo, head, entries)[0])[0]
        entries, left_out = self.tracked[head]
        words = shlex.split(self.plan["planner"])
        scope = [words[i + 1] for i, word in enumerate(words) if word == "--scope"]
        blob = {path: entry[1] for path, entry in entries.items() if path not in left_out}
        final_doc = {"commit": head,
                     "steps": {"unit": {"total": 1, "reviewed": 1, "carried": 0, "failed": 0},
                               "second_check": True, "passes": ["round1"], "nothing_to_do": []},
                     "findings": [], "primitives": [], "open": [], "gaps": [], **(final or {})}
        found = final_doc.get("findings")
        files = {
            "final.json": final_doc,
            "plan/plan.json": {"commit": head, "scope": sorted(release_scope.upstream_scope(scope, self.plan["exclude"])),
                               "skipped": {},
                               "files": {p: {"blob": blob[p], "bytes": 9, "lines": 1, "kind": "code", "unit": "unit"}
                                         for p in blob if p.startswith("src/")},
                               **(plan or {})},
            "report/baseline.json": {"commit": head,
                                     "files": {p: {"blob": b, "unit": "unit"} for p, b in blob.items()},
                                     **(baseline or {})},
            "report/findings.json": {"commit": head,
                                     "findings": [{"id": item["id"], "file": item["file"]} for item in found or []]},
            "report/cross-unit.json": {"commit": head, "findings": []},
        }
        for name, content in files.items():
            self.put(name, json.dumps(content))
        self.put("FINAL-REPORT.md", "# Final report\n")
        self.put("report/report.md", "# Report\n")

    def put(self, name: str, content: str | bytes) -> None:
        path = self.work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
