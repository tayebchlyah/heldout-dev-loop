#!/usr/bin/env python3
"""Shared fixtures of the held-out tests for configurable models (spec: 20261213 Configurable Models, issue #429).

Seams (spec `## Interfaces and seams`): the `devloop.py models` and `devloop.py status` processes of the kit source
in a scratch repo with a `main` branch (stdout JSON, exit code); `check_setup.py` and `bin/install.mjs init|upgrade`
on an installed scratch project (stdout, exit code, the files they write); `devloop.py build start` with the fake
`claude` and `codex` of `build_driver_support.py`; the kit text read as text. Every name in the scratch repos is
invented. An assertion message never holds the stderr of a process.

Fixture choices the spec leaves open:
- The scratch repo has no `origin`, so its main ref is `refs/heads/main`. An installed build project has an `origin`:
  a project layer change there is committed on `main` and pushed.
- A `models` CLI run takes its repo from its cwd; the kit layer is the kit source `skill/models.json`.
- A Stage 5 feature is a Track M spec, approved, with its worktree on `feat/<slug>`, a Stage 3 commit of
  `tests/acceptance/test_<slug with _>.py` in it, and a `Plan.md` beside the spec.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEVLOOP = REPO_ROOT / "skill" / "scripts" / "devloop.py"
CHECKER = REPO_ROOT / "skill" / "scripts" / "check_setup.py"
INSTALLER = REPO_ROOT / "bin" / "install.mjs"

CLAUDE_ROLES = ("shaping", "delivery", "planner", "spec_tester", "implementer", "reviewer", "security_verifier",
                "layout_check", "build")
CODEX_ROLES = ("shaping", "delivery", "planner", "spec_tester", "implementer", "reviewer", "build")
CLAUDE_DEFAULTS = {
    "shaping": (None, "high"), "delivery": (None, "medium"), "planner": ("opus", "high"),
    "spec_tester": ("opus", "high"), "reviewer": ("opus", "high"), "security_verifier": ("opus", "high"),
    "implementer": ("sonnet", "medium"), "layout_check": ("sonnet", None), "build": ("opus", "medium"),
}
CODEX_MODEL = "gpt-6.2-sol"
CODEX_DEFAULTS = {
    "shaping": (CODEX_MODEL, "high"), "planner": (CODEX_MODEL, "high"), "spec_tester": (CODEX_MODEL, "high"),
    "reviewer": (CODEX_MODEL, "high"), "delivery": (CODEX_MODEL, "medium"), "implementer": (CODEX_MODEL, "medium"),
    "build": (CODEX_MODEL, "medium"),
}
CODEX_AGENT_ROLES = {"planner.toml": "planner", "spec-tester.toml": "spec_tester", "implementer.toml": "implementer",
                     "task-reviewer.toml": "reviewer", "final-reviewer.toml": "reviewer",
                     "security-reviewer.toml": "reviewer"}
REVIEWER_FILES = ("task-reviewer.toml", "final-reviewer.toml", "security-reviewer.toml")
GLOSSARY = "# Kettle\n\n**Kettle**:\nA device that boils water.\n"


def put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def write_json(path: Path, value: object) -> None:
    put(path, json.dumps(value, indent=2) + "\n")


def read_json(path: Path) -> dict:
    return json.loads(path.read_text())


def with_models(path: Path, models: object) -> None:
    """Set the `models` key of the JSON file at `path` (created when missing), every other key kept."""
    data = read_json(path) if path.is_file() else {}
    data["models"] = models
    write_json(path, data)


def clean_env(root: Path) -> dict[str, str]:
    """No harness, kit or git variable inherited; HOME, TMPDIR and the git config in the scratch root."""
    home, scratch = root / "home", root / "tmp"
    for folder in (home, scratch):
        folder.mkdir(parents=True, exist_ok=True)
    put(home / ".gitconfig", "[user]\n\tname = Robin Quill\n\temail = robin@example.invalid\n[commit]\n\tgpgsign = "
                             "false\n[init]\n\tdefaultBranch = main\n[maintenance]\n\tauto = false\n")
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("GIT_", "DEV_LOOP", "DEVLOOP", "CLAUDE", "CODEX", "KIT_")) and key != "NODE_PATH"}
    env.update({"HOME": str(home), "TMPDIR": str(scratch), "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"), "GIT_EDITOR": "true", "GIT_TERMINAL_PROMPT": "0",
                "PYTHONDONTWRITEBYTECODE": "1", "XDG_CONFIG_HOME": str(home / ".config")})
    return env


def run(args: list[str], cwd: Path, env: dict[str, str], timeout: float = 180) -> tuple[int, str, str]:
    done = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout,
                          stdin=subprocess.DEVNULL)
    return done.returncode, done.stdout, done.stderr


def as_object(stdout: str) -> dict | None:
    try:
        value = json.loads(stdout)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def table(payload: dict) -> dict[str, tuple]:
    """Role to (model, effort, source model, source effort) of a `models` payload; `?` for a missing field."""
    out = {}
    for role, entry in (payload.get("roles") or {}).items():
        entry = entry if isinstance(entry, dict) else {}
        source = entry.get("source") if isinstance(entry.get("source"), dict) else {}
        out[role] = (entry.get("model", "?"), entry.get("effort", "?"), source.get("model", "?"),
                     source.get("effort", "?"))
    return out


def kit_table(defaults: dict[str, tuple]) -> dict[str, tuple]:
    """The expected table with every value from the kit layer: source `kit`, or null for a missing field."""
    return {role: (model, effort, "kit" if model is not None else None, "kit" if effort is not None else None)
            for role, (model, effort) in defaults.items()}


def toml_values(path: Path) -> dict:
    return tomllib.loads(path.read_text())


class Scratch(unittest.TestCase):
    """A scratch root, removed after the test, with a clean environment."""

    maxDiff = None

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="models-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.env = clean_env(self.root)
        self.notes = self.root / "notes"
        (self.notes / "Features").mkdir(parents=True)

    def git(self, cwd: Path, *args: str) -> str:
        code, out, _ = run(["git", *args], cwd, self.env, timeout=60)
        self.assertEqual(code, 0, msg=f"git {' '.join(args[:3])} failed: {out[-300:]}")
        return out.strip()

    def repo(self, name: str = "kettle-works", config: dict | None = None) -> Path:
        """A repo on `main` with GLOSSARY.md, a `dev-loop.json` (`config`), a gitignored `dev-loop.local.json`
        holding the notes path, one commit."""
        repo = self.root / name
        repo.mkdir()
        self.git(repo, "init", "-q", "-b", "main")
        self.git(repo, "config", "core.hooksPath", "/dev/null")
        put(repo / "GLOSSARY.md", GLOSSARY)
        put(repo / ".gitignore", "dev-loop.local.json\n")
        write_json(repo / "dev-loop.json", config if config is not None else {"harnesses": ["claude", "codex"]})
        write_json(repo / "dev-loop.local.json", {"notes": str(self.notes)})
        self.commit(repo, "Start the kettle works")
        return repo

    def commit(self, repo: Path, message: str) -> None:
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "--allow-empty", "-m", message)

    def models(self, cwd: Path, *args: str) -> tuple[int, dict | None, str]:
        """`devloop.py models <args>` in `cwd`: exit code, the stdout JSON object (None when not one), stdout."""
        code, out, _ = run([sys.executable, str(DEVLOOP), "models", *args], cwd, self.env, timeout=60)
        return code, as_object(out), out[-600:]

    def models_ok(self, cwd: Path, *args: str) -> dict:
        code, payload, out = self.models(cwd, *args)
        self.assertEqual(code, 0, msg=f"models {' '.join(args)}: exit {code}: {out}")
        self.assertIsNotNone(payload, msg=f"models {' '.join(args)}: stdout is not one JSON object: {out}")
        return payload
