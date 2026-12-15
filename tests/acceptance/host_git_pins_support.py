#!/usr/bin/env python3
"""Shared fixtures of the held-out host git pins tests (spec: Host Git Pins).

Seams: `devloop.py status`, `merge-check` and `logged`, `notes_path.py` (the kit source under `skill/scripts/`), and
the `seal.sh` Stop hook (`turn`) of both harnesses fed hook JSON on stdin, each run as a process on scratch git repos
with linked worktrees. Every name in the temp repos is invented. HOME and TMPDIR are temporary folders; no `GIT_*`,
`DEV_LOOP_*` or `DEVLOOP_*` variable leaks in, and no `core.fsmonitor` override is set (oracle 4 needs the repo
value to count).

Fixture choices the spec leaves open:
- `Project`: a bare `origin`, a main checkout `acme-shop` on `main` (pushed), a `GLOSSARY.md`, a `.gitignore` that
  ignores `dev-loop.local.json`, the kit folders and the in-repo notes folders. The notes folder comes from the main
  checkout `dev-loop.local.json` unless a case writes `notes` into `dev-loop.json` on main instead.
- A normal linked worktree: `git worktree add -b feat/widget <root>/worktrees/acme-shop-widget origin/main`, with one
  commit.
- The three redirects: `commondir` of the worktree git dir names `<root>/copy-repo/.git`, a copy of the whole main
  checkout (oracle 1); the worktree `.git` file names `<wt>/.planted/worktrees/<name>`, inside a copy of the main
  git dir planted in the worktree (oracle 2); the worktree `.git` file names `<root>/loose/.git`, a standalone repo
  (oracle 10).
- The kit layout for the hooks: the skill under `.agents/skills/dev-loop`, the hooks under `.dev-loop/hooks/<h>`,
  copied (untracked, ignored) into the main checkout and the worktree.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL = REPO_ROOT / "skill"
DEVLOOP = SKILL / "scripts" / "devloop.py"
NOTES_PATH = SKILL / "scripts" / "notes_path.py"
CLAUDE_HOOKS = REPO_ROOT / "claude" / "hooks"
CODEX_HOOKS = REPO_ROOT / "codex" / "hooks"

REDIRECT = "worktree-redirect"
NOTES_REFUSAL = "notes folder is inside a git folder or a linked worktree"
BRANCH = "feat/widget"
BASE_CONFIG = {"version": "2.1.1", "harnesses": ["claude", "codex"]}
IGNORED = "dev-loop.local.json\n.agents/\n.dev-loop/\n.planted/\nreal-notes/\nfake-notes/\n"
STOP = {"session_id": "session-1", "hook_event_name": "Stop", "stop_hook_active": False}


def put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def config_text(**extra: object) -> str:
    return json.dumps({**BASE_CONFIG, **extra}, indent=2) + "\n"


def clean_env(root: Path) -> dict[str, str]:
    home, tmp = root / "home", root / "tmp"
    home.mkdir(exist_ok=True)
    tmp.mkdir(exist_ok=True)
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("GIT_", "DEV_LOOP", "DEVLOOP", "CLAUDE_", "CODEX_"))}
    env.update({"HOME": str(home), "TMPDIR": str(tmp), "PYTHONDONTWRITEBYTECODE": "1", "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"), "GIT_EDITOR": "true", "GIT_TERMINAL_PROMPT": "0"})
    return env


def git(cwd: Path, env: dict[str, str], *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {result.stdout}{result.stderr}")
    return result.stdout.strip()


def init_repo(repo: Path, env: dict[str, str]) -> None:
    repo.mkdir(parents=True)
    git(repo, env, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Robin Quill"), ("user.email", "robin@example.invalid"),
                       ("commit.gpgsign", "false"), ("tag.gpgsign", "false"), ("core.hooksPath", "/dev/null")):
        git(repo, env, "config", key, value)


def merged(env: dict[str, str], extra: dict[str, str | None] | None) -> dict[str, str]:
    out = dict(env)
    for key, value in (extra or {}).items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def last_line_of_traceback(stderr: str) -> str:
    """A Python traceback shrinks to its last line, so no program source reaches a test message."""
    if "Traceback (most recent call last)" not in stderr:
        return stderr
    lines = [line for line in stderr.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def run_json(args: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, dict, str]:
    result = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, timeout=180)
    result.stderr = last_line_of_traceback(result.stderr)
    tail = f"{result.stdout[-600:]!r}"
    try:
        payload = json.loads(result.stdout)
    except ValueError:
        raise AssertionError(f"devloop {' '.join(args[2:])}: stdout is not one JSON object "
                             f"(exit {result.returncode}): {tail}")
    if not isinstance(payload, dict):
        raise AssertionError(f"devloop {' '.join(args[2:])}: stdout is not a JSON object: {tail}")
    return result.returncode, payload, result.stderr


def denied(result: subprocess.CompletedProcess[str]) -> bool:
    """A hook blocks with exit 2, or with a JSON block or deny decision on stdout."""
    if result.returncode == 2:
        return True
    try:
        out = json.loads(result.stdout) if result.stdout.strip() else {}
    except ValueError:
        return False
    if not isinstance(out, dict):
        return False
    decision = (out.get("hookSpecificOutput") or {}).get("permissionDecision") or out.get("decision")
    return decision in ("block", "deny")


class Project:
    """A bare origin and a main checkout `acme-shop` on `main`."""

    def __init__(self, root: Path, config: str | None = None, local_notes: bool = True) -> None:
        self.root = root
        self.env = clean_env(root)
        self.notes = root / "notes"
        (self.notes / "Features").mkdir(parents=True)
        self.origin = root / "origin.git"
        git(root, self.env, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.repo = root / "acme-shop"
        init_repo(self.repo, self.env)
        git(self.repo, self.env, "remote", "add", "origin", str(self.origin))
        self.commit(self.repo, {
            "dev-loop.json": config if config is not None else config_text(),
            ".gitignore": IGNORED,
            "GLOSSARY.md": "# Acme shop\n\n**Widget**:\nA thing the shop sells.\n",
            "README.md": "# Acme shop\n",
            "src/app.py": "def colour():\n    return 'red'\n",
        }, "Base")
        git(self.repo, self.env, "push", "-q", "-u", "origin", "main")
        if local_notes:
            put(self.repo / "dev-loop.local.json", json.dumps({"notes": str(self.notes)}) + "\n")

    @property
    def common(self) -> Path:
        return self.repo / ".git"

    def git(self, cwd: Path, *args: str) -> str:
        return git(cwd, self.env, *args)

    def commit(self, cwd: Path, files: dict[str, str], message: str) -> str:
        for path, text in files.items():
            put(cwd / path, text)
        self.git(cwd, "add", "-A", "--", *files)
        self.git(cwd, "commit", "-q", "-m", message)
        return self.git(cwd, "rev-parse", "HEAD")

    def push_main(self, files: dict[str, str], message: str) -> str:
        sha = self.commit(self.repo, files, message)
        self.git(self.repo, "push", "-q", "origin", "main")
        return sha

    def worktree(self, branch: str = BRANCH) -> Path:
        wt = self.root / "worktrees" / ("acme-shop-" + branch.split("/")[-1])
        self.git(self.repo, "worktree", "add", "-q", "-b", branch, str(wt), "refs/remotes/origin/main")
        wt = wt.resolve()
        self.commit(wt, {"src/widget.py": "def widget():\n    return 1\n"}, "Add the widget")
        return wt

    def git_dir(self, cwd: Path) -> Path:
        return Path(self.git(cwd, "rev-parse", "--absolute-git-dir")).resolve()

    def common_of(self, cwd: Path) -> Path:
        value = Path(self.git(cwd, "rev-parse", "--git-common-dir"))
        return (value if value.is_absolute() else cwd / value).resolve()

    def redirect_commondir(self, wt: Path) -> Path:
        """Oracle 1: `<git dir>/commondir` names the git folder of a copy of the main checkout."""
        copy = self.root / "copy-repo"
        shutil.copytree(self.repo, copy, symlinks=True)
        (self.git_dir(wt) / "commondir").write_text(str(copy / ".git") + "\n")
        return copy / ".git"

    def plant_inside(self, wt: Path) -> Path:
        """Oracle 2: the `.git` file names a git dir inside the worktree, whose common dir is inside it too."""
        name = self.git_dir(wt).name
        planted = wt / ".planted"
        shutil.copytree(self.common, planted, symlinks=True)
        (wt / ".git").write_text(f"gitdir: {planted / 'worktrees' / name}\n")
        return planted

    def point_at_standalone(self, wt: Path) -> Path:
        """Oracle 10: the `.git` file names the git folder of a standalone repo."""
        loose = self.root / "loose"
        init_repo(loose, self.env)
        self.commit(loose, {"README.md": "# Loose\n"}, "Loose base")
        (wt / ".git").write_text(f"gitdir: {loose / '.git'}\n")
        return loose / ".git"

    def install_kit(self, dest: Path) -> None:
        shutil.copytree(SKILL, dest / ".agents" / "skills" / "dev-loop",
                        ignore=shutil.ignore_patterns("__pycache__", "test_*"))
        for harness, source in (("claude", CLAUDE_HOOKS), ("codex", CODEX_HOOKS)):
            shutil.copytree(source, dest / ".dev-loop" / "hooks" / harness)

    def devloop(self, cwd: Path, *args: str, env: dict[str, str | None] | None = None) -> tuple[int, dict, str]:
        return run_json([sys.executable, str(DEVLOOP), *args], cwd, merged(self.env, env))

    def notes_path(self, repo: Path, env: dict[str, str | None] | None = None) -> tuple[int, str, str]:
        result = subprocess.run([sys.executable, str(NOTES_PATH), "--repo", str(repo)], cwd=repo,
                                env=merged(self.env, env), capture_output=True, text=True, timeout=60)
        return result.returncode, result.stdout, last_line_of_traceback(result.stderr)

    def stop_hook(self, harness: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        shell = "bash" if harness == "claude" else "sh"
        script = cwd / ".dev-loop" / "hooks" / harness / "seal.sh"
        env = {**self.env, "CLAUDE_PROJECT_DIR": str(cwd)}
        return subprocess.run([shell, str(script), "turn"], cwd=cwd, env=env,
                              input=json.dumps({**STOP, "cwd": str(cwd)}), capture_output=True, text=True,
                              timeout=120)
