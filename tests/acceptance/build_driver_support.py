#!/usr/bin/env python3
"""Shared fixtures of the held-out build driver tests (spec: 20261206 Build Driver, issue #413).

Seam 1 of the spec: the `devloop.py build ...` process of the kit source (`skill/scripts/devloop.py`), its stdout
JSON and exit code, in a scratch project with a local bare `origin`, a stub `gh` and fake `claude` and `codex`
scripts first on `PATH`. Seam 2: `garden-plan write` and the kit text (`test_build_driver_garden.py`). Every name in
the scratch repos is invented.

Fixture choices the spec leaves open:
- The project is installed by `bin/install.mjs init --yes --harness=<h> --notes=<notes>`, with a test
  `security-audit` skill, `"capabilities": []`, `commands.acceptance` and `source_dirs`, so that
  `check_setup.py --harness claude` passes (the Stack Model setup project). A Claude only install is the project
  where `check_setup.py --harness codex` fails. `CODEX_HOME` trusts the project.
- The notes folder is `DEV_LOOP_NOTES` and the init notes path; slices come from `garden-plan write` with the
  Garden Plan fixtures (`garden_plan_support.py`); a test maps its slices to ids by title.
- The fakes write real stream shapes: Claude `stream-json` (`system` `init` with `session_id`, `assistant`
  `tool_use`, `text`, `result` with `result`), Codex `--json` (`thread.started` with `thread_id`,
  `item.started`/`item.completed` `command_execution`, `agent_message`, `turn.completed`, and the `-o` file).
  A fake finds its target in the prompt (`/garden <id>`, `$garden <id>`, `Start Delivery of <slug>`), else by its
  cwd from an earlier start, and runs step `n` of `scenarios/<target>.json` on its `n`-th start: `tools` tool calls,
  then it waits for `release/<name>` (`wait`), opens a PR (`pr`: `OPEN` or `MERGED`), says `message`, exits with
  `exit`. On SIGINT it logs to `signals.jsonl` and exits 130, unless `ignore_sigint`. Each start logs its argv,
  cwd, environment, pid and stdin (Codex) to `calls.jsonl`.
- A PR: the fake pushes its branch; `MERGED` also pushes the branch tip to `main` and deletes the remote branch
  (a merge with `delete_branch_on_merge`). The stub `gh` answers `pr view <branch>` from `prs.json`, gives issue
  numbers from 101 up for `issue create` (`https://github.com/acme/widgets/issues/<n>`), and logs each argv.
- A watch line is of kind `k` for run `r` when its `run` is `r` and one of its top level values is `k`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import unittest
from pathlib import Path

from garden_plan_support import LOG_TEXT, judgment, new_slice

REPO_ROOT = Path(__file__).resolve().parents[2]
DEVLOOP = REPO_ROOT / "skill" / "scripts" / "devloop.py"
INSTALLER = REPO_ROOT / "bin" / "install.mjs"
ACCEPTANCE_COMMAND = "scripts/held-out.sh"
CALLER_SESSION = "caller-7f3a"
SECRET = "tok-5be1c0ffee"
STRIP = {"CLAUDE_CODE_SESSION_ID": CALLER_SESSION, "CLAUDE_CODE_CHILD_SESSION": "1",
         "CLAUDE_CODE_MESSAGING_SOCKET": "/tmp/msg.sock", "CODEX_COMPANION_PORT": "4411",
         "CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDE_CODE_SSE_PORT": "5522",
         "CLAUDE_AGENT_SDK_VERSION": "0.9.1", "CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS": "1"}
USER_SKILLS = ("security-audit", "grilling", "domain-modeling", "codebase-design", "code-review", "tdd",
               "diagnosing-bugs", "pr", "prototype", "wayfinder", "retro")
EVENT_LABELS = {"PreToolUse": "pre_tool_use", "PostToolUse": "post_tool_use", "SessionStart": "session_start",
                "UserPromptSubmit": "user_prompt_submit", "Stop": "stop", "SubagentStart": "subagent_start",
                "SubagentStop": "subagent_stop", "PermissionRequest": "permission_request",
                "PreCompact": "pre_compact", "PostCompact": "post_compact", "SessionEnd": "session_end"}


def trust_hash(event: str, group: dict, hook: dict) -> str:
    """The Codex trust hash of one hook entry (as `test_codex_fail_closed_walls.py` computes it)."""
    handler = {"type": hook.get("type", "command"), "command": hook["command"],
               "timeout": hook.get("timeout", 600), "async": hook.get("async", False)}
    for key in ("statusMessage", "onFailure"):
        if hook.get(key) is not None:
            handler[key] = hook[key]
    identity = {"event_name": EVENT_LABELS.get(event, event), "hooks": [handler]}
    if group.get("matcher") is not None:
        identity["matcher"] = group["matcher"]
    text = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()

FAKE = r'''
import fcntl, hashlib, json, os, re, select, signal, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
NAME = os.path.basename(sys.argv[0])
ARGS = sys.argv[1:]
if ARGS[:1] == ["--version"]:
    print("2.1.310 (Claude Code)" if NAME == "claude" else "codex-cli 0.173.0")
    sys.exit(0)


def log(name, record):
    with open(os.path.join(HERE, name), "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.write(json.dumps(record) + "\n")


def after(flag):
    return ARGS[ARGS.index(flag) + 1] if flag in ARGS[:-1] else None


stdin = None
if NAME == "codex":
    try:
        ready, _, _ = select.select([sys.stdin], [], [], 1.0)
        stdin = sys.stdin.read() if ready else "<open>"
    except (OSError, ValueError, AttributeError):
        stdin = "<closed>"
prompt = after("-p") if NAME == "claude" else (ARGS[-1] if ARGS else "")
resumed = after("--resume") if NAME == "claude" else (ARGS[2] if ARGS[:2] == ["exec", "resume"] else None)
cwd = os.path.realpath(os.getcwd())
key = hashlib.sha1(cwd.encode()).hexdigest()
os.makedirs(os.path.join(HERE, "state"), exist_ok=True)
found = (re.search(r"(?:/|\$)garden (G[0-9]+)\b", prompt or "")
         or re.search(r"Start Delivery of ([a-z0-9-]+)", prompt or ""))
if found:
    target = found.group(1)
    with open(os.path.join(HERE, "state", key), "w") as handle:
        handle.write(target)
else:
    try:
        with open(os.path.join(HERE, "state", key)) as handle:
            target = handle.read().strip()
    except OSError:
        target = "unknown"
calls = os.path.join(HERE, "calls.jsonl")
n = 0
if os.path.exists(calls):
    with open(calls) as handle:
        n = sum(1 for line in handle if line.strip() and json.loads(line).get("target") == target)
try:
    with open(os.path.join(HERE, "scenarios", target + ".json")) as handle:
        steps = json.load(handle)
except OSError:
    steps = [{}]
step = steps[min(n, len(steps) - 1)]
sid = resumed or "%s-%s-%d" % (NAME, target, n)
log("calls.jsonl", {"name": NAME, "argv": ARGS, "cwd": cwd, "env": dict(os.environ), "stdin": stdin,
                    "pid": os.getpid(), "target": target, "n": n, "session": sid, "time": time.time()})


def on_sigint(signum, frame):
    log("signals.jsonl", {"pid": os.getpid(), "target": target, "n": n})
    sys.stdout.flush()
    os._exit(130)


signal.signal(signal.SIGINT, signal.SIG_IGN if step.get("ignore_sigint") else on_sigint)
if NAME == "claude":
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    transcript = os.path.join(base, "projects", re.sub(r"[^A-Za-z0-9]", "-", cwd), sid + ".jsonl")
else:
    base = os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")
    day = time.strftime("%Y/%m/%d")
    transcript = os.path.join(base, "sessions", day, "rollout-%s-%s.jsonl" % (time.strftime("%Y-%m-%dT%H-%M-%S"), sid))
os.makedirs(os.path.dirname(transcript), exist_ok=True)


def emit(obj):
    line = json.dumps(obj)
    sys.stdout.write(line + "\n")
    sys.stdout.flush()
    with open(transcript, "a") as handle:
        handle.write(line + "\n")


def git(*args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


if NAME == "claude":
    emit({"type": "system", "subtype": "init", "session_id": sid, "cwd": cwd, "model": "opus", "tools": ["Bash"]})
else:
    emit({"type": "thread.started", "thread_id": sid})
    emit({"type": "turn.started"})
for i in range(step.get("tools", 1)):
    if NAME == "claude":
        emit({"type": "assistant", "session_id": sid, "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "toolu_%d_%d" % (n, i), "name": "Bash", "input": {"command": "ls"}}]}})
        emit({"type": "user", "session_id": sid, "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_%d_%d" % (n, i), "content": "README.md"}]}})
    else:
        item = {"id": "item_%d" % i, "type": "command_execution", "command": "bash -lc ls", "aggregated_output": "",
                "exit_code": None, "status": "in_progress"}
        emit({"type": "item.started", "item": item})
        emit({"type": "item.completed", "item": dict(item, aggregated_output="README.md\n", exit_code=0,
                                                       status="completed")})
if step.get("wait"):
    release = os.path.join(HERE, "release", step["wait"])
    deadline = time.time() + 300
    while not os.path.exists(release):
        if time.time() > deadline:
            sys.exit(9)
        time.sleep(0.2)
if step.get("pr"):
    try:
        branch = git("rev-parse", "--abbrev-ref", "HEAD")
        with open(os.path.join(cwd, "built-%s.txt" % target.lower()), "w") as handle:
            handle.write("built %s\n" % target)
        git("add", "-A")
        git("commit", "-q", "-m", "Build %s" % target)
        git("push", "-q", "origin", "HEAD:refs/heads/" + branch)
        if step["pr"] == "MERGED":
            git("push", "-q", "origin", "HEAD:refs/heads/main")
            git("push", "-q", "origin", "--delete", branch)
        with open(os.path.join(HERE, "prs.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            path = os.path.join(HERE, "prs.json")
            prs = json.load(open(path)) if os.path.exists(path) else {}
            number = 7 + len(prs)
            prs[branch] = {"state": step["pr"], "url": "https://github.com/acme/widgets/pull/%d" % number,
                           "number": number, "headRefName": branch}
            with open(path, "w") as handle:
                json.dump(prs, handle)
    except Exception as exc:
        log("errors.jsonl", {"target": target, "error": repr(exc)})
        sys.exit(1)
message = step.get("message", "Done.")
if NAME == "claude":
    emit({"type": "assistant", "session_id": sid, "message": {"role": "assistant", "content": [
        {"type": "text", "text": message}]}})
    emit({"type": "result", "subtype": "success", "is_error": False, "result": message, "session_id": sid,
          "num_turns": 2})
else:
    emit({"type": "item.completed", "item": {"id": "item_msg", "type": "agent_message", "text": message}})
    emit({"type": "turn.completed", "usage": {"input_tokens": 1, "cached_input_tokens": 0, "output_tokens": 1}})
    out = after("-o")
    if out:
        with open(out, "w") as handle:
            handle.write(message)
sys.exit(step.get("exit", 0))
'''

GH = r'''
import fcntl, json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ARGS = sys.argv[1:]
with open(os.path.join(HERE, "gh-calls.jsonl"), "a") as handle:
    handle.write(json.dumps(ARGS) + "\n")
if ARGS[:1] == ["--version"]:
    print("gh version 2.103.2 (2026-10-01)")
    sys.exit(0)
if ARGS[:2] == ["auth", "status"]:
    sys.exit(0)


def jq(value):
    for flag in ("--jq", "-q"):
        if flag in ARGS[:-1]:
            expr = ARGS[ARGS.index(flag) + 1]
            if re.fullmatch(r"(\.[A-Za-z_][A-Za-z0-9_]*)+", expr):
                for part in expr.split(".")[1:]:
                    value = value.get(part) if isinstance(value, dict) else None
                return value if isinstance(value, str) else json.dumps(value)
    return json.dumps(value)


with open(os.path.join(HERE, "prs.lock"), "a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    if ARGS[:2] == ["issue", "create"]:
        path = os.path.join(HERE, "issues.json")
        issues = json.load(open(path)) if os.path.exists(path) else []
        number = 101 + len(issues)
        issues.append({"number": number, "argv": ARGS})
        with open(path, "w") as handle:
            json.dump(issues, handle)
        print("https://github.com/acme/widgets/issues/%d" % number)
        sys.exit(0)
    if ARGS[:2] == ["pr", "view"]:
        path = os.path.join(HERE, "prs.json")
        prs = json.load(open(path)) if os.path.exists(path) else {}
        key = next((a for a in ARGS[2:] if a in prs), None)
        if key is None:
            sys.stderr.write("no pull requests found for branch\n")
            sys.exit(1)
        pr = prs[key]
        if "--json" in ARGS[:-1]:
            fields = ARGS[ARGS.index("--json") + 1].split(",")
            pr = {f: pr.get(f) for f in fields}
        print(jq(pr))
        sys.exit(0)
    if ARGS[:2] == ["issue", "view"]:
        number = next((a for a in ARGS[2:] if a.lstrip("#").isdigit()), "0")
        print(jq({"number": int(number.lstrip("#")), "state": "OPEN", "title": "x"}))
        sys.exit(0)
sys.stderr.write("stub gh: no answer\n")
sys.exit(1)
'''


def put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def jsonl(path: Path) -> list:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def pair(argv: list[str], flag: str, value: str) -> bool:
    """`flag` directly followed by `value` in argv."""
    return any(argv[i] == flag and argv[i + 1] == value for i in range(len(argv) - 1))


def values_of(argv: list[str], flag: str) -> list[str]:
    return [argv[i + 1] for i in range(len(argv) - 1) if argv[i] == flag]


FILESYSTEM_OPTION = "permissions.dev-workspace.filesystem="


def path_rules(argv: list[str]) -> dict:
    """The path rules of the one `-c permissions.dev-workspace.filesystem=<table>` option of a Codex argv, read as
    TOML (spec: 20261227 Codex Child Rebase); empty when the option is missing, given twice or not such a table."""
    values = [v for v in values_of(argv, "-c") if v.startswith(FILESYSTEM_OPTION)]
    if len(values) != 1:
        return {}
    try:
        data = tomllib.loads(values[0] + "\n")
    except tomllib.TOMLDecodeError:
        return {}
    rules = data["permissions"]["dev-workspace"]["filesystem"]
    alone = data == {"permissions": {"dev-workspace": {"filesystem": rules}}}
    return rules if alone and isinstance(rules, dict) else {}


def kind(line: dict, name: str, run: str) -> bool:
    return line.get("run") == run and name in [v for v in line.values() if isinstance(v, str)]


class Project:
    """An installed scratch project with a bare origin, notes, the stub `gh` and the fakes."""

    def __init__(self, test: unittest.TestCase, root: Path, harness: str = "both") -> None:
        self.test = test
        self.root = root
        self.home, self.tmp, self.notes = root / "home", root / "tmp", root / "notes"
        self.fakes = root / "fakes"
        for folder in (self.home, self.tmp, self.notes / "Features", self.fakes / "scenarios",
                       self.fakes / "release", root / "claude-a", root / "claude-b"):
            folder.mkdir(parents=True, exist_ok=True)
        self.project = root / "acme-widgets"
        self.codex_home = root / "codex-home"
        for name, text in (("claude", FAKE), ("codex", FAKE), ("gh", GH)):
            put(self.fakes / name, f"#!{sys.executable}\n{text}")
            (self.fakes / name).chmod(0o755)
        put(self.home / ".gitconfig", "[user]\n\tname = Robin Quill\n\temail = robin@example.invalid\n"
                                      "[commit]\n\tgpgsign = false\n[init]\n\tdefaultBranch = main\n")
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("GIT_", "DEV_LOOP", "DEVLOOP", "CLAUDE", "CODEX", "KIT_")) and key != "NODE_PATH"}
        env.update({"HOME": str(self.home), "TMPDIR": str(self.tmp), "PYTHONDONTWRITEBYTECODE": "1",
                    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": str(self.home / ".gitconfig"),
                    "GIT_EDITOR": "true", "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": "1",
                    "GIT_CONFIG_KEY_0": "core.fsmonitor", "GIT_CONFIG_VALUE_0": "false",
                    "DEV_LOOP_NOTES": str(self.notes), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
                    "PATH": f"{self.fakes}{os.pathsep}{os.environ.get('PATH', '')}"})
        self.base_env = env
        self.env = {**env, **STRIP, "CLAUDE_CONFIG_DIR": str(root / "claude-a"),
                    "CODEX_HOME": str(self.codex_home), "ACME_TOKEN": SECRET}
        self.origin = root / "origin.git"
        self.git(root, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.project.mkdir()
        self.git(self.project, "init", "-q", "-b", "main")
        self.git(self.project, "config", "core.hooksPath", "/dev/null")
        self.git(self.project, "remote", "add", "origin", str(self.origin))
        init = subprocess.run(["node", str(INSTALLER), "init", "--yes", f"--harness={harness}",
                               f"--notes={self.notes}"], cwd=self.project, env=self.base_env,
                              capture_output=True, text=True, timeout=300)
        test.assertEqual(init.returncode, 0, msg="kit init failed")
        self.plant_security_audit()
        config_path = self.project / "dev-loop.json"
        config = json.loads(config_path.read_text())
        config.update({"capabilities": [], "source_dirs": ["src/"],
                       "commands": {**(config.get("commands") or {}), "acceptance": ACCEPTANCE_COMMAND}})
        put(config_path, json.dumps(config, indent=2) + "\n")
        put(self.project / "src" / "widget.py", "def widget():\n    return 'blue'\n")
        put(self.project / ACCEPTANCE_COMMAND, "#!/bin/sh\nexit 0\n")
        (self.project / ACCEPTANCE_COMMAND).chmod(0o755)
        self.trust_codex_hooks()
        self.git(self.project, "add", "-A")
        self.git(self.project, "commit", "-q", "-m", "Install dev-loop")
        self.git(self.project, "push", "-q", "-u", "origin", "main")
        put(self.notes / "Gardener Log.md", LOG_TEXT)
        self.common = Path(self.git(self.project, "rev-parse", "--path-format=absolute", "--git-common-dir"))

    def plant_skills(self) -> None:
        """The user skills `check_setup.py` asks for, in the home and in each Claude config root."""
        for name in USER_SKILLS:
            folder = self.home / ".agents" / "skills" / name
            put(folder / "SKILL.md", f"---\nname: {name}\ndescription: The {name} skill.\n---\n\n# {name}\n")
            for config in (self.home / ".claude", self.root / "claude-a", self.root / "claude-b"):
                link = config / "skills" / name
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(folder, target_is_directory=True)

    def trust_codex_hooks(self) -> None:
        """A Codex config root that trusts the project and each of its hook entries."""
        lines = [f"[projects.{json.dumps(str(self.project))}]", 'trust_level = "trusted"']
        hooks_file = self.project / ".codex" / "hooks.json"
        if hooks_file.is_file():
            hooks = json.loads(hooks_file.read_text()).get("hooks") or {}
            for event, groups in hooks.items():
                for g, group in enumerate(groups):
                    for h, hook in enumerate(group.get("hooks", [])):
                        key = f"{self.project}/.codex/hooks.json:{EVENT_LABELS.get(event, event)}:{g}:{h}"
                        lines += ["", f"[hooks.state.{json.dumps(key)}]",
                                  f"trusted_hash = {json.dumps(trust_hash(event, group, hook))}"]
        put(self.codex_home / "config.toml", "\n".join(lines) + "\n")

    def plant_security_audit(self) -> None:
        self.plant_skills()
        folder = self.home / ".agents" / "skills" / "security-audit"
        scratch = self.root / "tree-scratch"
        self.git(self.root, "init", "-q", str(scratch))
        tree_env = {**self.base_env, "GIT_DIR": str(scratch / ".git"), "GIT_WORK_TREE": str(folder)}
        subprocess.run(["git", "add", "-A", "."], cwd=folder, env=tree_env, check=True, capture_output=True)
        tree = subprocess.run(["git", "write-tree"], cwd=folder, env=tree_env, check=True, capture_output=True,
                              text=True).stdout.strip()
        for env in (self.base_env, self.env):
            env["DEVLOOP_TEST_SECURITY_AUDIT_TREE"] = tree

    def git(self, cwd: Path, *args: str) -> str:
        result = subprocess.run(["git", *args], cwd=cwd, env=self.base_env, capture_output=True, text=True,
                                timeout=60)
        if result.returncode != 0:
            raise AssertionError(f"git {' '.join(args[:3])} failed")
        return result.stdout.strip()

    def devloop(self, *args: str, env: dict[str, str] | None = None, cwd: Path | None = None,
                timeout: float = 120, new_session: bool = False) -> tuple[int, dict]:
        result = subprocess.run([sys.executable, str(DEVLOOP), *args], cwd=cwd or self.project,
                                env=env if env is not None else self.env, capture_output=True, text=True,
                                timeout=timeout, stdin=subprocess.DEVNULL, start_new_session=new_session)
        try:
            payload = json.loads(result.stdout) if result.stdout.strip() else {}
        except json.JSONDecodeError:
            payload = {"unparsed_stdout": result.stdout[-400:]}
        if not isinstance(payload, dict):
            payload = {"unparsed_stdout": result.stdout[-400:]}
        return result.returncode, payload

    def build(self, *args: str, **kw) -> tuple[int, dict]:
        return self.devloop("build", *args, **kw)

    def start(self, *args: str, env: dict[str, str] | None = None) -> tuple[int, dict, float]:
        """`build start` in its own process group, as a shell would run it; the group is killed once it returns
        (the shell ends). Exit code, payload, seconds until it returned."""
        began = time.time()
        proc = subprocess.Popen([sys.executable, str(DEVLOOP), "build", "start", *args], cwd=self.project,
                                env=env if env is not None else self.env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            stdout, _ = proc.communicate(timeout=90)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            raise AssertionError("build start did not return in 90 s")
        took = time.time() - began
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            payload = json.loads(stdout) if stdout.strip() else {}
        except json.JSONDecodeError:
            payload = {"unparsed_stdout": stdout[-400:]}
        return proc.returncode, payload if isinstance(payload, dict) else {"unparsed_stdout": stdout[-400:]}, took

    def runs_of(self, target: str) -> list[dict]:
        code, out = self.build("status", "--all")
        return [r for r in out.get("runs") or [] if r.get("target") == target] if code == 0 else []

    def wait_target(self, target: str, states: tuple[str, ...], timeout: float = 60) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            found = [r for r in self.runs_of(target) if r.get("state") in states]
            if found:
                return found[-1]
            time.sleep(0.5)
        raise AssertionError(f"no run of {target} reached {states}")

    def watch(self, *args: str) -> "Watch":
        watch = Watch([sys.executable, str(DEVLOOP), "build", "watch", *args], self.project, self.env)
        self.test.addCleanup(watch.kill)
        return watch

    def plan(self, slices: list[tuple[str, str, list[str], str]], claims: tuple[str, ...] = ()) -> dict[str, str]:
        """Slices (title, file, depends_on titles, track), one Gardener item each; their ids by title."""
        lines = [f"- 2026-11-{10 + n:02d} (review wave): finding about {title.lower()}"
                 for n, (title, _, _, _) in enumerate(slices)]
        put(self.notes / "Project Note.md", "# Acme Widgets\n\nThe widget service.\n\n## Deferred\n\n\n## Gardener\n\n"
            + "".join(line + "\n" for line in lines))
        code, items = self.devloop("garden-plan", "items")
        self.test.assertEqual(code, 0, msg="garden-plan items failed")
        ids = {}
        for title, _, _, _ in slices:
            found = [i["id"] for i in items.get("items") or [] if title.lower() in str(i.get("text"))]
            self.test.assertEqual(len(found), 1, msg=f"no item for {title}")
            ids[title] = found[0]
        keys = {title: f"new-{n}" for n, (title, _, _, _) in enumerate(slices)}
        data = judgment({ids[t]: ("fix", "P2") for t in ids},
                        [new_slice(keys[t], t, [ids[t]], [f], [keys[d] for d in deps], track)
                         for t, f, deps, track in slices])
        path = self.root / "judgment.json"
        put(path, json.dumps(data))
        code, out = self.devloop("garden-plan", "write", "--in", str(path))
        self.test.assertEqual(code, 0, msg="garden-plan write failed")
        code, items = self.devloop("garden-plan", "items")
        found = {s.get("title"): s.get("id") for s in items.get("plan") or []}
        for title in claims:
            code, _ = self.devloop("garden-plan", "slice", found[title], "--status", "in progress")
            self.test.assertEqual(code, 0, msg="claim failed")
        return found

    def slice_status(self, sid: str) -> str:
        code, out = self.devloop("garden-plan", "slice", sid)
        return str((out.get("slice") or {}).get("status"))

    def spec(self, slug: str, review: str = "approved", shipped: str = "", issue: str = "") -> None:
        put(self.notes / "Features" / f"20261201 {slug.replace('-', ' ').title()}" / "Spec.md",
            f"---\ntype: spec\nfeature: {slug}\ntrack: M\nacceptance:\nreview_status: {review}\nissue: {issue}\n"
            f"shipped: {shipped}\npr:\n---\n\n# {slug}\n\n## Goal\n\nA widget.\n")

    def scenario(self, target: str, *steps: dict) -> None:
        put(self.fakes / "scenarios" / f"{target}.json", json.dumps(list(steps)))

    def release(self, name: str) -> None:
        put(self.fakes / "release" / name, "")

    def calls(self, target: str | None = None) -> list[dict]:
        return [c for c in jsonl(self.fakes / "calls.jsonl") if target is None or c.get("target") == target]

    def signals(self) -> list[dict]:
        return jsonl(self.fakes / "signals.jsonl")

    def gh_calls(self) -> list[list[str]]:
        return jsonl(self.fakes / "gh-calls.jsonl")

    def issue_creates(self) -> int:
        return len([a for a in self.gh_calls() if a[:2] == ["issue", "create"]])

    def wait_calls(self, target: str, count: int, timeout: float = 60) -> list[dict]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            found = self.calls(target)
            if len(found) >= count:
                return found
            time.sleep(0.2)
        raise AssertionError(f"fake for {target}: fewer than {count} starts")

    def run_dir(self, run: str) -> Path:
        return self.common / "dev-loop-host" / "builds" / run

    def run_json(self, run: str) -> dict:
        return json.loads((self.run_dir(run) / "run.json").read_text())

    def wt_git_dir(self, run: str) -> Path:
        return self.common / "worktrees" / run

    def child_temp(self, run: str, tmp: Path | None = None) -> Path:
        """`<caller TMPDIR>/devloop-build-<key>-<run>` of this repository (spec: 20261221 Build Child Temp Key)."""
        return (tmp or self.tmp) / f"devloop-build-{repo_key(self.common)}-{run}"

    def status_of(self, run: str) -> dict:
        code, out = self.build("status", "--run", run)
        found = [r for r in out.get("runs") or [] if r.get("run") == run]
        return found[0] if code == 0 and len(found) == 1 else {}

    def wait_state(self, run: str, states: tuple[str, ...], timeout: float = 60, every: float = 0.5) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            found = self.status_of(run)
            if found.get("state") in states:
                return found
            time.sleep(every)
        raise AssertionError(f"run {run} never reached {states}")

    def wait_result(self, run: str, result: str, timeout: float = 60) -> dict:
        """The status of `run` once it is `ended` with `result`, or the last status seen."""
        deadline, found = time.time() + timeout, {}
        while time.time() < deadline:
            found = self.status_of(run)
            if found.get("state") == "ended" and found.get("result") == result:
                break
            time.sleep(0.5)
        return found

    def branches(self) -> list[str]:
        return sorted(self.git(self.project, "for-each-ref", "--format=%(refname)", "refs/heads").split())

    def worktrees(self) -> list[str]:
        return sorted(line for line in self.git(self.project, "worktree", "list", "--porcelain").splitlines()
                      if line.startswith("worktree "))

    def kill_all(self) -> None:
        """Kill every supervisor of a run and every process whose command line names the scratch root, twice (a
        supervisor may start a process between the passes)."""
        self._kill_once()
        time.sleep(0.3)
        self._kill_once()

    def _kill_once(self) -> None:
        builds = self.common / "dev-loop-host" / "builds" if hasattr(self, "common") else None
        pids: set[int] = set()
        if builds and builds.is_dir():
            for path in builds.glob("*/run.json"):
                try:
                    data = json.loads(path.read_text())
                except (OSError, ValueError):
                    continue
                for name in ("supervisor_pid", "child_pid"):
                    if isinstance(data.get(name), int):
                        pids.add(data[name])
        pids.update(c.get("pid") for c in jsonl(self.fakes / "calls.jsonl") if isinstance(c.get("pid"), int))
        listing = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True).stdout
        for line in listing.splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) != 2 or not parts[0].isdigit():
                continue
            pid, command = int(parts[0]), parts[1]
            if pid == os.getpid():
                continue
            if str(self.root) in command or (pid in pids and ("_supervise" in command or "fakes" in command)):
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass


class Watch:
    """A `build watch` process; its stdout lines parsed as JSON, read on a thread."""

    def __init__(self, args: list[str], cwd: Path, env: dict[str, str]) -> None:
        self.proc = subprocess.Popen(args, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     stdin=subprocess.DEVNULL, text=True)
        self.lines: list[dict] = []
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self) -> None:
        for raw in self.proc.stdout:
            try:
                line = json.loads(raw)
            except ValueError:
                line = {"unparsed": raw[:200]}
            self.lines.append(line if isinstance(line, dict) else {"unparsed": str(line)[:200]})

    def wait_for(self, name: str, run: str, timeout: float = 30) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if [line for line in list(self.lines) if kind(line, name, run)]:
                return True
            time.sleep(0.2)
        return False

    def count(self, name: str, run: str) -> int:
        return len([line for line in list(self.lines) if kind(line, name, run)])

    def finish(self, timeout: float = 90) -> int | None:
        try:
            code = self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None
        self.thread.join(timeout=5)
        return code

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=10)
        if self.proc.stdout:
            self.proc.stdout.close()


class BuildCase(unittest.TestCase):
    """A scratch root, removed after the test, after every process of it is killed."""

    longMessage = False
    maxDiff = 0

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="build-driver-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)

    def project(self, harness: str = "both") -> Project:
        p = Project(self, self.root, harness)
        self.addCleanup(p.kill_all)
        return p

    def ok(self, result: tuple[int, dict], what: str) -> dict:
        code, payload = result
        self.assertEqual(code, 0, msg=f"{what}: exit {code}: {json.dumps(payload)[:600]}")
        return payload

    def refused(self, result: tuple[int, dict], error: str, what: str) -> dict:
        code, payload = result
        self.assertEqual((code, payload.get("error")), (1, error), msg=f"{what}: {json.dumps(payload)[:600]}")
        return payload

    def alive(self, pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout
        return not state.strip().startswith("Z")


def repo_key(common: Path) -> str:
    """D2 of the Build Child Temp Key spec: the first 8 hex digits of the SHA-256 of the resolved common dir path."""
    return hashlib.sha256(str(Path(common).resolve()).encode("utf-8")).hexdigest()[:8]


def same_path(a: object, b: Path) -> bool:
    return isinstance(a, str) and bool(a) and os.path.realpath(a) == os.path.realpath(str(b))


def under(a: object, folder: Path) -> bool:
    if not isinstance(a, str) or not a:
        return False
    real, base = os.path.realpath(a), os.path.realpath(str(folder))
    return real == base or real.startswith(base + os.sep)


def slug_of(run: str) -> str:
    return re.sub(r"^[0-9]+-", "", run)
