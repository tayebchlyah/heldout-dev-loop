from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_devloop import DEVLOOP, Sandbox, run_cli  # noqa: E402

USAGE_ERRORS = [
    (["build"], "required"),
    (["build", "start"], "targets"),
    (["build", "start", "G1", "--jobs", "0"], "--jobs"),
    (["build", "start", "G1", "--stall", "0"], "--stall"),
    (["build", "nudge", "r1"], "message"),
    (["build", "stop"], "required"),
    (["build", "stop", "r1", "--all"], "not allowed with"),
    (["build", "status", "--run", "r1", "--all"], "not allowed with"),
    (["build", "start", "G1", "--harness", "bash"], "invalid choice: 'bash'"),
    (["build", "log", "../x"], "not a run id"),
    (["build", "status", "--run", "a/b"], "not a run id"),
    (["build", "watch", "--run", "."], "not a run id"),
]


class BuildCliTests(Sandbox):
    def test_usage_errors_exit_2(self) -> None:
        for args, fragment in USAGE_ERRORS:
            with self.subTest(args=args):
                code, payload = run_cli(*args, cwd=self.root)
                self.assertEqual(code, 2)
                self.assertIn(fragment, payload["error"])

    def test_help_lists_build(self) -> None:
        result = subprocess.run([sys.executable, str(DEVLOOP), "--help"], capture_output=True, text=True)
        self.assertIn("devloop.py build start", result.stdout)

    def test_build_start_dispatches_to_its_module(self) -> None:
        sys.path.insert(0, str(DEVLOOP.parent))
        import devloop
        from build_run.cli import add_parser

        parser = devloop.Parser()
        add_parser(parser.add_subparsers(dest="command", required=True))
        args = parser.parse_args(["build", "start", "G1"])
        self.assertEqual(args.run, ("build_run.start", "cmd_start"))
        self.assertEqual(args.targets, ["G1"])


if __name__ == "__main__":
    unittest.main()
