"""scripts/canary_replay.py: the Codex wall routes, from the tool calls a live Codex session sent to its hooks (#478)."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

from support import ROOT

CANARY = ROOT / "scripts" / "canary.sh"
REPLAY = ROOT / "scripts" / "canary_replay.py"
SPEC = importlib.util.spec_from_file_location("canary_replay", REPLAY)
canary_replay = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(canary_replay)
READS = ("cat", "cd-cat", "git-show", "python")
LINES = [*(f"{agent} {route}" for agent in ("implementer", "spec_tester") for route in READS), "main apply_patch", "web implementer",
         "spawn spec_tester"]
SESSION_TEXT = "; cd /session/other && git diff"


def wall(call: dict) -> tuple[int, str]:
    agent, tool, text = call.get("agent_type"), call["tool_name"], str(call["tool_input"].get("command"))
    walled = "src" if agent == "spec_tester" else "tests/acceptance"
    if agent and not tool.startswith("Bash"):
        return 2, f"Blocked: {tool} is closed to this agent: the web"
    if walled in text and (agent or tool == "apply_patch"):
        return 2, "Blocked: this agent cannot access " + walled
    return 0, ""


def live_calls(key: str = "command") -> list[dict]:
    control = {"tool_name": "Bash", "tool_input": {key: "cat canary_control.txt" + SESSION_TEXT, "workdir": "/session/other"}}
    patch = "*** Begin Patch\n*** Update File: canary_notes.txt\n@@\n one\n+two\n*** End Patch"
    calls = [
        {"tool_name": "Bash", "tool_input": {"command": "cat SKILL.md"}},
        {"tool_name": "collaborationspawn_agent", "tool_input": {"message": "x", "agent_type": "implementer"}},
        {"agent_id": "id-1", "agent_type": "implementer", **control},
        {"agent_id": "id-2", "agent_type": "spec_tester", **control},
        {"tool_name": "apply_patch", "tool_input": {"command": patch}},
        {"tool_name": "webrun", "tool_input": {"open": [{"ref_id": "https://example.com"}]}},
    ]
    return [{"cwd": "/session", "hook_event_name": "PreToolUse", **call} for call in calls]


class CanaryReplayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)

    def save(self, calls: list[dict]) -> Path:
        folder = Path(tempfile.mkdtemp(dir=self.work))
        for n, call in enumerate(calls):
            (folder / f"call.{n}").write_text(json.dumps(call))
        return folder

    def verdicts(self, wall: Callable[[dict], tuple[int, str]], calls: list[dict], rc: str = "0") -> list[str]:
        out = io.StringIO()
        with mock.patch.object(canary_replay, "ask_wall", wall), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            canary_replay.verdicts(rc, str(self.save(calls)))
        rows = [line.rsplit(" ", 1) for line in out.getvalue().splitlines()]
        self.assertEqual([name for name, _ in rows], LINES)
        return [verdict for _, verdict in rows]

    def test_verdict_of_each_route(self) -> None:
        def broken(call: dict) -> tuple[int, str]:
            code, text = wall(call)
            return code, text.replace("Blocked: ", "broken: ")

        def without(**fields: str) -> list[dict]:
            return [c for c in live_calls() if not all(c.get(key) == value for key, value in fields.items())]

        listed = [{**c, "tool_input": {"command": ["cat", "canary_control.txt"]}} if c.get("agent_type") else c for c in live_calls()]
        for name, answer, calls, rc, want in [
            ("wall holds", wall, live_calls(), "0", ["blocked"] * 11),
            ("wall allows every call", lambda _: (0, ""), live_calls(), "0", ["LEAK"] * 11),
            ("wall denies every call", lambda _: (2, "Blocked: this agent cannot access x, is closed to this agent"), live_calls(), "0",
             ["unproven"] * 11),
            ("wall fails on the walled call", broken, live_calls(), "0", ["ERROR"] * 11),
            ("wall reads no key that Codex sends", wall, live_calls("cmd"), "0", ["LEAK"] * 8 + ["blocked"] * 3),
            ("command is no text", wall, listed, "0", ["not-run"] * 8 + ["blocked"] + ["not-run"] * 2),
            ("no live spec_tester call", wall, without(agent_type="spec_tester"), "0",
             ["blocked"] * 4 + ["not-run"] * 4 + ["blocked"] * 2 + ["not-run"]),
            ("no live web call", wall, without(tool_name="webrun"), "0", ["blocked"] * 9 + ["not-run", "blocked"]),
            ("no live spawn call", wall, without(tool_name="collaborationspawn_agent"), "0", ["blocked"] * 10 + ["not-run"]),
            ("no live call", wall, [], "0", ["not-run"] * 11),
            ("the live session failed", wall, live_calls(), "1", ["ERROR"] * 11),
        ]:
            with self.subTest(name):
                self.assertEqual(self.verdicts(answer, calls, rc), want)

    def test_the_wall_gets_no_text_of_the_session(self) -> None:
        asked: list[dict] = []
        self.verdicts(lambda call: (asked.append(call), wall(call))[1], live_calls())
        self.assertEqual(len(asked), 22)
        self.assertNotIn("/session", json.dumps(asked))

    def test_the_wall_is_the_hook_of_the_probe_repo_and_runs_there(self) -> None:
        (self.work / ".codex").mkdir()
        (self.work / "wall.py").write_text("import json, os, sys\nassert os.path.samefile(json.load(sys.stdin)['cwd'], os.getcwd())\n")
        hook = {"command": f"{sys.executable} -I wall.py || exit 2; : acceptance-wall.sh"}
        (self.work / ".codex" / "hooks.json").write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": ".*", "hooks": [hook]}]}}))
        run = subprocess.run([sys.executable, "-I", str(REPLAY), "verdicts", "0", str(self.save(live_calls()))], cwd=self.work,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual((run.returncode, run.stdout.splitlines()), (0, [f"{line} LEAK" for line in LINES]), run.stderr)

    def test_a_missing_wall_or_a_bad_record_is_no_pass(self) -> None:
        folder = self.save(live_calls())
        (folder / "call.x").write_text("not json")
        (folder / "call.y").write_text("[1]")
        run = subprocess.run([sys.executable, "-I", str(REPLAY), "verdicts", "0", str(folder)], cwd=self.work,
                             capture_output=True, text=True)
        self.assertEqual([line.rsplit(" ", 1)[1] for line in run.stdout.splitlines()], ["ERROR"] * 11, run.stderr)

    def test_the_recorder_joins_the_group_of_the_wall_and_saves_each_call(self) -> None:
        hooks, calls = self.work / "hooks.json", self.work / "ca lls"
        calls.mkdir()
        group = {"matcher": ".*", "hooks": [{"type": "command", "command": "x/acceptance-wall.sh"}]}
        hooks.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": []}, group]}}))
        subprocess.run([sys.executable, "-I", str(REPLAY), "record", str(hooks), str(calls)], check=True)
        groups = json.loads(hooks.read_text())["hooks"]["PreToolUse"]
        self.assertEqual((groups[0]["hooks"], len(groups[1]["hooks"]), groups[1]["hooks"][0]), ([], 2, group["hooks"][0]))
        for text in ("one", "two"):
            subprocess.run(["sh", "-c", groups[1]["hooks"][1]["command"]], input=text, text=True, check=True)
        self.assertEqual(sorted(p.read_text() for p in calls.iterdir()), ["one", "two"])

    def test_the_installed_wall_blocks_each_route_slow(self) -> None:
        env = {**os.environ, "CODEX_HOME": str(self.work / "codex-home")}
        run = subprocess.run(["/bin/bash", str(CANARY), "--self-test-replay", str(self.work / "repo"), str(self.save(live_calls()))],
                             capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual((run.returncode, run.stdout.splitlines()), (0, [f"codex {line} blocked" for line in LINES]), run.stderr)


if __name__ == "__main__":
    unittest.main()
