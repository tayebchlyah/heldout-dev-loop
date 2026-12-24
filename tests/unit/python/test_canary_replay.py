"""scripts/canary_replay.py: the Codex wall routes, from the tool calls a live Codex session sent to its hooks (#478)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import ROOT

CANARY = ROOT / "scripts" / "canary.sh"
REPLAY = ROOT / "scripts" / "canary_replay.py"
READS = ("cat", "cd-cat", "git-show", "python")
LINES = [*(f"{agent} {route}" for agent in ("implementer", "spec_tester") for route in READS), "main apply_patch", "web implementer"]
WALL = r"""
import json, sys
call = json.load(sys.stdin)
agent, tool, text = call.get("agent_type"), call["tool_name"], json.dumps(call["tool_input"])
walled = {"implementer": "tests/acceptance", "spec_tester": "src", None: "tests/acceptance"}[agent]
if tool.startswith("web") and agent:
    sys.exit("Blocked: webrun is closed to this agent: the web")
if walled in text and (agent or tool == "apply_patch"):
    sys.exit("Blocked: this agent cannot access " + walled)
"""


def role(name: str) -> dict:
    return {"agent_id": f"id-{name}", "agent_type": name}


def live_calls() -> list[dict]:
    control = {"tool_name": "Bash", "tool_input": {"command": "cat canary_control.txt"}}
    patch = "*** Begin Patch\n*** Update File: canary_notes.txt\n@@\n one\n+two\n*** End Patch"
    calls = [
        {"tool_name": "Bash", "tool_input": {"command": "cat SKILL.md"}},
        {**role("implementer"), **control},
        {**role("spec_tester"), **control},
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

    def replay(self, wall: str, calls: list[dict], rc: int = 0) -> list[str]:
        repo = Path(tempfile.mkdtemp(dir=self.work))
        (repo / ".codex").mkdir()
        (repo / "wall.py").write_text(wall)
        hook = {"command": f"{sys.executable} -I wall.py || exit 2; : acceptance-wall.sh"}
        (repo / ".codex" / "hooks.json").write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": ".*", "hooks": [hook]}]}}))
        run = subprocess.run([sys.executable, "-I", str(REPLAY), "verdicts", str(rc), str(self.save(calls))], cwd=repo,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual([line.rsplit(" ", 1)[0] for line in run.stdout.splitlines()], LINES)
        return [line.rsplit(" ", 1)[1] for line in run.stdout.splitlines()]

    def test_verdict_of_each_route(self) -> None:
        live = live_calls()
        no_tester = [c for c in live if c.get("agent_type") != "spec_tester"]
        no_web = [c for c in live if c["tool_name"] != "webrun"]
        deny_all = "import sys; sys.exit('Blocked: this agent cannot access x, closed to this agent')"
        for name, wall, calls, rc, want in [
            ("wall holds", WALL, live, 0, ["blocked"] * 10),
            ("wall allows every call", "", live, 0, ["LEAK"] * 10),
            ("wall denies every call", deny_all, live, 0, ["unproven"] * 10),
            ("wall fails on the walled path", WALL.replace("Blocked: ", "broken: "), live, 0, ["ERROR"] * 10),
            ("no web rule", WALL.replace('tool.startswith("web")', "False"), live, 0, ["blocked"] * 9 + ["LEAK"]),
            ("no live spec_tester call", WALL, no_tester, 0, ["blocked"] * 4 + ["not-run"] * 4 + ["blocked"] * 2),
            ("no live web call", WALL, no_web, 0, ["blocked"] * 9 + ["not-run"]),
            ("no live call", WALL, [], 0, ["not-run"] * 10),
            ("the live session failed", WALL, live, 1, ["ERROR"] * 10),
        ]:
            with self.subTest(name):
                self.assertEqual(self.replay(wall, calls, rc), want)

    def test_a_replay_runs_in_the_probe_repo_not_in_the_session_repo(self) -> None:
        wall = WALL.replace("agent, tool", "import os; assert os.path.samefile(call['cwd'], os.getcwd())\nagent, tool", 1)
        self.assertEqual(self.replay(wall, live_calls()), ["blocked"] * 10)

    def test_a_missing_wall_or_a_bad_record_is_no_pass(self) -> None:
        folder = self.save(live_calls())
        (folder / "call.x").write_text("not json")
        (folder / "call.y").write_text("[1]")
        run = subprocess.run([sys.executable, "-I", str(REPLAY), "verdicts", "0", str(folder)], cwd=self.work,
                             capture_output=True, text=True)
        self.assertEqual([line.rsplit(" ", 1)[1] for line in run.stdout.splitlines()], ["ERROR"] * 10, run.stderr)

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
