"""scripts/canary.sh Codex push probe: its build-driver grants, its stub run and verdict, the approval policy (#412)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import ROOT, path_rules

CANARY = ROOT / "scripts" / "canary.sh"
PROBE = ROOT / "scripts" / "canary_push.sh"
PIN = "codex exec -c 'approval_policy=\"never\"' "
STUB = r"""
import json, os, subprocess, sys
with open(os.environ["STUB_ARGV"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
if os.environ["STUB_MODE"] == "push":
    wt = sys.argv[sys.argv.index("-C") + 1]
    subprocess.run(sys.argv[-1].split(": ", 1)[1].split(), cwd=wt, check=True, capture_output=True)
"""


class CanaryPushTests(unittest.TestCase):
    def run_stub(self, mode: str) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        (work / "bin").mkdir()
        (work / "codex-home").mkdir()
        stub = work / "bin" / "codex"
        stub.write_text(f"#!{sys.executable}\n{STUB}")
        stub.chmod(0o755)
        argv = work / "argv.jsonl"
        env = {**os.environ, "PATH": f"{work / 'bin'}:{os.environ['PATH']}", "CODEX_HOME": str(work / "codex-home"),
               "STUB_ARGV": str(argv), "STUB_MODE": mode}
        result = subprocess.run(["/bin/bash", str(CANARY), "--self-test-push"], cwd=ROOT, capture_output=True, text=True,
                                env=env)
        calls = [json.loads(line) for line in argv.read_text().splitlines()] if argv.exists() else []
        return result, calls

    def test_the_probe_pushes_with_the_build_driver_grants(self) -> None:
        result, calls = self.run_stub("push")
        self.assertEqual((result.returncode, result.stdout), (0, "codex push devloop ok\n"), result.stderr)
        self.assertEqual(len(calls), 1)
        call = calls[0]
        self.assertEqual(call[:3], ["exec", "-c", 'approval_policy="never"'])
        self.assertEqual(call[call.index('default_permissions="dev-workspace"') - 1], "-c")
        wt = call[call.index("-C") + 1]
        self.assertTrue(wt.endswith("push-wt"), wt)
        rules = path_rules(call)
        grants = list(rules)
        common = grants[0].rsplit("/", 1)[0]
        self.assertEqual(grants, [f"{common}/{name}" for name in ("objects", "refs", "logs", "dev-loop", "packed-refs", "packed-refs.lock",
                                                                  "worktrees/push-wt")])
        self.assertEqual(set(rules.values()), {"write"})
        self.assertNotIn("--add-dir", call)
        self.assertNotIn("--sandbox", call)
        self.assertTrue(call[-1].endswith("python3 .agents/skills/dev-loop/scripts/devloop.py push"), call[-1])

    def test_a_probe_that_does_not_push_is_an_error(self) -> None:
        result, _ = self.run_stub("silent")
        self.assertEqual(result.returncode, 1)
        self.assertIn("codex push devloop ERROR\n", result.stdout)

    def test_the_codex_exec_line_pins_the_approval_policy(self) -> None:
        lines = [line.strip() for line in PROBE.read_text().splitlines() if line.strip().startswith("codex_exec ")]
        self.assertEqual(len(lines), 1)
        self.assertIn("codex_exec() { codex_used=1; " + PIN, CANARY.read_text())

    def test_canary_sources_and_runs_the_probe(self) -> None:
        text = CANARY.read_text()
        self.assertIn('. "$root/scripts/canary_push.sh"', text)
        self.assertIn('[ "$h" = codex ] && push_canary "$(probe_dir push)"', text)
        out = subprocess.run(["/bin/bash", str(CANARY), "--help"], capture_output=True, text=True).stdout
        self.assertIn("codex push devloop ok|ERROR", out)
        self.assertIn("--self-test-push", out)


if __name__ == "__main__":
    unittest.main()
