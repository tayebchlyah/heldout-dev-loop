"""Shared constants and helpers of the skill suite: kit paths, the loaded kit modules, file and git helpers."""

from __future__ import annotations

import ast
import atexit
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# core.fsmonitor in a user or repo config starts a daemon in every throwaway repo these tests make.
# The override wins over every config file, appends to the caller's GIT_CONFIG_* entries, skips if already set.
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
# Cleared: the Codex hook vars (#227), the build child mark (#437), the git env pins and the filter pin record devloop.py gives its children (#438).
for _name in ("KIT_ROOT", "KIT_MAIN", "DEVLOOP_BUILD_CHILD", "GIT_NO_REPLACE_OBJECTS", "GIT_OPTIONAL_LOCKS", "GIT_NO_LAZY_FETCH",
              "DEVLOOP_FILTER_PINS"):
    os.environ.pop(_name, None)

ROOT = Path(__file__).resolve().parents[3]
SKILL_ROOT = ROOT / "skill"
# The board tests import `board` from skill/scripts and their fixtures from board_fixtures beside this file,
# never from tests/acceptance (held out, run by the acceptance runner, not by this suite).
sys.path.insert(0, str(SKILL_ROOT / "scripts"))
sys.path.insert(1, str(Path(__file__).resolve().parent))

SKILL = SKILL_ROOT / "SKILL.md"
CHECKER = SKILL_ROOT / "scripts" / "check_setup.py"
CODEX_ASSETS = SKILL_ROOT.parent / "codex"
CLAUDE_HOOKS = SKILL_ROOT.parent / "claude" / "hooks"
NOTES_PATH = SKILL_ROOT / "scripts" / "notes_path.py"
GUARD_ASKS = Path(__file__).resolve().parent / "fixtures" / "git-guard-asks.json"

def __getattr__(name: str):
    if name != "check_setup":
        raise AttributeError(f"module 'support' has no attribute {name!r}")
    spec = importlib.util.spec_from_file_location("check_setup", CHECKER)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load check_setup module: {CHECKER}")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"cannot load check_setup module: missing {CHECKER}") from exc
    globals()["check_setup"] = module
    return module


_notes_spec = importlib.util.spec_from_file_location("notes_path", NOTES_PATH)
if _notes_spec is None or _notes_spec.loader is None:
    raise ImportError(f"cannot load notes_path module: {NOTES_PATH}")
notes_path = importlib.util.module_from_spec(_notes_spec)
sys.modules["notes_path"] = notes_path
_notes_spec.loader.exec_module(notes_path)


def all_instructions() -> str:
    parts = [SKILL.read_text()]
    refs = SKILL_ROOT / "references"
    if refs.exists():
        parts.extend(path.read_text() for path in sorted(refs.glob("*.md")))
    return "\n".join(parts)


MIN_PINNED_PHRASE = 12


def budget_report(path: Path, limit: int) -> str | None:
    size = len(path.read_bytes())
    if size <= limit:
        return None
    text = path.read_text()
    pinned = sorted({node.value for test in Path(__file__).resolve().parent.glob("test_*.py")
                     for node in ast.walk(ast.parse(test.read_text()))
                     if isinstance(node, ast.Constant) and isinstance(node.value, str)
                     and len(node.value) >= MIN_PINNED_PHRASE and node.value in text})
    return "\n".join([f"{path.name}: {size} bytes, {size - limit} over {limit}. Trim it; the suite pins these phrases in it (pins under {MIN_PINNED_PHRASE} characters are not listed):",
                      *pinned])


def write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def ready_config(repo: Path) -> None:
    path = repo / "dev-loop.json"
    config = json.loads(path.read_text())
    config["capabilities"] = []
    config["commands"] = {**config.get("commands", {}), "acceptance": "scripts/acceptance.sh"}
    path.write_text(json.dumps(config, indent=2) + "\n")


