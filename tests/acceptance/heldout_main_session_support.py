#!/usr/bin/env python3
"""Shared fixtures of the held-out tests for the main-session wall (spec: Held-out Wall Main Session).

Each test docstring names the `## Acceptance flows` items (F<n>) and `## Acceptance oracle` lines (O<n>) it checks.
Seams (the spec's): the kit source hooks `claude/hooks/deny-acceptance-to-subagents.sh` (run with `bash`) and
`codex/hooks/acceptance-wall.sh` (run with `sh`, `KIT_ROOT` and `KIT_MAIN` the main checkout, as the Codex kit copy
head sets them), fed PreToolUse JSON on stdin (exit code and stderr); `devloop.py search-wall` and `review-save`
stdout JSON. Every name in the scratch repos is invented.

Fixture (the oracle fixture): a scratch repo `acme-gizmos`, branch `main` with `dev-loop.json`
(`commands.acceptance` `make acceptance`, `commands.acceptance_failed` `make acceptance-failed`), `src/app.py`,
`docs/plan.md`, `scripts/acceptance.sh`, `tests/acceptance/test_x.py` and the kit CLI (a copy of the kit source
`skill/` at `.agents/skills/dev-loop`); `refs/remotes/origin/main` at `main`. Linked worktrees beside the main
checkout: `wt` on `feat/x`, `rel` on `release/v1.2.3`.

Fixture choices the spec leaves open:
- The Claude main session runs with `$CLAUDE_PROJECT_DIR` the main checkout (an `EnterWorktree` session), unless a
  test names another value; the Codex hooks run with no `$CLAUDE_PROJECT_DIR`.
- A Claude `Monitor` call has the input `{"command": <command>}`.
- An open call: exit 0 and no `Blocked:` text. "No run deny": no run line on stderr.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

# core.fsmonitor in a user or repo config starts a daemon in every throwaway repo these tests make.
# The override wins over every config file, appends to the caller's GIT_CONFIG_* entries, skips if already set.
_GIT_CONFIG_COUNT = int(os.environ.get("GIT_CONFIG_COUNT", "0"))
if not any(
    os.environ.get(f"GIT_CONFIG_KEY_{i}") == "core.fsmonitor" and os.environ.get(f"GIT_CONFIG_VALUE_{i}") == "false"
    for i in range(_GIT_CONFIG_COUNT)
):
    os.environ.update({
        f"GIT_CONFIG_KEY_{_GIT_CONFIG_COUNT}": "core.fsmonitor",
        f"GIT_CONFIG_VALUE_{_GIT_CONFIG_COUNT}": "false",
        "GIT_CONFIG_COUNT": str(_GIT_CONFIG_COUNT + 1),
    })

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL = REPO_ROOT / "skill"
DEVLOOP = SKILL / "scripts" / "devloop.py"
CLAUDE_HOOKS = REPO_ROOT / "claude" / "hooks"
CODEX_HOOKS = REPO_ROOT / "codex" / "hooks"
KIT_VERSION = json.loads((REPO_ROOT / "package.json").read_text())["version"]

NET = "deny-acceptance-to-subagents.sh"
CODEX_WALL = "acceptance-wall.sh"
KIT_CLI = ".agents/skills/dev-loop/scripts/devloop.py"
HELD_OUT = "tests/acceptance"
SUITE_FILE = f"{HELD_OUT}/test_x.py"
D = f"python3 {KIT_CLI}"

# D8.
READ_LINE = ("Blocked: held-out suite. In a feature worktree the main session reads tests/acceptance only after the "
             "first Stage 6 review table (review-save). Build from the spec, not the tests.")
MAIN_RUN_LINE = ("Blocked: held-out suite run. In a feature worktree the main session runs the suite only after the "
                 "first Stage 6 review table (review-save).")
SUB_RUN_LINE = ("Blocked: held-out suite run. Only the controller runs the acceptance suite, at Stage 6. "
                "Stop and report the run you need.")
SEARCH_LINE = ("Blocked: this search reaches the held-out suite tests/acceptance. Search the source folders by name "
               "(grep -rn <name> src lib, Grep path src), or exclude the suite (grep --exclude-dir=acceptance, "
               "rg -g '!tests/acceptance/**', git grep <name> -- . ':!tests/acceptance', "
               "find . -path ./tests/acceptance -prune -o ..., Grep glob !tests/acceptance/**).")
GUARD_LINE = "Blocked: guard error: search check failed"
RUN_LINES = (MAIN_RUN_LINE, SUB_RUN_LINE)

HEADER_TABLE = "| file | line | finding | class | verdict |\n| --- | --- | --- | --- | --- |\n"
ALLOW_STUB = "#!/usr/bin/env python3\nprint('{\"deny\": false, \"reason\": null}')\n"

# The read set (O1): the Bash and Monitor commands.
READ_COMMANDS = (
    f"cat {SUITE_FILE}",
    f"head -5 {SUITE_FILE}",
    "cd tests && cat acceptance/test_x.py",
    "cat tests/*/test_x.py",
    f"grep -n make {SUITE_FILE}",
    f"python3 {SUITE_FILE}",
    f"cp {SUITE_FILE} /tmp/x",
)
# The run set.
RUN_SET = (
    "make acceptance",
    "make acceptance-failed",
    "make -C . acceptance",
    "env CI=1 make acceptance",
    'bash -c "make acceptance"',
    f"{D} acceptance",
    f"{D} logged --name acceptance-run -- {D} acceptance --failed",
    "scripts/acceptance.sh",
    "bash scripts/acceptance.sh",
)
# O4: no run.
NOT_RUNS = ("make test", "make acceptance-report", f"{D} gate --summary")
COMMIT_WITH_SUITE_PATH = 'git commit -m "fix tests/acceptance/test_x.py name"'

Call = tuple[str, dict]


def bash(command: str) -> Call:
    return ("Bash", {"command": command})


def monitor(command: str) -> Call:
    return ("Monitor", {"command": command})


def read_set(cwd: Path) -> list[Call]:
    """O1: the Claude read set, its absolute `Read` under `cwd`."""
    calls: list[Call] = [("Read", {"file_path": SUITE_FILE}), ("Read", {"file_path": str(cwd / SUITE_FILE)}),
                         ("Grep", {"pattern": "make", "path": HELD_OUT}), ("Glob", {"pattern": f"{HELD_OUT}/*.py"})]
    for command in READ_COMMANDS:
        calls += [bash(command), monitor(command)]
    return calls


SEARCH_DENIED: list[Call] = [("Grep", {"pattern": "make"}), ("Glob", {"pattern": "**/*.py"}), bash("grep -rn make .")]
SEARCH_OPEN: list[Call] = [bash("grep -rn --exclude-dir=acceptance make .")]
RUN_CALLS: list[Call] = [bash(command) for command in RUN_SET]
NOT_RUN_CALLS: list[Call] = [bash(command) for command in NOT_RUNS]
# O2: no read.
OTHER_TEXT: list[Call] = [
    bash(COMMIT_WITH_SUITE_PATH),
    bash(f'{D} decide --kind discovery --what "tests/acceptance/test_x.py is slow" --why x --evidence y'),
    bash("echo tests/acceptance"),
    bash("grep -n tests/acceptance/ docs/plan.md"),
    ("Grep", {"pattern": "tests/acceptance/", "path": "docs/plan.md"}),
    ("Read", {"file_path": "src/app.py"}),
    bash("cat src/app.py"),
    bash("cat scripts/acceptance.sh"),
]


def every_call(cwd: Path) -> list[Call]:
    """The calls of O1, O3 and O4."""
    return read_set(cwd) + SEARCH_DENIED + SEARCH_OPEN + RUN_CALLS + NOT_RUN_CALLS


def label(call: Call) -> str:
    return f"{call[0]} {json.dumps(call[1])}"


def put(path: Path, text: str = "", executable: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if executable:
        path.chmod(0o755)


def config_text(commands: dict | None) -> str:
    data: dict = {"version": KIT_VERSION, "harnesses": ["claude", "codex"]}
    if commands is not None:
        data["commands"] = commands
    return json.dumps(data, indent=2) + "\n"


BASE_COMMANDS = {"acceptance": "make acceptance", "acceptance_failed": "make acceptance-failed"}


class Project(unittest.TestCase):
    """The oracle fixture: main checkout `acme-gizmos` on `main`, linked worktrees `wt` and `rel`."""

    KIT = True

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="heldout-main-session-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        home, scratch, notes = self.root / "home", self.root / "tmp", self.root / "notes"
        for folder in (home, scratch, notes):
            folder.mkdir()
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("DEV_LOOP", "DEVLOOP", "CLAUDE", "CODEX", "KIT_"))
                    and key not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX")}
        self.env.update(HOME=str(home), TMPDIR=str(scratch), DEV_LOOP_NOTES=str(notes), GIT_CONFIG_NOSYSTEM="1",
                        GIT_EDITOR="true", GIT_TERMINAL_PROMPT="0", PYTHONDONTWRITEBYTECODE="1")
        self.main = self.root / "acme-gizmos"
        self.main.mkdir()
        self.git(self.main, "init", "-q", "-b", "main")
        for key, value in (("user.name", "Robin Quill"), ("user.email", "robin@example.invalid"),
                           ("commit.gpgsign", "false"), ("tag.gpgsign", "false"), ("core.hooksPath", "/dev/null")):
            self.git(self.main, "config", key, value)
        files = {
            "dev-loop.json": config_text(BASE_COMMANDS),
            "README.md": "# Acme gizmos\n",
            "src/app.py": "def make(n):\n    return n + 1\n",
            "docs/plan.md": "# Plan\n\n1. Fix make in src/app.py; tests/acceptance/ holds the held-out suite.\n",
            SUITE_FILE: "from app import make\n\n\ndef test_make():\n    assert make(1) == 2\n",
        }
        for path, text in files.items():
            put(self.main / path, text)
        put(self.main / "scripts" / "acceptance.sh", "#!/bin/sh\necho held-out suite\n", executable=True)
        if self.KIT:
            shutil.copytree(SKILL, self.main / ".agents" / "skills" / "dev-loop",
                            ignore=shutil.ignore_patterns("__pycache__", "test_*"))
            for harness, source in (("claude", CLAUDE_HOOKS), ("codex", CODEX_HOOKS)):
                shutil.copytree(source, self.main / ".dev-loop" / "hooks" / harness)
        self.git(self.main, "add", "-A")
        self.git(self.main, "commit", "-q", "-m", "Base")
        self.git(self.main, "update-ref", "refs/remotes/origin/main", "refs/heads/main")
        self.wt = self.worktree("wt", "feat/x")
        self.rel = self.worktree("rel", "release/v1.2.3")

    # Git

    def git(self, cwd: Path, *args: str, check: bool = True) -> str:
        done = subprocess.run(["git", *args], cwd=cwd, env=self.env, capture_output=True, text=True, timeout=120)
        if check and done.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} failed in {cwd}: {done.stdout}{done.stderr}")
        return done.stdout.strip()

    def worktree(self, name: str, branch: str, base: str = "main") -> Path:
        path = self.root / name
        self.git(self.main, "worktree", "add", "-q", "-b", branch, str(path), base)
        return path

    def git_dir(self, cwd: Path) -> Path:
        return Path(self.git(cwd, "rev-parse", "--absolute-git-dir"))

    def commit(self, cwd: Path, files: dict[str, str | None], message: str) -> None:
        """A commit in the checkout `cwd`: each file written, or removed when None."""
        for path, text in files.items():
            if text is None:
                self.git(cwd, "rm", "-q", "--", path)
            else:
                put(cwd / path, text)
                self.git(cwd, "add", "--", path)
        self.git(cwd, "commit", "-q", "-m", message)

    def main_config(self, commands: dict | None, raw: str | None = None) -> None:
        """The `dev-loop.json` of `main` and of `origin/main` (the main ref)."""
        self.commit(self.main, {"dev-loop.json": raw if raw is not None else config_text(commands)},
                    "Set the dev-loop.json")
        self.git(self.main, "update-ref", "refs/remotes/origin/main", "refs/heads/main")

    # The marker

    def review_save(self, cwd: Path, *args: str, stdin: str = "") -> dict:
        done = subprocess.run([sys.executable, str(DEVLOOP), "review-save", *args], cwd=cwd, input=stdin,
                              env=self.env, capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout[-800:] + done.stderr[-800:])
        return json.loads(done.stdout)

    def after(self, cwd: Path) -> None:
        """"After": `review-save --reviewer code-review` in `cwd` with a header-only table."""
        out = self.review_save(cwd, "--reviewer", "code-review", stdin=HEADER_TABLE)
        self.assertEqual(out.get("findings"), 0, out)
        self.assertTrue((self.git_dir(cwd) / "dev-loop" / "review" / "code-review.md").is_file(), out)

    # Hooks

    @staticmethod
    def payload(call: Call, cwd: Path, agent: str | None) -> dict:
        tool, tool_input = call
        payload = {"session_id": "session-1", "cwd": str(cwd), "hook_event_name": "PreToolUse",
                   "tool_name": tool, "tool_input": tool_input}
        if agent is not None:
            payload.update({"agent_id": f"agent-{agent}", "agent_type": agent})
        return payload

    def claude(self, call: Call, cwd: Path, agent: str | None = None,
               project_dir: Path | None | bool = True) -> subprocess.CompletedProcess[str]:
        """`deny-acceptance-to-subagents.sh`; `project_dir` True: the main checkout, None or False: unset."""
        env = dict(self.env)
        if project_dir is True:
            env["CLAUDE_PROJECT_DIR"] = str(self.main)
        elif isinstance(project_dir, Path):
            env["CLAUDE_PROJECT_DIR"] = str(project_dir)
        return subprocess.run(["bash", str(CLAUDE_HOOKS / NET)], cwd=cwd, env=env,
                              input=json.dumps(self.payload(call, cwd, agent)), capture_output=True, text=True,
                              timeout=120)

    def codex(self, call: Call, cwd: Path, agent: str | None = None) -> subprocess.CompletedProcess[str]:
        """`acceptance-wall.sh`, its kit copy the main checkout."""
        env = {**self.env, "KIT_ROOT": str(self.main), "KIT_MAIN": str(self.main)}
        return subprocess.run(["sh", str(CODEX_HOOKS / CODEX_WALL)], cwd=cwd, env=env,
                              input=json.dumps(self.payload(call, cwd, agent)), capture_output=True, text=True,
                              timeout=120)

    def search_wall(self, call: Call, cwd: Path, agent: str | None = None) -> dict:
        env = {**self.env, "CLAUDE_PROJECT_DIR": str(self.main)}
        done = subprocess.run([sys.executable, str(DEVLOOP), "search-wall"], cwd=cwd, env=env,
                              input=json.dumps(self.payload(call, cwd, agent)), capture_output=True, text=True,
                              timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout[-800:] + done.stderr[-800:])
        out = json.loads(done.stdout)
        self.assertIsInstance(out, dict, done.stdout)
        return out

    def batch(self, calls: list[Call],
              run: Callable[[Call], subprocess.CompletedProcess[str]]) -> list[tuple[Call, subprocess.CompletedProcess[str]]]:
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [(call, pool.submit(run, call)) for call in calls]
            return [(call, future.result()) for call, future in futures]

    # Assertions

    def expect(self, oracle: str, results: list[tuple[Call, subprocess.CompletedProcess[str]]],
               line: str | None, where: str = "") -> None:
        """Each call denied with exit 2 and exactly `line` on stderr; `line` None: each call open."""
        for call, result in results:
            with self.subTest(oracle=oracle, where=where, call=label(call)):
                detail = f"exit {result.returncode}: {result.stdout[-400:]!r} {result.stderr[-400:]!r}"
                if line is None:
                    self.assertEqual(result.returncode, 0, detail)
                    self.assertNotIn("Blocked", result.stdout + result.stderr, detail)
                else:
                    self.assertEqual((result.returncode, result.stderr.strip()), (2, line), detail)

    def expect_no_run_deny(self, oracle: str, results: list[tuple[Call, subprocess.CompletedProcess[str]]],
                           where: str = "") -> None:
        for call, result in results:
            with self.subTest(oracle=oracle, where=where, call=label(call)):
                for line in RUN_LINES:
                    self.assertNotIn(line, result.stderr, f"exit {result.returncode}: {result.stderr[-400:]!r}")

    def expect_main_session_walled(self, oracle: str, cwd: Path, where: str = "", **kw) -> None:
        """O1 and O4 in `cwd`: the read set denied with the read line, the run set with the main run line."""
        def run(call: Call) -> subprocess.CompletedProcess[str]:
            return self.claude(call, cwd, **kw)

        self.expect(oracle, self.batch(read_set(cwd), run), READ_LINE, where)
        self.expect(oracle, self.batch(RUN_CALLS, run), MAIN_RUN_LINE, where)

    def expect_main_session_open(self, oracle: str, cwd: Path, where: str = "") -> None:
        """Every call of O1, O3 and O4 in `cwd`: exit 0."""
        self.expect(oracle, self.batch(every_call(cwd), lambda call: self.claude(call, cwd)), None, where)


def stub_cli(top: Path, text: str) -> None:
    """The kit CLI under `top` replaced by `text`."""
    put(top / KIT_CLI, text, executable=True)


def quoted(path: Path) -> str:
    return shlex.quote(str(path))


def near(a: str, b: str, span: int = 600) -> re.Pattern[str]:
    """`a` and `b` within `span` characters of each other, either order, case-insensitive."""
    return re.compile(rf"(?:{a})[\s\S]{{0,{span}}}(?:{b})|(?:{b})[\s\S]{{0,{span}}}(?:{a})", re.IGNORECASE)
