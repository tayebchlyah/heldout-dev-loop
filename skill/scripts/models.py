#!/usr/bin/env python3
"""The `models` key: roles, validator, layers (kit, `dev-loop.json` at the main ref, `dev-loop.local.json` of the main
worktree) merged field by field, the `models` command and the installer entry."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Mapping

KIT = Path(__file__).resolve().parent.parent / "models.json"
ROLES: dict[str, tuple[str, ...]] = {
    "claude": ("shaping", "delivery", "planner", "spec_tester", "implementer", "reviewer", "security_verifier",
               "layout_check", "build"),
    "codex": ("shaping", "delivery", "planner", "spec_tester", "implementer", "reviewer", "build"),
}
AGENT_ROLES: dict[str, str] = {
    "planner.toml": "planner", "spec-tester.toml": "spec_tester", "implementer.toml": "implementer",
    "task-reviewer.toml": "reviewer", "final-reviewer.toml": "reviewer", "security-reviewer.toml": "reviewer",
}
EFFORTS: dict[str, tuple[str, ...]] = {
    "claude": ("low", "medium", "high", "xhigh", "max"),
    "codex": ("low", "medium", "high", "xhigh", "max", "ultra"),
}
CLAUDE_MODELS = ("opus", "sonnet", "haiku", "fable")
CODEX_MODEL = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
FIELDS = ("model", "effort")


class BadConfig(Exception):
    def __init__(self, file: str, detail: str) -> None:
        super().__init__(f"{file}: {detail}")
        self.file = file
        self.detail = detail


def _field_error(harness: str, field: str, value: object) -> str | None:
    if value is None:
        return None
    shown = json.dumps(value)
    if field == "effort":
        allowed = EFFORTS[harness]
        return None if value in allowed else f"{shown} is not one of {', '.join(allowed)}"
    if harness == "claude":
        return None if value in CLAUDE_MODELS else f"{shown} is not one of {', '.join(CLAUDE_MODELS)}"
    ok = isinstance(value, str) and CODEX_MODEL.fullmatch(value)
    return None if ok else f"{shown} does not match {CODEX_MODEL.pattern}"


def validate(value: object) -> str | None:
    if not isinstance(value, dict):
        return "models: must be an object"
    for harness, roles in value.items():
        if harness not in ROLES:
            return f"models.{harness}: unknown harness, not one of {', '.join(ROLES)}"
        if not isinstance(roles, dict):
            return f"models.{harness}: must be an object"
        for role, entry in roles.items():
            where = f"models.{harness}.{role}"
            if role not in ROLES[harness]:
                return f"{where}: unknown role for {harness}"
            if not isinstance(entry, dict):
                return f"{where}: must be an object with model and effort"
            for field, field_value in entry.items():
                if field not in FIELDS:
                    return f"{where}.{field}: unknown key, not model or effort"
                error = _field_error(harness, field, field_value)
                if error:
                    return f"{where}.{field}: {error}"
    return None


def _layer(text: str | bytes, file: str, where: str) -> dict:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise BadConfig(file, f"not valid JSON {where}: {exc}") from exc
    if not isinstance(data, dict):
        raise BadConfig(file, f"not a JSON object {where}")
    value = data.get("models", {})
    error = validate(value)
    if error:
        raise BadConfig(file, f"{error} ({where})")
    return value


def _merge(layers: list[tuple[str, dict]], harness: str) -> dict[str, dict]:
    roles: dict[str, dict] = {}
    for role in ROLES[harness]:
        entry: dict = {"model": None, "effort": None, "source": {"model": None, "effort": None}}
        for name, layer in layers:
            for field, value in layer.get(harness, {}).get(role, {}).items():
                entry[field] = value
                entry["source"][field] = name
        roles[role] = entry
    return roles


def _kit_layer() -> dict:
    return json.loads(KIT.read_text())


def _strip(roles: dict[str, dict]) -> dict[str, dict]:
    return {role: {field: entry[field] for field in FIELDS} for role, entry in roles.items()}


def kit(harness: str) -> dict[str, dict]:
    return _strip(_merge([("kit", _kit_layer())], harness))


def resolve_sources(repo: Path, harness: str, local: bool = True) -> dict[str, dict]:
    from notes_path import main_ref, worktrees

    layers = [("kit", _kit_layer())]
    ref = main_ref(repo)
    if ref:
        shown = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:dev-loop.json"], capture_output=True)
        if shown.returncode == 0:
            layers.append(("project", _layer(shown.stdout, "dev-loop.json", f"at {ref}")))
    if local:
        file = worktrees(repo)[1] / "dev-loop.local.json"
        if file.is_file():
            try:
                text = file.read_text()
            except OSError as exc:
                raise BadConfig("dev-loop.local.json", f"unreadable at {file}: {exc}") from exc
            layers.append(("local", _layer(text, "dev-loop.local.json", f"at {file}")))
    return _merge(layers, harness)


def resolve(repo: Path, harness: str, local: bool = True) -> dict[str, dict]:
    return _strip(resolve_sources(repo, harness, local))


def from_file(config: Path | None, harness: str) -> dict[str, dict]:
    layers = [("kit", _kit_layer())]
    if config is not None and config.is_file():
        layers.append(("project", _layer(config.read_text(), "dev-loop.json", f"at {config}")))
    return _strip(_merge(layers, harness))


def session_harness(env: Mapping[str, str]) -> str:
    if env.get("CLAUDECODE") or env.get("CLAUDE_CODE_SESSION_ID"):
        return "claude"
    return "codex" if env.get("CODEX_THREAD_ID") else "claude"


def cmd_models(args: argparse.Namespace) -> int:
    from devloop import emit

    if args.role is not None and args.role not in ROLES[args.harness]:
        return emit({"error": f"unknown role {args.role} for {args.harness}"}, 2)
    try:
        roles = resolve_sources(Path(args.repo).resolve(), args.harness)
    except BadConfig as exc:
        return emit({"error": "bad-config", "file": exc.file, "detail": exc.detail}, 1)
    if args.role is not None:
        roles = {args.role: roles[args.role]}
    return emit({"harness": args.harness, "roles": roles}, 0)


def main() -> int:
    parser = argparse.ArgumentParser(description="Installer entry: the Codex role values of the kit and a dev-loop.json.")
    parser.add_argument("--install", action="store_true", required=True)
    parser.add_argument("--config")
    args = parser.parse_args()
    try:
        codex = from_file(Path(args.config) if args.config else None, "codex")
    except BadConfig as exc:
        print(f"models in dev-loop.json is invalid: {exc.detail}", file=sys.stderr)
        return 1
    print(json.dumps({"codex": codex}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
