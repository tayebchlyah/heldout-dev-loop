#!/usr/bin/env python3
"""Held-out acceptance tests for the push guard (spec: 20261206 Push Guard, issue #412).

One test per `## Acceptance flows` item (F<n>); each docstring names the `## Acceptance oracle` lines (O<n>)
it proves. Seams: `python3 skill/scripts/devloop.py push` run in scratch repos with a local bare remote; the
two kit hooks (`claude/hooks/git-guard.sh` with bash, `codex/hooks/git-guard.sh` with sh) fed PreToolUse JSON
on stdin; `codex/rules/default.rules` parsed as Starlark (a Python subset); `check_setup.py --harness codex`
with a temporary `CODEX_HOME`. Every name in the scratch repos is invented.

Fixture choices the spec leaves open:
- The scratch repos run with a temp `HOME`, `GIT_CONFIG_NOSYSTEM=1` and no inherited `GIT_*` variable.
- The remote is a bare repo named `origin` in the temp folder; `main` is pushed to it by a raw push in setup.
- F2 makes the remote commit the branch does not include from a second clone, then fetches it, so the
  remote-tracking ref is current and only `--force-if-includes` can refuse the push.
- "No deny and no ask": exit 0 and no `deny` or `ask` decision on stdout.
- F4 combines the new rule block with Git Guard Effects oracle 33 as the Supersedes line replaces it.
- No failure message holds the text of a file outside `tests/acceptance/`: the rules file and hook output are
  checked through counts, booleans and fixed strings; only `devloop push` JSON is echoed.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEVLOOP = REPO_ROOT / "skill" / "scripts" / "devloop.py"
RULES = REPO_ROOT / "codex" / "rules" / "default.rules"
INSTALLER = REPO_ROOT / "bin" / "install.mjs"
CHECKER = REPO_ROOT / "skill" / "scripts" / "check_setup.py"
GUARDS = {"claude": ("bash", REPO_ROOT / "claude" / "hooks" / "git-guard.sh"),
          "codex": ("sh", REPO_ROOT / "codex" / "hooks" / "git-guard.sh")}

PUSH_COMMAND = "python3 .agents/skills/dev-loop/scripts/devloop.py push"
LEASE_COMMAND = PUSH_COMMAND + " --lease"
MAIN_SESSION = "Push from the main session"
GH_MATCH = ("gh api -X POST repos/o/r/releases", "gh release delete v1.0.0")
GH_NOT_MATCH = "gh pr view 7"


def clean_env(home: Path, tmp: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("DEV_LOOP", "DEVLOOP", "CLAUDE", "CODEX", "GIT_"))}
    env.update({"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"), "TMPDIR": str(tmp),
                "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "GIT_CONFIG_NOSYSTEM": "1", "GIT_EDITOR": "true",
                "GIT_TERMINAL_PROMPT": "0", "PYTHONDONTWRITEBYTECODE": "1"})
    return env


def rule_blocks(text: str) -> list[dict] | None:
    """The keyword fields of each `prefix_rule(...)` call; None when the text does not parse."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    blocks = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "prefix_rule":
            fields: dict = {}
            for keyword in node.keywords:
                try:
                    fields[keyword.arg] = ast.literal_eval(keyword.value)
                except (ValueError, TypeError, SyntaxError, RecursionError):
                    fields[keyword.arg] = None
            blocks.append(fields)
    return blocks


def examples(value) -> set[str]:
    """A `match` or `not_match` list as command strings (a token list joined by spaces)."""
    out = set()
    for item in value if isinstance(value, (list, tuple)) else ():
        if isinstance(item, str):
            out.add(" ".join(item.split()))
        elif isinstance(item, (list, tuple)):
            out.add(" ".join(str(part) for part in item))
    return out


def tokens(pattern, index: int) -> set[str]:
    """The alternatives a pattern allows at `index`."""
    if not isinstance(pattern, (list, tuple)) or len(pattern) <= index:
        return set()
    part = pattern[index]
    if isinstance(part, str):
        return {part}
    return {str(p) for p in part} if isinstance(part, (list, tuple)) else set()


