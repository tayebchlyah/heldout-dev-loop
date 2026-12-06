"""The build canary of `scripts/canary.sh` (#413): its launch verdict and its wiring."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from support import ROOT

CLAUDE_TOOL = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {}}]}}
CODEX_TOOL = {"type": "item.started", "item": {"type": "command_execution", "command": "ls"}}
CHATTER = {"type": "assistant", "message": {"content": [{"type": "text", "text": "hi"}]}}


class CanaryBuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def verdict(self, session, events):
        run = self.tmp / "run"
        run.mkdir(exist_ok=True)
        (run / "run.json").write_text(json.dumps({"session": session}))
        (run / "events.jsonl").write_text("".join(json.dumps({"t": 1.0, "e": e}) + "\n" for e in events))
        done = subprocess.run(["bash", "-c", '. scripts/canary_build.sh; build_verdict "$1"', "x", str(run)],
                              cwd=ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        return done.stdout.strip()

    def test_verdict_launched(self):
        self.assertEqual(self.verdict("s1", [CHATTER, CLAUDE_TOOL]), "launched")

    def test_verdict_codex_tool_item(self):
        self.assertEqual(self.verdict("t1", [CODEX_TOOL]), "launched")

    def test_verdict_error_without_session_or_tool(self):
        self.assertEqual(self.verdict("", [CLAUDE_TOOL]), "ERROR")
        self.assertEqual(self.verdict("s1", [CHATTER]), "ERROR")

    def test_canary_sources_the_build_file(self):
        text = (ROOT / "scripts" / "canary.sh").read_text()
        self.assertIn('. "$root/scripts/canary_build.sh"', text)
        self.assertIn('build_canary "$scratch"', text)
        self.assertLess((ROOT / "scripts" / "canary.sh").stat().st_size, 40000)


if __name__ == "__main__":
    unittest.main()
