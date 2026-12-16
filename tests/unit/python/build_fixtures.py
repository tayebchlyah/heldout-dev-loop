"""Fixtures of the `build` tests: a fake `claude` and `codex` harness, a stub `gh`, a stub `check_setup.py` and `BuildSandbox`.

Public API: `BuildSandbox` (`spec`, `plan`, `build`, `run_json`, `run_folder`, `temp_folder`, `wait_ended`, `invocations`, `gh_calls`, `fail_gh`,
`fail_issue_once`), `record`.
"""

from __future__ import annotations

import atexit
import hashlib
import json
import os
import shutil
import signal
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_devloop import Sandbox, put, run_cli  # noqa: E402

STRIP = (
    "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION", "CODEX_THREAD_ID", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_SSE_PORT", "CLAUDE_AGENT_SDK_VERSION", "CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS",
)
HANG_SECONDS = 10.0
STRIP_PREFIXES = ("CLAUDE_CODE_MESSAGING_", "CODEX_COMPANION_")

FAKE_HARNESS = f"""#!{sys.executable}
import json, os, signal, subprocess, sys, time

name = os.path.basename(sys.argv[0])
args = sys.argv[1:]
records = os.environ["FAKE_RECORDS"]
os.makedirs(records, exist_ok=True)
stdin = sys.stdin.read()
n = 0
while True:
    try:
        fd = os.open(os.path.join(records, "%03d.json" % n), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        break
    except FileExistsError:
        n += 1
temp = os.environ.get("TMPDIR")
tmp_ok = bool(temp) and os.path.isdir(temp)
record = dict(
    name=name, argv=args, cwd=os.getcwd(), env=dict(os.environ), stdin=stdin, pid=os.getpid(),
    tmp_mode=oct(os.stat(temp).st_mode & 0o777) if tmp_ok else None,
    tmp_git=subprocess.run(["git", "-C", temp, "rev-parse", "--is-inside-work-tree"], capture_output=True).returncode if tmp_ok else None,
    tmp_entries=sorted(os.listdir(temp)) if tmp_ok else None,
)
os.write(fd, json.dumps(record).encode())
os.close(fd)

try:
    with open(os.environ["FAKE_PLAN"]) as handle:
        steps = json.load(handle)
except FileNotFoundError:
    steps = [{{}}]
step = steps[min(n, len(steps) - 1)]
session = step.get("session", "s-%d" % n)
last = step.get("last", "done")
claude = name == "claude"
if step.get("touch_tmp"):
    with open(os.path.join(temp, "mark"), "w") as handle:
        handle.write("x")


def flag(option):
    return args[args.index(option) + 1] if option in args else None


def emit(event):
    print(json.dumps(event), flush=True)


def finish(code):
    if claude:
        emit(dict(type="result", subtype="success", result=last, session_id=session))
    else:
        emit(dict(type="item.completed", item=dict(type="agent_message", text=last)))
        out = flag("-o")
        if out:
            with open(out, "w") as handle:
                handle.write(last)
    sys.exit(code)


if step.get("ignore_sigint"):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
else:
    signal.signal(signal.SIGINT, lambda *_: finish(130))

if claude:
    emit(dict(type="system", subtype="init", session_id=session))
else:
    emit(dict(type="thread.started", thread_id=session))
for i in range(step.get("tools", 1)):
    if i and step.get("tool_gap", 0.0):
        time.sleep(step["tool_gap"])
    if claude:
        emit(dict(type="assistant", message=dict(content=[dict(type="tool_use", name="Bash", input=dict(command="ls"))])))
    else:
        emit(dict(type="item.started", item=dict(type="command_execution", command="ls")))

pr = step.get("pr")
if pr:
    worktree = os.getcwd() if claude else flag("-C")
    branch = subprocess.run(["git", "-C", worktree, "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True).stdout.strip()
    path = os.path.join(os.environ["GH_STATE"], "prs.json")
    try:
        with open(path) as handle:
            prs = json.load(handle)
    except FileNotFoundError:
        prs = {{}}
    prs[branch] = pr
    with open(path + ".tmp", "w") as handle:
        json.dump(prs, handle)
    os.replace(path + ".tmp", path)

deadline = time.monotonic() + step.get("sleep", 0.0)
while time.monotonic() < deadline:
    time.sleep(0.05)
finish(step.get("exit", 0))
"""

