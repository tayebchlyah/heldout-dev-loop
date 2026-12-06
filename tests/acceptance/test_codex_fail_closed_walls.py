#!/usr/bin/env python3
"""Held-out oracle tests for the Codex fail-closed walls (spec: Codex Fail Closed Walls).

One test per `## Acceptance flows` item (F<n>); each docstring names the `## Acceptance oracle` lines (O<n>) it
checks. Seams: `bin/install.mjs init` and `upgrade` as processes on scratch projects with both harnesses (the
written `.codex/hooks.json`, the stdout lines); `check_setup.py --harness codex` as a subprocess with a stub
`codex` on `PATH`, in a folder outside every repo, that reports a version; `devloop.py second-review --harness
claude` with the argv-recording `codex` stub of `second_model_reviewer_support.py`. Every name in the scratch
projects is invented.

Fixture choices the spec leaves open:
- The 3.1.1 wall entries (F2) are the entries `init` writes with the `onFailure` key removed: D2 keeps matchers,
  timeouts and status messages, so the two differ only by that key.
- O1 "unchanged": the spec does not quote the earlier matcher or status message. The test holds `timeout` 30,
  the `.*` matcher of `acceptance-wall.sh` that `reference/kit.md` documents (#283), and a non-empty matcher
  and status message on each wall; F2 holds every other key of each wall entry equal across `upgrade`.
- A version line is a line that names the minimum 0.173.0 or says `older than`.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from second_model_reviewer_support import CODEX_PERMISSIONS, Case

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALLER = REPO_ROOT / "bin" / "install.mjs"
CHECKER = REPO_ROOT / "skill" / "scripts" / "check_setup.py"

HOOKS = ".codex/hooks.json"
WALLS = ("git-guard.sh", "acceptance-wall.sh")
MINIMUM = "0.173.0"
TOO_OLD = "0.172.0"
MISSING_ON_FAILURE = 'missing onFailure: "block" on '
APPROVAL = 'approval_policy="never"'
MISSING_TRUST = "missing trusted Codex hook hash"
EVENT_LABELS = {"PreToolUse": "pre_tool_use", "PostToolUse": "post_tool_use", "SessionStart": "session_start",
                "UserPromptSubmit": "user_prompt_submit", "Stop": "stop", "SubagentStart": "subagent_start",
                "SubagentStop": "subagent_stop", "PermissionRequest": "permission_request",
                "PreCompact": "pre_compact", "PostCompact": "post_compact", "SessionEnd": "session_end"}
USER_GROUP = {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo heron-user-guard", "timeout": 5}]}


def script_of(hook: dict) -> str | None:
    """The wall script a hook command runs, if any."""
    command = hook.get("command", "")
    for script in WALLS:
        if f"/{script}\"" in command or command.rstrip().endswith(f"/{script}"):
            return script
    return None


def trust_hash(event: str, group: dict, hook: dict, on_failure: bool) -> str:
    """Codex rust-v0.174.0 trust hash of one hook entry (the Stage 4 `discovery` row of the spec)."""
    handler = {"type": hook.get("type", "command"), "command": hook["command"],
               "timeout": hook.get("timeout", 600), "async": hook.get("async", False)}
    for key in ("statusMessage", "onFailure") if on_failure else ("statusMessage",):
        if hook.get(key) is not None:
            handler[key] = hook[key]
    identity = {"event_name": EVENT_LABELS[event], "hooks": [handler]}
    if group.get("matcher") is not None:
        identity["matcher"] = group["matcher"]
    text = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def version_lines(output: str) -> list[str]:
    return [line for line in output.splitlines() if MINIMUM in line or "older than" in line]


def on_failure_lines(output: str) -> list[str]:
    return [line for line in output.splitlines() if "onFailure" in line]


class FailClosedProject(unittest.TestCase):
    """Scratch projects under one temporary root: a temp `HOME`, a notes folder, stub `codex` CLIs."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="codex-fail-closed-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home, self.notes, scratch = self.root / "home", self.root / "notes", self.root / "tmp"
        for folder in (self.home, self.notes / "Features", scratch):
            folder.mkdir(parents=True)
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("DEV_LOOP", "DEVLOOP", "CLAUDE", "CODEX", "GIT_"))}
        self.env.update(HOME=str(self.home), TMPDIR=str(scratch), GIT_CONFIG_NOSYSTEM="1", GIT_EDITOR="true",
                        GIT_TERMINAL_PROMPT="0", PYTHONDONTWRITEBYTECODE="1")

    def run_in(self, project: Path, *args: str) -> subprocess.CompletedProcess[str]:
        done = subprocess.run(args, cwd=project, env=self.env, capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, f"{args}: {done.stdout[-1500:]} {done.stderr[-1500:]}")
        return done

    def init(self, name: str) -> Path:
        project = self.root / name
        project.mkdir()
        self.run_in(project, "git", "init", "-q", "-b", "main")
        self.run_in(project, "node", str(INSTALLER), "init", "--yes", "--harness=both", f"--notes={self.notes}")
        harnesses = json.loads((project / "dev-loop.json").read_text()).get("harnesses")
        self.assertEqual(sorted(harnesses or []), ["claude", "codex"], harnesses)
        return project

    def upgrade(self, project: Path) -> str:
        return self.run_in(project, "node", str(INSTALLER), "upgrade", "--yes").stdout

    def hooks(self, project: Path) -> dict:
        return json.loads((project / HOOKS).read_text())["hooks"]

    def save_hooks(self, project: Path, hooks: dict) -> None:
        data = json.loads((project / HOOKS).read_text())
        data["hooks"] = hooks
        (project / HOOKS).write_text(json.dumps(data, indent=2) + "\n")

    def entries(self, hooks: dict) -> list[tuple[str, dict, dict]]:
        """(event, group, hook) of each hook entry."""
        return [(event, group, hook) for event, groups in hooks.items() for group in groups
                for hook in group.get("hooks", [])]

    def wall_entries(self, hooks: dict, script: str) -> list[tuple[str, dict, dict]]:
        return [entry for entry in self.entries(hooks) if script_of(entry[2]) == script]

    def wall(self, hooks: dict, script: str) -> tuple[dict, dict]:
        """(group, hook) of the one entry that runs `script`, on PreToolUse."""
        found = self.wall_entries(hooks, script)
        self.assertEqual(len(found), 1, f"{len(found)} entries run {script}")
        event, group, hook = found[0]
        self.assertEqual(event, "PreToolUse", script)
        return group, hook

    def drop_on_failure(self, project: Path, *scripts: str) -> None:
        hooks = self.hooks(project)
        for script in scripts:
            _, hook = self.wall(hooks, script)
            self.assertIn("onFailure", hook, script)
            del hook["onFailure"]
        self.save_hooks(project, hooks)

    def stub_codex(self, version: str) -> Path:
        folder = self.root / f"stub-codex-{version}"
        if not folder.is_dir():
            folder.mkdir()
            (folder / "codex").write_text(f"#!/bin/sh\necho 'codex-cli {version}'\n")
            (folder / "codex").chmod(0o755)
        return folder

    def check_setup(self, project: Path, version: str = MINIMUM) -> tuple[int, str]:
        env = {**self.env, "PATH": f"{self.stub_codex(version)}{os.pathsep}{self.env.get('PATH', '')}"}
        done = subprocess.run([sys.executable, str(CHECKER), "--harness", "codex", "--home", str(self.home),
                               "--repo", str(project)], env=env, capture_output=True, text=True, timeout=300)
        return done.returncode, done.stdout + done.stderr

    def hooks_trust(self, project: Path, walls_on_failure: bool) -> str:
        """`check_setup.py --hooks-trust` output, with a Codex config root that trusts each project hook entry; the
        two wall hashes cover `onFailure` only when `walls_on_failure`."""
        codex_home = self.home / ".codex"
        codex_home.mkdir(exist_ok=True)
        lines = [f"[projects.{json.dumps(str(project))}]", 'trust_level = "trusted"']
        for event, groups in self.hooks(project).items():
            for g, group in enumerate(groups):
                for h, hook in enumerate(group.get("hooks", [])):
                    covered = walls_on_failure or script_of(hook) is None
                    key = f"{project}/{HOOKS}:{EVENT_LABELS[event]}:{g}:{h}"
                    lines += ["", f"[hooks.state.{json.dumps(key)}]",
                              f"trusted_hash = {json.dumps(trust_hash(event, group, hook, covered))}"]
        (codex_home / "config.toml").write_text("\n".join(lines) + "\n")
        env = {**self.env, "CODEX_HOME": str(codex_home),
               "PATH": f"{self.stub_codex(MINIMUM)}{os.pathsep}{self.env.get('PATH', '')}"}
        done = subprocess.run([sys.executable, str(CHECKER), "--harness", "codex", "--home", str(self.home),
                               "--repo", str(project), "--hooks-trust"], cwd=project, env=env,
                              capture_output=True, text=True, timeout=300)
        return done.stdout + done.stderr

    def assert_walls_fail_closed(self, hooks: dict) -> None:
        """O1 and O2 on a parsed `.codex/hooks.json`."""
        for script in WALLS:
            with self.subTest(oracle=1, wall=script):
                group, hook = self.wall(hooks, script)
                self.assertEqual(hook.get("onFailure"), "block", hook)
                self.assertEqual(hook.get("timeout"), 30, hook)
                self.assertIsInstance(group.get("matcher"), str, group)
                self.assertTrue(group["matcher"], group)
                if script == "acceptance-wall.sh":
                    self.assertEqual(group["matcher"], ".*", group)
                status = [value for key, value in hook.items() if "status" in key.lower()]
                self.assertEqual(len(status), 1, f"no status message on {script}: {sorted(hook)}")
                self.assertIsInstance(status[0], str, hook)
                self.assertTrue(status[0].strip(), hook)
        with self.subTest(oracle=2):
            others = [(event, hook.get("command", "")[-80:]) for event, group, hook in self.entries(hooks)
                      if script_of(hook) is None and ("onFailure" in hook or "onFailure" in group)]
            self.assertEqual(others, [], "a Codex hook entry other than the two walls has onFailure")


