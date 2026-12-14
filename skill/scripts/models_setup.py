"""The check_setup.py lines of the `models` key: bad values, Codex agent drift, local Codex agent roles, Fable."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from models import AGENT_ROLES, BadConfig, from_file, resolve
from notes_path import worktrees

AGENT_KEYS = (("model", "model"), ("model_reasoning_effort", "effort"))


def _agent_drift(worktree: Path) -> list[str]:
    wants = from_file(worktree / "dev-loop.json", "codex")
    lines = []
    for name, role in AGENT_ROLES.items():
        path = worktree / ".codex" / "agents" / name
        if not path.is_file():
            continue
        try:
            data = tomllib.loads(path.read_text())
        except (OSError, tomllib.TOMLDecodeError):
            data = {}
        have = {field: data.get(key) for key, field in AGENT_KEYS}
        want = wants[role]
        if have != want:
            lines.append(f".codex/agents/{name}: model {have['model']}, effort {have['effort']}; models wants model "
                         f"{want['model']}, effort {want['effort']}: run upgrade")
    return lines


def setup(repo: Path, harness: str) -> tuple[list[str], list[str]]:
    worktree, main = worktrees(repo)
    try:
        from_file(worktree / "dev-loop.json", "codex")
        resolve(repo, "claude", local=False)
        claude = resolve(repo, "claude")
    except BadConfig as exc:
        return [f"models in {exc.file} is invalid: {exc.detail}"], []
    failures = _agent_drift(worktree) if harness == "codex" else []
    notices = []
    local = main / "dev-loop.local.json"
    if local.is_file():
        codex = json.loads(local.read_text()).get("models", {}).get("codex", {})
        roles = [role for role in dict.fromkeys(AGENT_ROLES.values()) if role in codex]
        if roles:
            notices.append(f"models.codex in dev-loop.local.json sets {', '.join(roles)}: the Codex agent files read "
                           "dev-loop.json only; set it there and run upgrade")
    fable = [role for role, entry in claude.items() if entry["model"] == "fable"]
    if fable:
        notices.append(f"models.claude {', '.join(fable)} resolve to fable: Fable uses usage credits")
    return failures, notices
