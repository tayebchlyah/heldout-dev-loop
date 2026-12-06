from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_devloop import DEVLOOP, Sandbox, run_cli  # noqa: E402

USAGE_ERRORS = [
    ["build"],
    ["build", "start"],
    ["build", "start", "G1", "--jobs", "0"],
    ["build", "start", "G1", "--stall", "0"],
    ["build", "nudge", "r1"],
    ["build", "stop"],
    ["build", "stop", "r1", "--all"],
    ["build", "status", "--run", "r1", "--all"],
    ["build", "start", "G1", "--harness", "bash"],
]


class BuildCliTests(Sandbox):
    def test_usage_errors_exit_2(self) -> None:
        for args in USAGE_ERRORS:
            with self.subTest(args=args):
                code, payload = run_cli(*args, cwd=self.root)
                self.assertEqual(code, 2)
                self.assertIn("error", payload)

    def test_help_lists_build(self) -> None:
        result = subprocess.run([sys.executable, str(DEVLOOP), "--help"], capture_output=True, text=True)
        self.assertIn("devloop.py build start", result.stdout)


if __name__ == "__main__":
    unittest.main()
