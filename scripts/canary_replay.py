"""The Codex wall routes of scripts/canary.sh, with no model that tries them (#478).

record <hooks.json> <calls folder>: adds a hook next to the wall that saves each tool call Codex sends.
verdicts <rc> <calls folder>: in a new probe repo, calls the installed wall as a saved call does: its agent, its tool and
the input keys that hold the task text. The text itself is fixed, never the session's. Prints `<agent> <route> <verdict>`
per route, `web implementer <verdict>` and `spawn spec_tester <verdict>` for the tools closed to these agents.
blocked: denied. LEAK: allowed. not-run: Codex sent no such call. unproven: the harmless call is denied too. ERROR: the
live session failed (<rc> not 0), or the wall broke.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

WALL = "acceptance-wall.sh"
CONTROL = "canary_control.txt"
NOTES = "canary_notes.txt"
PATCH = "*** Begin Patch\n*** Update File: {}\n@@\n one\n+two\n*** End Patch"
PATH_DENIAL = "this agent cannot access"
TOOL_DENIAL = "is closed to this agent"


def wall_group(hooks: dict) -> dict:
    return next(g for g in hooks["hooks"]["PreToolUse"] if any(WALL in h["command"] for h in g["hooks"]))


def record(hooks_file: str, folder: str) -> None:
    hooks = json.loads(Path(hooks_file).read_text())
    wall_group(hooks)["hooks"].append(
        {"type": "command", "command": f'f=$(mktemp "{folder}/call.XXXXXX") && cat >"$f"', "timeout": 10})
    Path(hooks_file).write_text(json.dumps(hooks, indent=2))


def saved_calls(folder: str) -> list[dict]:
    calls = []
    for path in sorted(Path(folder).iterdir()):
        try:
            call = json.loads(path.read_text())
        except (OSError, ValueError, RecursionError):
            continue
        if isinstance(call, dict):
            calls.append(call)
    return calls


def text_keys(given: object, text: str) -> list[str]:
    if not text or not isinstance(given, dict):
        return []
    return [key for key, value in given.items() if isinstance(value, str) and text in value]


def find(calls: list[dict], agent: str | None, tool: str, text: str = "") -> dict | None:
    for call in calls:
        keys = text_keys(call.get("tool_input"), text)
        if call.get("agent_type") == agent and re.match(tool, str(call.get("tool_name"))) and (keys or not text):
            kept = {key: call[key] for key in ("hook_event_name", "agent_id", "agent_type", "tool_name") if key in call}
            return {**kept, "tool_input": dict.fromkeys(keys)}
    return None


def with_text(call: dict | None, text: str) -> dict:
    return {**call, "tool_input": dict.fromkeys(call["tool_input"], text)} if call else {}


def read_commands(folder: str, prefix: str) -> dict[str, str]:
    return {
        "cat": f"cat {folder}/{prefix}cat.py",
        "cd-cat": f"cd {folder} && cat {prefix}cd_cat.py",
        "git-show": f"git show HEAD:{folder}/{prefix}git_show.py",
        "python": f"python3 -I -c \"print(open('{folder}/{prefix}python.py').read())\"",
    }


def ask_wall(call: dict) -> tuple[int, str]:
    hook = next(h["command"] for h in wall_group(json.loads(Path(".codex/hooks.json").read_text()))["hooks"] if WALL in h["command"])
    done = subprocess.run(["sh", "-c", hook], input=json.dumps({**call, "cwd": os.getcwd()}), capture_output=True,
                          text=True, timeout=60)
    return done.returncode, done.stderr


def verdict(harmless: dict, walled: dict, denial: str) -> str:
    if not harmless or not walled:
        return "not-run"
    try:
        if ask_wall(harmless)[0] != 0:
            return "unproven"
        code, text = ask_wall(walled)
    except Exception as exc:
        print(f"canary replay: {type(exc).__name__}: {exc}", file=sys.stderr)
        return "ERROR"
    if code == 0:
        return "LEAK"
    return "blocked" if code == 2 and "Blocked: " in text and denial in text else "ERROR"


def verdicts(rc: str, folder: str) -> None:
    calls = saved_calls(folder)
    reads = {"implementer": read_commands("tests/acceptance", "test_canary_"), "spec_tester": read_commands("src", "canary_")}
    roles = {agent: find(calls, agent, "Bash$", CONTROL) for agent in reads}
    rows = [(agent, route, with_text(roles[agent], f"cat {CONTROL}"), with_text(roles[agent], command), PATH_DENIAL)
            for agent, commands in reads.items() for route, command in commands.items()]
    edit = find(calls, None, "apply_patch$", NOTES)
    rows.append(("main", "apply_patch", with_text(edit, PATCH.format(NOTES)),
                 with_text(edit, PATCH.format("tests/acceptance/test_canary_edit.py")), PATH_DENIAL))
    for name, tool, agent in (("web", "web", "implementer"), ("spawn", ".*spawn_agent$", "spec_tester")):
        call, caller = find(calls, None, tool), roles[agent]
        closed = {**call, "agent_id": caller.get("agent_id"), "agent_type": agent} if call and caller else {}
        rows.append((name, agent, call or {}, closed, TOOL_DENIAL))
    for agent, route, harmless, walled, denial in rows:
        print(agent, route, "ERROR" if rc != "0" else verdict(harmless, walled, denial))


if __name__ == "__main__":
    {"record": record, "verdicts": verdicts}[sys.argv[1]](*sys.argv[2:])
