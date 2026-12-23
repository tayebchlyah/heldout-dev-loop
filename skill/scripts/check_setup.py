#!/usr/bin/env python3
"""Validate harness walls and dependencies required by dev-loop."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path, PurePosixPath
from typing import Mapping

# Write no __pycache__ into the skill folder: in a project it is a vendored kit folder.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent))
from board import store, writer  # noqa: E402
from notes_path import NotesPathError, resolve, worktrees  # noqa: E402
from devloop import AUDITS, BOARD, claude_home, codex_home, old_layout  # noqa: E402
import capabilities  # noqa: E402
import ci  # noqa: E402
import merge_check  # noqa: E402
import models_setup  # noqa: E402
import second_review  # noqa: E402
import source_dirs  # noqa: E402
import stacks  # noqa: E402
from mutation import setup as mutation_setup  # noqa: E402
from security_skill import AUDIT_EXEMPT_ERROR, audit_exempt_ok, security_audit_groups, tree_id  # noqa: E402,F401
from seal.skills import NAMES_ERROR, names_ok, setup_lines  # noqa: E402
from size import EXEMPT_ERROR, exempt_ok  # noqa: E402
from verify import check as check_verify, gh_line  # noqa: E402


CODEX_SKILLS = ["grilling", "domain-modeling", "codebase-design", "code-review", "tdd", "diagnosing-bugs", "pr", "prototype", "wayfinder", "retro"]
# D16: the Superpowers skills that Pocock grilling, tdd, diagnosing-bugs and pr replace, denied per project.
PROJECT_SKILL_DENIES = [
    "Skill(superpowers:test-driven-development)",
    "Skill(superpowers:systematic-debugging)",
    "Skill(superpowers:brainstorming)",
    "Skill(superpowers:finishing-a-development-branch)",
]
SAFE_OPS = ("rm", "cp", "mv", "ln")
COMMAND_KEYS = ("gate", "stack_up", "stack_reset", "acceptance", "acceptance_failed", "compose_project",
                "release_prepare", "release_check", "release_verify", "gate_retime")
MERGE_VALUES = ("auto", "human")


def load_json(path: Path, failures: list[str]) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        failures.append(f"invalid or missing {path}: {exc}")
        return {}


def load_toml(path: Path, failures: list[str]) -> tuple[dict, str]:
    try:
        raw = path.read_text()
        return tomllib.loads(raw), raw
    except (OSError, tomllib.TOMLDecodeError) as exc:
        failures.append(f"invalid or missing {path}: {exc}")
        return {}, ""


def require_file(path: Path, failures: list[str]) -> None:
    if not path.is_file():
        failures.append(f"missing {path}")


def require_text(raw: str, token: str, label: str, failures: list[str]) -> None:
    if token not in raw:
        failures.append(f"missing {label}: {token}")


def uses_dev_loop(repo: Path) -> bool:
    return (repo / "dev-loop.json").is_file()


def check_notes(home: Path, repo: Path, env: Mapping[str, str] | None = None) -> list[str]:
    try:
        resolve(repo, os.environ if env is None else env, home)
    except NotesPathError as exc:
        return [re.sub(r"^no notes path", "missing notes path", str(exc))]
    return []


def check_notes_layout(home: Path, repo: Path, env: Mapping[str, str] | None = None) -> list[str]:
    try:
        notes = resolve(repo, os.environ if env is None else env, home)
    except NotesPathError:
        return []
    names = old_layout(notes)
    if not names:
        return []
    return [f"old-notes-layout: {', '.join(names)} in {notes}: run devloop.py notes-migrate (dry run), then --apply --plan <hash>"]


def dataview_ready(root: Path) -> bool:
    try:
        plugins = json.loads((root / ".obsidian" / "community-plugins.json").read_text())
        data = json.loads((root / ".obsidian" / "plugins" / "dataview" / "data.json").read_text())
    except (OSError, ValueError):
        return False
    return isinstance(plugins, list) and "dataview" in plugins and isinstance(data, dict) and data.get("enableDataviewJs") is True


def vault_unignored(top: Path, notes: Path, folder: str) -> bool:
    """True when git in `top` says `<notes>/<folder>/` is not ignored."""
    try:
        ignored = subprocess.run(
            ["git", "check-ignore", "-q", "--no-index", f"{notes.resolve().relative_to(top.resolve())}/{folder}/"],
            cwd=top,
            capture_output=True,
            check=False,
        ).returncode
    except (OSError, ValueError):
        return False
    return ignored == 1


def check_board_vault(home: Path, repo: Path, env: Mapping[str, str] | None = None) -> list[str]:
    """D24, D34: user actions for the board note in an Obsidian vault. Nothing when the notes path does not resolve."""
    try:
        notes = resolve(repo, os.environ if env is None else env, home)
    except NotesPathError:
        return []
    root = store.root_of(Path(notes))
    actions = []
    try:
        local = json.loads((worktrees(repo)[1] / "dev-loop.local.json").read_text())
    except (OSError, ValueError):
        local = {}
    if not isinstance(local, dict):
        local = {}
    if local.get("board_dataview") is not False and (root / ".obsidian").is_dir() and not dataview_ready(root):
        actions.append("Install the Dataview plugin and turn on JavaScript queries (Dataview settings) for the board note")
    if local.get("board_vault_git") != "shared":
        if (root / ".git").exists() and vault_unignored(root, Path(notes), BOARD):
            actions.append(f"add {BOARD}/ to the vault .gitignore, unless a partner receives the notes by git")
        # D13: the vault git repo is wherever git finds it, with or without an .obsidian folder.
        try:
            top = subprocess.run(["git", "-C", str(notes), "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False)
        except OSError:
            top = None
        if top is not None and top.returncode == 0 and top.stdout.strip():
            if vault_unignored(Path(top.stdout.strip()), Path(notes), AUDITS):
                actions.append(f"add {AUDITS}/ to the vault .gitignore")
    # D24: `board` keeps a note at the kit version whatever its body, so a planted body is the user's to delete.
    note = Path(notes) / BOARD / store.BOARD_NOTE
    kit = writer.kit_version(repo)
    if note.is_file() and not note.is_symlink():
        have = (store.read_note(note) or {}).get("version")
        if store.version_key(have) == store.version_key(kit) and note.read_text() != writer.board_text(kit):
            actions.append(f"{store.BOARD_NOTE} differs from the dev-loop template: delete it, the next board run writes it again")
    return actions


AUDIT_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
AUDIT_SHAPE = 'security_audit in dev-loop.json must be {"images": {<name>: <image>}}, names ^[a-z0-9][a-z0-9_-]*$'


def audit_images(config: dict) -> dict[str, str] | None:
    """D12: the security_audit images map, or None when the key is absent or its shape is wrong."""
    audit = config.get("security_audit")
    images = audit.get("images") if isinstance(audit, dict) and set(audit) == {"images"} else None
    if isinstance(images, dict) and all(
        AUDIT_NAME.fullmatch(name) and isinstance(image, str) and image for name, image in images.items()
    ):
        return images
    return None


def check_release_sandbox(repo: Path) -> list[str]:
    """D12: user actions for the release audit sandbox. Only for a valid, non-empty images map."""
    config = load_json(repo / "dev-loop.json", [])
    images = audit_images(config) if isinstance(config, dict) else None
    if not images:
        return []

    def docker(*args: str) -> bool:
        try:
            return subprocess.run(["docker", *args], capture_output=True, timeout=10, check=False).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    if not docker("info"):
        return ["start a Docker engine for the release audit sandbox"]
    return [
        f"pull or docker build the release audit sandbox image {image} (security_audit.images.{name}; dev-loop reference/release.md)"
        for name, image in images.items()
        if not docker("image", "inspect", image)
    ]


def _prompts(word: str) -> bool:
    if word == "--interactive" or word.startswith("--interactive="):
        return True
    return re.fullmatch(r"-[A-Za-z]*i[A-Za-z]*", word) is not None


def check_agent_shell(harness: str, env: Mapping[str, str]) -> list[str]:
    """#165: the harness shell snapshot copies the interactive shell config, no terminal: no noclobber, no `-i` alias."""
    shell = env.get("SHELL")
    if not shell:
        return []
    try:
        out = subprocess.run([shell, "-ic", f'echo "flags=$-"; alias {" ".join(SAFE_OPS)}'], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, timeout=30, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for line in out.splitlines():
        if line.startswith("flags=") and "C" in line:
            found.append("noclobber")
        name, eq, value = line.removeprefix("alias ").partition("=")
        if eq and name in SAFE_OPS and any(_prompts(word) for word in value.strip("'\"").split()):
            found.append(f"{name} -i")
    if not found:
        return []
    return [f"Turn off in the {harness} shell snapshot ({shell} -ic, no terminal): {', '.join(found)} "
            "(guard each with [[ ! -t 0 && ! -t 1 ]] in the shell config; dev-loop reference/kit.md, Verify after install)"]


def check_second_review(repo: Path, harness: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """D2 to D4: the project allows a second reviewer at the main ref, so the user must choose one or turn it off."""
    ref = merge_check.main_ref(repo)
    if ref is None:
        return [], []
    # project_lock reads the ref with git: a replace ref must not change what it shows.
    had = os.environ.get("GIT_NO_REPLACE_OBJECTS")
    os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"
    try:
        lock = second_review.project_lock(repo, ref)
    finally:
        if had is None:
            del os.environ["GIT_NO_REPLACE_OBJECTS"]
        else:
            os.environ["GIT_NO_REPLACE_OBJECTS"] = had
    if lock is None:
        return [f"second_review in dev-loop.json at {ref} must be true or false"], []
    if not lock:
        return [], []
    path = second_review.main_worktree(repo) / second_review.LOCAL
    reviewer = second_review.REVIEWER[harness]
    status, _ = second_review.read_local(repo, reviewer)
    if status == "tracked":
        return [f"second_review in {path} is not used: the file is tracked by git, so its answer would reach every "
                f"clone. Run git rm --cached {second_review.LOCAL} in {path.parent}"], []
    if status == "bad-config":
        return [f"second_review in {path} is not valid: write false, or an object keyed by claude or codex, "
                "each value false or an object with optional model and effort"], []
    if status != "not-chosen":
        return [], []
    heading = (f'Choose the {reviewer} second reviewer: write "second_review": {{"{reviewer}": {{"model": "<model>"}}}} '
               f'(or {{}} for the CLI default model) or "second_review": false to {path}')
    return [], [(heading, [])]


def check_project_config(repo: Path) -> list[str]:
    """The optional `commands` map and `merge` value of dev-loop.json."""
    failures: list[str] = []
    config = load_json(repo / "dev-loop.json", failures)
    if not isinstance(config, dict):
        return failures + ["dev-loop.json must hold a JSON object"]
    commands = config.get("commands", {})
    if not isinstance(commands, dict):
        return failures + ["commands in dev-loop.json must be an object"]
    for key, value in commands.items():
        if key not in COMMAND_KEYS:
            failures.append(f"unknown commands key in dev-loop.json: {key}")
        elif not isinstance(value, str) or not value.strip():
            failures.append(f"commands.{key} in dev-loop.json must be a non-empty string")
    if config.get("merge", "auto") not in MERGE_VALUES:
        failures.append("merge in dev-loop.json must be auto or human")
    paths = config.get("merge_human_paths")
    if "merge_human_paths" in config and not (
        isinstance(paths, list)
        and all(isinstance(item, str) and item.strip() and not item.endswith("/") for item in paths)
    ):
        failures.append("merge_human_paths in dev-loop.json must be a list of non-empty strings")
    if "file_size_exempt" in config and not exempt_ok(config["file_size_exempt"]):
        failures.append(EXEMPT_ERROR)
    if "audit_exempt" in config and not audit_exempt_ok(config["audit_exempt"]):
        failures.append(AUDIT_EXEMPT_ERROR)
    if "walled_skills" in config and not names_ok(config["walled_skills"]):
        failures.append(NAMES_ERROR)
    if "security_audit" in config and audit_images(config) is None:
        failures.append(AUDIT_SHAPE)
    if "delete_branch_on_merge" in config and not isinstance(config["delete_branch_on_merge"], bool):
        failures.append("delete_branch_on_merge in dev-loop.json must be true or false")
    if config.get("release_notes", "cliff") not in ("cliff", "written"):
        failures.append("release_notes in dev-loop.json must be cliff or written")
    if "version_files" in config:
        files = config["version_files"]
        if not (isinstance(files, list) and all(
                isinstance(p, str) and p and not p.startswith("/") and ".." not in p.split("/") for p in files)):
            failures.append("version_files in dev-loop.json must be a list of repo-relative paths (no leading /, no ..)")
        else:
            failures += [f"version_files path in dev-loop.json does not exist: {p}"
                         for p in files if not (repo / p).exists()]
    return failures


GATE_SCRIPT_CALL = re.compile(r"(?:^|\s)(?:\./)?scripts/gate\.sh(?:\s|$)")
GIT_CALL = re.compile(r"(?:^|[;&|({]|\$\()\s*(?:(?:if|!|then|while|until|exec|command|sudo|env)\s+)*git\b")
GUARD_PARTS = [
    re.compile(r"\bexport\b"),
    re.compile(r"GIT_CONFIG_KEY_[^\s=]+=[\"']?core\.fsmonitor\b"),
    re.compile(r"GIT_CONFIG_VALUE_[^\s=]+=[\"']?false\b"),
    re.compile(r"GIT_CONFIG_COUNT="),
]
GUARD_MISSING = (
    "scripts/gate.sh lacks the core.fsmonitor guard: export core.fsmonitor=false through "
    "GIT_CONFIG_COUNT, GIT_CONFIG_KEY_<n> and GIT_CONFIG_VALUE_<n>, before its first git call"
)
GUARD_AFTER_GIT = (
    "scripts/gate.sh runs git before the core.fsmonitor guard: move the GIT_CONFIG_* export above its first git call"
)


GATE_JUNIT = (
    "scripts/gate.sh does not name DEVLOOP_REPORT_DIR: the time ratchet reads the gate JUnit XML there and is skipped. "
    "Copy each JUnit file the gate writes to $DEVLOOP_REPORT_DIR (references/bootstrap.md)"
)


def gate_lines(repo: Path) -> list[str] | None:
    gate = repo / "scripts" / "gate.sh"
    config = load_json(repo / "dev-loop.json", [])
    commands = config.get("commands") if isinstance(config, dict) else None
    mapped = commands.get("gate") if isinstance(commands, dict) else None
    if (isinstance(mapped, str) and mapped and not GATE_SCRIPT_CALL.search(mapped)) or not gate.is_file():
        return None
    return [line for line in gate.read_text(errors="replace").splitlines() if not line.lstrip().startswith("#")]


def check_gate_junit(repo: Path) -> list[str]:
    """#363: notice when scripts/gate.sh never names DEVLOOP_REPORT_DIR, unless test_time is false."""
    config = load_json(repo / "dev-loop.json", [])
    if isinstance(config, dict) and config.get("test_time") is False:
        return []
    lines = gate_lines(repo)
    return [GATE_JUNIT] if lines is not None and not any("DEVLOOP_REPORT_DIR" in line for line in lines) else []


def check_gate_guard(repo: Path) -> list[str]:
    """A project scripts/gate.sh disables core.fsmonitor through GIT_CONFIG_* before its first git call.

    Skipped when commands.gate maps a command that does not run scripts/gate.sh."""
    lines = gate_lines(repo)
    if lines is None:
        return []
    guard = next((i for i, line in enumerate(lines) if all(part.search(line) for part in GUARD_PARTS)), None)
    if guard is None:
        return [GUARD_MISSING]
    if any(GIT_CALL.search(line) for line in lines[:guard]):
        return [GUARD_AFTER_GIT]
    return []


MIN_VERSIONS = {
    "claude": ((2, 1, 295), "Claude Code {found} is older than 2.1.295 (onFailure needs it). Update Claude Code."),
    "codex": ((0, 173, 0), "codex-cli {found} is older than 0.173.0 (onFailure needs it). Update Codex."),
    "git": ((2, 45, 0), "git {found} does not honour GIT_NO_LAZY_FETCH (needs 2.45.0, or 2.39.4, 2.40.2, 2.41.1, 2.42.2, 2.43.4, 2.44.1 or later on its line). Update git."),
}
BACKPORT = {39: 4, 40: 2, 41: 1, 42: 2, 43: 4, 44: 1}
KIT_GUARDS = (".dev-loop/hooks/claude/git-guard.sh", ".dev-loop/hooks/claude/deny-acceptance-to-subagents.sh")
CODEX_HOME_DENIES = ("~/.aws", "~/.azure", "~/.config/gcloud", "~/.kube", "~/.gnupg", "~/.netrc", "~/.docker/config.json", "~/.npmrc")
CODEX_WALLS = ("git-guard.sh", "acceptance-wall.sh")
CODEX_KIT_SCRIPT = re.compile(r'/\.dev-loop/hooks/codex/([\w.-]+)"')
WALLED_AGENTS = ("implementer", "spec-tester")


def read_version(exe: str) -> tuple:
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, check=True, timeout=30).stdout
        match = re.search(r"\d+(?:\.\d+)+", out)
        if not match:
            raise ValueError(f"no version in {out.strip()!r}")
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return (), [f"cannot read the {exe} version: {exc}"]
    return tuple(map(int, match.group().split("."))), []


def check_version(exe: str) -> list[str]:
    """D11: the harness binary on PATH must be new enough for the seal hooks."""
    found, bad = read_version(exe)
    minimum, message = MIN_VERSIONS[exe]
    major, minor, patch = (found + (0,) * 3)[:3]
    backported = exe == "git" and major == 2 and patch >= BACKPORT.get(minor, 99)
    return bad or ([message.format(found=".".join(map(str, found)))] if found < minimum and not backported else [])


def check_on_failure(repo: Path) -> list[str]:
    """D8: each kit guard hook, in the settings and in the agent frontmatter, carries onFailure: block."""
    missing = []
    settings = load_json(repo / ".claude" / "settings.json", [])
    for entry in settings.get("hooks", {}).get("PreToolUse", []):
        for hook in entry.get("hooks", []):
            command = hook.get("command", "")
            if any(guard in command for guard in KIT_GUARDS) and hook.get("onFailure") != "block":
                missing.append(command)
    for name in WALLED_AGENTS:
        path = repo / ".claude" / "agents" / f"{name}.md"
        text = path.read_text(errors="replace") if path.is_file() else ""
        for block in re.split(r"(?m)^\s*- type:", text.partition("\n---\n")[0])[1:]:
            command = re.search(r"command:\s*(.+)", block)
            if command and "deny-path.sh" in command.group(1) and not re.search(r"onFailure:\s*[\"']?block[\"']?\s*$", block, re.M):
                missing.append(command.group(1).strip().strip("'\""))
    return [f'missing onFailure: "block" on {command}' for command in missing]


def check_codex_on_failure(hooks: object) -> list[str]:
    """#401: each Codex kit wall hook under PreToolUse carries onFailure: block."""
    groups = hooks.get("PreToolUse") if isinstance(hooks, dict) else None
    missing = []
    for group in groups if isinstance(groups, list) else []:
        entries = group.get("hooks") if isinstance(group, dict) else None
        for hook in entries if isinstance(entries, list) else []:
            command = str(hook.get("command", "")) if isinstance(hook, dict) else ""
            found = CODEX_KIT_SCRIPT.search(command)
            if found and found[1] in CODEX_WALLS and hook.get("onFailure") != "block":
                missing.append(command)
    return [f'missing onFailure: "block" on {command}' for command in missing]


def check_claude_settings(path: Path, failures: list[str]) -> None:
    settings = load_json(path, failures)
    hooks = settings.get("hooks", {})
    for event in ["SessionStart", "PreToolUse", "Stop", "SubagentStart", "SubagentStop"]:
        if event not in hooks:
            failures.append(f"missing Claude hook event: {event}")
    for event, matcher, script in [("PreToolUse", "AskUserQuestion", "deny-ask.sh"), ("PreToolUse", "Edit|Write|NotebookEdit", "worktree-wall.sh"), ("PreToolUse", "Bash|Monitor", "git-guard.sh"), ("StopFailure", "rate_limit", "pause.sh")]:
        groups = hooks.get(event, [])
        if not any(isinstance(g, dict) and g.get("matcher") == matcher
                   and any(script in str(h.get("command", "")) for h in g.get("hooks", []) if isinstance(h, dict))
                   for g in groups if isinstance(groups, list)):
            failures.append(f"missing Claude hook: {event} {matcher} {script}")
    denies = settings.get("permissions", {}).get("deny", [])
    for rule in [
        "Skill(superpowers:verification-before-completion)",
        "Read(./.env)",
        "Read(./.env.*)",
        *PROJECT_SKILL_DENIES,
    ]:
        if rule not in denies:
            failures.append(f"missing Claude deny: {rule}")


def check_claude_repo(repo: Path) -> list[str]:
    """The repo walls a dev-loop repo needs in its .claude/settings.json."""
    failures: list[str] = []
    if uses_dev_loop(repo):
        repo_settings = load_json(repo / ".claude" / "settings.json", failures)
        repo_denies = repo_settings.get("permissions", {}).get("deny", [])
        for agent in [
            "Agent(caveman:cavecrew-reviewer)",
            "Agent(caveman:cavecrew-builder)",
            "Agent(caveman:cavecrew-investigator)",
        ]:
            if agent not in repo_denies:
                failures.append(f"missing Claude repo deny: {agent}")
        repo_env = repo_settings.get("env", {})
        for variable, setting in [
            ("ENABLE_STOP_REVIEW", "0"),
            ("ENABLE_COMMIT_REVIEW", "0"),
            ("SG_PUSH_SWEEP", "0"),
            ("CLAUDE_CODE_ENABLE_TODO_TOOLS", "1"),
        ]:
            if repo_env.get(variable) != setting:
                failures.append(f"missing Claude repo env: {variable}={setting}")
    return failures


def codex_hook_main(repo: Path) -> str:
    listed = subprocess.run(["git", "-C", str(repo), "worktree", "list", "--porcelain"], capture_output=True, text=True)
    first = listed.stdout.split("\n\n", 1)[0].splitlines()
    return "" if not first or "bare" in first else first[0].removeprefix("worktree ")


def check_codex_home_rules(rules: dict) -> list[str]:
    values = {}
    home = f"{Path.home()}/"
    for key, value in rules.items():
        for name, permission in (value if isinstance(value, dict) else {".": value}).items():
            full = str(PurePosixPath(key, name))
            values["~/" + full.removeprefix(home) if full.startswith(home) else full] = permission
    failures = [f"missing Codex filesystem rule: {path}" for path in CODEX_HOME_DENIES if path not in values]
    for path in CODEX_HOME_DENIES:
        below = [key for key, permission in values.items() if key.startswith(f"{path}/") and permission != "deny"]
        if below and values.get(path) == "deny":
            failures += [f"unsupported Codex filesystem rule below {path}: {key}" for key in below]
            failures.append(f'open the whole path instead: "{path}" = "read"')
    return failures


def check_codex_root(root: Path, rules_path: Path) -> list[str]:
    """Config, hooks, agents and rules of the project .codex folder."""
    failures: list[str] = []
    config, raw_config = load_toml(root / "config.toml", failures)
    if "sandbox_mode" in raw_config:
        failures.append("legacy sandbox_mode disables permission-profile enforcement")
    if config.get("features", {}).get("hooks") is not True:
        failures.append("Codex hooks are not enabled")
    if config.get("features", {}).get("unified_exec_tty") is not False:
        failures.append("Codex tty sessions are on: write_stdin passes the walls (features.unified_exec_tty)")

    profile_name = config.get("default_permissions")
    profiles = config.get("permissions", {})
    profile = profiles.get(profile_name, {}) if isinstance(profile_name, str) else {}
    if not profile_name or profile.get("extends") != ":workspace":
        failures.append("missing Codex workspace permission profile")
    workspace_rules = profile.get("filesystem", {}).get(":workspace_roots", {})
    for pattern in ["**/.env", "**/.env.*"]:
        if workspace_rules.get(pattern) != "deny":
            failures.append(f"missing Codex filesystem deny: {pattern}")
    failures += check_codex_home_rules(profile.get("filesystem", {}))
    network = profile.get("network", {})
    if network.get("enabled") is True and config.get("features", {}).get("network_proxy") is not True:
        failures.append("Codex network on without the managed proxy (features.network_proxy)")
    if network.get("dangerously_allow_all_unix_sockets") is True:
        failures.append("Codex network dangerously_allow_all_unix_sockets opens every local socket")

    hooks = load_json(root / "hooks.json", failures).get("hooks", {})
    for event in ["SessionStart", "PreToolUse", "Stop", "SubagentStart", "SubagentStop"]:
        if event not in hooks:
            failures.append(f"missing Codex hook event: {event}")
    scripts = set()
    for groups in hooks.values():
        for group in groups if isinstance(groups, list) else []:
            for hook in group.get("hooks", []) if isinstance(group, dict) else []:
                found = CODEX_KIT_SCRIPT.search(str(hook.get("command", "")) if isinstance(hook, dict) else "")
                if found:
                    scripts.add(found[1])
    main = codex_hook_main(root.parent)
    for script in sorted(scripts):
        if not os.access(f"{main}/.dev-loop/hooks/codex/{script}", os.X_OK):
            failures.append(f"missing Codex hook script: {main}/.dev-loop/hooks/codex/{script}")
    failures += check_codex_on_failure(hooks)

    for filename in ["implementer.toml", "spec-tester.toml", "task-reviewer.toml", "final-reviewer.toml", "security-reviewer.toml", "planner.toml"]:
        path = root / "agents" / filename
        require_file(path, failures)
        if path.is_file():
            _, raw = load_toml(path, failures)
            for field in ["name", "description", "developer_instructions"]:
                require_text(raw, field, f"{filename} field", failures)

    require_file(rules_path, failures)
    if rules_path.is_file():
        rules = rules_path.read_text()
        require_text(rules, '"/usr/bin/git"', "absolute git executable rule", failures)
        require_text(rules, '["git", "-C"]', "git -C rule", failures)
        require_text(rules, 'decision="prompt"', "git push prompt", failures)
        require_text(rules, '"reset", "--hard"', "hard reset rule", failures)
        require_text(rules, 'decision="forbidden"', "forbidden command decision", failures)
        require_text(rules, "match=", "command rule inline tests", failures)
    return failures


def codex_skill_groups(home: Path) -> list[tuple[str, list[str]]]:
    skill_failures: list[str] = []
    for skill in CODEX_SKILLS:
        path = home / ".agents" / "skills" / skill / "SKILL.md"
        if not path.is_file():
            skill_failures.append(f"missing {path}")
    if not skill_failures:
        return []
    return [(f"Install these skills from their own source: {', '.join(CODEX_SKILLS)}.", skill_failures)]


MANIFEST = ".dev-loop/MANIFEST.json"
LINK_PREFIX = "link:"


def safe_kit_path(repo: Path, key: str) -> Path | None:
    """The kit path for a MANIFEST.json key, or None when the key could leave the repo."""
    segments = key.split("/")
    if key.startswith("/") or "\\" in key or "\0" in key or any(s in ("", ".", "..") for s in segments):
        return None
    path = repo / key
    if not path.parent.resolve().is_relative_to(repo.resolve()):
        return None
    return path


def kit_entry_state(path: Path, expected: object) -> str:
    """same, changed or missing. A link is read, never followed."""
    if not os.path.lexists(path):
        return "missing"
    if not isinstance(expected, str):
        return "changed"
    if expected.startswith(LINK_PREFIX):
        same = path.is_symlink() and os.readlink(path) == expected[len(LINK_PREFIX):]
        return "same" if same else "changed"
    if path.is_symlink() or not path.is_file():
        return "changed"
    digest = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    return "same" if digest == expected else "changed"


def check_manifest(repo: Path) -> list[str]:
    try:
        files = json.loads((repo / MANIFEST).read_text()).get("files")
    except (OSError, ValueError, AttributeError):
        files = None
    if not isinstance(files, dict):
        return [f"missing or invalid {MANIFEST}"]
    failures: list[str] = []
    for key, expected in files.items():
        path = safe_kit_path(repo, key)
        if path is None:
            failures.append(f"invalid kit path in MANIFEST.json: {key}")
            continue
        state = kit_entry_state(path, expected)
        if state == "changed":
            failures.append(f"kit file changed locally: {key}. Move the change to dev-loop, then run upgrade")
        elif state == "missing":
            failures.append(f"missing kit file: {key}")
    return failures


def check_user_skill(home: Path, env: Mapping[str, str]) -> list[str]:
    removed_by_uninstall = [home / ".agents" / "skills" / "dev-loop", claude_home({}, home) / "skills" / "dev-loop"]
    found = [*removed_by_uninstall, claude_home(env, home) / "skills" / "dev-loop"]
    return [
        f"user-level dev-loop skill found: {path}. "
        + ("Run npx github:tayebchlyah/heldout-dev-loop#<tag> uninstall-global" if path in removed_by_uninstall else "Remove that folder")
        for index, path in enumerate(found)
        if path not in found[:index] and os.path.lexists(path)
    ]


def main_checkout(repo: Path) -> str:
    common = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    return str(Path(common.stdout.strip()).parent) if common.returncode == 0 else str(repo.resolve())


def snake_case(event: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", event).lower()


def codex_hook_hash(event: str, group: dict, hook: dict) -> str:
    handler = {"type": "command", "command": hook["command"], "timeout": hook.get("timeout", 600), "async": bool(hook.get("async", False))}
    if hook.get("statusMessage") is not None:
        handler["statusMessage"] = hook["statusMessage"]
    if hook.get("onFailure") is not None:
        handler["onFailure"] = hook["onFailure"]
    ident: dict = {"event_name": snake_case(event), "hooks": [handler]}
    if group.get("matcher") is not None:
        ident["matcher"] = group["matcher"]
    text = json.dumps(ident, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def untrusted_hook_events(config: dict, repo: Path, main: str) -> list[str]:
    """The project hook events with a hook entry whose trusted_hash in the config.toml of the Codex config root is missing or differs from its entry: Codex skips it without a message. Hash: sha256 of the sorted compact JSON of the handler, onFailure in it when set (openai/codex rust-v0.174.0 hooks/src/engine/discovery.rs hook_hash, #401)."""
    hooks_file = f"{main}/.codex/hooks.json"
    states = config.get("hooks", {}).get("state", {})
    events = load_json(repo / ".codex" / "hooks.json", []).get("hooks", {})

    def trusted(event: str, i: int, j: int, group: dict, hook: dict) -> bool:
        if not isinstance(hook, dict) or hook.get("type", "command") != "command":
            return True
        value = states.get(f"{hooks_file}:{snake_case(event)}:{i}:{j}")
        return isinstance(value, dict) and value.get("trusted_hash") == codex_hook_hash(event, group, hook)

    return [
        snake_case(event) for event, groups in events.items()
        if not all(trusted(event, i, j, group, hook) for i, group in enumerate(groups) for j, hook in enumerate(group.get("hooks", [])))
    ]


def project_trust_groups(home: Path, repo: Path, env: Mapping[str, str]) -> list[tuple[str, list[str]]]:
    """D14: the trust Codex records in the config.toml of the Codex config root once the user trusts the project."""
    main = main_checkout(repo)
    config, _ = load_toml(codex_home(env, home) / "config.toml", [])
    trust_failures: list[str] = []
    if config.get("projects", {}).get(main, {}).get("trust_level") != "trusted":
        trust_failures.append(f'missing trusted Codex project: [projects."{main}"] trust_level = "trusted"')
    trust_failures += [f"missing trusted Codex hook hash: {event}" for event in untrusted_hook_events(config, repo, main)]
    return [("Trust the project, then run /hooks in Codex.", trust_failures)] if trust_failures else []


def user_config_lines(home: Path, env: Mapping[str, str]) -> list[str]:
    """#412, #416: the user Codex config lines: a root sandbox_mode key, profile tables with no root default_permissions."""
    path = codex_home(env, home) / "config.toml"
    try:
        config = tomllib.loads(path.read_text())
    except FileNotFoundError:
        return []
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return [f"Fix {path}: {exc}"]
    no_default = bool(config.get("permissions")) and "default_permissions" not in config
    if "sandbox_mode" in config:
        hint = ", then set a root default_permissions key" if no_default else ""
        return [f"Remove the root sandbox_mode key from {path}{hint}: Codex ignores the kit permission profile while it is set."]
    if no_default:
        return [f'Set a root default_permissions key in {path} (for example "dev-workspace"), or remove its [permissions.*] tables: '
                "Codex fails outside a kit project while profile tables have no default."]
    return []


def check_project(home: Path, repo: Path, harness: str, env: Mapping[str, str]) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """D10: the kit against its manifest, the project merged files, and no user-level skill."""
    failures = check_manifest(repo) + check_user_skill(home, env) + check_gate_guard(repo)
    if harness == "claude":
        check_claude_settings(repo / ".claude" / "settings.json", failures)
        return failures + check_on_failure(repo) + check_claude_repo(repo), security_audit_groups(home, harness, env)
    root = repo / ".codex"
    failures += check_codex_root(root, root / "rules" / "dev-loop.rules")
    legacy = [(line, []) for line in user_config_lines(home, env)]
    return failures, project_trust_groups(home, repo, env) + legacy + codex_skill_groups(home) + security_audit_groups(home, harness, env)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--harness", choices=["claude", "codex"], required=True)
    parser.add_argument("--home", type=Path, default=Path.home())
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    # Codex SessionStart: one line, the untrusted project hook events joined by ", " (empty when all are trusted).
    parser.add_argument("--hooks-trust", action="store_true")
    # #416, the canary preflight: only the user Codex config lines, exit 1 when there is one.
    parser.add_argument("--user-config", action="store_true")
    args = parser.parse_args()

    if args.user_config:
        lines = user_config_lines(args.home, os.environ)
        for line in lines:
            print(f"- {line}")
        return 1 if lines else 0

    if args.hooks_trust:
        config, _ = load_toml(codex_home(os.environ, args.home) / "config.toml", [])
        print(", ".join(untrusted_hook_events(config, args.repo, main_checkout(args.repo))))
        return 0

    if not uses_dev_loop(args.repo):
        print(f"{args.harness}: FAIL")
        print(f"- no dev-loop.json in {args.repo}. Run npx github:tayebchlyah/heldout-dev-loop#<tag> init")
        return 1
    failures, action_groups = check_project(args.home, args.repo, args.harness, os.environ)
    failures += check_version(args.harness) + check_version("git")
    failures += check_notes(args.home, args.repo)
    failures += check_notes_layout(args.home, args.repo)
    failures += check_project_config(args.repo)
    second_failures, second_groups = check_second_review(args.repo, args.harness)
    failures += second_failures
    action_groups += second_groups
    mutation_failures, mutation_notices = mutation_setup.lines(args.repo)
    failures += mutation_failures
    failures += check_verify(args.repo)
    failures += gh_line(args.repo)
    action_groups += [(line, []) for line in check_board_vault(args.home, args.repo)]
    action_groups += [(line, []) for line in check_release_sandbox(args.repo)]
    action_groups += [(line, []) for line in check_agent_shell(args.harness, os.environ)]
    action_groups += [(line, []) for line in ci.check_github(args.repo)]
    source_failures, source_actions, source_notices = source_dirs.setup(args.repo)
    failures += source_failures
    action_groups += [(line, []) for line in source_actions]
    cap_failures, cap_actions = capabilities.setup(args.repo)
    failures += cap_failures
    action_groups += [(line, []) for line in cap_actions]
    failures += stacks.setup(args.repo)
    model_failures, model_notices = models_setup.setup(args.repo, args.harness)
    failures += model_failures

    notices = [(line, []) for line in setup_lines(args.repo)] if args.harness == "claude" else []
    notices += [(line, []) for line in source_notices] + mutation_notices
    notices += [(line, []) for line in check_gate_junit(args.repo)]
    notices += [(line, []) for line in model_notices]
    blocked = failures or action_groups
    print(f"{args.harness}: {'FAIL' if blocked else 'PASS'}")
    for failure in failures:
        print(f"- {failure}")
    if action_groups or notices:
        print()
        print("User actions required (expected manual steps, not install defects):")
        for heading, items in action_groups + notices:
            print(f"- {heading} ({'; '.join(items)})" if items else f"- {heading}")
    return 1 if blocked else 0


if __name__ == "__main__":
    sys.exit(main())
