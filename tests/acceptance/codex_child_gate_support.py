#!/usr/bin/env python3
"""Shared fixtures of the held-out Codex child gate tests (spec: 20261226 Codex Child Gate, issue #490).

Seam 1 of the spec: `devloop.py build start`, `resume`, `nudge` and `stop` with the Build Driver setup
(`build_driver_support.py`: scratch project, bare `origin`, stub `gh`, fake `claude` and `codex` first on `PATH`).
Every name in the scratch repos is invented.

Fixture choices the spec leaves open:
- A fake session has one step key more: `do`, the name of a `Child` method that the fake runs in the worktree after
  its first events. Each method writes what it saw to `notes.jsonl`. With no `DEVLOOP_GATE_ROUTE` a method does
  nothing, except `elsewhere`.
- The scratch main checkout holds a fake `.dev-loop/hooks/codex/sandbox.py`, committed with a MANIFEST and hook
  hashes that match it, so that `check_setup.py --harness codex` passes. It logs its path, argv, environment, `-I`
  and stdin to `launches.jsonl`, then runs the command in the worktree, in its own process group. While the file
  `launcher-fails` exists it prints `Sandbox startup failed: x` and ends with 125.
- `scripts/gate.sh` and the acceptance command run `probe.py`: it logs its environment, begin and end to
  `probes.jsonl`, prints one line on stdout and one on stderr, then does what `mode.json` says (`junit`, `hold`,
  `exit`). A direct request runs `probe.py <label> [<hold>]`.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from build_driver_support import ACCEPTANCE_COMMAND, DEVLOOP, FAKE, BuildCase, Project, jsonl, put

ROUTE = "DEVLOOP_GATE_ROUTE"
OPEN_EVERYWHERE = "DEVLOOP_TEST_GATE_ROUTE"
MANIFEST = ".dev-loop/MANIFEST.json"
LAUNCHER = ".dev-loop/hooks/codex/sandbox.py"
STARTUP_FAILURE = "Sandbox startup failed: x"
GUARD = ("export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.fsmonitor GIT_CONFIG_VALUE_0=false\n"
         ': "the probe writes its JUnit file to ${DEVLOOP_REPORT_DIR:-no folder}"')
WAIT_ANCHOR = 'if step.get("wait"):'
MIB = 1024 * 1024

DO = f'''
if step.get("do"):
    sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})
    import codex_child_gate_support
    codex_child_gate_support.Child(HERE, cwd, target, n).perform(step["do"])
'''

PROBE = r'''
import fcntl, json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
label = sys.argv[1]
mode = {"hold": float(sys.argv[2])} if len(sys.argv) > 2 else {}
if label in ("gate", "acceptance") and os.path.exists(os.path.join(HERE, "mode.json")):
    with open(os.path.join(HERE, "mode.json")) as handle:
        mode = json.load(handle)


def log(event):
    with open(os.path.join(HERE, "probes.jsonl"), "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.write(json.dumps({"label": label, "event": event, "env": dict(os.environ), "cwd": os.getcwd(),
                                 "pid": os.getpid(), "ppid": os.getppid(), "time": time.time()}) + "\n")


log("begin")
print("pelican %s stdout" % label, flush=True)
print("pelican %s stderr" % label, file=sys.stderr, flush=True)
if mode.get("junit"):
    with open(os.path.join(os.environ["DEVLOOP_REPORT_DIR"], "pelican.xml"), "w") as handle:
        handle.write(mode["junit"])
time.sleep(mode.get("hold", 0))
log("end")
sys.exit(mode.get("exit", 0))
'''

SANDBOX = r'''
import fcntl, json, os, subprocess, sys
HERE = FAKES
null = os.fstat(0).st_rdev == os.stat("/dev/null").st_rdev
with open(os.path.join(HERE, "launches.jsonl"), "a") as handle:
    fcntl.flock(handle, fcntl.LOCK_EX)
    handle.write(json.dumps({"argv": sys.argv[1:], "env": dict(os.environ), "isolated": sys.flags.isolated,
                             "stdin_null": null, "path": os.path.realpath(__file__)}) + "\n")
if os.path.exists(os.path.join(HERE, "launcher-fails")):
    print("Sandbox startup failed: x", file=sys.stderr, flush=True)
    sys.exit(125)
at = sys.argv.index("--")
sys.exit(subprocess.run(sys.argv[at + 1:], cwd=sys.argv[2]).returncode)
'''


def junit(red: bool) -> str:
    """A report of two cases, `test_blue` and `test_red`; the second one fails when `red`."""
    failure = '<failure message="red widget">red widget</failure>' if red else ""
    return (f'<testsuites><testsuite name="pelican" tests="2" failures="{int(red)}">'
            '<testcase classname="pelican.widgets" name="test_blue" time="0.01"/>'
            f'<testcase classname="pelican.widgets" name="test_red" time="0.01">{failure}</testcase>'
            "</testsuite></testsuites>")


def route_of(call: dict) -> dict | None:
    """The parsed `DEVLOOP_GATE_ROUTE` of a fake start, None when the child has none."""
    value = (call.get("env") or {}).get(ROUTE)
    return None if value is None else json.loads(value)


def alive(pid: int) -> bool:
    """`pid` is a process that runs, not a zombie."""
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


def accepts(port: int) -> bool:
    """Something on the loopback port accepts a connection."""
    try:
        socket.create_connection(("127.0.0.1", port), timeout=2).close()
    except OSError:
        return False
    return True


class Child:
    """What a fake `codex` session does in the worktree of its run."""

    def __init__(self, here: str, cwd: str, target: str, n: int) -> None:
        self.fakes, self.cwd, self.target, self.n = Path(here), cwd, target, n
        self.route = json.loads(os.environ.get(ROUTE) or "null")

    def perform(self, name: str) -> None:
        """Run the method `name`; a failure of it is a note `error`."""
        if self.route is None and name != "elsewhere":
            return
        try:
            getattr(self, name)()
        except Exception as exc:
            self.note("error", action=name, error=repr(exc))

    def note(self, name: str, **data: object) -> None:
        with open(self.fakes / "notes.jsonl", "a") as handle:
            handle.write(json.dumps({"note": name, "target": self.target, "n": self.n, **data}) + "\n")

    def mode(self, **mode: object) -> None:
        put(self.fakes / "mode.json", json.dumps(mode))

    def launches(self) -> int:
        return len(jsonl(self.fakes / "launches.jsonl"))

    def kit(self, *args: str, cwd: Path | None = None, route: dict | None = None) -> dict:
        env = {**os.environ, **({ROUTE: json.dumps(route)} if route else {})}
        return kit_result(subprocess.run([sys.executable, str(DEVLOOP), *args], cwd=cwd or self.cwd, env=env,
                                         stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=50))

    def request(self, label: str, hold: float = 0) -> dict:
        return {"token": self.route["token"], "env": {},
                "command": [sys.executable, str(self.fakes / "probe.py"), label, str(hold)]}

    def ask(self, request: dict) -> dict:
        """One request on its own connection, read until its `exit` or `error` line."""
        replies, problem = [], None
        try:
            with socket.create_connection(("127.0.0.1", self.route["port"]), timeout=40) as connection:
                try:
                    connection.sendall(json.dumps(request).encode() + b"\n")
                except OSError as exc:
                    problem = repr(exc)
                for line in connection.makefile("rb"):
                    replies.append(json.loads(line))
                    if "exit" in replies[-1] or "error" in replies[-1]:
                        break
        except OSError as exc:
            problem = repr(exc)
        output = b"".join(base64.b64decode(reply["out"]) for reply in replies if "out" in reply)
        last = replies[-1] if replies else {}
        return {"exit": last.get("exit"), "error": last.get("error"), "output": output.decode(),
                "problem": problem}

    def wait_probe(self, label: str, count: int = 1, timeout: float = 30) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            begun = [p for p in jsonl(self.fakes / "probes.jsonl")
                     if (p["label"], p["event"]) == (label, "begin")]
            if len(begun) >= count:
                return begun[-1]
            time.sleep(0.1)
        raise AssertionError(f"probe {label} did not start")

    def green(self) -> None:
        """Flow 1: one green gate."""
        self.mode(exit=0)
        self.note("green", **self.kit("gate", "--summary"))

    def red_and_acceptance(self) -> None:
        """Flow 2: a red gate with a report, a scoped gate, a gate with no scope, the acceptance run."""
        self.mode(exit=3, junit=junit(red=True))
        self.note("red", **self.kit("gate", "--summary"))
        self.mode(exit=0)
        self.note("changed", **self.kit("gate", "--summary", "--changed"))
        self.note("full", scope_in_child="GATE_SCOPE" in os.environ, **self.kit("gate", "--summary"))
        self.mode(exit=0, junit=junit(red=False))
        before = self.launches()
        self.note("acceptance", before=before, **self.kit("acceptance"))

    def refusals(self) -> None:
        """Flow 3: refused requests and one correct request, a launcher that cannot start, a closed port."""
        good = self.request("refused")
        bad = {"wrong token": {**good, "token": "0" * 64},
               "worktree key": {**good, "worktree": self.cwd},
               "PATH in env": {**good, "env": {"PATH": os.environ["PATH"]}},
               "empty command": {**good, "command": []},
               "line over 1 MiB": {**good, "command": [*good["command"], "x" * MIB]}}
        for case, request in bad.items():
            self.note("refused", case=case, reply=self.ask(request), launches=self.launches())
        self.note("correct", reply=self.ask(self.request("correct")), launches=self.launches())

        self.mode(exit=0)
        flag = self.fakes / "launcher-fails"
        put(flag, "")
        self.note("startup", **self.kit("gate", "--summary"))
        flag.unlink()

        before = self.launches()
        with socket.socket() as bound:
            bound.bind(("127.0.0.1", 0))
            closed = {**self.route, "port": bound.getsockname()[1]}
        result = self.kit("gate", "--summary", route=closed)
        self.note("closed", launches=self.launches() - before, **result)

    def two_then_leave(self) -> None:
        """Flow 4, first start: two requests at the same time, then the session ends while a gate runs."""
        replies: dict[str, dict] = {}
        barrier = threading.Barrier(2)

        def one(label: str) -> None:
            barrier.wait()
            replies[label] = self.ask(self.request(label, 1.5))

        threads = [threading.Thread(target=one, args=(label,)) for label in ("left", "right")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.note("pair", replies=replies)
        self.hold_gate(own_session=True)

    def old_token_then_wait(self) -> None:
        """Flow 4, after `resume`: the token of the start before, then a wait for the nudge."""
        self.old_token()
        time.sleep(120)

    def old_token_then_gate(self) -> None:
        """Flow 4, after `nudge`: the token of the start before, then a gate that runs until `build stop`."""
        self.old_token()
        self.hold_gate(own_session=False)
        time.sleep(120)

    def old_token(self) -> None:
        previous = [c for c in jsonl(self.fakes / "calls.jsonl")
                    if (c["target"], c["n"]) == (self.target, self.n - 1)][-1]
        old = self.ask({**self.request("old"), "token": route_of(previous)["token"]})
        self.note("tokens", old=old, new=self.ask(self.request("new")))

    def hold_gate(self, own_session: bool) -> None:
        count = len([p for p in jsonl(self.fakes / "probes.jsonl") if (p["label"], p["event"]) == ("gate", "begin")])
        self.mode(hold=90)
        client = subprocess.Popen([sys.executable, str(DEVLOOP), "gate", "--summary"], cwd=self.cwd,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  start_new_session=own_session)
        gate = self.wait_probe("gate", count + 1)
        self.note("held", client=client.pid, gate=[gate["pid"], gate["ppid"]])

    def elsewhere(self) -> None:
        """Flow 5: a gate in another repository."""
        self.mode(exit=0)
        self.note("elsewhere", **self.kit("gate", "--summary", cwd=self.fakes.parent / "other-repo"))


def kit_result(done: subprocess.CompletedProcess[str]) -> dict:
    """Exit code, JSON and log text of a `gate` or `acceptance` run."""
    try:
        out = json.loads(done.stdout)
    except ValueError:
        out = {"unparsed_stdout": done.stdout[-400:]}
    log = Path(str(out.get("log") or "missing"))
    return {"code": done.returncode, "out": out, "log": log.read_text() if log.is_file() else None}


class ChildGateCase(BuildCase):
    """A Build Driver scratch project whose main checkout holds the fake launcher."""

    def gate_project(self) -> Project:
        p = self.project()
        for env in (p.base_env, p.env):
            env.pop("GATE_SCOPE", None)
        self.assertIn(WAIT_ANCHOR, FAKE, msg="the Build Driver fake changed: no wait step")
        text = FAKE.replace(WAIT_ANCHOR, DO + WAIT_ANCHOR, 1)
        for name in ("claude", "codex"):
            put(p.fakes / name, f"#!{sys.executable}\n{text}")
            (p.fakes / name).chmod(0o755)
        put(p.fakes / "probe.py", PROBE)
        self.probe_script(p, p.project / "scripts" / "gate.sh", "gate")
        self.probe_script(p, p.project / ACCEPTANCE_COMMAND, "acceptance")
        self.plant_launcher(p)
        p.git(p.project, "add", "-A")
        p.git(p.project, "commit", "-q", "-m", "Add the probe scripts and the fake launcher")
        p.git(p.project, "push", "-q", "origin", "main")
        self.addCleanup(self.kill_clients, p)
        return p

    def plant_launcher(self, p: Project) -> None:
        """The fake launcher as a kit file: its hash in the MANIFEST, the MANIFEST hash in the trusted hooks."""
        manifest, hooks = p.project / MANIFEST, p.project / ".codex" / "hooks.json"
        before = hashlib.sha256(manifest.read_bytes()).hexdigest()
        put(p.project / LAUNCHER, SANDBOX.replace("FAKES", repr(str(p.fakes)), 1))
        data = json.loads(manifest.read_text())
        self.assertIn(LAUNCHER, data["files"], msg="the launcher is not a kit file")
        data["files"][LAUNCHER] = "sha256:" + hashlib.sha256((p.project / LAUNCHER).read_bytes()).hexdigest()
        put(manifest, json.dumps(data, indent=2) + "\n")
        after = hashlib.sha256(manifest.read_bytes()).hexdigest()
        put(hooks, hooks.read_text().replace(before, after))
        p.trust_codex_hooks()

    def probe_script(self, p: Project, path: Path, label: str) -> None:
        put(path, f"#!/bin/sh\n{GUARD}\n'{sys.executable}' '{p.fakes / 'probe.py'}' {label}\n")
        path.chmod(0o755)

    def kill_clients(self, p: Project) -> None:
        for note in jsonl(p.fakes / "notes.jsonl"):
            pid = note.get("client")
            if not isinstance(pid, int):
                continue
            command = subprocess.run(["ps", "-o", "args=", "-p", str(pid)], capture_output=True, text=True).stdout
            if "gate --summary" in command:
                os.kill(pid, signal.SIGKILL)

    def open_env(self, p: Project) -> dict[str, str]:
        """The caller environment in which the route opens on each platform."""
        return {**p.env, OPEN_EVERYWHERE: "1"}

    def start_runs(self, p: Project, *targets: str, env: dict[str, str]) -> dict[str, str]:
        """`build start` of approved specs; the run id of each target."""
        for n, target in enumerate(targets):
            p.spec(target.split(":")[0], issue=str(40 + len(p.calls()) + n))
        code, out, _ = p.start(*targets, env=env)
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        return {r["target"]: r["run"] for r in out["runs"]}

    def worktree(self, p: Project, run: str) -> str:
        return os.path.realpath(p.project / ".claude" / "worktrees" / run)

    def open_route(self, call: dict) -> dict:
        """The route of a child that must have one."""
        route = route_of(call)
        self.assertIsNotNone(route, msg=f"the {call['name']} child has no {ROUTE}")
        return route

    def notes(self, p: Project, name: str) -> list[dict]:
        return [note for note in jsonl(p.fakes / "notes.jsonl") if note["note"] == name]

    def wait_note(self, p: Project, name: str, count: int = 1, timeout: float = 45) -> dict:
        """The newest note `name` once there are `count` of them."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.assertEqual(self.notes(p, "error"), [], msg=f"the child failed: {self.notes(p, 'error')}")
            found = self.notes(p, name)
            if len(found) >= count:
                return found[count - 1]
            time.sleep(0.1)
        self.fail(f"the child gave no result for {name}")

    def launches(self, p: Project) -> list[dict]:
        return jsonl(p.fakes / "launches.jsonl")

    def probes(self, p: Project, label: str, event: str = "begin") -> list[dict]:
        return [probe for probe in jsonl(p.fakes / "probes.jsonl") if (probe["label"], probe["event"]) == (label, event)]

    def other_repo(self, p: Project) -> Path:
        """A git repository beside the project, with its own `scripts/gate.sh` (probe label `other`)."""
        other = p.root / "other-repo"
        other.mkdir()
        p.git(other, "init", "-q", "-b", "main")
        self.probe_script(p, other / "scripts" / "gate.sh", "other")
        p.git(other, "add", "-A")
        p.git(other, "commit", "-q", "-m", "Another project")
        return other

    def assert_gone(self, what: str, pids: list[int], port: int, since: float) -> None:
        """Oracle line 12: within 15 s of `since` no pid runs and the port accepts no connection."""
        left, listening = pids, True
        while time.time() < since + 15 and (left or listening):
            left, listening = [pid for pid in pids if alive(pid)], accepts(port)
            time.sleep(0.2)
        self.assertEqual((left, listening), ([], False), msg=f"{what}: gate processes left, port still open")
