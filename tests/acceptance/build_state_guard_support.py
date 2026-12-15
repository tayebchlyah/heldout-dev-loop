#!/usr/bin/env python3
"""Shared fixtures of the held-out build state guard tests (spec: 20261215 Build State Guard, issue #437).

Seam 1 of the spec: the `devloop.py build ...` process of the kit source with the Build Driver setup
(`build_driver_support.py`: scratch project, bare `origin`, stub `gh`, fake `claude` and `codex` first on `PATH`).
Every name in the scratch repos is invented.

Fixture choices the spec leaves open:
- The fakes are the Build Driver fakes with two step keys more: `session` replaces the session id the fake reports
  in its first event; `link` (a list of paths) plants, in the fake's `TMPDIR`, a symlink `escape-<i>` to each path
  and a folder `locked` (mode `0500`) that holds a file and a second symlink `escape-<i>` to each path, so that
  removing the folder needs its modes opened; the fake logs to `links.jsonl` once the links exist.
- F6 links a host file of mode `0400` (the oracle) and a host folder of mode `0500` (D8: no link target changes
  mode).
- A planted record is a copy of a `run.json` the CLI wrote, with one field changed.
- "No child starts" for a planted run: no fake start whose prompt holds `Build run: <run>`, and no worktree folder
  `<main>/.claude/worktrees/<run>`.
- The supervisor's host runs are seen two ways, both recorded: a `sitecustomize.py` on `PYTHONPATH` that logs each
  Python process whose command line holds `devloop.py` (the word after it, and `DEVLOOP_EXPECT_COMMON`), and a `git`
  first on `PATH` that logs the same for each call whose parent command line holds `devloop.py`.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
import time
from pathlib import Path

from build_driver_support import FAKE, BuildCase, Project, jsonl, put

HOST = "dev-loop-host"
SID_ANCHOR = 'sid = resumed or "%s-%s-%d" % (NAME, target, n)'
WAIT_ANCHOR = 'if step.get("wait"):'
LINK = r'''
if step.get("link"):
    tmp = os.environ.get("TMPDIR", "")
    locked = os.path.join(tmp, "locked")
    os.makedirs(locked)
    with open(os.path.join(locked, "note.txt"), "w") as handle:
        handle.write("left by this child\n")
    for i, path in enumerate(step["link"]):
        os.symlink(path, os.path.join(tmp, "escape-%d" % i))
        os.symlink(path, os.path.join(locked, "escape-%d" % i))
    os.chmod(locked, 0o500)
    log("links.jsonl", {"target": target, "n": n, "tmpdir": tmp})
'''

SITE = r'''
import os, sys
try:
    _argv = list(getattr(sys, "orig_argv", None) or sys.argv)
    _at = [i for i, a in enumerate(_argv) if a.endswith("devloop.py")]
    if _at and _at[0] + 1 < len(_argv):
        import fcntl, json
        with open(LOG, "a") as _handle:
            fcntl.flock(_handle, fcntl.LOCK_EX)
            _handle.write(json.dumps({"via": "python", "command": _argv[_at[0] + 1], "pid": os.getpid(),
                                      "expect": os.environ.get("DEVLOOP_EXPECT_COMMON")}) + "\n")
except Exception:
    pass
'''

GIT = r'''
import fcntl, json, os, subprocess, sys
try:
    parent = subprocess.run(["ps", "-o", "args=", "-p", str(os.getppid())], capture_output=True, text=True,
                            timeout=10).stdout.split()
except Exception:
    parent = []
at = [i for i, a in enumerate(parent) if a.endswith("devloop.py")]
if at and at[0] + 1 < len(parent):
    with open(LOG, "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.write(json.dumps({"via": "git", "command": parent[at[0] + 1], "pid": os.getppid(),
                                 "expect": os.environ.get("DEVLOOP_EXPECT_COMMON")}) + "\n")
os.execv(REAL, [REAL] + sys.argv[1:])
'''


def mode(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


def prompt_of(call: dict) -> str:
    argv = call.get("argv") or []
    if call.get("name") == "claude":
        return argv[argv.index("-p") + 1] if "-p" in argv[:-1] else ""
    return argv[-1] if argv else ""


class GuardCase(BuildCase):
    """A Build Driver scratch root whose fakes know `session` and `link`; read-only folders opened before removal."""

    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(self.open_tree)

    def open_tree(self) -> None:
        for folder, dirs, _ in os.walk(self.root):
            for name in dirs:
                path = os.path.join(folder, name)
                if not os.path.islink(path):
                    try:
                        os.chmod(path, 0o700)
                    except OSError:
                        pass

    def guard_project(self, harness: str = "both") -> Project:
        p = self.project(harness)
        self.assertIn(SID_ANCHOR, FAKE, msg="the Build Driver fake changed: no session line")
        self.assertIn(WAIT_ANCHOR, FAKE, msg="the Build Driver fake changed: no wait step")
        text = FAKE.replace(SID_ANCHOR, 'sid = step.get("session") or ' + SID_ANCHOR.split("= ", 1)[1], 1)
        text = text.replace(WAIT_ANCHOR, LINK + WAIT_ANCHOR, 1)
        for name in ("claude", "codex"):
            put(p.fakes / name, f"#!{sys.executable}\n{text}")
            (p.fakes / name).chmod(0o755)
        return p

    def recorder(self, p: Project) -> tuple[dict[str, str], Path]:
        """The environment of `build start` with the host run recorders, and their log."""
        folder, log = p.root / "recorder", p.root / "host-runs.jsonl"
        real = shutil.which("git", path=p.base_env.get("PATH"))
        self.assertTrue(real, msg="no git on PATH")
        put(folder / "sitecustomize.py", f"LOG = {str(log)!r}\n{SITE}")
        put(folder / "git", f"#!{sys.executable}\nREAL = {real!r}\nLOG = {str(log)!r}\n{GIT}")
        (folder / "git").chmod(0o755)
        env = {**p.env, "PATH": f"{folder}{os.pathsep}{p.env['PATH']}", "PYTHONPATH": str(folder)}
        return env, log

    def host_root(self, p: Project) -> Path:
        return p.common / HOST

    def old_root(self, p: Project) -> Path:
        return p.common / "dev-loop" / "builds"

    def record(self, p: Project, run: str) -> dict:
        path = p.run_dir(run) / "run.json"
        self.assertTrue(path.is_file(), msg=f"no run.json of {run} under <common>/{HOST}/builds/")
        return json.loads(path.read_text())

    def plant(self, folder: Path, data: dict) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)
        put(folder / "run.json", json.dumps(data, indent=2) + "\n")
        (folder / "run.json").chmod(0o600)

    def listed(self, p: Project, *args: str) -> list[str]:
        code, out = p.build("status", *args)
        self.assertEqual(code, 0, msg=f"build status {' '.join(args)}: exit {code}: {json.dumps(out)[:600]}")
        return [str(r.get("run")) for r in out.get("runs") or []]

    def started(self, p: Project, run: str) -> bool:
        """A fake start for `run`, or its worktree folder."""
        return (any(f"Build run: {run}" in prompt_of(c) for c in p.calls())
                or (p.project / ".claude" / "worktrees" / run).exists())

    def wait_dead(self, pid: object, timeout: float = 30) -> bool:
        if not isinstance(pid, int):
            return True
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not self.alive(pid):
                return True
            time.sleep(0.2)
        return not self.alive(pid)

    def wait_ended(self, p: Project, run: str, timeout: float = 60) -> dict:
        """The status of `run` once it is `ended`, whatever the result, or the last status seen."""
        deadline, found = time.time() + timeout, {}
        while time.time() < deadline:
            found = p.status_of(run)
            if found.get("state") == "ended":
                break
            time.sleep(0.5)
        return found

    def settle(self, p: Project, *runs: str) -> None:
        """Wait until the supervisor of each run is gone."""
        for run in runs:
            path = p.run_dir(run) / "run.json"
            if path.is_file():
                self.wait_dead(json.loads(path.read_text()).get("supervisor_pid"))


def host_runs(log: Path) -> dict[str, list]:
    """`DEVLOOP_EXPECT_COMMON` values seen per `devloop.py` command."""
    seen: dict[str, list] = {}
    for line in jsonl(log):
        seen.setdefault(str(line.get("command")), []).append(line.get("expect"))
    return seen