class FreshInstallTests(FailClosedProject):
    def test_f1_fresh_install_writes_fail_closed_walls_that_setup_accepts(self) -> None:
        """F1, O1, O2, O4, O8: `init` with both harnesses gives the two Codex walls `onFailure` "block" with timeout
        30, matcher and status message kept, and no other Codex entry the key; `check_setup.py --harness codex`
        with codex-cli 0.173.0 names no version and no `onFailure` failure; `--hooks-trust` with each entry's
        trusted hash names no missing hash when the wall hashes cover `onFailure`, and `pre_tool_use` when not."""
        project = self.init("heron-bakery")
        self.assert_walls_fail_closed(self.hooks(project))
        with self.subTest(oracle=4):
            _, output = self.check_setup(project)
            self.assertEqual(version_lines(output), [], output)
            self.assertEqual(on_failure_lines(output), [], output)
        with self.subTest(oracle=8, walls="hash with onFailure"):
            output = self.hooks_trust(project, walls_on_failure=True)
            self.assertEqual([line for line in output.splitlines() if MISSING_TRUST in line], [], output)
        with self.subTest(oracle=8, walls="hash without onFailure"):
            output = self.hooks_trust(project, walls_on_failure=False)
            self.assertTrue([line for line in output.splitlines() if "pre_tool_use" in line], output)


