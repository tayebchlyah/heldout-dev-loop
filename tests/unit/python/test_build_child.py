"""Tests for build_run/child.py: child environment, prompts, argv of both harnesses, kit setup check."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import devloop
import support
from build_run import child

COMMON = Path("/c/.git")
WT_GIT = Path("/c/.git/worktrees/w")
RUN = Path("/c/.git/dev-loop-host/builds/r1")


class ChildTests(unittest.TestCase):
    def test_child_env_marks_the_build_child(self) -> None:
        self.assertEqual(child.child_env({"PATH": "/bin"}, RUN, 3)["DEVLOOP_BUILD_CHILD"], "1")
        self.assertNotIn("DEVLOOP_BUILD_CHILD", child.STRIP)

    def test_child_env_strips_session_variables_and_keeps_accounts(self) -> None:
        env = {name: "x" for name in child.STRIP}
        env.update({"CLAUDE_CODE_MESSAGING_X": "1", "CODEX_COMPANION_Y": "1", "CLAUDE_CONFIG_DIR": "/a", "CODEX_HOME": "/b", "PATH": "/bin", "ANTHROPIC_API_KEY": "k"})
        out = child.child_env(env, RUN, 3, cpus=4)
        for name in child.STRIP + ("CLAUDE_CODE_MESSAGING_X", "CODEX_COMPANION_Y"):
            self.assertNotIn(name, out)
        for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "PATH", "ANTHROPIC_API_KEY"):
            self.assertEqual(out[name], env[name])
        self.assertEqual(child.child_env({**env, "TMPDIR": "/caller"}, RUN, 3)["TMPDIR"], "/caller")
        self.assertNotIn("TMPDIR", child.child_env(env, RUN, 3))
        self.assertEqual(out["DEVLOOP_TEST_JOBS"], "2")
        self.assertEqual(child.child_env(env, RUN, 3, cpus=12)["DEVLOOP_TEST_JOBS"], "4")
        self.assertEqual(child.child_env(out, RUN, 3, cpus=12), child.child_env(env, RUN, 3, cpus=12))

    def scratch_repo_with_filter(self) -> tuple[Path, dict[str, str]]:
        repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        for argv in (["init", "-q"], ["config", "filter.lfs.clean", "cat"]):
            subprocess.run(["git", *argv], cwd=repo, check=True)
        empty = repo / ".git" / "empty-config"
        empty.write_text("")
        env = {"PATH": "/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": str(empty), "GIT_CONFIG_COUNT": "2",
               "GIT_CONFIG_KEY_0": "filter.lfs.required", "GIT_CONFIG_VALUE_0": "false",
               "GIT_CONFIG_KEY_1": "user.name", "GIT_CONFIG_VALUE_1": "caller"}
        return repo, env

    def session_pairs(self, out: dict[str, str]) -> list[tuple[str, str]]:
        count = int(out["GIT_CONFIG_COUNT"])
        self.assertEqual(sorted(k for k in out if k.startswith("GIT_CONFIG_KEY_")),
                         sorted(f"GIT_CONFIG_KEY_{i}" for i in range(count)))
        return [(out[f"GIT_CONFIG_KEY_{i}"], out[f"GIT_CONFIG_VALUE_{i}"]) for i in range(count)]

    def test_session_env_drops_the_filter_pins_and_keeps_the_other_pairs(self) -> None:
        repo, env = self.scratch_repo_with_filter()
        devloop.pin_git(env)
        devloop.pin_filter_drivers(repo, env)
        out = child.session_env(env, Path("/t/devloop-build-r1"))
        self.assertEqual(self.session_pairs(out),
                         [("filter.lfs.required", "false"), ("user.name", "caller"), *devloop.GIT_CONFIG_PINS])
        self.assertNotIn("DEVLOOP_FILTER_PINS", out)
        self.assertEqual({name: out[name] for name in devloop.GIT_ENV_PINS}, devloop.GIT_ENV_PINS)
        self.assertEqual((out["TMPDIR"], out["PATH"]), ("/t/devloop-build-r1", "/bin"))
        self.assertEqual(child.session_env({"PATH": "/bin"}, Path("/t/x")), {"PATH": "/bin", "TMPDIR": "/t/x"})

    def test_session_env_drops_the_filter_pins_of_two_nested_rounds(self) -> None:
        repo, env = self.scratch_repo_with_filter()
        for _ in range(2):
            devloop.pin_git(env)
            devloop.pin_filter_drivers(repo, env)
        out = child.session_env(env, Path("/t/x"))
        self.assertEqual(self.session_pairs(out),
                         [("filter.lfs.required", "false"), ("user.name", "caller"), *devloop.GIT_CONFIG_PINS, *devloop.GIT_CONFIG_PINS])
        self.assertNotIn("DEVLOOP_FILTER_PINS", out)

    def test_a_git_add_in_the_session_env_runs_the_repo_clean_filter(self) -> None:
        repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        for argv in (["init", "-q"], ["config", "filter.up.clean", "tr a-z A-Z"]):
            subprocess.run(["git", *argv], cwd=repo, check=True)
        (repo / ".gitattributes").write_text("*.txt filter=up\n")
        (repo / "a.txt").write_text("hello\n")
        env = dict(os.environ)
        devloop.pin_git(env)
        devloop.pin_filter_drivers(repo, env)

        def stored(run_env: dict[str, str]) -> str:
            subprocess.run(["git", "add", "a.txt"], cwd=repo, env=run_env, check=True)
            blob = subprocess.run(["git", "cat-file", "-p", ":a.txt"], cwd=repo, capture_output=True, text=True, check=True).stdout
            subprocess.run(["git", "rm", "-q", "-f", "--cached", "a.txt"], cwd=repo, check=True)
            return blob

        self.assertEqual(stored(env), "hello\n")
        self.assertEqual(stored(child.session_env(env, repo)), "HELLO\n")

    def test_temp_folder_is_keyed_by_the_common_dir_and_the_run(self) -> None:
        repos = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, repos, ignore_errors=True)
        one, two = repos / "one" / ".git", repos / "two" / ".git"
        key = hashlib.sha256(str(one.resolve()).encode()).hexdigest()[:8]
        self.assertEqual(child.temp_folder({"TMPDIR": "/t"}, one, "r1"), Path(f"/t/devloop-build-{key}-r1"))
        for env in ({}, {"TMPDIR": ""}):
            self.assertEqual(child.temp_folder(env, one, "r1"), Path(tempfile.gettempdir()) / f"devloop-build-{key}-r1")
        self.assertEqual(child.temp_folder({"TMPDIR": "/t"}, Path("/devloop-key-pin/.git"), "r1"), Path("/t/devloop-build-64ea35d5-r1"))
        self.assertNotEqual(child.temp_folder({"TMPDIR": "/t"}, one, "r1"), child.temp_folder({"TMPDIR": "/t"}, two, "r1"))
        self.assertEqual(child.temp_folder({"TMPDIR": "/t"}, repos / "one" / "x" / ".." / ".git", "r1"),
                         child.temp_folder({"TMPDIR": "/t"}, one, "r1"))

    def test_caller_harness(self) -> None:
        cases = [
            ({"CLAUDECODE": "1"}, "claude"),
            ({"CLAUDE_CODE_SESSION_ID": "s"}, "claude"),
            ({"CODEX_THREAD_ID": "t"}, "codex"),
            ({"CLAUDECODE": "", "CODEX_THREAD_ID": "t"}, "codex"),
            ({"CLAUDECODE": "", "CODEX_THREAD_ID": ""}, None),
            ({}, None),
        ]
        for env, want in cases:
            with self.subTest(env=env):
                self.assertEqual(child.caller_harness(env), want)

    def test_account(self) -> None:
        self.assertEqual(child.account("claude", {"CLAUDE_CONFIG_DIR": "/a"}), "/a")
        self.assertEqual(child.account("claude", {"CODEX_HOME": "/b"}), "default")
        self.assertEqual(child.account("codex", {"CODEX_HOME": "/b"}), "/b")
        self.assertEqual(child.account("codex", {}), "default")

    def test_prompts(self) -> None:
        wt = Path("/w/t")
        text = child.prompt("slice", "G1", "claude", "101-first-slice", 101, wt)
        self.assertTrue(text.startswith("/garden G1\nBuild run: 101-first-slice\nIssue: #101\nWorktree: "))
        self.assertTrue(text.endswith("Track S accepted by the build caller."))
        self.assertTrue(child.prompt("slice", "G1", "codex", "r", 1, wt).startswith("$garden G1\n"))
        slug = child.prompt("slug", "widget", "claude", "r", None, wt)
        self.assertEqual(slug.split("\n")[0], "Start Delivery of widget")
        self.assertNotIn("Track S", slug)
        self.assertIn("\nIssue: none\n", slug)
        line = "Build child: never end a turn while a subagent or background run is live (references/build.md section Child)."
        for kind, target, harness in (("slice", "G1", "claude"), ("slice", "G1", "codex"), ("slug", "widget", "claude"), ("slug", "widget", "codex")):
            lines = child.prompt(kind, target, harness, "r", 1, wt).split("\n")
            self.assertEqual(lines[3], f"Worktree: {wt}")
            self.assertEqual(lines[4], line)
        self.assertEqual(child.TURN_RULE, line)

    def test_continue_prompt(self) -> None:
        self.assertEqual(child.continue_prompt("codex", "fix it"), "$continue\n\nfix it")
        self.assertEqual(child.continue_prompt("claude", None), "/continue")

    def test_resume_brief(self) -> None:
        mark = "The session that continues this run is a build child: follow references/build.md section Child of the dev-loop skill."
        slice_parts = (
            "Garden slice G1, Track S accepted, the claim exists: garden skill, section Slice session, steps 4 to 6.",
            "`Garden-Item: <id>`",
            "for an `encode` item `Garden-Item: <id> Check: <check> Proof: red at <sha>` (rung 4: `Proof: seen at <sha>`).",
            'After the PR opens: `garden-plan slice G1 --status "in progress <PR URL>"`.',
        )
        for kind, target, issue, issue_text in (("slice", "G1", 101, "Issue: #101."), ("spec", "widget", None, "Issue: none.")):
            with self.subTest(kind=kind):
                text = child.resume_brief(kind, target, "101-run", issue)
                self.assertNotIn("\n", text)
                self.assertTrue(text.startswith(f"{mark} Build run: 101-run. {issue_text} {child.TURN_RULE}"), text)
                for part in slice_parts:
                    self.assertEqual(part in text, kind == "slice", part)
                self.assertEqual("Garden" in text, kind == "slice")

    def test_claude_argv(self) -> None:
        base = ["claude", "-p", "go", "--permission-mode", "auto", "--permission-prompts", "none", "--output-format", "stream-json", "--verbose", "--model", "opus", "--effort", "high"]
        self.assertEqual(child.claude_argv("go", "opus", "high"), base)
        self.assertEqual(child.claude_argv("go", "sonnet", "low")[11], "sonnet")
        self.assertEqual(child.claude_argv("go", "opus", "high", "s1"), base + ["--resume", "s1"])
        self.assertEqual(child.claude_argv("$(touch x)", None, "high")[2], "$(touch x)")
        self.assertNotIn("--model", child.claude_argv("go", None, None))
        self.assertNotIn("--effort", child.claude_argv("go", None, None))

    def test_codex_argv(self) -> None:
        bare = child.codex_argv("go", Path("/w/t"), RUN, None, None, [])
        self.assertFalse(any(a.startswith("model_reasoning_effort") for a in bare))
        grants = child.codex_grants(COMMON, WT_GIT)
        self.assertEqual(grants, [COMMON / "objects", COMMON / "refs", COMMON / "logs", COMMON / "dev-loop",
                                  COMMON / "packed-refs", COMMON / "packed-refs.lock", WT_GIT])
        argv = child.codex_argv("do it", Path("/w/t"), RUN, "high", None, grants)
        self.assertEqual(argv[:5], ["codex", "exec", "-C", "/w/t", "--json"])
        self.assertEqual(argv[5:7], ["-o", str(RUN / "last.md")])
        self.assertIn('approval_policy="never"', argv)
        self.assertIn('default_permissions="dev-workspace"', argv)
        self.assertIn("model_reasoning_effort=high", argv)
        self.assertEqual(support.path_rules(argv), {str(g): "write" for g in grants})
        self.assertNotIn("--add-dir", argv)
        self.assertNotIn(str(COMMON), argv)
        for banned in ("--sandbox", "--dangerously-bypass-hook-trust", "--model"):
            self.assertNotIn(banned, argv)
        self.assertEqual(argv[-1], "do it")
        with_model = child.codex_argv("do it", Path("/w/t"), RUN, "high", "gpt-x", grants)
        self.assertEqual(with_model[with_model.index("--model") + 1], "gpt-x")
        self.assertEqual(with_model[-1], "do it")

    def test_codex_resume_argv(self) -> None:
        grants = child.codex_grants(COMMON, WT_GIT)
        argv = child.codex_resume_argv("sess", "again", RUN, "high", "gpt-x", grants)
        self.assertEqual(argv[:3], ["codex", "exec", "--json"])
        self.assertEqual(argv[-3:], ["resume", "sess", "again"])
        self.assertIn('default_permissions="dev-workspace"', argv)
        self.assertIn("gpt-x", argv)
        self.assertEqual(support.path_rules(argv), {str(g): "write" for g in grants})
        self.assertNotIn("--add-dir", argv)
        self.assertNotIn("-C", argv)

    def test_codex_rules_quote_each_path_as_a_toml_basic_string(self) -> None:
        for name, text in (("a é b", "a é b"), ("a😀b", "a😀b"), ('a"b', 'a\\"b'), ("a\\b", "a\\\\b"), ("a\tb", "a\\tb"),
                           ("a\nb", "a\\nb"), ("a\x01b", "a\\u0001b"), ("a\x7fb", "a\\u007fb")):
            with self.subTest(name=name):
                option = child.codex_rules([Path("/r") / name])
                self.assertEqual(option, 'permissions.dev-workspace.filesystem={"/r/%s"="write"}' % text)
                self.assertEqual(support.path_rules(["-c", option]), {f"/r/{name}": "write"})

    def test_setup_failures(self) -> None:
        main = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, main)
        self.assertEqual(child.setup_failures(main, "claude"), [f"no kit check_setup.py in {main}"])
        script = main / ".agents/skills/dev-loop/scripts/check_setup.py"
        script.parent.mkdir(parents=True)
        script.write_text("raise SystemExit(0)\n")
        self.assertIsNone(child.setup_failures(main, "claude"))
        script.write_text("print('a bad')\nprint()\nprint('b bad')\nraise SystemExit(1)\n")
        self.assertEqual(child.setup_failures(main, "codex"), ["a bad", "b bad"])
        script.write_text("import sys\nprint('\\nboom', file=sys.stderr)\nraise SystemExit(1)\n")
        self.assertEqual(child.setup_failures(main, "claude"), ["boom"])
        script.write_text("raise SystemExit(3)\n")
        self.assertEqual(child.setup_failures(main, "claude"), ["exit 3"])


if __name__ == "__main__":
    unittest.main()
