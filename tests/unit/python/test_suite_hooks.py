"""The suite walls through the hooks: Claude `deny-acceptance-to-subagents.sh` and Codex `acceptance-wall.sh` (main session read, run and search walls, subagent run wall)."""

from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from test_devloop import git, put
from test_search_hooks import GUARD, run_wall
from test_search_wall import D8, HELD, search_repo
from test_suite_wall import (D, MAIN_RUN, READ, READ_SET, RUN_SET, SUBAGENT_RUN, rebasing, save_review,
                             worktree_repo)

CLAUDE_WALL = ("bash", "claude/hooks/deny-acceptance-to-subagents.sh")
CODEX_WALL = ("sh", "codex/hooks/acceptance-wall.sh")
OK = (0, "")
SEARCH_CALLS = [("Grep", {"pattern": "make"}), ("Glob", {"pattern": "**/*.py"}), ("Bash", {"command": "grep -rn make ."})]
OPEN_CALLS = [("Bash", {"command": c}) for c in ("make test", "make acceptance-report", "cat scripts/acceptance.sh",
                                                  f"{D} gate --summary", "grep -rn --exclude-dir=acceptance make .")]
OPEN_READS = [("Read", {"file_path": "src/app.py"}), ("Bash", {"command": "cat src/app.py"}),
              ("Bash", {"command": f"echo {HELD}"})]


def refusal(line: str) -> tuple[int, str]:
    return 2, line + "\n"


def bare_repos(root: Path, *, main_worktree: bool = True, main_cli: bool = True) -> Path:
    seed = worktree_repo(root / "seed")["main"]
    bare = root / "bare.git"
    git(seed, "clone", "-q", "--bare", str(seed), str(bare))
    if main_worktree:
        git(bare, "worktree", "add", "-q", str(root / "bmain"), "main")
        if not main_cli:
            (root / "bmain" / ".agents" / "skills" / "dev-loop" / "scripts").unlink()
    git(bare, "worktree", "add", "-q", "-b", "feat/bare", str(root / "bfeat"), "main")
    return root / "bfeat"


def bare_rows(wall: tuple[str, ...], root: Path, env: dict) -> list[tuple]:
    no_main = refusal(GUARD.rstrip("\n") + ": no worktree of main holds the kit")
    rows = []
    for name, kwargs, expected in (("ok", {}, OK), ("no-main", {"main_worktree": False}, no_main),
                                   ("no-cli", {"main_cli": False}, no_main)):
        feat = bare_repos(root / name, **kwargs)
        for caller, command in (({"agent_id": "a", "agent_type": "implementer"}, "ls src"), ({}, "git status")):
            rows.append((wall, caller, "Bash", {"command": command}, feat, env, expected))
    return rows


def check(case: unittest.TestCase, rows: list[tuple]) -> None:
    calls = [(wall, {**caller, "cwd": str(cwd), "tool_name": tool, "tool_input": tool_input}, env)
             for wall, caller, tool, tool_input, cwd, env, _ in rows]
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda call: run_wall(*call), calls))
    for (wall, caller, tool, tool_input, cwd, env, expected), result in zip(rows, results):
        with case.subTest(caller=caller.get("agent_type", "main"), tool=tool, tool_input=tool_input, cwd=str(cwd)):
            case.assertEqual((result.returncode, result.stderr), expected)


class ClaudeSuiteWallTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.repos = worktree_repo(self.tmp / "repos")
        self.wt, self.main = self.repos["wt"], self.repos["main"]
        self.env = {"HOME": str(self.tmp), "CLAUDE_PROJECT_DIR": str(self.main)}

    def rows(self, calls: list[tuple], cwd: Path, expected: tuple[int, str], caller: dict | None = None,
             env: dict | None = None) -> list[tuple]:
        return [(CLAUDE_WALL, caller or {}, tool, tool_input, cwd, env or self.env, expected) for tool, tool_input in calls]

    def test_slow_main_session_walls(self) -> None:
        rows = self.rows(READ_SET, self.wt, refusal(READ)) + self.rows(SEARCH_CALLS, self.wt, refusal(D8))
        rows += self.rows(RUN_SET, self.wt, refusal(MAIN_RUN)) + self.rows(OPEN_CALLS + OPEN_READS, self.wt, OK)
        check(self, rows)

    def test_slow_after_the_marker_and_open_checkouts(self) -> None:
        save_review(self.wt)
        calls = READ_SET + SEARCH_CALLS + RUN_SET
        rows = self.rows(calls, self.wt, OK)
        for name in ("main", "scratch", "plain", "rel"):
            rows += self.rows(calls[::4], self.repos[name], OK)
        check(self, rows)
        blocked = run_wall(CLAUDE_WALL, {"cwd": str(self.wt), "tool_name": "Write",
                                         "tool_input": {"file_path": f"{HELD}/test_x.py", "content": "x"}}, self.env)
        self.assertEqual(blocked.returncode, 2)

    def test_marker_names_and_rebase(self) -> None:
        git_dir = Path(git(self.wt, "rev-parse", "--absolute-git-dir").strip()) / "dev-loop"
        put(git_dir / "review-done")
        put(git_dir / "review" / "notes.txt")
        calls = [READ_SET[0], READ_SET[3], RUN_SET[0], RUN_SET[2]]
        walled = self.rows(calls[:2], self.wt, refusal(READ)) + self.rows(calls[2:], self.wt, refusal(MAIN_RUN))
        check(self, walled)
        rebasing(self.wt)
        check(self, walled)

    def test_slow_subagent_run_wall(self) -> None:
        rows = []
        for agent in ("implementer", "general-purpose"):
            for name in ("wt", "main"):
                caller = {"agent_id": "a", "agent_type": agent}
                rows += self.rows(RUN_SET, self.repos[name], refusal(SUBAGENT_RUN), caller)
                rows += self.rows(OPEN_CALLS[:4], self.repos[name], OK, caller)
        check(self, rows)
        tester = {"agent_id": "a", "agent_type": "spec-tester"}
        for tool, tool_input in RUN_SET[:2]:
            result = run_wall(CLAUDE_WALL, {**tester, "cwd": str(self.wt), "tool_name": tool, "tool_input": tool_input}, self.env)
            self.assertNotIn(SUBAGENT_RUN, result.stderr)

    def test_main_checkout_cli_copy(self) -> None:
        scripts = self.wt / ".agents" / "skills" / "dev-loop" / "scripts"
        scripts.unlink()
        put(scripts / "devloop.py", 'print(\'{"deny": false, "reason": null}\')\n')
        rows = []
        for env in (self.env, {**self.env, "CLAUDE_PROJECT_DIR": str(self.wt)}):
            rows += self.rows([("Bash", {"command": f"cat {HELD}/test_x.py"}), ("Read", {"file_path": f"{HELD}/test_x.py"})],
                              self.wt, refusal(READ), env=env)
        rows += self.rows([("Bash", {"command": f"cat {self.main}/{HELD}/test_x.py"}),
                           ("Read", {"file_path": f"{self.main}/{HELD}/test_x.py"})], self.wt, refusal(READ))
        check(self, rows)

    def test_slow_bare_repository_main_worktree(self) -> None:
        check(self, bare_rows(CLAUDE_WALL, self.tmp, {"HOME": str(self.tmp)}))

    def test_fail_closed(self) -> None:
        implementer = {"agent_id": "a", "agent_type": "implementer"}
        env = {"HOME": str(self.tmp)}
        rows = []
        broken = {"no-cli": None, "stub-exit": "stub-exit", "stub-text": "stub-text"}
        for name, cli in broken.items():
            repo = search_repo(self.tmp / name, cli=cli)
            rows += self.rows([("Bash", {"command": "grep -rn make ."}), ("Bash", {"command": "cat src/app.py"})], repo,
                              (2, GUARD), implementer, env)
        no_cli = self.tmp / "no-cli"
        result = run_wall(CLAUDE_WALL, {**implementer, "cwd": str(no_cli), "tool_name": "Bash",
                                        "tool_input": {"command": f"cat {HELD}/test_x.py"}}, env)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("search check failed", result.stderr)
        check(self, rows)


class CodexSuiteWallTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.repos = worktree_repo(self.tmp / "repos")
        self.wt, self.main = self.repos["wt"], self.repos["main"]
        self.env = {"HOME": str(self.tmp)}

    def rows(self, commands: list[str], cwd: Path, expected: tuple[int, str], caller: dict | None = None,
             env: dict | None = None) -> list[tuple]:
        return [(CODEX_WALL, caller or {}, "Bash", {"command": c}, cwd, env or self.env, expected) for c in commands]

    def test_slow_main_session(self) -> None:
        reads = [f"cat {HELD}/test_x.py", "rg make", "make acceptance", f'git commit -m "fix {HELD}/test_x.py name"']
        expected = [refusal(READ), refusal(D8), refusal(MAIN_RUN), OK]
        rows = [row for command, outcome in zip(reads, expected) for row in self.rows([command], self.wt, outcome)]
        for name in ("main", "rel"):
            rows += self.rows(reads, self.repos[name], OK)
        check(self, rows)
        save_review(self.wt)
        check(self, self.rows(reads, self.wt, OK))

    def test_slow_codex_subagent_run_wall(self) -> None:
        run =[tool_input["command"] for tool, tool_input in RUN_SET if tool == "Bash"]
        rows = []
        for agent in ("implementer", "task_reviewer"):
            for name in ("wt", "main"):
                caller = {"agent_id": "a", "agent_type": agent}
                rows += self.rows(run, self.repos[name], refusal(SUBAGENT_RUN), caller)
                rows += self.rows(["make test"], self.repos[name], OK, caller)
        check(self, rows)
        tester = {"agent_id": "a", "agent_type": "spec_tester"}
        for command in run[:2]:
            result = run_wall(CODEX_WALL, {**tester, "cwd": str(self.wt), "tool_name": "Bash",
                                           "tool_input": {"command": command}}, self.env)
            self.assertNotIn(SUBAGENT_RUN, result.stderr)

    def test_slow_bare_repository_main_worktree(self) -> None:
        check(self, bare_rows(CODEX_WALL, self.tmp, self.env))

    def test_fail_closed(self) -> None:
        implementer = {"agent_id": "a", "agent_type": "implementer"}
        rows = []
        for name, cli in {"no-cli": None, "stub-exit": "stub-exit", "stub-text": "stub-text"}.items():
            repo = search_repo(self.tmp / name, cli=cli)
            commands = ["cat src/app.py"] + ([] if cli is None else ["grep -rn make ."])
            rows += self.rows(commands, repo, (2, GUARD), implementer)
        check(self, rows)


if __name__ == "__main__":
    unittest.main()
