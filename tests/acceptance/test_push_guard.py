#!/usr/bin/env python3
"""Held-out acceptance tests for the push guard (spec: 20261206 Push Guard, issue #412).

One test per `## Acceptance flows` item (F<n>); each docstring names the `## Acceptance oracle` lines (O<n>) it
proves. Seams (spec seams 1 to 3): `python3 skill/scripts/devloop.py push` as a process in a scratch repo with a
local bare remote; the two kit hooks run from the source tree (`claude/hooks/git-guard.sh` with bash,
`codex/hooks/git-guard.sh` with sh) fed PreToolUse JSON on stdin; `codex/rules/default.rules` read as text;
`skill/scripts/check_setup.py --harness codex` on a project `bin/install.mjs init --harness=codex` made, with a
temporary `CODEX_HOME`. Every name in the scratch repos is invented.

Fixture choices the spec leaves open:
- The scratch repo is `main` with one commit, pushed to the bare remote `origin`; `HOME`, `XDG_CONFIG_HOME` and
  `CODEX_HOME` point to temp folders, `GIT_CONFIG_NOSYSTEM=1`, author and committer set in the temp global config.
- `devloop push` runs with the scratch repo as its working folder and as `--repo`.
- "The remote does not change": every ref of the bare remote (`for-each-ref`, tags included) is equal before
  and after.
- O6 is checked twice: once with the remote-tracking ref stale (the lease refuses), once after a fetch (only
  `--force-if-includes` refuses).
- A Claude guard deny is a `deny` permissionDecision on stdout or exit 2; its reason is the JSON reason plus
  stderr.
- The rules file is read as Starlark call syntax (a Python subset): each `prefix_rule(...)` call is one block; a
  `match` item that is a token list is joined with spaces; a `pattern` token that is a list of alternatives counts
  as its first spelling. "The `git push` block" is each block whose pattern starts `git push`; "the two `gh`
  blocks" are the blocks whose pattern starts `gh`.
- `check_setup.py` exit 1 is held only for the root key case (O12); other setup failures of the scratch project
  are not part of this feature.
- Oracle lines in no flow (2 to 4, 8, 13, 14) are left to the spec's unit seams.
- Supersedes (Git Guard Effects oracle 33): F4 holds the replacement line on the rules file, beside the new
  block. Its `payload.test.mjs` part is a unit test, left out.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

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
CLI = REPO_ROOT / "skill" / "scripts" / "devloop.py"
CHECKER = REPO_ROOT / "skill" / "scripts" / "check_setup.py"
INSTALLER = REPO_ROOT / "bin" / "install.mjs"
RULES = REPO_ROOT / "codex" / "rules" / "default.rules"
GUARDS = {"claude": ("bash", REPO_ROOT / "claude" / "hooks" / "git-guard.sh"),
          "codex": ("sh", REPO_ROOT / "codex" / "hooks" / "git-guard.sh")}

PUSH = "python3 .agents/skills/dev-loop/scripts/devloop.py push"
PUSH_LEASE = PUSH + " --lease"
MAIN_SESSION_TEXT = "Push from the main session"


def base_env(home: Path, tmp: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("DEV_LOOP", "DEVLOOP", "CLAUDE", "CODEX", "GIT_DIR", "GIT_WORK_TREE",
                                  "GIT_INDEX_FILE"))}
    env.update({"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"), "TMPDIR": str(tmp),
                "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "GIT_CONFIG_NOSYSTEM": "1", "GIT_EDITOR": "true",
                "GIT_TERMINAL_PROMPT": "0", "PYTHONDONTWRITEBYTECODE": "1"})
    return env


class ScratchCase(unittest.TestCase):
    """A temp root with a home, a bare `origin` and the repo `parcel-desk` on `main`, pushed."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.codex_home = self.root / "codex-home"
        for folder in (self.home / ".config", self.root / "tmp", self.codex_home):
            folder.mkdir(parents=True)
        self.env = base_env(self.home, self.root / "tmp")
        self.env["CODEX_HOME"] = str(self.codex_home)
        for key, value in (("user.name", "Robin Quill"), ("user.email", "robin@example.invalid"),
                           ("commit.gpgsign", "false"), ("tag.gpgsign", "false"), ("core.hooksPath", "/dev/null"),
                           ("init.defaultBranch", "main")):
            self.git(self.root, "config", "--global", key, value)
        self.origin = self.root / "origin.git"
        self.git(self.root, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.repo = self.root / "parcel-desk"
        self.repo.mkdir()
        self.git(self.repo, "init", "-q", "-b", "main")
        self.git(self.repo, "remote", "add", "origin", str(self.origin))
        self.commit(self.repo, "readme")
        self.git(self.repo, "push", "-q", "-u", "origin", "main")

    def git(self, cwd: Path, *args: str) -> str:
        result = subprocess.run(["git", *args], cwd=cwd, env=self.env, capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} failed: {result.stdout}{result.stderr}")
        return result.stdout.strip()

    def commit(self, cwd: Path, name: str) -> str:
        (cwd / f"{name}.txt").write_text(f"{name} {time.monotonic_ns()}\n")
        self.git(cwd, "add", "-A")
        self.git(cwd, "commit", "-q", "-m", name)
        return self.git(cwd, "rev-parse", "HEAD")

    def head(self) -> str:
        return self.git(self.repo, "rev-parse", "HEAD")

    def remote_refs(self) -> dict[str, str]:
        out = self.git(self.origin, "for-each-ref", "--format=%(refname) %(objectname)")
        return dict(line.split(" ", 1) for line in out.splitlines() if line.strip())

    def push(self, *args: str) -> tuple[int, dict | None, str]:
        result = subprocess.run([sys.executable, str(CLI), "push", *args, "--repo", str(self.repo)],
                                cwd=self.repo, env=self.env, capture_output=True, text=True, timeout=120)
        try:
            payload = json.loads(result.stdout)
        except ValueError:
            payload = None
        return result.returncode, payload, result.stdout + result.stderr


class FirstPushTests(ScratchCase):
    def test_f1_first_push_creates_the_branch_and_tracks_it(self) -> None:
        """F1: a feature branch with a commit runs `devloop push`; the remote gets the branch, the branch tracks
        it. O1."""
        self.git(self.repo, "checkout", "-q", "-b", "fix/a")
        head = self.commit(self.repo, "first-fix")
        self.assertNotIn("refs/heads/fix/a", self.remote_refs())
        code, payload, out = self.push()
        self.assertEqual(code, 0, out)
        self.assertIsInstance(payload, dict, out)
        self.assertEqual((payload.get("pushed"), payload.get("branch"), payload.get("remote"), payload.get("mode"),
                          payload.get("head")), (True, "fix/a", "origin", "plain", head), payload)
        self.assertEqual(self.remote_refs().get("refs/heads/fix/a"), head)
        self.assertEqual(self.git(self.repo, "rev-parse", "--abbrev-ref", "fix/a@{upstream}"), "origin/fix/a")


class RebasedPushTests(ScratchCase):
    def test_f2_lease_push_after_rebase_and_refusal_on_a_remote_commit(self) -> None:
        """F2: the pushed branch is rebased, `devloop push --lease` updates the remote; a remote commit the
        branch does not include makes it fail with no change. O5, O6."""
        self.git(self.repo, "checkout", "-q", "-b", "fix/a")
        first = self.commit(self.repo, "first-fix")
        code, payload, out = self.push()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.remote_refs().get("refs/heads/fix/a"), first)

        self.git(self.repo, "checkout", "-q", "main")
        self.commit(self.repo, "menu")
        self.git(self.repo, "push", "-q", "origin", "main")
        self.git(self.repo, "checkout", "-q", "fix/a")
        self.git(self.repo, "rebase", "-q", "main")
        rebased = self.head()
        self.assertNotEqual(rebased, first)

        with self.subTest(oracle=5):
            code, payload, out = self.push("--lease")
            self.assertEqual(code, 0, out)
            self.assertIsInstance(payload, dict, out)
            self.assertEqual((payload.get("pushed"), payload.get("branch"), payload.get("remote"),
                              payload.get("mode"), payload.get("head")),
                             (True, "fix/a", "origin", "lease", rebased), payload)
            self.assertEqual(self.remote_refs().get("refs/heads/fix/a"), rebased)

        other = self.root / "other-clone"
        self.git(self.root, "clone", "-q", "-b", "fix/a", str(self.origin), str(other))
        self.commit(other, "teammate")
        self.git(other, "push", "-q", "origin", "fix/a")
        self.commit(self.repo, "second-fix")

        with self.subTest(oracle=6, tracking="stale"):
            before = self.remote_refs()
            code, payload, out = self.push("--lease")
            self.assertEqual(code, 1, out)
            self.assertIsInstance(payload, dict, out)
            self.assertEqual((payload.get("pushed"), payload.get("error")), (False, "push-failed"), payload)
            self.assertEqual(self.remote_refs(), before)
        with self.subTest(oracle=6, tracking="fetched"):
            self.git(self.repo, "fetch", "-q", "origin")
            before = self.remote_refs()
            code, payload, out = self.push("--lease")
            self.assertEqual(code, 1, out)
            self.assertIsInstance(payload, dict, out)
            self.assertEqual((payload.get("pushed"), payload.get("error")), (False, "push-failed"), payload)
            self.assertEqual(self.remote_refs(), before)