STUB_GH = f"""#!{sys.executable}
import json, os, sys

state = os.environ["GH_STATE"]
args = sys.argv[1:]
os.makedirs(state, exist_ok=True)
with open(os.path.join(state, "calls.jsonl"), "a") as handle:
    handle.write(json.dumps(args) + "\\n")
if args[:2] == ["issue", "create"]:
    once = os.path.join(state, "fail-issue")
    if os.path.exists(once):
        os.unlink(once)
        print("issue create refused", file=sys.stderr)
        sys.exit(1)
    counter = os.path.join(state, "issues")
    n = int(open(counter).read()) + 1 if os.path.exists(counter) else 101
    with open(counter + ".tmp", "w") as handle:
        handle.write(str(n))
    os.replace(counter + ".tmp", counter)
    print("https://github.com/o/r/issues/%d" % n)
elif args[:2] == ["pr", "view"]:
    if os.path.exists(os.path.join(state, "fail")):
        print("network down", file=sys.stderr)
        sys.exit(1)
    try:
        prs = json.load(open(os.path.join(state, "prs.json")))
    except FileNotFoundError:
        prs = {{}}
    if args[2] not in prs:
        print('no pull requests found for branch "%s"' % args[2], file=sys.stderr)
        sys.exit(1)
    print(json.dumps(prs[args[2]]))
else:
    print("{{}}")
"""

STUB_CHECK_SETUP = f"""#!{sys.executable}
import os, sys

harness = sys.argv[sys.argv.index("--harness") + 1]
if harness in os.environ.get("FAKE_SETUP_FAIL", "").split(","):
    print(harness + ": FAIL")
    print("- project hooks are not trusted")
    sys.exit(1)
print(harness + ": PASS")
"""

_STUBS: list[Path] = []


def record(**fields: object) -> dict:
    return {"state": "queued", "harness": "claude", "kind": "slice", "target": "G1", "jobs": 3, "depends_on": [],
            "worktree": None, "branch": None, "session": None, "model": None, "effort": None, "timeout": None, "stall": 20,
            "ended": None, "resume": None, **fields}


def stub_bins() -> Path:
    if not _STUBS:
        folder = Path(tempfile.mkdtemp(prefix="build-bins-")).resolve()
        atexit.register(shutil.rmtree, folder, ignore_errors=True)
        for name, text in (("claude", FAKE_HARNESS), ("gh", STUB_GH), ("check_setup.py", STUB_CHECK_SETUP)):
            put(folder / name, text)
            (folder / name).chmod(0o755)
        (folder / "codex").symlink_to("claude")
        _STUBS.append(folder)
    return _STUBS[0]


SLICES = (
    ("G1", "First slice", "S", "todo", []),
    ("G2", "Second slice", "S", "todo", []),
    ("G3", "Third slice", "M", "todo", []),
    ("G4", "Fourth slice", "S", "in progress", []),
    ("G5", "Fifth slice", "S", "todo", ["G1"]),
)


