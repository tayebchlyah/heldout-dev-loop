"""`scripts/retime.sh`: `commands.gate_retime` of this repo runs one skill or node test id alone."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from gate import case_id, junit_cases
from support import ROOT as REPO_ROOT


def retime(test_id: str, folder: str) -> int:
    env = {**os.environ, "DEVLOOP_TEST_IDS": test_id, "DEVLOOP_REPORT_DIR": folder}
    return subprocess.run(["bash", "scripts/retime.sh"], cwd=REPO_ROOT, env=env, capture_output=True).returncode


class RetimeScriptTests(unittest.TestCase):
    def assert_alone(self, rows: list[str]) -> None:
        for test_id in rows:
            with self.subTest(test_id), tempfile.TemporaryDirectory() as folder:
                code = retime(test_id, folder)
                ids = {case_id(c, REPO_ROOT) for p in Path(folder).glob("*.xml") for c in junit_cases(p) or []}
                self.assertEqual((code, ids), (0, {test_id}))

    def test_skill_id_alone(self) -> None:
        self.assert_alone(["test_skill_text.InstructionContractTests::test_tests_md_holds_ten_rules"])

    def test_node_ids_alone(self) -> None:
        self.assert_alone(["tests/unit/node/args.test.mjs::test::every flag parses",
                           "tests/unit/node/fragments.test.mjs::test::the Claude agents wall LSP, MCP and Monitor (#97)"])

    def test_unknown_id_exits_2(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(retime("nope", folder), 2)