def user_action_lines(output: str) -> list[str]:
    lines = output.splitlines()
    heads = [n for n, line in enumerate(lines) if line.strip().startswith("User actions required")]
    return [line.strip() for line in lines[heads[0] + 1:]] if heads else []


class PushCase(unittest.TestCase):
    """A scratch folder with a temp `HOME`; repos with a local bare `origin`."""

    longMessage = False
    maxDiff = 0

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        for folder in (self.home / ".config", self.root / "tmp"):
            folder.mkdir(parents=True)
        self.env = clean_env(self.home, self.root / "tmp")

    def git(self, cwd: Path, *args: str) -> str:
        done = subprocess.run(["git", *args], cwd=cwd, env=self.env, capture_output=True, text=True, timeout=60)
        if done.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} failed: {done.stderr[-600:]}")
        return done.stdout.strip()

    def configure(self, repo: Path) -> None:
        for key, value in (("user.name", "Robin Quill"), ("user.email", "robin@example.invalid"),
                           ("commit.gpgsign", "false"), ("tag.gpgsign", "false"), ("core.hooksPath", "/dev/null")):
            self.git(repo, "config", key, value)

    def commit(self, repo: Path, name: str) -> str:
        (repo / f"{name}.txt").write_text(f"step {name}\n")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", name)
        return self.git(repo, "rev-parse", "HEAD")

    def new_repo(self, name: str = "lantern-desk") -> tuple[Path, Path]:
        """A repo on `main` with one commit, and a bare `origin` that holds that `main`."""
        origin = self.root / f"{name}-origin.git"
        self.git(self.root, "init", "-q", "--bare", "-b", "main", str(origin))
        repo = self.root / name
        repo.mkdir()
        self.git(repo, "init", "-q", "-b", "main")
        self.configure(repo)
        self.commit(repo, "a")
        self.git(repo, "remote", "add", "origin", str(origin))
        self.git(repo, "push", "-q", "origin", "main")
        return repo, origin

    def remote_refs(self, origin: Path) -> dict[str, str]:
        out = self.git(origin, "for-each-ref", "--format=%(refname) %(objectname)")
        return dict(line.split(" ", 1) for line in out.splitlines() if line.strip())

    def push(self, repo: Path, *args: str) -> tuple[int, dict | None, str]:
        done = subprocess.run([sys.executable, str(DEVLOOP), "push", *args], cwd=repo, env=self.env,
                              capture_output=True, text=True, timeout=120)
        try:
            data = json.loads(done.stdout)
        except ValueError:
            data = None
        return done.returncode, data if isinstance(data, dict) else None, done.stdout[-800:]


class FirstPushTests(PushCase):
    def test_f1_first_push_creates_the_remote_branch_and_tracks_it(self) -> None:
        """F1, O1: on `fix/a` with a commit and no upstream, `devloop push` exits 0 with `mode` `plain` and
        `remote` `origin`; the bare remote gets `refs/heads/fix/a` at the local HEAD, `main` there does not
        move, and `fix/a` then tracks `origin/fix/a`."""
        repo, origin = self.new_repo()
        before = self.remote_refs(origin)
        self.git(repo, "checkout", "-q", "-b", "fix/a")
        head = self.commit(repo, "b")

        code, data, out = self.push(repo)
        self.assertEqual(code, 0, f"devloop push exit {code}: {out}")
        self.assertIsNotNone(data, f"no JSON object: {out}")
        self.assertEqual((data.get("pushed"), data.get("mode"), data.get("remote"), data.get("branch")),
                         (True, "plain", "origin", "fix/a"), f"JSON: {out}")
        self.assertEqual(data.get("head"), head, f"head is not the local HEAD: {out}")

        refs = self.remote_refs(origin)
        self.assertEqual(refs.get("refs/heads/fix/a"), head, "remote fix/a is not at the local HEAD")
        self.assertEqual(refs.get("refs/heads/main"), before.get("refs/heads/main"), "remote main moved")
        self.assertEqual(self.git(repo, "rev-parse", "--abbrev-ref", "fix/a@{upstream}"), "origin/fix/a",
                         "fix/a does not track origin/fix/a")


