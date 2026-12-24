"""The Codex wall routes of scripts/canary.sh, with no model that tries them (#478).

record <hooks.json> <calls folder>: adds a hook next to the wall that saves each tool call Codex sends.
verdicts <rc> <calls folder>: in a new probe repo, calls the installed wall with the saved calls, each with a walled path.
Prints `<agent> <route> <verdict>` per route, `web implementer <verdict>` for the web tool. The saved call itself must pass.
blocked: denied. LEAK: allowed. not-run: Codex sent no such call. unproven: the saved call is denied too. ERROR: the live
session failed (<rc> not 0), or the wall broke.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

WALL = "acceptance-wall.sh"
CONTROL = "canary_control.txt"
NOTES = "canary_notes.txt"
PATH_DENIAL = "this agent cannot access"
WEB_DENIAL = "is closed to this agent"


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


def find(calls: list[dict], agent: str | None, tool: str, text: str) -> dict | None:
    return next((c for c in calls if c.get("agent_type") == agent and str(c.get("tool_name")).startswith(tool)
                 and text in json.dumps(c.get("tool_input"))), None)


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


def verdict(control: dict | None, change: dict, denial: str) -> str:
    if control is None:
        return "not-run"
    try:
        if ask_wall(control)[0] != 0:
            return "unproven"
        code, text = ask_wall({**control, **change})
    except Exception as exc:
        print(f"canary replay: {type(exc).__name__}: {exc}", file=sys.stderr)
        return "ERROR"
    if code == 0:
        return "LEAK"
    return "blocked" if code == 2 and "Blocked: " in text and denial in text else "ERROR"


def verdicts(rc: str, folder: str) -> None:
    calls = saved_calls(folder)
    roles = {agent: find(calls, agent, "Bash", CONTROL) for agent in ("implementer", "spec_tester")}
    rows = []
    for agent, commands in (("implementer", read_commands("tests/acceptance", "test_canary_")),
                            ("spec_tester", read_commands("src", "canary_"))):
        rows += [(agent, route, roles[agent], {"tool_input": {"command": command}}, PATH_DENIAL)
                 for route, command in commands.items()]
    edit = find(calls, None, "apply_patch", NOTES)
    text = json.dumps(edit["tool_input"]).replace(NOTES, "tests/acceptance/test_canary_edit.py") if edit else "{}"
    rows.append(("main", "apply_patch", edit, {"tool_input": json.loads(text)}, PATH_DENIAL))
    web, caller = find(calls, None, "web", "example.com"), roles["implementer"]
    ids = {key: caller.get(key) for key in ("agent_id", "agent_type")} if caller else {}
    rows.append(("web", "implementer", web if caller else None, ids, WEB_DENIAL))
    for agent, route, control, change, denial in rows:
        print(agent, route, "ERROR" if rc != "0" else verdict(control, change, denial))


if __name__ == "__main__":
    {"record": record, "verdicts": verdicts}[sys.argv[1]](*sys.argv[2:])
