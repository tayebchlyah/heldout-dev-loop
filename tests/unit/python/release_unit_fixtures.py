"""Fixtures of the unit audit tests: a repo with source, test, doc and kit copy files, and its notes folder."""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401

import size

KIT_FILE = ".agents/skills/dev-loop/SKILL.md"
MANIFEST = ".dev-loop/MANIFEST.json"
NOTE = "# Demo\n\n## Deferred\n\n## Gardener\n\n## Release audits\n"


def manifest(files: dict[str, str]) -> str:
    return json.dumps({"version": "1.0.0", "files": files})


def sha256(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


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
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@t")
        self.commit({"src/app.py": "print(1)\n", "tests/test_app.py": "pass\n", "README.md": "# Demo\n",
                     KIT_FILE: "kit\n", MANIFEST: manifest({KIT_FILE: sha256("kit\n")})})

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