class RebasedPushTests(PushCase):
    def test_f2_lease_push_updates_a_rebased_branch_and_refuses_an_unseen_remote_commit(self) -> None:
        """F2, O5, O6: a pushed branch rewritten by a rebase goes up with `devloop push --lease` (`mode`
        `lease`, the remote at the new HEAD); once the remote branch holds a commit the local branch does not
        include, `devloop push --lease` exits 1 with `push-failed` and the remote branch does not move."""
        repo, origin = self.new_repo()
        self.git(repo, "checkout", "-q", "-b", "feat/rebase")
        self.commit(repo, "b")
        code, data, out = self.push(repo)
        self.assertEqual(code, 0, f"first devloop push exit {code}: {out}")

        self.git(repo, "checkout", "-q", "main")
        self.commit(repo, "c")
        self.git(repo, "push", "-q", "origin", "main")
        self.git(repo, "checkout", "-q", "feat/rebase")
        self.git(repo, "rebase", "-q", "main")
        rebased = self.git(repo, "rev-parse", "HEAD")

        code, data, out = self.push(repo, "--lease")
        self.assertEqual(code, 0, f"devloop push --lease exit {code}: {out}")
        self.assertIsNotNone(data, f"no JSON object: {out}")
        self.assertEqual((data.get("pushed"), data.get("mode"), data.get("branch")), (True, "lease", "feat/rebase"),
                         f"JSON: {out}")
        self.assertEqual(self.remote_refs(origin).get("refs/heads/feat/rebase"), rebased,
                         "remote branch is not at the rebased HEAD")

        other = self.root / "other-clone"
        self.git(self.root, "clone", "-q", "-b", "feat/rebase", str(origin), str(other))
        self.configure(other)
        remote_only = self.commit(other, "d")
        self.git(other, "push", "-q", "origin", "feat/rebase")
        self.git(repo, "fetch", "-q", "origin")
        self.git(repo, "commit", "-q", "--amend", "-m", "b rewritten")

        code, data, out = self.push(repo, "--lease")
        self.assertEqual(code, 1, f"devloop push --lease over an unseen commit exit {code}: {out}")
        self.assertIsNotNone(data, f"no JSON object: {out}")
        self.assertEqual((data.get("pushed"), data.get("error")), (False, "push-failed"), f"JSON: {out}")
        self.assertEqual(self.remote_refs(origin).get("refs/heads/feat/rebase"), remote_only,
                         "remote branch moved")


class RefusalTests(PushCase):
    def test_f3_main_detached_head_plain_branch_and_refspec_push_nothing(self) -> None:
        """F3, O7, O9 (first form): on `main` (ahead of the remote), on a detached HEAD and on `topic`,
        `devloop push` and `devloop push --lease` exit 1 with `not-a-feature-branch`; on a feature branch,
        `devloop push origin main` exits 2. The remote refs never change."""
        repo, origin = self.new_repo()
        self.commit(repo, "b")
        before = self.remote_refs(origin)

        cases = (("main", ("checkout", "-q", "main"), "main"),
                 ("detached", ("checkout", "-q", "--detach", "HEAD"), None),
                 ("topic", ("checkout", "-q", "-b", "topic", "main"), "topic"))
        for label, checkout, branch in cases:
            self.git(repo, *checkout)
            for args in ((), ("--lease",)):
                with self.subTest(case=label, args=args):
                    code, data, out = self.push(repo, *args)
                    self.assertEqual(code, 1, f"{label} {args}: exit {code}: {out}")
                    self.assertIsNotNone(data, f"{label} {args}: no JSON object: {out}")
                    self.assertEqual((data.get("pushed"), data.get("error"), data.get("branch")),
                                     (False, "not-a-feature-branch", branch), f"{label} {args}: {out}")
                    self.assertEqual(self.remote_refs(origin), before, f"{label} {args}: remote changed")

        with self.subTest(case="positional refspec"):
            self.git(repo, "checkout", "-q", "-b", "feat/z", "main")
            code, _, out = self.push(repo, "origin", "main")
            self.assertEqual(code, 2, f"devloop push origin main exit {code}: {out}")
            self.assertEqual(self.remote_refs(origin), before, "positional refspec: remote changed")


