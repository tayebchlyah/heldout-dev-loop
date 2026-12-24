#!/usr/bin/env python3
"""Tests for `search-wall` as the decider of the four held-out suite rules (`seal.suite_wall`, D1, D2, D7 to D9)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_devloop import DEVLOOP, git, put
from test_search_wall import D8, HELD
from test_seal_hooks import ROOT

from seal.suite_wall import (COLLECT_BLOCK, COPY_BLOCK, GIT_BLOCK, MAIN_RUN_BLOCK, NOT_OBJECT, READ_BLOCK, SUBAGENT_READ_BLOCK,  # noqa: E402
                             SUBAGENT_RUN_BLOCK, decide)

READ = READ_BLOCK
MAIN_RUN = MAIN_RUN_BLOCK
SUBAGENT_RUN = SUBAGENT_RUN_BLOCK
D = "python3 .agents/skills/dev-loop/scripts/devloop.py"
CONFIG = {"version": "3.0.0", "commands": {"acceptance": "make acceptance", "acceptance_failed": "make acceptance-failed"}}
READ_COMMANDS = (f"cat {HELD}/test_x.py", f"head -5 {HELD}/test_x.py", f"cd tests && cat acceptance/test_x.py",
                 "cat tests/*/test_x.py", f"grep -n make {HELD}/test_x.py", f"python3 {HELD}/test_x.py",
                 f"cp {HELD}/test_x.py /tmp/x")
READ_SET = [("Read", {"file_path": f"{HELD}/test_x.py"}), ("Grep", {"pattern": "make", "path": HELD}),
            ("Glob", {"pattern": f"{HELD}/*.py"})] + [(tool, {"command": c}) for c in READ_COMMANDS for tool in ("Bash", "Monitor")]
RUN_COMMANDS = ("make acceptance", "make acceptance-failed", "make -C . acceptance", "env CI=1 make acceptance",
                'bash -c "make acceptance"', f"{D} acceptance", f"{D} logged --name acceptance-run -- {D} acceptance --failed",
                "scripts/acceptance.sh", "bash scripts/acceptance.sh")
RUN_SET = [(tool, {"command": c}) for c in RUN_COMMANDS for tool in ("Bash", "Monitor")]
OPEN_CALLS = [("Read", {"file_path": "src/app.py"}), ("Bash", {"command": "cat src/app.py"}),
              ("Bash", {"command": "cat scripts/acceptance.sh"}), ("Bash", {"command": "make test"}),
              ("Bash", {"command": "make acceptance-report"}), ("Bash", {"command": f"{D} gate --summary"}),
              ("Grep", {"pattern": f"{HELD}/", "path": "docs/plan.md"}),
              ("Bash", {"command": f'git commit -m "fix {HELD}/test_x.py name"'}),
              ("Bash", {"command": f'{D} decide --kind discovery --what "{HELD}/test_x.py is slow" --why x --evidence y'}),
              ("Bash", {"command": f"echo {HELD}"}), ("Bash", {"command": f"grep -n {HELD}/ docs/plan.md"})]
SEARCH_CALLS = [("Bash", {"command": "grep -rn make ."}), ("Grep", {"pattern": "make"}), ("Glob", {"pattern": "**/*.py"})]
EXCLUDED = [("Bash", {"command": "grep -rn --exclude-dir=acceptance make ."}),
            ("Bash", {"command": f"find . -path ./{HELD} -prune -o -name '*.py' -print"}),
            ("Bash", {"command": f"rg -g '!{HELD}/**' make"}),
            ("Bash", {"command": f"git grep make -- . ':!{HELD}'"})]
ALLOWED = {"deny": False, "reason": None}


def worktree_repo(root: Path, config: dict | None = None) -> dict[str, Path]:
    main = root / "main"
    main.mkdir(parents=True)
    git(main, "init", "-q", "-b", "main")
    put(main / "dev-loop.json", json.dumps(config or CONFIG))
    put(main / "src/app.py", "x = 1\n")
    put(main / "docs/plan.md", "# plan\n")
    put(main / "scripts/acceptance.sh", "#!/bin/sh\n")
    put(main / HELD / "test_x.py", "x = 1\n")
    scripts = main / ".agents" / "skills" / "dev-loop" / "scripts"
    scripts.parent.mkdir(parents=True)
    scripts.symlink_to(ROOT / "skill" / "scripts")
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "init")
    git(main, "update-ref", "refs/remotes/origin/main", "main")
    made = {"main": main.resolve()}
    for key, name, branch in (("wt", "wt", "feat/x"), ("rel", "rel", "release/v1.2.3"), ("scratch", "scratch", "scratch"),
                              ("plain", "plain", "feat/plain")):
        git(main, "worktree", "add", "-q", "-b", branch, f"../{name}")
        made[key] = (root / name).resolve()
    git(made["plain"], "rm", "-q", "dev-loop.json")
    git(made["plain"], "commit", "-q", "-m", "drop marker")
    return made


def save_review(wt: Path) -> None:
    table = "| file | line | finding | class | verdict |\n| --- | --- | --- | --- | --- |\n"
    subprocess.run([sys.executable, str(DEVLOOP), "review-save", "--reviewer", "code-review"], cwd=wt, input=table,
                   text=True, check=True, capture_output=True)


def rebasing(wt: Path) -> None:
    git(wt, "checkout", "-q", "--detach")
    state = Path(git(wt, "rev-parse", "--absolute-git-dir").strip()) / "rebase-merge"
    put(state / "head-name", "refs/heads/feat/x\n")


def call(cwd: Path | str, tool: str, tool_input: object, **caller: str) -> dict:
    return decide({**caller, "cwd": str(cwd), "tool_name": tool, "tool_input": tool_input}, {"HOME": "/nonexistent"})


def deny(reason: str) -> dict:
    return {"deny": True, "reason": reason}


class SuiteWallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.repos = worktree_repo(Path(tmp.name).resolve())
        cls.wt = cls.repos["wt"]

    def setUp(self) -> None:
        self.addCleanup(self.restore)

    def restore(self) -> None:
        git_dir = Path(git(self.wt, "rev-parse", "--absolute-git-dir").strip())
        shutil.rmtree(git_dir / "dev-loop", ignore_errors=True)
        shutil.rmtree(git_dir / "rebase-merge", ignore_errors=True)
        (self.wt.parent / "outside.md").unlink(missing_ok=True)
        git(self.wt, "checkout", "-q", "-B", "feat/x")
        subprocess.run(["git", "-C", str(self.wt), "branch", "-D", "Release/v2"], capture_output=True)

    def test_a_test_runner_over_the_suite(self) -> None:
        implementer = {"agent_id": "a", "agent_type": "implementer"}
        for caller, command, expected in ((implementer, "pytest", deny(COLLECT_BLOCK)), ({}, "pytest tests", deny(COLLECT_BLOCK)),
                                          (implementer, "pytest tests/unit", ALLOWED),
                                          ({"agent_id": "a", "agent_type": "spec-tester"}, "pytest tests", ALLOWED)):
            with self.subTest(caller=caller, command=command):
                self.assertEqual(call(self.wt, "Bash", {"command": command}, **caller), expected)

    def test_a_copy_of_a_folder_above_the_suite(self) -> None:
        implementer = {"agent_id": "a", "agent_type": "implementer"}
        for cwd, caller, command, expected in (
                (self.wt, {}, "cp -r tests /tmp/x", deny(COPY_BLOCK)), (self.wt, implementer, "tar cf - tests", deny(COPY_BLOCK)),
                (self.repos["main"], {}, "cp -r tests /tmp/x", ALLOWED), (self.repos["main"], implementer, "cp -r tests /tmp/x", deny(COPY_BLOCK)),
                (self.repos["main"], implementer, f"tar -C{self.wt} -cf - .", deny(COPY_BLOCK)),
                (self.wt, {}, "rsync -a --exclude=acceptance ./ /tmp/x", ALLOWED), (self.wt, {}, "tar cf - --exclude=acceptance .", ALLOWED),
                (self.wt, implementer, "diff -r -x acceptance . /tmp/x", ALLOWED), (self.wt, implementer, "cp -r src /tmp/x", ALLOWED)):
            with self.subTest(cwd=cwd.name, caller=caller, command=command):
                self.assertEqual(call(cwd, "Bash", {"command": command}, **caller), expected)

    def test_a_subagent_wildcard_read(self) -> None:
        for agent in ("implementer", "general-purpose"):
            for command, expected in (("cat tests/*/test_x.py", deny(SUBAGENT_READ_BLOCK)), ("cat src/*.py", ALLOWED)):
                with self.subTest(agent=agent, command=command):
                    self.assertEqual(call(self.wt, "Bash", {"command": command}, agent_id="a", agent_type=agent), expected)
            report = f"cat > r.json <<'EOF'\nthe `{HELD}/test_x.py` row\nEOF"
            self.assertEqual(call(self.wt, "Bash", {"command": report}, agent_id="a", agent_type=agent), ALLOWED)
        self.assertEqual(call(self.wt, "Bash", {"command": "cat tests/*/test_x.py"}, agent_id="a", agent_type="spec-tester"), ALLOWED)

    def test_git_content_callers(self) -> None:
        implementer, reviewer = ({"agent_id": "a", "agent_type": agent} for agent in ("implementer", "general-purpose"))
        for cwd, caller, command, expected in (
                (self.wt, {}, "git diff main...HEAD", deny(GIT_BLOCK)), (self.wt, implementer, "git log -p -1", deny(GIT_BLOCK)),
                (self.wt, reviewer, "git diff main...HEAD", ALLOWED), (self.repos["main"], {}, "git show HEAD", ALLOWED),
                (self.wt, {}, f"git diff main...HEAD -- . ':!{HELD}'", ALLOWED)):
            with self.subTest(cwd=cwd.name, caller=caller, command=command):
                self.assertEqual(call(cwd, "Bash", {"command": command}, **caller), expected)

    def test_findings_for_each_caller(self) -> None:
        implementer, reviewer = ({"agent_id": "a", "agent_type": agent} for agent in ("implementer", "general-purpose"))
        new = self.wt.parent / "new folder"
        for caller, command, expected in (
                *((who, f"mkdir -p '{new}'; cd '{new}'; grep -rn foo .", ALLOWED) for who in ({}, implementer, reviewer)),
                *((who, "cd missing; grep -rn x .", deny(D8)) for who in ({}, implementer, reviewer)),
                *((who, command, ALLOWED) for who in ({}, implementer) for command in (
                    f"git diff main -- '**/*.py' ':!{HELD}'", "git diff --stat main -- '**/*.py'", "git ls-files '**/*.py'")),
                (reviewer, "git diff main -- 'tests/*'", ALLOWED), ({}, f"git diff main -- {HELD}", deny(READ)),
                ({}, "git -C tests blame acceptance/test_x.py", deny(GIT_BLOCK)), ({}, "git stash list -p", deny(GIT_BLOCK)),
                (implementer, "cat > notes.md <<'EOF'\nthe `x` row\ngit show HEAD\nEOF", ALLOWED),
                (implementer, "git commit -F - <<'EOF'\ngit show HEAD\nEOF", ALLOWED),
                (implementer, "bash <<'EOF'\ngit show HEAD\nEOF", deny(GIT_BLOCK))):
            with self.subTest(caller=caller, command=command):
                self.assertEqual(call(self.wt, "Bash", {"command": command}, **caller), expected)
        self.assertEqual(call(self.wt.parent, "Bash", {"command": f"git --git-dir={self.wt}/.git show HEAD"}, **implementer), deny(GIT_BLOCK))

    def test_a_main_checkout_without_the_suite(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        main, wt = Path(tmp.name).resolve() / "main", Path(tmp.name).resolve() / "wt"
        main.mkdir()
        git(main, "init", "-q", "-b", "main")
        put(main / "dev-loop.json", json.dumps(CONFIG))
        put(main / "src/app.py", "x = 1\n")
        git(main, "add", "-A")
        git(main, "commit", "-q", "-m", "init")
        git(main, "worktree", "add", "-q", "-b", "feat/x", str(wt))
        shows = ("git show feat/x", "git diff main...feat/x")
        for held in (False, True):
            if held:
                put(wt / HELD / "test_x.py", "x = 1\n")
            for command, reason in (*((show, GIT_BLOCK) for show in shows), (f"W={wt}; cd $W && cat tests/*/test_x.py", SUBAGENT_READ_BLOCK)):
                with self.subTest(held=held, command=command):
                    self.assertEqual(call(main, "Bash", {"command": command}, agent_id="a", agent_type="implementer"),
                                     deny(reason) if held else ALLOWED)
        for command in ("git show feat/x -- src", "git diff", "grep -rn x ."):
            with self.subTest(command=command):
                self.assertEqual(call(main, "Bash", {"command": command}, agent_id="a", agent_type="implementer"), ALLOWED)

    def test_one_suite_list_for_each_checkout_a_call_names(self) -> None:
        main, wt, implementer = self.repos["main"], self.wt, {"agent_id": "a", "agent_type": "implementer"}
        for command, expected in (("pytest", COLLECT_BLOCK), ("./scripts/acceptance.sh", SUBAGENT_RUN_BLOCK), ("make acceptance", SUBAGENT_RUN_BLOCK),
                                  ("rg -n hidden .", D8), ("cat tests/*/test_x.py", SUBAGENT_READ_BLOCK), ("git show HEAD", GIT_BLOCK)):
            for cwd, line in ((main, f"cd {wt} && {command}"), (main, f"cd ../wt; {command}"), (wt.parent, f"cd wt && {command}"),
                              *([] if command.startswith("rg") else [(main, f"bash -c 'cd {wt} && {command}'")])):
                with self.subTest(cwd=cwd.name, line=line):
                    self.assertEqual(call(cwd, "Bash", {"command": line}, **implementer), deny(expected))
        for tool, tool_input, expected in (("Bash", {"command": f"rg hidden {wt}"}, D8), ("Bash", {"command": "rg hidden .."}, D8),
                                           ("Grep", {"pattern": "x", "path": str(wt)}, D8), ("Glob", {"pattern": f"{wt}/**/*.py"}, D8),
                                           ("Bash", {"command": f"pytest --rootdir={wt} {wt}/tests"}, COLLECT_BLOCK),
                                           ("Bash", {"command": f"git -C {wt} show HEAD"}, GIT_BLOCK)):
            with self.subTest(tool=tool, tool_input=tool_input):
                self.assertEqual(call(main, tool, tool_input, **implementer), deny(expected))
        for command in (f"cd {wt} && rg hidden src", f"cd {wt} && pytest tests/unit", f"cat {wt}/src/app.py",
                        f"find . -path ./{HELD} -prune -o -name '*.py' -print"):
            with self.subTest(command=command):
                self.assertEqual(call(main, "Bash", {"command": command}, **implementer), ALLOWED)
        self.assertEqual(call(main, "Bash", {"command": f"cd {wt} && rg hidden ."}), ALLOWED)

    def test_a_worktree_nested_in_the_main_checkout(self) -> None:
        nested = self.repos["main"] / ".claude/worktrees/nested"
        git(self.repos["main"], "worktree", "add", "-q", "-b", "feat/nested", str(nested))
        self.addCleanup(git, self.repos["main"], "worktree", "remove", "--force", str(nested))
        implementer = {"agent_id": "a", "agent_type": "implementer"}
        for command, expected in (("rg --hidden make .claude", deny(D8)), ("cat .claude/worktrees/*/tests/*/test_x.py", deny(SUBAGENT_READ_BLOCK)),
                                  ("cd .claude/worktrees/nested && git show HEAD", deny(GIT_BLOCK)), ("rg make .claude/worktrees/*/src", ALLOWED),
                                  (f"rg -g '!{HELD}/**' make .", ALLOWED),
                                  (f"find . -path ./{HELD} -prune -o -path ./.claude/worktrees -prune -o -name x -print", ALLOWED)):
            with self.subTest(command=command):
                self.assertEqual(call(self.repos["main"], "Bash", {"command": command}, **implementer), expected)

    def check_walled(self, cwd: Path, step: int = 1) -> None:
        for tool, tool_input in READ_SET[::step]:
            with self.subTest(read=(tool, tool_input)):
                self.assertEqual(call(cwd, tool, tool_input), deny(READ))
        for tool, tool_input in SEARCH_CALLS:
            with self.subTest(search=(tool, tool_input)):
                self.assertEqual(call(cwd, tool, tool_input), deny(D8))
        for tool, tool_input in RUN_SET[::step]:
            with self.subTest(run=(tool, tool_input)):
                self.assertEqual(call(cwd, tool, tool_input), deny(MAIN_RUN))

    def check_open(self, cwd: Path, step: int = 1) -> None:
        for tool, tool_input in (READ_SET + SEARCH_CALLS + RUN_SET + OPEN_CALLS + EXCLUDED)[::step]:
            with self.subTest(open=(tool, tool_input)):
                self.assertEqual(call(cwd, tool, tool_input), ALLOWED)

    def test_slow_main_session_before_the_marker(self) -> None:
        self.check_walled(self.wt)
        for tool, tool_input in OPEN_CALLS + EXCLUDED:
            with self.subTest(allowed=(tool, tool_input)):
                self.assertEqual(call(self.wt, tool, tool_input), ALLOWED)

    def test_slow_main_session_after_the_marker(self) -> None:
        save_review(self.wt)
        self.check_open(self.wt)

    def test_slow_marker_and_release_edges(self) -> None:
        git_dir = Path(git(self.wt, "rev-parse", "--absolute-git-dir").strip()) / "dev-loop"
        outside = self.wt.parent / "outside.md"
        put(outside, "x\n")
        put(git_dir / "review-done")
        put(git_dir / "review" / "notes.txt")
        (git_dir / "review" / "x.md").mkdir()
        (git_dir / "review" / "y.md").symlink_to(outside)
        self.check_walled(self.wt, 4)
        git(self.wt, "branch", "-m", "Release/v2")
        self.check_open(self.wt, 4)

    def test_open_checkouts(self) -> None:
        for name in ("main", "scratch", "plain", "rel"):
            with self.subTest(checkout=name):
                self.check_open(self.repos[name], 5)

    def test_rebase_keeps_the_wall(self) -> None:
        rebasing(self.wt)
        self.check_walled(self.wt, 4)

    def test_slow_subagent_runs(self) -> None:
        for name in ("wt", "main"):
            for agent in ("implementer", "general-purpose"):
                caller = {"agent_id": "a", "agent_type": agent}
                for tool, tool_input in RUN_SET:
                    with self.subTest(cwd=name, agent=agent, run=(tool, tool_input)):
                        self.assertEqual(call(self.repos[name], tool, tool_input, **caller), deny(SUBAGENT_RUN))
                for tool, tool_input in OPEN_CALLS[2:6]:
                    with self.subTest(cwd=name, agent=agent, open=(tool, tool_input)):
                        self.assertEqual(call(self.repos[name], tool, tool_input, **caller), ALLOWED)
            for agent in ("spec-tester", "spec_tester"):
                for tool, tool_input in RUN_SET:
                    with self.subTest(cwd=name, agent=agent, run=(tool, tool_input)):
                        self.assertEqual(call(self.repos[name], tool, tool_input, agent_id="a", agent_type=agent), ALLOWED)

    def test_main_session_exclusions_stay_open(self) -> None:
        for tool, tool_input in EXCLUDED:
            with self.subTest(command=tool_input):
                self.assertEqual(call(self.wt, tool, tool_input), ALLOWED)

    def test_odd_inputs_never_raise(self) -> None:
        gone = self.repos["scratch"].parent / "gone"
        calls = [call(self.wt, "Read", {"file_path": 5}), call(self.wt, "Grep", {"path": "src", "glob": ["x"]}),
                 call(self.wt, "Bash", {"command": 7}), call(self.wt, "Bash", ["x"]),
                 decide({"tool_name": "Bash", "tool_input": {"command": "cat x"}}, {}),
                 call(gone, "Bash", {"command": f"cat {HELD}/test_x.py"})]
        for result in calls:
            self.assertEqual(result, ALLOWED)
        self.assertEqual(decide("x", {}), deny(NOT_OBJECT))

    def test_cli_round_trip(self) -> None:
        for cwd, tool, tool_input, expected in ((self.wt, "Bash", {"command": "grep -rn make ."}, deny(D8)),
                                                 (self.wt, "Bash", {"command": f"cat {HELD}/test_x.py"}, deny(READ)),
                                                 (self.wt, "Bash", {"command": "make acceptance"}, deny(MAIN_RUN)),
                                                 (self.repos["main"], "Bash", {"command": "make acceptance"}, ALLOWED)):
            with self.subTest(cwd=cwd.name, tool_input=tool_input):
                hook = json.dumps({"cwd": str(cwd), "tool_name": tool, "tool_input": tool_input})
                result = subprocess.run([sys.executable, str(DEVLOOP), "search-wall"], input=hook, capture_output=True,
                                        text=True, cwd=cwd)
                self.assertEqual((result.returncode, json.loads(result.stdout)), (0, expected))
        hook = json.dumps({"cwd": str(self.repos["main"]), "agent_id": "a", "agent_type": "implementer", "tool_name": "Bash",
                           "tool_input": {"command": "make acceptance"}})
        result = subprocess.run([sys.executable, str(DEVLOOP), "search-wall"], input=hook, capture_output=True, text=True)
        self.assertEqual(json.loads(result.stdout), deny(SUBAGENT_RUN))


class SuiteWallTextTests(unittest.TestCase):
    def text(self, path: str) -> str:
        return (ROOT / path).read_text(encoding="utf-8")

    def test_texts_name_the_main_session_wall(self) -> None:
        self.assertIn("Only the controller runs the held-out suite (`scripts/devloop.py acceptance`, `commands.acceptance`), "
                      "after the first review table. A brief never grants it; a hook denies it to every subagent but "
                      "`spec-tester`.", self.text("skill/SKILL.md"))
        self.assertNotIn("reads stay open", self.text("skill/references/claude.md"))
        for path in ("skill/references/claude.md", "skill/references/codex.md", "reference/cli/search-wall.md"):
            for phrase in ("main session", "review table", "review-save"):
                with self.subTest(path=path, phrase=phrase):
                    self.assertIn(phrase, self.text(path))
        row = next(line for line in self.text("reference/kit.md").splitlines() if line.startswith("| `.dev-loop/hooks/claude/`"))
        walls = self.text("README.md").split("### The walls")[1].split("###")[0]
        for phrase in ("main session", "review table"):
            self.assertIn(phrase, row)
            self.assertIn(phrase, walls)
        for path in ("skill/SKILL.md", "reference/kit.md"):
            self.assertLessEqual(len((ROOT / path).read_bytes()), 40000, path)

    def test_search_wall_names_command_strings(self) -> None:
        lines = self.text("reference/cli/search-wall.md").splitlines()
        read, run, gaps = (next(line for line in lines if line.startswith(head))
                           for head in ("- Read rule", "- Run match:", "- Written gaps:"))
        for line in (read, run):
            for phrase in ("command string", "depth of 4", "`git`", "`gh`", "`echo`", "`printf`", "`decide`", "`pause`"):
                with self.subTest(line=line[:12], phrase=phrase):
                    self.assertIn(phrase, line)
        for phrase in ("a `NAME=value` word", "attached value of a short option", "`devloop.py` is the command word"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, run)
                self.assertIn(phrase, read)
        for phrase in ("`egrep`", "`fgrep`", "attached form", "`env LC_ALL=C grep -n"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, read if phrase != "`env LC_ALL=C grep -n" else run)
        self.assertIn("reads the `python -c` value again", run)
        for phrase in ("a command string in a non-path position", "`git -c core.pager=", "`GIT_PAGER`", "`git rebase --exec`",
                       "`git submodule foreach`", "`GIT_PAGER='cat <path>' git log` is a hit",
                       "a variable set in another tool call", "`$X` with no `X=...`"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, gaps)


if __name__ == "__main__":
    unittest.main()
