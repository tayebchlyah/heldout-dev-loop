"""The worktree wall: an edit of a file in a feature worktree from another checkout."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path

from support import CLAUDE_HOOKS, git_in, write


class WorktreeWallTests(unittest.TestCase):
    """An edit into a feature worktree is denied unless the session cwd is in that worktree."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.main = self.root / "main"
        write(self.main / "dev-loop.json", "{}\n")
        write(self.main / "docs" / "d.txt", "d\n")
        git_in(self.root, "init", "-q", str(self.main))
        git_in(self.main, "add", "-A")
        git_in(self.main, "commit", "-q", "-m", "base")
        self.marker = self.root / "marker"
        self.wt = {}
        for name, branch, path in [("x", "feat/x", self.main / ".claude" / "worktrees" / "x"),
                                   ("y", "feat/y", self.root / "y"), ("scratch", "scratch", self.root / "scratch"),
                                   ("release", "release/v1.2.0", self.root / "release"),
                                   ("odd", "feat/z", self.root / f"z $(touch {self.marker}) `b` 'q\" end")]:
            git_in(self.main, "worktree", "add", "-q", "-b", branch, str(path))
            self.wt[name] = path
        other = self.root / "other"
        git_in(self.root, "init", "-q", str(other))
        write(other / "a.txt", "a\n")
        git_in(other, "add", "-A")
        git_in(other, "commit", "-q", "-m", "base")
        self.wt["other"] = self.root / "other-x"
        git_in(other, "worktree", "add", "-q", "-b", "feat/x", str(self.wt["other"]))
        (self.main / "link").symlink_to(self.wt["x"])
        write(self.wt["x"] / "a.txt", "a\n")
        (self.main / "flink").symlink_to(self.wt["x"] / "a.txt")
        (self.wt["x"] / "sub").mkdir()

    def run_wall(self, stdin: str, env: dict | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["/bin/bash", str(CLAUDE_HOOKS / "worktree-wall.sh")], input=stdin, text=True,
                              capture_output=True, check=False, env=env, cwd=self.root, timeout=10)

    def edit(self, cwd: object, target: object, tool: str = "Edit", key: str = "file_path") -> str:
        return json.dumps({"cwd": str(cwd), "tool_name": tool, "tool_input": {key: str(target)}})

    def assert_quiet(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)

    def test_denies_from_another_cwd(self) -> None:
        x = self.wt["x"]
        cases = [(self.edit(self.main, x / "a.txt"), x), (self.edit(self.wt["y"], x / "a.txt"), x),
                 (self.edit(self.main, x / "new" / "dir" / "f.txt", "Write"), x),
                 (self.edit(self.main, x / "n.ipynb", "NotebookEdit", "notebook_path"), x),
                 (self.edit(self.main, ".claude/worktrees/x/a.txt"), x),
                 (self.edit(self.main, self.main / "link" / "a.txt"), x),
                 (self.edit(self.main, f"{self.main}/docs/../.claude/worktrees/x/a.txt"), x),
                 (self.edit(self.main, self.wt["odd"] / "a.txt"), self.wt["odd"]),
                 (self.edit(self.main, f"{self.main}/nope/../.claude/worktrees/x/a.txt", "Write"), x),
                 (self.edit(self.main, self.main / "flink"), x),
                 (self.edit(self.main, f"{self.main}/nope/../flink", "Write"), x),
                 (self.edit(self.main, f"{self.main}/link/../flink", "Write"), x),
                 (self.edit(self.root / "gone", x / "a.txt"), x)]
        for stdin, worktree in cases:
            with self.subTest(stdin=stdin):
                result = self.run_wall(stdin)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), {"hookSpecificOutput": {
                    "hookEventName": "PreToolUse", "permissionDecision": "deny",
                    "permissionDecisionReason": f"EnterWorktree {worktree} first: Stages 3 to 7 run with the session "
                                                "cwd in the feature worktree."}})
        self.assertFalse(self.marker.exists())

    def test_allows(self) -> None:
        x = self.wt["x"]
        cases = [self.edit(x, x / "a.txt"), self.edit(x / "sub", x / "a.txt"),
                 self.edit(self.main, self.main / "docs" / "d.txt"), self.edit(self.main, self.root / "loose.txt"),
                 self.edit(self.main, self.wt["scratch"] / "a.txt"), self.edit(self.main, self.wt["other"] / "a.txt"),
                 self.edit(self.main, self.wt["release"] / "a.txt")]
        for stdin in cases:
            with self.subTest(stdin=stdin):
                self.assert_quiet(self.run_wall(stdin))

    def test_rebase_stopped_on_a_conflict_keeps_the_wall(self) -> None:
        write(self.main / "c.txt", "main\n")
        git_in(self.main, "add", "-A")
        git_in(self.main, "commit", "-q", "-m", "main")
        for name in ("x", "release"):
            write(self.wt[name] / "c.txt", name + "\n")
            git_in(self.wt[name], "add", "-A")
            git_in(self.wt[name], "commit", "-q", "-m", name)
        for backend in ("--merge", "--apply"):
            for name, denied in (("x", True), ("release", False)):
                with self.subTest(backend=backend, worktree=name):
                    wt = self.wt[name]
                    stopped = subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "rebase",
                                              backend, "main"], cwd=wt, capture_output=True, text=True)
                    self.assertNotEqual(stopped.returncode, 0, stopped.stdout)
                    result = self.run_wall(self.edit(self.main, wt / "c.txt"))
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout or "{}").get("hookSpecificOutput", {}).get(
                        "permissionDecision"), "deny" if denied else None)
                    git_in(wt, "rebase", "--abort")

    def test_fails_open(self) -> None:
        envs = {}
        for name, tools in (("no_jq", ("git", "cat")), ("no_git", ("jq", "cat"))):
            bins = self.root / name
            bins.mkdir()
            for tool in tools:
                (bins / tool).symlink_to(shutil.which(tool))
            envs[name] = {**os.environ, "PATH": str(bins)}
        target = {"tool_name": "Edit", "tool_input": {"file_path": str(self.wt["x"] / "a.txt")}}
        cases = [("{", None), (json.dumps(target), None),
                 (json.dumps({"cwd": str(self.main), "tool_name": "Edit", "tool_input": {}}), None),
                 (json.dumps({"cwd": str(self.main), "tool_name": "Edit", "tool_input": {"file_path": 7}}), None),
                 (self.edit(self.main, self.wt["x"] / "a.txt"), envs["no_jq"]),
                 (self.edit(self.main, self.wt["x"] / "a.txt"), envs["no_git"])]
        for stdin, env in cases:
            with self.subTest(stdin=stdin, env=bool(env)):
                self.assert_quiet(self.run_wall(stdin, env))

    def test_ends_on_odd_paths(self) -> None:
        gone = self.root / "gone"
        gone.mkdir()
        gone.rmdir()
        cases = [self.edit(self.main, f"/nonexistent-{uuid.uuid4()}/a/b/c.txt"), self.edit(".", "a/b.txt"),
                 self.edit(gone, self.root / "loose.txt")]
        for stdin in cases:
            with self.subTest(stdin=stdin):
                self.assert_quiet(self.run_wall(stdin))