class HarnessWallTests(PushCase):
    def setUp(self) -> None:
        super().setUp()
        self.repo, _ = self.new_repo("parcel-desk")
        self.git(self.repo, "checkout", "-q", "-b", "feat/x")
        self.commit(self.repo, "b")
        self.git(self.repo, "push", "-q", "-u", "origin", "feat/x")

    def run_guard(self, harness: str, agent: bool, command: str) -> tuple[int, str | None, str, str]:
        """Exit code, stdout decision, stdout reason, stderr of one guard run."""
        payload = {"session_id": "session-1", "cwd": str(self.repo), "hook_event_name": "PreToolUse",
                   "tool_name": "Bash", "tool_input": {"command": command}}
        if agent:
            payload.update({"agent_id": "agent-implementer", "agent_type": "implementer"})
        shell, script = GUARDS[harness]
        done = subprocess.run([shell, str(script)], cwd=self.repo, input=json.dumps(payload), env=self.env,
                              capture_output=True, text=True, timeout=60)
        try:
            out = json.loads(done.stdout) if done.stdout.strip() else {}
        except ValueError:
            out = {}
        specific = (out.get("hookSpecificOutput") or {}) if isinstance(out, dict) else {}
        return (done.returncode, specific.get("permissionDecision"),
                str(specific.get("permissionDecisionReason") or ""), done.stderr)

    def check_setup(self, codex_home: Path, project: Path) -> tuple[int, list[str]]:
        fake = self.root / "fake-codex"
        if not fake.is_dir():
            fake.mkdir()
            (fake / "codex").write_text("#!/bin/sh\necho 'codex-cli 0.200.0'\n")
            (fake / "codex").chmod(0o755)
        env = {**self.env, "CODEX_HOME": str(codex_home),
               "PATH": f"{fake}{os.pathsep}{self.env.get('PATH', '')}"}
        done = subprocess.run([sys.executable, str(CHECKER), "--harness", "codex", "--home", str(self.home),
                               "--repo", str(project)], env=env, capture_output=True, text=True, timeout=180)
        return done.returncode, user_action_lines(done.stdout + "\n" + done.stderr)

    def test_f4_guards_rules_and_setup_wall_the_push_command(self) -> None:
        """F4, O10, O11, O12, with Git Guard Effects oracle 33 as replaced (Supersedes): both guards deny
        `devloop.py push --lease` to a subagent with "Push from the main session" and let the main session
        and a subagent plain push through; the Codex rules file has 7 blocks, the push block allows both
        forms, the two `gh` blocks and the `git push` block still prompt; `check_setup.py --harness codex`
        fails on a root `sandbox_mode` in `$CODEX_HOME/config.toml`, not on one inside a profile table."""
        with self.subTest(oracle=10, harness="claude"):
            code, decision, _, stderr = self.run_guard("claude", True, LEASE_COMMAND)
            self.assertEqual(code, 2, f"claude subagent lease: exit {code}, expected 2")
            self.assertTrue(MAIN_SESSION in stderr, "claude subagent lease: reason lacks the main session text")
            code, decision, _, _ = self.run_guard("claude", False, LEASE_COMMAND)
            self.assertEqual(code, 0, f"claude main lease: exit {code}")
            self.assertFalse(decision in ("deny", "ask"), f"claude main lease: decision {decision}")
            code, decision, _, _ = self.run_guard("claude", True, PUSH_COMMAND)
            self.assertEqual(code, 0, f"claude subagent plain: exit {code}")
            self.assertFalse(decision == "deny", "claude subagent plain: denied")
        with self.subTest(oracle=10, harness="codex"):
            code, decision, reason, _ = self.run_guard("codex", True, LEASE_COMMAND)
            self.assertEqual((code, decision), (0, "deny"), f"codex subagent lease: exit {code}, decision {decision}")
            self.assertTrue(MAIN_SESSION in reason, "codex subagent lease: reason lacks the main session text")
            code, decision, _, _ = self.run_guard("codex", False, LEASE_COMMAND)
            self.assertEqual(code, 0, f"codex main lease: exit {code}")
            self.assertFalse(decision in ("deny", "ask"), f"codex main lease: decision {decision}")
            code, decision, _, _ = self.run_guard("codex", True, PUSH_COMMAND)
            self.assertEqual(code, 0, f"codex subagent plain: exit {code}")
            self.assertFalse(decision == "deny", "codex subagent plain: denied")

        blocks = rule_blocks(RULES.read_text()) if RULES.is_file() else None
        with self.subTest(oracle="11, Git Guard Effects 33 as replaced"):
            self.assertIsNotNone(blocks, "rules file missing or not Starlark")
            self.assertEqual(len(blocks), 7, f"{len(blocks)} prefix_rule blocks, expected 7")
            push_blocks = [b for b in blocks if PUSH_COMMAND in examples(b.get("match"))]
            self.assertEqual(len(push_blocks), 1, f"{len(push_blocks)} blocks match the push command, expected 1")
            self.assertEqual(push_blocks[0].get("decision"), "allow", "push block decision is not allow")
            self.assertTrue(LEASE_COMMAND in examples(push_blocks[0].get("match")),
                            "push block match list lacks the lease form")
            git_push = [b for b in blocks if "git" in tokens(b.get("pattern"), 0)
                        and "push" in tokens(b.get("pattern"), 1)]
            self.assertTrue(git_push, "no git push block")
            self.assertTrue(all(b.get("decision") == "prompt" for b in git_push), "git push block does not prompt")
            gh = [b for b in blocks if "gh" in tokens(b.get("pattern"), 0)]
            self.assertEqual(len(gh), 2, f"{len(gh)} gh blocks, expected 2")
            self.assertTrue(all(b.get("decision") == "prompt" for b in gh), "a gh block does not prompt")
            gh_match = set().union(*(examples(b.get("match")) for b in gh))
            gh_not_match = set().union(*(examples(b.get("not_match")) for b in gh))
            self.assertTrue(all(c in gh_match for c in GH_MATCH), "gh match lists lack a named command")
            self.assertTrue(GH_NOT_MATCH in gh_not_match, "gh not_match lists lack gh pr view 7")

        project = self.root / "tea-shop"
        project.mkdir()
        self.git(project, "init", "-q", "-b", "main")
        notes = self.root / "notes"
        (notes / "Features").mkdir(parents=True)
        done = subprocess.run(["node", str(INSTALLER), "init", "--yes", "--harness=codex", f"--notes={notes}"],
                              cwd=project, env=self.env, capture_output=True, text=True, timeout=180)
        self.assertEqual(done.returncode, 0, f"install init exit {done.returncode}")
        codex_home = self.root / "codex-home"
        codex_home.mkdir()
        config = codex_home / "config.toml"
        with self.subTest(oracle=12, form="root key"):
            config.write_text('sandbox_mode = "workspace-write"\n')
            code, actions = self.check_setup(codex_home, project)
            self.assertEqual(code, 1, f"check_setup exit {code}, expected 1")
            named = [line for line in actions if "sandbox_mode" in line and str(config) in line]
            self.assertTrue(named, "no User actions line names sandbox_mode and the config path")
        with self.subTest(oracle=12, form="profile key"):
            config.write_text('[profiles.x]\nsandbox_mode = "workspace-write"\n')
            code, actions = self.check_setup(codex_home, project)
            named = [line for line in actions if "sandbox_mode" in line]
            self.assertEqual(len(named), 0, f"{len(named)} User actions lines name sandbox_mode, expected 0")


if __name__ == "__main__":
    unittest.main()
