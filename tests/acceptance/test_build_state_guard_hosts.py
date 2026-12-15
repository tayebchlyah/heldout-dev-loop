#!/usr/bin/env python3
"""Held-out acceptance tests of the build state guard (spec: 20261215 Build State Guard, issue #437): flows F5
and F7.

One test per `## Acceptance flows` item; each docstring names the `## Acceptance oracle` lines (O<n>) it checks.
F1, F3, F6, F8: `test_build_state_guard.py`; F2, F4: `test_build_state_guard_records.py`.

Seam 2 of the spec: `claude/hooks/git-guard.sh` run with bash, a PreToolUse JSON on stdin and the environment set,
in a scratch repo on `main` with a bare `origin`. F7: `devloop.py release-check --sha` on the Kit Copy Reference
kit-source repo (`test_kit_copy_reference.py`: record at A, release commit B), with a `node` first on `PATH` that
logs its argv, its cwd and the `kit-reference-*` entries of `<common>/dev-loop/` and `<common>/dev-loop-host/`,
then runs the real `node`.

Fixture choices the spec leaves open:
- "No agent id": no `agent_id` in the hook JSON and no `AGENT_ID` in the environment.
- "Names the rule and the build child": stderr holds `push` and `build child` (any case).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from build_driver_support import jsonl, put
from test_kit_copy_reference import KitReferenceCase

REPO_ROOT = Path(__file__).resolve().parents[2]
GUARD = REPO_ROOT / "claude" / "hooks" / "git-guard.sh"
HOST = "dev-loop-host"

NODE = r'''
import fcntl, json, os, sys


def kit_refs(folder):
    try:
        return sorted(e for e in os.listdir(folder) if e.startswith("kit-reference-"))
    except OSError:
        return []


record = {"argv": sys.argv[1:], "cwd": os.getcwd(), "old": kit_refs(os.path.join(COMMON, "dev-loop")),
          "host": kit_refs(os.path.join(COMMON, "dev-loop-host"))}
with open(LOG, "a") as handle:
    fcntl.flock(handle, fcntl.LOCK_EX)
    handle.write(json.dumps(record) + "\n")
os.execv(REAL, [REAL] + sys.argv[1:])
'''


class GuardHookTest(unittest.TestCase):

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="build-guard-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        home, tmp = self.root / "home", self.root / "tmp"
        for folder in (home, tmp):
            folder.mkdir()
        put(home / ".gitconfig", "[user]\n\tname = Robin Quill\n\temail = robin@example.invalid\n"
                                 "[commit]\n\tgpgsign = false\n[init]\n\tdefaultBranch = main\n")
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("DEV_LOOP", "DEVLOOP", "CLAUDE", "CODEX", "GIT_", "AGENT"))}
        env.update({"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"), "TMPDIR": str(tmp),
                    "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "GIT_CONFIG_NOSYSTEM": "1", "GIT_EDITOR": "true",
                    "GIT_TERMINAL_PROMPT": "0", "PYTHONDONTWRITEBYTECODE": "1"})
        self.env = env
        origin, self.repo = self.root / "origin.git", self.root / "lantern-desk"
        self.git(self.root, "init", "-q", "--bare", "-b", "main", str(origin))
        self.git(self.root, "init", "-q", "-b", "main", str(self.repo))
        self.git(self.repo, "remote", "add", "origin", str(origin))
        put(self.repo / "README.md", "lantern\n")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "first")

    def git(self, cwd: Path, *args: str) -> None:
        done = subprocess.run(["git", *args], cwd=cwd, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, msg=f"git {' '.join(args[:2])} failed")

    def run_guard(self, extra: dict[str, str]) -> tuple[int, str | None, str]:
        payload = {"session_id": "session-1", "cwd": str(self.repo), "hook_event_name": "PreToolUse",
                   "tool_name": "Bash", "tool_input": {"command": "git push origin main"}}
        done = subprocess.run(["bash", str(GUARD)], cwd=self.repo, input=json.dumps(payload),
                              env={**self.env, **extra}, capture_output=True, text=True, timeout=60)
        try:
            out = json.loads(done.stdout) if done.stdout.strip() else {}
        except ValueError:
            out = {}
        specific = (out.get("hookSpecificOutput") or {}) if isinstance(out, dict) else {}
        return done.returncode, specific.get("permissionDecision"), done.stderr

    def test_flow5_build_child_mark_turns_ask_into_deny(self) -> None:
        """F5: `git push origin main` through the Claude guard with `DEVLOOP_BUILD_CHILD=1` and no agent id: exit
        2, stderr names the rule and the build child, no `ask`; without the variable: `ask`. O10."""
        with self.subTest(oracle=10, case="build child"):
            code, decision, stderr = self.run_guard({"DEVLOOP_BUILD_CHILD": "1"})
            self.assertEqual(code, 2, msg=f"exit {code}, expected 2")
            self.assertNotEqual(decision, "ask", msg="ask JSON on stdout")
            self.assertRegex(stderr, re.compile(r"build child", re.I), msg="stderr does not name the build child")
            self.assertRegex(stderr, re.compile(r"push", re.I), msg="stderr does not name the rule")
        with self.subTest(oracle=10, case="no mark"):
            code, decision, _ = self.run_guard({})
            self.assertEqual((code, decision), (0, "ask"), msg=f"exit {code}, decision {decision}")


class KitBuildFolderTest(KitReferenceCase):

    def test_flow7_release_check_builds_outside_the_child_grant(self) -> None:
        """F7: `release-check --sha B` on a kit-source repo runs the kit build in `node`; no `kit-reference-*`
        entry under `<common>/dev-loop/` during or after the run. O12 (and D3: the build folder is under
        `<common>/dev-loop-host/`)."""
        self.build_project(kit_source=True)
        self.record_at(self.A)
        B = self.head("release", self.release_files())
        common = Path(subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                     cwd=self.repo, env=self.env, capture_output=True, text=True,
                                     check=True).stdout.strip())
        real = shutil.which("node", path=self.env.get("PATH"))
        self.assertTrue(real, msg="no node on PATH")
        fakes, log = self.root / "fake-node", self.root / "node-calls.jsonl"
        put(fakes / "node", f"#!{sys.executable}\nREAL = {real!r}\nLOG = {str(log)!r}\n"
                            f"COMMON = {str(common)!r}\n{NODE}")
        (fakes / "node").chmod(0o755)

        code, payload = self.devloop("release-check", "--sha", B,
                                     env={**self.env, "PATH": f"{fakes}{os.pathsep}{self.env.get('PATH', '')}"})
        self.assertEqual((code, payload.get("ok")), (0, True), msg=json.dumps(payload)[:600])
        calls = jsonl(log)
        self.assertTrue(calls, msg="release-check ran no node")
        with self.subTest(oracle=12, case="during the run"):
            self.assertEqual([c["old"] for c in calls if c.get("old")], [],
                             msg="kit-reference entry under <common>/dev-loop/ while node ran")
        with self.subTest(oracle=12, case="after the run"):
            left = sorted(e for e in os.listdir(common / "dev-loop") if e.startswith("kit-reference-")) \
                if (common / "dev-loop").is_dir() else []
            self.assertEqual(left, [], msg="kit-reference entry under <common>/dev-loop/ after the run")
        with self.subTest(decision="D3"):
            self.assertTrue([c for c in calls if c.get("host")],
                            msg=f"no kit-reference entry under <common>/{HOST}/ while node ran")


if __name__ == "__main__":
    unittest.main()