class RefusalTests(ScratchCase):
    def test_f3_main_detached_head_plain_name_and_positional_refspec_push_nothing(self) -> None:
        """F3: `main`, `master`, a branch with no `/`, a detached HEAD, a positional refspec: no push. O7, O9."""
        self.commit(self.repo, "main-ahead")
        cases: list[tuple[str, str | None]] = [("main", "main")]
        for name in ("master", "hotfix"):
            self.git(self.repo, "checkout", "-q", "-b", name)
            self.commit(self.repo, f"{name}-work")
            cases.append((name, name))
        cases.append(("detached", None))
        before = self.remote_refs()

        for label, branch in cases:
            if branch is None:
                self.git(self.repo, "checkout", "-q", "--detach", "main")
            else:
                self.git(self.repo, "checkout", "-q", branch)
            for args in ((), ("--lease",)):
                with self.subTest(oracle=7, case=label, args=args):
                    code, payload, out = self.push(*args)
                    self.assertEqual(code, 1, out)
                    self.assertIsInstance(payload, dict, out)
                    self.assertEqual((payload.get("pushed"), payload.get("error"), payload.get("branch")),
                                     (False, "not-a-feature-branch", branch), payload)
                    self.assertEqual(self.remote_refs(), before)

        self.git(self.repo, "checkout", "-q", "-b", "fix/b", "main")
        self.git(self.repo, "tag", "-a", "-m", "Release v9.9.9", "v9.9.9")
        for args in (("origin", "main"), ("--tags",)):
            with self.subTest(oracle=9, args=args):
                code, _, out = self.push(*args)
                self.assertEqual(code, 2, out)
                self.assertEqual(self.remote_refs(), before)


