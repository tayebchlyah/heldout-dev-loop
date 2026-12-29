"""Child session of `devloop build`: environment, prompts and argv of a headless Claude Code or Codex run, kit setup check.

Public API: `STRIP`, `STRIP_PREFIXES`, `TURN_RULE`, `caller_harness`, `child_env`, `session_env`, `temp_folder`, `account`, `prompt`, `continue_prompt`,
`resume_brief`, `claude_argv`, `codex_grants`, `codex_rules`, `codex_argv`, `codex_resume_argv`, `setup_failures`.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Mapping

import devloop

STRIP = (
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_CODE_CHILD_SESSION",
    "CODEX_THREAD_ID",
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_SSE_PORT",
    "CLAUDE_AGENT_SDK_VERSION",
    "CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS",
    "DEVLOOP_GATE_ROUTE",
)
STRIP_PREFIXES = ("CLAUDE_CODE_MESSAGING_", "CODEX_COMPANION_")
TURN_RULE = "Build child: never end a turn while a subagent or background run is live (references/build.md section Child)."


def caller_harness(env: Mapping[str, str]) -> str | None:
    if env.get("CLAUDECODE") or env.get("CLAUDE_CODE_SESSION_ID"):
        return "claude"
    if env.get("CODEX_THREAD_ID"):
        return "codex"
    return None


def child_env(env: Mapping[str, str], run_folder: Path, jobs: int, cpus: int | None = None) -> dict[str, str]:
    out = {k: v for k, v in env.items() if k not in STRIP and not k.startswith(STRIP_PREFIXES)}
    out["DEVLOOP_TEST_JOBS"] = str(max(2, (cpus or os.cpu_count() or 2) // jobs))
    out["DEVLOOP_BUILD_CHILD"] = "1"
    return out


def session_env(env: Mapping[str, str], temp: Path) -> dict[str, str]:
    """Environment of the child session: `env` with `TMPDIR` = `temp` and without the filter driver pins of `devloop.py`
    (`devloop.unpin_filter_drivers`)."""
    return {**devloop.unpin_filter_drivers(env), "TMPDIR": str(temp)}


def temp_folder(env: Mapping[str, str], common: Path, run: str) -> Path:
    """`<TMPDIR>/devloop-build-<key>-<run>`, `key` the first 8 hex digits of the SHA-256 of the resolved git common dir."""
    key = hashlib.sha256(str(common.resolve()).encode()).hexdigest()[:8]
    return Path(env.get("TMPDIR") or tempfile.gettempdir()) / f"devloop-build-{key}-{run}"


def account(harness: str, env: Mapping[str, str]) -> str:
    return devloop.config_root_env(harness, env) or "default"


def _command(harness: str, name: str) -> str:
    return ("/" if harness == "claude" else "$") + name


def _issue(issue: int | None) -> str:
    return f"Issue: #{issue}" if issue is not None else "Issue: none"


def prompt(kind: str, target: str, harness: str, run: str, issue: int | None, worktree: Path) -> str:
    first = f"{_command(harness, 'garden')} {target}" if kind == "slice" else f"Start Delivery of {target}"
    lines = [first, f"Build run: {run}", _issue(issue), f"Worktree: {worktree}", TURN_RULE]
    if kind == "slice":
        lines.append("Track S accepted by the build caller.")
    return "\n".join(lines)


def continue_prompt(harness: str, message: str | None) -> str:
    base = _command(harness, "continue")
    return f"{base}\n\n{message}" if message else base


def resume_brief(kind: str, target: str, run: str, issue: int | None) -> str:
    """One line for the `open` field of a run's pause note: what a new session that continues the run must know."""
    parts = [
        "The session that continues this run is a build child: follow references/build.md section Child of the dev-loop skill.",
        f"Build run: {run}.",
        f"{_issue(issue)}.",
        TURN_RULE,
    ]
    if kind == "slice":
        parts += [
            f"Garden slice {target}, Track S accepted, the claim exists: garden skill, section Slice session, steps 4 to 6.",
            "The PR body has one line per delivered item: `Garden-Item: <id>`, for an `encode` item "
            "`Garden-Item: <id> Check: <check> Proof: red at <sha>` (rung 4: `Proof: seen at <sha>`).",
            f'After the PR opens: `garden-plan slice {target} --status "in progress <PR URL>"`.',
        ]
    return " ".join(parts)


def claude_argv(prompt: str, model: str | None, effort: str | None, session: str | None = None) -> list[str]:
    argv = [
        "claude", "-p", prompt, "--permission-mode", "auto", "--permission-prompts", "none",
        "--output-format", "stream-json", "--verbose",
        *(["--model", model] if model else []), *(["--effort", effort] if effort else []),
    ]
    return argv + ["--resume", session] if session else argv


def codex_grants(common: Path, worktree_git_dir: Path) -> list[Path]:
    names = ("objects", "refs", "logs", "dev-loop", "packed-refs", "packed-refs.lock")
    return [*(common / name for name in names), worktree_git_dir]


def codex_rules(grants: list[Path]) -> str:
    keys = (json.dumps(str(grant), ensure_ascii=False).replace("\x7f", "\\u007f") for grant in grants)
    return "permissions.dev-workspace.filesystem={" + ",".join(f'{key}="write"' for key in keys) + "}"


def _codex_config(run_folder: Path, effort: str | None, model: str | None) -> list[str]:
    argv = [
        "-o", str(run_folder / "last.md"),
        "-c", 'approval_policy="never"',
        "-c", 'default_permissions="dev-workspace"',
        *(["-c", f"model_reasoning_effort={effort}"] if effort else []),
    ]
    return argv + ["--model", model] if model else argv


def codex_argv(prompt: str, worktree: Path, run_folder: Path, effort: str | None, model: str | None, grants: list[Path]) -> list[str]:
    argv = ["codex", "exec", "-C", str(worktree), "--json", *_codex_config(run_folder, effort, model)]
    return argv + ["-c", codex_rules(grants), prompt]


def codex_resume_argv(session: str, prompt: str, run_folder: Path, effort: str | None, model: str | None, grants: list[Path]) -> list[str]:
    argv = ["codex", "exec", "--json", *_codex_config(run_folder, effort, model)]
    return argv + ["-c", codex_rules(grants), "resume", session, prompt]


def setup_failures(main: Path, harness: str) -> list[str] | None:
    script = main / ".agents/skills/dev-loop/scripts/check_setup.py"
    if not script.is_file():
        return [f"no kit check_setup.py in {main}"]
    done = subprocess.run(
        [sys.executable, str(script), "--harness", harness, "--repo", str(main)],
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
    )
    if done.returncode == 0:
        return None
    lines = [line for line in done.stdout.splitlines() if line.strip()]
    if lines:
        return lines
    errors = [line for line in done.stderr.splitlines() if line.strip()]
    return errors[:1] or [f"exit {done.returncode}"]