class UpgradeTests(FailClosedProject):
    def test_f2_upgrade_adds_on_failure_to_the_earlier_wall_entries(self) -> None:
        """F2, O3, O4: a project with the 3.1.1 Codex wall entries (no `onFailure`) and a user PreToolUse entry;
        `upgrade` leaves one entry per wall with `onFailure` "block" and every other key as before, keeps the
        user entry unchanged and prints the `/hooks` line; `check_setup.py --harness codex` then names no version
        and no `onFailure` failure."""
        project = self.init("heron-bakery")
        self.drop_on_failure(project, *WALLS)
        hooks = self.hooks(project)
        hooks.setdefault("PreToolUse", []).append(copy.deepcopy(USER_GROUP))
        self.save_hooks(project, hooks)
        before = {script: copy.deepcopy(self.wall(hooks, script)) for script in WALLS}

        stdout = self.upgrade(project)
        after = self.hooks(project)
        for script in WALLS:
            with self.subTest(oracle=3, wall=script):
                group, hook = self.wall(after, script)
                self.assertEqual(hook.get("onFailure"), "block", hook)
                old_group, old_hook = before[script]
                self.assertEqual({key: value for key, value in hook.items() if key != "onFailure"}, old_hook)
                self.assertEqual(group.get("matcher"), old_group.get("matcher"), group)
        with self.subTest(oracle=3, part="user entry"):
            self.assertIn(USER_GROUP, after.get("PreToolUse", []))
        with self.subTest(oracle=3, part="/hooks line"):
            self.assertTrue([line for line in stdout.splitlines() if "/hooks" in line], stdout)
        with self.subTest(oracle=4):
            _, output = self.check_setup(project)
            self.assertEqual(version_lines(output), [], output)
            self.assertEqual(on_failure_lines(output), [], output)