def rule_blocks(text: str) -> list[dict]:
    """Each `prefix_rule(...)` call of a rules file, keywords as Python values."""
    blocks = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "prefix_rule":
            blocks.append({kw.arg: ast.literal_eval(kw.value) for kw in node.keywords if kw.arg})
    return blocks


def commands(items: object) -> list[str]:
    """A `match` or `not_match` list as command strings (a token list joined with spaces)."""
    out = []
    for item in items or []:
        out.append(" ".join(item) if isinstance(item, (list, tuple)) else str(item))
    return out


def pattern_head(block: dict) -> list[str]:
    """The pattern tokens, an alternatives list as its first spelling (`["git", "/usr/bin/git"]`: `git`)."""
    head = []
    for token in block.get("pattern") or []:
        if isinstance(token, (list, tuple)):
            token = token[0] if token else ""
        head.append(str(token))
    return head


class HarnessWallTests(ScratchCase):
    def run_guard(self, harness: str, agent: bool, command: str) -> tuple[str | None, str, str]:
        payload = {"session_id": "session-1", "cwd": str(self.repo), "hook_event_name": "PreToolUse",
                   "tool_name": "Bash", "tool_input": {"command": command}}
        if agent:
            payload.update({"agent_id": "agent-implementer", "agent_type": "implementer"})
        shell, script = GUARDS[harness]
        result = subprocess.run([shell, str(script)], cwd=self.repo, input=json.dumps(payload), env=self.env,
                                capture_output=True, text=True, timeout=60)
        try:
            out = json.loads(result.stdout) if result.stdout.strip() else {}
        except ValueError:
            out = {}
        specific = (out.get("hookSpecificOutput") or {}) if isinstance(out, dict) else {}
        decision = specific.get("permissionDecision")
        if decision is None and result.returncode == 2:
            decision = "deny"
        reason = str(specific.get("permissionDecisionReason") or "") + "\n" + result.stderr
        return decision, reason, f"{harness} agent={agent} {command!r}: {result.returncode} {result.stdout} " \
                                 f"{result.stderr}"

    def setup_lines(self, project: Path) -> tuple[int, list[str], str]:
        result = subprocess.run([sys.executable, str(CHECKER), "--harness", "codex", "--home", str(self.home),
                                 "--repo", str(project)], cwd=self.root, env=self.env, capture_output=True,
                                text=True, timeout=180)
        output = result.stdout + result.stderr
        lines = output.splitlines()
        heads = [n for n, line in enumerate(lines) if line.startswith("User actions required")]
        return result.returncode, (lines[heads[0] + 1:] if heads else []), output

    def test_f4_claude_guard_codex_rules_and_legacy_sandbox_key(self) -> None:
        """F4, with Git Guard Effects (Supersedes oracle 33): the guards deny the lease form to a subagent; the
        Codex rules file allows the command beside the earlier `gh` prompt blocks; `check_setup` reports the
        legacy key. O10, O11, O12, Git Guard Effects O33 replacement."""
        self.git(self.repo, "checkout", "-q", "-b", "feat/x")
        self.commit(self.repo, "feature-work")

        with self.subTest(oracle=10):
            for harness in GUARDS:
                decision, reason, where = self.run_guard(harness, True, PUSH_LEASE)
                self.assertEqual(decision, "deny", where)
                self.assertIn(MAIN_SESSION_TEXT, reason, where)
                decision, _, where = self.run_guard(harness, False, PUSH_LEASE)
                self.assertNotIn(decision, ("deny", "ask"), where)
                decision, _, where = self.run_guard(harness, True, PUSH)
                self.assertNotEqual(decision, "deny", where)

        blocks = rule_blocks(RULES.read_text())
        with self.subTest(oracle=11):
            self.assertEqual(len(blocks), 7, blocks)
            allow = [b for b in blocks if b.get("decision") == "allow"]
            self.assertEqual(len(allow), 1, blocks)
            self.assertTrue({PUSH, PUSH_LEASE} <= set(commands(allow[0].get("match"))), allow[0])
            git_push = [b for b in blocks if pattern_head(b)[:2] == ["git", "push"]]
            self.assertTrue(git_push, blocks)
            for block in git_push:
                self.assertEqual(block.get("decision"), "prompt", block)
        with self.subTest(supersedes="Git Guard Effects O33"):
            for wanted in ("gh api -X POST repos/o/r/releases", "gh release delete v1.0.0"):
                holders = [b for b in blocks if wanted in commands(b.get("match"))]
                self.assertTrue(holders, (wanted, blocks))
                for block in holders:
                    self.assertEqual(block.get("decision"), "prompt", block)
            gh_blocks = [b for b in blocks if pattern_head(b)[:1] == ["gh"]]
            self.assertEqual(len(gh_blocks), 2, blocks)
            self.assertTrue(any("gh pr view 7" in commands(b.get("not_match")) for b in gh_blocks), gh_blocks)

        with self.subTest(oracle=12):
            project = self.root / "lantern-shop"
            project.mkdir()
            self.git(project, "init", "-q", "-b", "main")
            notes = self.root / "notes"
            (notes / "Features").mkdir(parents=True)
            init = subprocess.run(["node", str(INSTALLER), "init", "--yes", "--harness=codex", f"--notes={notes}"],
                                  cwd=project, env=self.env, capture_output=True, text=True, timeout=180)
            self.assertEqual(init.returncode, 0, init.stdout + init.stderr)
            config = self.codex_home / "config.toml"
            earlier = config.read_text() if config.exists() else ""
            config.write_text('sandbox_mode = "workspace-write"\n' + earlier)
            code, actions, output = self.setup_lines(project)
            self.assertEqual(code, 1, output)
            named = [line for line in actions if "sandbox_mode" in line and str(config) in line]
            self.assertTrue(named, output)
            config.write_text(earlier + '\n[profiles.x]\nsandbox_mode = "workspace-write"\n')
            _, actions, output = self.setup_lines(project)
            self.assertFalse([line for line in actions if "sandbox_mode" in line], output)


if __name__ == "__main__":
    sys.exit(unittest.main())