class BuildSandbox(Sandbox):
    def setUp(self) -> None:
        super().setUp()
        self.bins = stub_bins()
        self.records = self.root / "records"
        self.gh_state = self.root / "gh"
        self.records.mkdir()
        self.gh_state.mkdir()
        setup = self.repo / ".agents" / "skills" / "dev-loop" / "scripts" / "check_setup.py"
        put(setup, (self.bins / "check_setup.py").read_text())
        exclude = self.repo / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        with exclude.open("a") as handle:
            handle.write(".agents/\n")
        put(self.notes / "Project Note.md", "# Project Note\n\n## Gardener\n\n")
        slices = [{"id": i, "title": t, "track": k, "status": s, "items": [], "files": [f"{i.lower()}.py"], "depends_on": d}
                  for i, t, k, s, d in SLICES]
        put(self.notes / "Gardener Plan.json", json.dumps({"run": None, "next": 6, "items": {}, "slices": slices}, indent=2))
        env = {k: v for k, v in self.env.items()
               if k not in STRIP and not k.startswith(STRIP_PREFIXES) and k not in ("CLAUDE_CONFIG_DIR", "CODEX_HOME")}
        env["PATH"] = f"{self.bins}{os.pathsep}{env.get('PATH', '')}"
        (self.root / "tmp").mkdir(exist_ok=True)
        env["TMPDIR"] = str(self.root / "tmp")
        env.update(FAKE_PLAN=str(self.root / "fake-plan.json"), FAKE_RECORDS=str(self.records),
                   GH_STATE=str(self.gh_state), CLAUDE_CODE_SESSION_ID="caller-1")
        self.env = env

    def tearDown(self) -> None:
        try:
            self.kill_runs()
        finally:
            super().tearDown()

    def kill_runs(self) -> None:
        pids = []
        for path in (self.repo / ".git" / "dev-loop-host" / "builds").glob("*/run.json"):
            try:
                data = json.loads(path.read_text())
            except ValueError:
                continue
            pids += [data.get(key) for key in ("supervisor_pid", "child_pid") if isinstance(data.get(key), int)]
        for pid in pids:
            try:
                os.killpg(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                try:
                    os.kill(pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline and any(self._alive(pid) for pid in pids):
            time.sleep(0.02)

    @staticmethod
    def _alive(pid: int) -> bool:
        try:
            if os.waitpid(pid, os.WNOHANG)[0] == pid:
                return False
        except ChildProcessError:
            pass
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True

    def spec(self, slug: str, **fields: str | None) -> Path:
        merged = {"feature": slug, "review_status": "approved", "track": "L", "issue": "7", "shipped": "", **fields}
        text = "---\n" + "".join(f"{k}: {v}".rstrip() + "\n" for k, v in merged.items() if v is not None) + "---\n\n# Spec\n"
        path = self.notes / "Features" / f"20261201 {slug.replace('-', ' ').title()}" / "Spec.md"
        put(path, text)
        return path

    def plan(self, *steps: dict) -> None:
        defaults = {"tools": 1, "tool_gap": 0.0, "sleep": 0.0, "exit": 0, "ignore_sigint": False, "last": "done", "pr": None}
        put(self.root / "fake-plan.json",
            json.dumps([{"session": f"s-{n}", **defaults, **step} for n, step in enumerate(steps)]))

    def build(self, *args: str, env: dict | None = None) -> tuple[int, dict]:
        return run_cli("build", *args, "--repo", str(self.repo), cwd=self.repo, env=env or self.env)

    def run_folder(self, run: str) -> Path:
        return self.repo / ".git" / "dev-loop-host" / "builds" / run

    def temp_folder(self, run: str) -> Path:
        key = hashlib.sha256(str((self.repo / ".git").resolve()).encode()).hexdigest()[:8]
        return Path(self.env["TMPDIR"]) / f"devloop-build-{key}-{run}"

    def run_json(self, run: str) -> dict:
        return json.loads((self.run_folder(run) / "run.json").read_text())

    def wait_ended(self, run: str, timeout: float = HANG_SECONDS) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                data = self.run_json(run)
            except (FileNotFoundError, ValueError):
                data = {}
            if data.get("ended"):
                return data
            time.sleep(0.05)
        self.fail(f"run {run} did not end within {timeout} s")

    def invocations(self) -> list[dict]:
        texts = [p.read_text() for p in sorted(self.records.glob("*.json"))]
        return [json.loads(t) for t in texts if t]

    def gh_calls(self) -> list[list[str]]:
        path = self.gh_state / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def fail_gh(self) -> None:
        put(self.gh_state / "fail")

    def fail_issue_once(self) -> None:
        put(self.gh_state / "fail-issue")