class BrokenSetupTests(FailClosedProject):
    def test_f3_setup_refuses_a_wall_without_on_failure_and_an_old_codex(self) -> None:
        """F3, O5, O6: with `onFailure` removed from one wall, `check_setup.py --harness codex` exits 1 with a
        `missing onFailure: "block" on <command>` line naming that wall; codex-cli 0.172.0 adds a failure line
        naming 0.173.0, codex-cli 0.173.0 none."""
        project = self.init("heron-bakery")
        kit = (project / HOOKS).read_text()
        for script, version in (("acceptance-wall.sh", TOO_OLD), ("git-guard.sh", MINIMUM)):
            (project / HOOKS).write_text(kit)
            self.drop_on_failure(project, script)
            code, output = self.check_setup(project, version)
            with self.subTest(oracle=5, wall=script, codex=version):
                self.assertEqual(code, 1, output)
                named = [line for line in output.splitlines() if MISSING_ON_FAILURE in line and script in line]
                self.assertTrue(named, output)
            with self.subTest(oracle=6, codex=version):
                if version == TOO_OLD:
                    self.assertTrue([line for line in output.splitlines() if MINIMUM in line], output)
                else:
                    self.assertEqual(version_lines(output), [], output)


class SecondReviewTests(Case):
    def test_f4_second_review_on_claude_runs_codex_with_a_fixed_approval_policy(self) -> None:
        """F4, O7, with Second-Model Reviewer O3: `second-review --harness claude` with the local entry
        `{"codex": {}}` runs the stub `codex` with `-c approval_policy="never"` and every argument that oracle
        names."""
        project = self.ready()
        code, payload, _ = project.run("claude")
        self.assert_result(code, payload, "done", None, exit=0)
        log = project.stub_log()
        self.assertIsNotNone(log, "the codex stub never ran")
        argv = log["argv"]
        settings = [argv[n + 1] for n, arg in enumerate(argv[:-1]) if arg == "-c"]
        with self.subTest(oracle=7):
            self.assertIn(APPROVAL, settings, argv)
        with self.subTest(oracle="Second-Model Reviewer O3"):
            self.assertEqual(argv[0], "exec", argv)
            self.assertIn("--ignore-user-config", argv)
            self.assertIn("--ephemeral", argv)
            self.assertIn("-C", argv)
            self.assertEqual(os.path.realpath(argv[argv.index("-C") + 1]), os.path.realpath(log["cwd"]), argv)
            self.assertIn('default_permissions="devloop-review"', settings)
            self.assertIn(CODEX_PERMISSIONS, settings)
            self.assertIn('model_reasoning_effort="high"', settings)
            self.assertIn("-o", argv)
            self.assertEqual(argv[-1], "-", argv)
            self.assertFalse([arg for arg in argv if arg.startswith("--sandbox")], argv)


if __name__ == "__main__":
    unittest.main()
