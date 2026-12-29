"""Tests for build_run/start.py: `devloop build start`, from the target checks to the started supervisors and the queue."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import support
from build_fixtures import HANG_SECONDS, STRIP, BuildSandbox
from build_run import prepare, runs, start
from test_devloop import git


class StartTests(BuildSandbox):
    def start(self, *args: str, env: dict | None = None) -> dict:
        code, out = self.build("start", *args, env=env)
        self.assertEqual(code, 0, out)
        return out

    def start_here(self, *targets: str, jobs: int = 3) -> dict:
        args = argparse.Namespace(targets=list(targets), jobs=jobs, model=None, effort="medium", timeout=None, stall=20,
                                  issue=[], no_issue=True, harness=None, repo=str(self.repo))
        with mock.patch.dict("os.environ", self.env, clear=True), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(start.cmd_start(args), 0)
        return json.loads(out.getvalue())

    def slice_status(self, slice_id: str) -> str:
        done = subprocess.run([sys.executable, str(prepare.DEVLOOP), "garden-plan", "slice", slice_id, "--repo",
                               str(self.repo)], capture_output=True, text=True, stdin=subprocess.DEVNULL, env=self.env)
        return json.loads(done.stdout)["slice"]["status"]

    def branches(self) -> str:
        return git(self.repo, "branch", "--list")

    def wait_for(self, run: str, key: str, timeout: float = HANG_SECONDS) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            data = self.run_json(run)
            if data.get(key):
                return data
            time.sleep(0.05)
        self.fail(f"run {run} has no {key} within {timeout} s")

    @staticmethod
    def after(argv: list[str], option: str) -> str:
        return argv[argv.index(option) + 1]

    def test_issue_text_for_security_slices(self) -> None:
        neutral = "Garden slice G7: security hardening"
        ordinary = "Improve checks"
        for tier, text, title in (
            ("P0", "- 2026-12-27: Private details", neutral),
            ("P1", "- 2026-12-27 (security, confirmed, audit): Private details", neutral),
            ("P4", "- 2026-12-27 (security, low): Private details", neutral),
            ("P1", "- 2026-12-27: Explain security checks", ordinary),
        ):
            with self.subTest(tier=tier, text=text):
                view = {"id": "G7", "title": ordinary, "tier": tier, "files": ["a.py", "b.py"],
                        "items": [{"id": "g-1", "text": "- Public task"}, {"id": "g-2", "text": text}]}
                with mock.patch.object(prepare.subprocess, "run") as gh:
                    gh.return_value = subprocess.CompletedProcess([], 0, "https://example.org/issues/7\n")
                    self.assertEqual(prepare.create_issue(self.repo, view), 7)
                body = neutral if title == neutral else f"Garden slice G7: {ordinary}\n\nItems:\n- g-1: - Public task\n- g-2: {text}"
                self.assertEqual(gh.call_args.args[0], ["gh", "issue", "create", "--title", title,
                                                       "--body", body + "\n\nFiles: a.py, b.py"])

    def test_two_slices_start_with_issues_branches_and_worktrees_slow(self) -> None:
        out = self.start("G1", "G2")
        got = [(r["run"], r["target"], r["state"], r["issue"], r["branch"], r["worktree"]) for r in out["runs"]]
        trees = self.repo / ".claude" / "worktrees"
        self.assertEqual(got, [
            ("101-first-slice", "G1", "starting", 101, "fix/101-first-slice", str(trees / "101-first-slice")),
            ("102-second-slice", "G2", "starting", 102, "fix/102-second-slice", str(trees / "102-second-slice")),
        ])
        for branch in ("fix/101-first-slice", "fix/102-second-slice"):
            self.assertEqual(git(self.repo, "config", f"branch.{branch}.merge").strip(), f"refs/heads/{branch}")
        self.assertTrue((trees / "101-first-slice").is_dir() and (trees / "102-second-slice").is_dir())
        self.assertEqual((self.slice_status("G1"), self.slice_status("G2")), ("in progress", "in progress"))
        self.assertEqual([r["account"] for r in out["runs"]], ["default", "default"])
        self.assertEqual(self.run_json("101-first-slice")["account"], "default")

    def test_start_returns_before_the_child_and_survives_the_caller(self) -> None:
        self.plan({"sleep": 30})
        begin = time.monotonic()
        out = self.start("--no-issue", "G1")
        self.assertLess(time.monotonic() - begin, 1.5)
        run = out["runs"][0]["run"]
        data = self.wait_for(run, "child_pid")
        self.assertTrue(runs.is_supervisor(data["supervisor_pid"], run))
        self.assertTrue(runs.alive(data["child_pid"]))

    def test_claude_child_argv_cwd_and_prompt(self) -> None:
        run = self.start("G1")["runs"][0]["run"]
        data = self.wait_ended(run)
        record = self.invocations()[0]
        argv = record["argv"]
        self.assertEqual(record["name"], "claude")
        self.assertIn("-p", argv)
        pairs = {"--permission-mode": "auto", "--permission-prompts": "none", "--output-format": "stream-json",
                 "--model": "opus", "--effort": "medium"}
        self.assertEqual({k: self.after(argv, k) for k in pairs}, pairs)
        self.assertEqual(record["cwd"], str(Path(data["worktree"]).resolve()))
        prompt = self.after(argv, "-p")
        self.assertTrue(prompt.startswith("/garden G1"), prompt)
        self.assertIn("Issue: #101", prompt)

    def test_codex_child_argv(self) -> None:
        run = self.start("--no-issue", "G1:codex")["runs"][0]["run"]
        data = self.wait_ended(run)
        record = self.invocations()[0]
        argv = record["argv"]
        self.assertEqual((record["name"], record["stdin"]), ("codex", ""))
        self.assertEqual(argv[:4], ["exec", "-C", data["worktree"], "--json"])
        self.assertEqual(self.after(argv, "-o"), str(self.run_folder(run) / "last.md"))
        configs = [argv[n + 1] for n, a in enumerate(argv) if a == "-c"]
        self.assertEqual(configs[:-1], ['approval_policy="never"', 'default_permissions="dev-workspace"',
                                        "model_reasoning_effort=medium"])
        self.assertEqual(len(support.path_rules(argv)), 7)
        self.assertEqual(self.after(argv, "--model"), "gpt-6.2-sol")
        self.assertTrue(argv[-1].startswith("$garden G1"), argv[-1])

    def child_flags(self, target: str, *args: str) -> tuple[str, str]:
        run = self.start("--no-issue", *args, target)["runs"][0]["run"]
        self.wait_ended(run)
        argv = self.invocations()[-1]["argv"]
        return self.after(argv, "--model"), self.after(argv, "--effort")

    def test_build_role_and_flags(self) -> None:
        (self.repo / "dev-loop.local.json").write_text(json.dumps({"models": {"claude": {"build": {"model": "sonnet", "effort": "high"}}}}))
        self.assertEqual(self.child_flags("G1", "--effort", "low"), ("sonnet", "low"))
        self.assertEqual(self.child_flags("G2", "--model", "haiku"), ("haiku", "high"))

    def test_bad_models_value_refuses(self) -> None:
        (self.repo / "dev-loop.local.json").write_text(json.dumps({"models": {"claude": {"build": {"model": "x"}}}}))
        code, out = self.build("start", "--no-issue", "G1")
        self.assertEqual((code, out["error"], out["file"]), (1, "bad-config", "dev-loop.local.json"))

    def test_child_environment_and_account(self) -> None:
        env = {**self.env, "CLAUDE_CONFIG_DIR": "/acc/a", "CODEX_HOME": "/acc/c",
               "CLAUDE_CODE_MESSAGING_PORT": "1", "CODEX_COMPANION_TOKEN": "1",
               **{name: "x" for name in STRIP if name != "CLAUDE_CODE_SESSION_ID"}}
        out = self.start("--no-issue", "G1", env=env)
        run = out["runs"][0]["run"]
        self.assertEqual(out["runs"][0]["account"], "/acc/a")
        self.wait_ended(run)
        child_env = self.invocations()[0]["env"]
        self.assertEqual((child_env["CLAUDE_CONFIG_DIR"], child_env["CODEX_HOME"]), ("/acc/a", "/acc/c"))
        temp = self.temp_folder(run)
        record = self.invocations()[0]
        self.assertEqual(child_env["TMPDIR"], str(temp))
        self.assertEqual((record["tmp_mode"], record["tmp_git"] != 0), ("0o700", True))
        self.assertFalse(temp.exists())
        self.assertNotIn("tmp", os.listdir(self.run_folder(run)))
        self.assertGreaterEqual(int(child_env["DEVLOOP_TEST_JOBS"]), 2)
        self.assertEqual(child_env["DEVLOOP_BUILD_CHILD"], "1")
        leaked = [k for k in child_env if k in STRIP or k.startswith(("CLAUDE_CODE_MESSAGING_", "CODEX_COMPANION_"))]
        self.assertEqual(leaked, [])
        self.assertEqual(self.run_json(run)["account"], "/acc/a")

    def test_the_child_session_gets_no_filter_pin(self) -> None:
        git(self.repo, "config", "filter.up.clean", "tr a-z A-Z")
        run = self.start("--no-issue", "G1")["runs"][0]["run"]
        self.wait_ended(run)
        env = self.invocations()[0]["env"]
        keys = [env[f"GIT_CONFIG_KEY_{i}"] for i in range(int(env["GIT_CONFIG_COUNT"]))]
        self.assertEqual([key for key in keys if key.startswith("filter.")], [])
        self.assertIn("core.fsmonitor", keys)

    def test_a_queued_run_gets_the_caller_temp_folder(self) -> None:
        first, second = [r["run"] for r in self.start("--no-issue", "--jobs", "1", "G1", "G2")["runs"]]
        self.wait_ended(first)
        self.wait_ended(second)
        tree = str(Path(self.run_json(second)["worktree"]).resolve())
        record = next(i for i in self.invocations() if i["cwd"] == tree)
        self.assertEqual(record["env"]["TMPDIR"], str(self.temp_folder(second)))

    def test_no_harness_exits_2_slow(self) -> None:
        env = {k: v for k, v in self.env.items() if k != "CLAUDE_CODE_SESSION_ID"}
        code, out = self.build("start", "G1", env=env)
        self.assertEqual(code, 2, out)
        self.assertIn("error", out)
        for args in (["--issue", "G1"], ["--issue", "G2=5"], ["--issue", "G1=x"], ["--issue", "G1=5", "--no-issue"]):
            code, out = self.build("start", "G1", *args)
            self.assertEqual(code, 2, (args, out))
            self.assertIn("error", out)
        self.assertFalse(runs.root(self.repo / ".git").exists())
        self.assertEqual(self.gh_calls(), [])
        out = self.start("--no-issue", "G1", "--harness", "claude", env=env)
        self.assertEqual(out["runs"][0]["harness"], "claude")

    def test_a_model_or_effort_with_a_dash_lead_or_whitespace_is_a_usage_error(self) -> None:
        before = self.branches()
        for args in (["--model=opus 4"], ["--model=-x"], ["--effort=a b"], ["--effort=-high"]):
            code, out = self.build("start", *args, "G1")
            self.assertEqual(code, 2, (args, out))
            self.assertEqual(list(out), ["error"])
        self.assertFalse(runs.root(self.repo / ".git").exists())
        self.assertEqual(self.branches(), before)
        self.assertFalse((self.repo / ".claude" / "worktrees").exists())
        self.assertEqual(self.gh_calls(), [])

    def test_bad_targets_make_nothing(self) -> None:
        self.spec("draft-spec", review_status="draft")
        self.spec("old-spec", shipped="2026-11-01")
        before = self.branches()
        for bad in ("draft-spec", "old-spec", "G3", "G4", "nope"):
            code, out = self.build("start", "G1", bad)
            self.assertEqual((code, out["error"], out["target"]), (1, "bad-target", bad), out)
        builds = runs.root(self.repo / ".git")
        self.assertEqual([p for p in builds.glob("*") if p.is_dir()] if builds.exists() else [], [])
        self.assertFalse((self.repo / ".claude" / "worktrees").exists())
        self.assertEqual(self.branches(), before)
        self.assertEqual([c for c in self.gh_calls() if c[:2] == ["issue", "create"]], [])

    def test_an_old_root_run_is_not_listed_and_its_worktree_keeps_the_target_busy(self) -> None:
        git(self.repo, "worktree", "add", "-q", "-b", "fix/first-slice", str(self.repo / ".claude" / "worktrees" / "first-slice"))
        old = self.repo / ".git" / "dev-loop" / "builds" / "first-slice"
        old.mkdir(parents=True)
        (old / "run.json").write_text(json.dumps({"run": "first-slice", "target": "G1", "state": "running", "harness": "claude",
                                                  "kind": "slice", "jobs": 3, "depends_on": [], "worktree": None}))
        self.assertEqual(self.build("status", "--all")[1]["runs"], [])
        code, out = self.build("start", "--no-issue", "G1")
        self.assertEqual((code, out), (1, {"error": "busy", "target": "G1", "run": None}))

    def test_failed_setup_check(self) -> None:
        code, out = self.build("start", "G1:codex", env={**self.env, "FAKE_SETUP_FAIL": "codex"})
        self.assertEqual((code, out["error"], out["harness"]), (1, "check-setup-failed", "codex"), out)
        self.assertIn("- project hooks are not trusted", out["lines"])
        self.assertEqual(self.gh_calls(), [])

    def test_busy_running_target(self) -> None:
        self.plan({"sleep": 30})
        run = self.start("--no-issue", "G1")["runs"][0]["run"]
        code, out = self.build("start", "G1")
        self.assertEqual((code, out), (1, {"error": "busy", "target": "G1", "run": run}))

    def test_jobs_1_queues_the_second_slow(self) -> None:
        self.plan({})
        self.spec("alpha")
        out = self.start_here("alpha", "G2", jobs=1)
        second = out["runs"][1]
        self.assertEqual((second["state"], second["issue"], second["branch"], second["worktree"]),
                         ("queued", None, None, None))
        self.assertEqual(out["runs"][0]["state"], "starting")
        self.assertTrue(Path(self.wait_for(second["run"], "worktree")["worktree"]).is_dir())

    def test_dependency_that_stops_cancels_the_queued_slice_slow(self) -> None:
        out = self.start_here("G1", "G5")
        first, fifth = out["runs"]
        self.assertEqual((first["state"], fifth["state"]), ("starting", "queued"))
        self.assertEqual(self.run_json(fifth["run"])["depends_on"], [first["run"]])
        self.assertEqual(self.wait_ended(first["run"])["result"], "stopped")
        data = self.wait_ended(fifth["run"])
        self.assertEqual((data["result"], data["worktree"]), ("cancelled", None))

    def test_failed_issue_ends_that_run_and_the_next_still_starts(self) -> None:
        self.plan({"sleep": 30})
        self.fail_issue_once()
        first, second = self.start("G1", "G2")["runs"]
        self.assertEqual((first["run"], first["state"], first["error"]), ("first-slice", "failed", "issue create refused"))
        data = self.run_json("first-slice")
        self.assertEqual((data["state"], data["result"], data["report"]), ("ended", "failed", "issue create refused"))
        self.assertEqual((second["run"], second["state"], second["issue"]), ("101-second-slice", "starting", 101))

    def test_failed_start_cancels_its_queued_dependent_slow(self) -> None:
        self.fail_issue_once()
        first, fifth = self.start("G1", "G5")["runs"]
        self.assertEqual((first["state"], fifth["state"]), ("failed", "queued"))
        data = self.run_json(fifth["run"])
        self.assertEqual((data["state"], data["result"]), ("ended", "cancelled"))
        self.assertEqual(data["report"], f"dependency {first['run']} ended failed")
        self.assertEqual(self.start("G5", "G1")["runs"][1]["state"], "starting")

    def test_unexpected_error_ends_the_run_failed(self) -> None:
        args = argparse.Namespace(targets=["G1"], jobs=3, model=None, effort="medium", timeout=None, stall=20, issue=[],
                                  no_issue=True, harness=None, repo=str(self.repo))
        with mock.patch.dict("os.environ", self.env, clear=True), \
                mock.patch.object(prepare, "prepare", side_effect=ValueError("odd")), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(start.cmd_start(args), 0)
        entry = json.loads(out.getvalue())["runs"][0]
        self.assertEqual((entry["state"], entry["error"]), ("failed", "start error: odd"))
        data = self.run_json(entry["run"])
        self.assertEqual((data["state"], data["result"], data["report"]), ("ended", "failed", "start error: odd"))

    def test_unsafe_target_and_modes(self) -> None:
        code, out = self.build("start", "G1;touch x")
        self.assertEqual((code, out["error"]), (1, "bad-target"))
        self.assertFalse((self.repo / "x").exists())
        run = self.start("--no-issue", "G1")["runs"][0]["run"]
        self.wait_ended(run)
        folder = self.run_folder(run)
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        for name in ("run.json", "events.jsonl"):
            self.assertEqual((folder / name).stat().st_mode & 0o777, 0o600, name)

    def test_run_json_holds_caller_session_and_no_env_values(self) -> None:
        run = self.start("--no-issue", "G1")["runs"][0]["run"]
        data = self.wait_ended(run)
        self.assertEqual(data["caller_session"], "caller-1")
        for key in ("state", "created", "child_started", "jobs", "timeout", "stall", "no_issue", "depends_on", "resume"):
            self.assertIn(key, data)
        secrets = {v for v in self.env.values() if len(v) > 8}
        shown = {str(v) for k, v in data.items() if k != "account"}
        self.assertEqual(secrets & shown, set())

    def test_no_issue(self) -> None:
        entry = self.start("--no-issue", "G1")["runs"][0]
        self.assertEqual((entry["run"], entry["branch"], entry["issue"]), ("first-slice", "fix/first-slice", None))
        self.assertEqual([c for c in self.gh_calls() if c[:2] == ["issue", "create"]], [])
        self.assertEqual(os.stat(self.repo / ".git" / "dev-loop-host").st_mode & 0o777, 0o700)
        self.assertFalse((self.repo / ".git" / "dev-loop" / "builds").exists())

    def test_spec_target_uses_feat_branch(self) -> None:
        self.spec("widget")
        entry = self.start("widget")["runs"][0]
        self.assertEqual((entry["run"], entry["branch"], entry["issue"]), ("7-widget", "feat/7-widget", 7))
        self.wait_ended(entry["run"])
        prompt = self.after(self.invocations()[0]["argv"], "-p")
        self.assertTrue(prompt.startswith("Start Delivery of widget"), prompt)
        self.assertIn("Issue: #7", prompt)

    def test_concurrent_starts_of_one_target_make_one_run(self) -> None:
        self.plan({"sleep": 30})
        argv = [sys.executable, str(prepare.DEVLOOP), "build", "start", "G1", "--repo", str(self.repo)]
        procs = [subprocess.Popen(argv, cwd=self.repo, env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True) for _ in range(2)]
        outs = [(p.communicate(timeout=10)[0], p.returncode) for p in procs]
        self.assertEqual(sorted(code for _, code in outs), [0, 1], outs)
        failed = next(json.loads(text) for text, code in outs if code == 1)
        self.assertEqual(failed["error"], "busy")
        mine = [d for _, d in runs.all_runs(self.repo / ".git") if d.get("target") == "G1"]
        self.assertEqual(len(mine), 1)