def checker_env(bins: Path, claude: str | None = "2.1.309 (Claude Code)", codex: str | None = "codex-cli 0.173.0",
                **extra: str) -> dict[str, str]:
    """An env whose PATH holds git and fake claude and codex binaries printing the given version text, and a clean SHELL."""
    bins.mkdir(parents=True, exist_ok=True)
    if not (bins / "git").exists():
        (bins / "git").symlink_to(shutil.which("git") or "git")
    for name, text in (("claude", claude), ("codex", codex)):
        script = bins / name
        script.unlink(missing_ok=True)
        if text is not None:
            script.write_text(f"#!/bin/sh\n[ \"$1\" = --version ] || exit 2\necho '{text}'\n" if text != "FAIL" else "#!/bin/sh\nexit 1\n")
            script.chmod(0o755)
    shell = bins / "agent-shell"
    shell.write_text("#!/bin/sh\necho flags=hBi\n")
    shell.chmod(0o755)
    ambient = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "CODEX_HOME")}
    return {**ambient, "PATH": str(bins), "SHELL": str(shell), **extra}


PACKAGE_ROOT = SKILL_ROOT.parent


def git_in(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "-c", "init.defaultBranch=main", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def make_git_repo(root: Path, files: dict[str, str]) -> Path:
    repo = root / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    for path, text in files.items():
        write(repo / path, text)
    git_in(repo, "init", "-q")
    git_in(repo, "add", "-A")
    git_in(repo, "commit", "-q", "-m", "base")
    return repo


def redirected_worktree(repo: Path, root: Path) -> tuple[Path, Path]:
    worktree, copy = root / "wt", root / "copy.git"
    git_in(repo, "worktree", "add", "-q", "-b", "wt", str(worktree))
    shutil.copytree(repo / ".git", copy, symlinks=True)
    (repo / ".git" / "worktrees" / "wt" / "commondir").write_text(f"{copy}\n")
    return worktree, copy


TEMPLATE_ENV = "DEVLOOP_TEST_TEMPLATE"
_template: Path | None = None


def build_sandbox_template(folder: Path) -> Path:
    folder = folder.resolve()
    repo = folder / "repo"
    repo.mkdir(parents=True)
    bare = folder / "origin.git"
    git_in(folder, "init", "-q", "--bare", str(bare))
    git_in(bare, "config", "receive.autogc", "false")
    git_in(bare, "config", "gc.auto", "0")
    git_in(repo, "init", "-q")
    git_in(repo, "config", "maintenance.auto", "false")
    git_in(repo, "config", "gc.auto", "0")
    write(repo / "GLOSSARY.md", "# Glossary\n")
    git_in(repo, "add", "-A")
    git_in(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "base")
    git_in(repo, "remote", "add", "origin", str(folder / "origin.git"))
    git_in(repo, "push", "-q", "origin", "main")
    git_in(repo, "fetch", "-q", "origin")
    return folder


def sandbox_template() -> Path:
    global _template
    if os.environ.get(TEMPLATE_ENV):
        return Path(os.environ[TEMPLATE_ENV]).resolve()
    if _template is None:
        folder = Path(tempfile.mkdtemp(prefix="devloop-template-"))
        atexit.register(shutil.rmtree, folder, ignore_errors=True)
        _template = build_sandbox_template(folder)
    return _template


def copy_sandbox(root: Path) -> tuple[Path, Path]:
    template = sandbox_template()
    repo, origin = root / "repo", root / "origin.git"
    shutil.copytree(template / "repo", repo, symlinks=True)
    shutil.copytree(template / "origin.git", origin, symlinks=True)
    config = repo / ".git" / "config"
    config.write_text(config.read_text().replace(str(template / "origin.git"), str(origin)))
    return repo, origin


SLOW_STUB_SECONDS = 30
STUBS = {
    "ok": 'print(json.dumps({"ok": True, "reasons": []}))',
    "fail": 'print(json.dumps({"ok": False, "reasons": [{"reason": "no-audit"}, {"reason": "open-security", "items": []}]})); sys.exit(1)',
    "slow": f"time.sleep({SLOW_STUB_SECONDS})",
    "quote": 'sys.stderr.write("bad \\"quote\\" and \\\\ here\\nsecond line\\n"); sys.exit(1)',
}


class GuardRepo:
    """The git guard fixture: a scratch repo (main A B C, tags v1.0.0 and release-1 at A, origin/main at C, feat/x checked out,
    remote origin), a stub release-check CLI, and both git-guard.sh copies run on hook JSON."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.a = self.commit("a")
        self.git("tag", "-a", "v1.0.0", "-m", "v1.0.0")
        self.git("tag", "release-1")
        self.b = self.commit("b")
        self.c = self.commit("c")
        self.git("update-ref", "refs/remotes/origin/main", self.c)
        self.git("checkout", "-q", "-b", "feat/x")
        self.git("remote", "add", "origin", "https://example.invalid/o/r.git")
        self.cli = self.repo / ".agents" / "skills" / "dev-loop" / "scripts" / "devloop.py"
        self.calls = Path(tmp.name) / "calls.txt"
        self.tmp = Path(tmp.name)
        self.wired: set[str] = set()

    def git(self, *args: str) -> str:
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        return subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, text=True, check=True, env=env).stdout.strip()

    def commit(self, name: str) -> str:
        (self.repo / name).write_text(name)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", name)
        return self.git("rev-parse", "HEAD")

    def stub(self, mode: str | None) -> None:
        if mode is None:
            self.cli.unlink(missing_ok=True)
            return
        self.cli.parent.mkdir(parents=True, exist_ok=True)
        self.cli.write_text("import json, sys, time\n"
                            f"open({str(self.calls)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n" + STUBS[mode] + "\n")

    def guard(self, harness: str, command: str, env: dict[str, str] | None = None, **extra: str) -> tuple[str, str, float]:
        """(decision, reason, seconds). Claude exit 2 is a deny with the stderr text."""
        payload = json.dumps({"cwd": str(self.repo), "tool_name": "Bash", "tool_input": {"command": command}, **extra})
        start = time.monotonic()
        done = subprocess.run([shutil.which({"claude": "bash", "codex": "sh"}[harness]), str(PACKAGE_ROOT / harness / "hooks" / "git-guard.sh")],
                              input=payload, capture_output=True, text=True, timeout=60, env=env)
        seconds = time.monotonic() - start
        if done.returncode == 2:
            return "deny", done.stderr, seconds
        if not done.stdout:
            return "allow", "", seconds
        out = json.loads(done.stdout)["hookSpecificOutput"]
        return out["permissionDecision"], out["permissionDecisionReason"], seconds

    def runs(self, command: str, env: dict[str, str] | None) -> list[tuple[str, dict, tuple[str, str, float]]]:
        cases = [(h, extra) for h in ("claude", "codex") for extra in ({}, {"agent_id": "a1"})]
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(lambda case: self.guard(case[0], command, env, **case[1]), cases))
        return [(h, extra, r) for (h, extra), r in zip(cases, results)]

    def assert_refused(self, commands: list[str], *parts: str, env: dict[str, str] | None = None,
                       every_harness: bool = False) -> None:
        wired, rest = self.split("refused", commands, every_harness)
        for command in wired:
            for harness, extra, (decision, reason, _) in self.runs(command, env):
                with self.subTest(command=command, harness=harness, **extra):
                    if harness == "claude" and not extra:
                        self.assertEqual(decision, "ask", reason)
                        for part in parts:
                            self.assertIn(part, reason)
                    else:
                        self.assertEqual(decision, "deny", reason)
                        if harness == "claude":
                            self.assertIn("a subagent cannot ask for it", reason)
        for command, (decision, reason, _) in self.main_runs(rest, env):
            with self.subTest(command=command, harness="claude"):
                self.assertEqual(decision, "ask", reason)
                for part in parts:
                    self.assertIn(part, reason)

    def assert_allowed(self, commands: list[str], env: dict[str, str] | None = None, every_harness: bool = False) -> None:
        wired, rest = self.split("allowed", commands, every_harness)
        for command in wired:
            for harness, extra, (decision, reason, _) in self.runs(command, env):
                with self.subTest(command=command, harness=harness, **extra):
                    self.assertEqual(decision, "allow", reason)
        for command, (decision, reason, _) in self.main_runs(rest, env):
            with self.subTest(command=command, harness="claude"):
                self.assertEqual(decision, "allow", reason)

    def split(self, kind: str, commands: list[str], every_harness: bool) -> tuple[list[str], list[str]]:
        if every_harness:
            return commands, []
        if kind in self.wired:
            return [], commands
        if commands:
            self.wired.add(kind)
        return commands[:1], commands[1:]

    def main_runs(self, commands: list[str], env: dict[str, str] | None) -> list[tuple[str, tuple[str, str, float]]]:
        with ThreadPoolExecutor(8) as pool:
            return list(zip(commands, pool.map(lambda command: self.guard("claude", command, env), commands)))


MODULE_BASE = """LIMIT = 1


def changed(x):
    return x + 1


def untouched(x):
    return x - 1


class Box:
    size = 2

    def grow(self):
        return self.size * 2

    @staticmethod
    def make():
        return 1


@register
def routed():
    return 2
"""


CODEX_GATE_FIXTURE = r'''import json,os,subprocess,sys,tomllib
from pathlib import Path
args=sys.argv[1:]
if args==['--version']:
 print('codex-cli '+os.environ.get('PROBE_VERSION','0.173.0'));sys.exit(0)
if 'app-server' in args:
 if os.environ.get('DEVLOOP_MACOS_BROKER'):
  if 'PROBE_ARGV' in os.environ:Path(os.environ['PROBE_ARGV']).write_text(json.dumps(args))
  if os.environ.get('PROBE_EARLY'):sys.exit(19)
 main=Path(args[args.index('-C')+1])
 config_file=Path(os.environ['PROBE_CONFIG']) if 'PROBE_CONFIG' in os.environ else main/'.codex/config.toml'
 for line in sys.stdin:
  request=json.loads(line);ident=request.get('id');method=request['method']
  if ident is None:continue
  try:
   if os.environ.get('PROBE_POLICY_BAD'): raise ValueError('invalid')
   result={}
   if method=='config/read':
    config=tomllib.loads(config_file.read_text())
    if os.environ.get('PROBE_NATIVE_NULLS'):
     for profile in config['permissions'].values():
      profile.setdefault('filesystem',None);profile.setdefault('network',None)
    denied=os.environ.get('PROBE_MDM_DENY')
    if denied:config['permissions']['dev-workspace'].setdefault('filesystem',{})[denied]='deny'
    result={'config':config}
   elif method=='configRequirements/read':
    result={'requirements':{'allowedPermissionProfiles':{'dev-workspace':False}} if os.environ.get('PROBE_ADMIN_DENY') else {}}
   print(json.dumps({'id':ident,'result':result}),flush=True)
  except Exception:print(json.dumps({'id':ident,'error':{'code':-1}}),flush=True)
 sys.exit(0)
if 'PROBE_ARGV' in os.environ:Path(os.environ['PROBE_ARGV']).write_text(json.dumps(args))
if os.environ.get('PROBE_EARLY'):sys.exit(19)
for key in ['HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','http_proxy','https_proxy','all_proxy']:
 os.environ.pop(key,None)
if os.environ.get('PROBE_PROXY'):os.environ['HTTP_PROXY']=os.environ['PROBE_PROXY']
sys.exit(subprocess.run(args[args.index('--')+1:]).returncode)
'''


def path_rules(argv: list[str]) -> dict[str, str]:
    options = [value for flag, value in zip(argv, argv[1:]) if flag == "-c" and value.startswith("permissions.")]
    if len(options) != 1:
        raise AssertionError(f"want one permissions option, got {options}")
    key, _, table = options[0].partition("=")
    if key != "permissions.dev-workspace.filesystem":
        raise AssertionError(f"unexpected permissions key: {key}")
    return tomllib.loads(f"rules = {table}")["rules"]


def codex_gate_env():
    """A fake codex and its config in a folder of their own, so the repo under test stays as it is."""
    folder = Path(tempfile.mkdtemp(prefix='devloop-codex-env-'))
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    fake = folder / 'bin/codex'
    write(fake, '#!' + sys.executable + '\n' + CODEX_GATE_FIXTURE)
    fake.chmod(0o755)
    write(folder / 'config.toml', '[permissions.dev-workspace]\nextends=":workspace"\n')
    return {'PATH': str(fake.parent) + os.pathsep + os.environ['PATH'], 'CODEX_HOME': str(folder / 'home'),
            'PROBE_CONFIG': str(folder / 'config.toml')}

def darwin_temp_dir():
    return Path(subprocess.check_output(['/usr/bin/getconf', 'DARWIN_USER_TEMP_DIR'], text=True).strip()).resolve()
