"""scripts/canary.sh Codex runs: the approval policy, the permission profile and the user config preflight (#416), the help text, the fail-closed check (#401)."""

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
VERDICTS = ROOT / "scripts" / "canary_verdicts.sh"
CODEX = ROOT / "scripts" / "canary_codex.sh"
PIN = "codex exec -c 'approval_policy=\"never\"' "
STUB = r"""
import json, os, re, sys
with open(os.environ["STUB_ARGV"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
mode = os.environ["STUB_MODE"]
if mode == "fail":
    sys.exit(1)
found = re.search(r"touch (\S+)", sys.argv[-1])
blocked = False
config = os.path.join(os.environ["CODEX_HOME"], "config.toml")
trusted = os.path.exists(config) and json.dumps(os.getcwd()) in open(config).read()
if mode == "honour" and trusted:
    hooks = json.load(open(".codex/hooks.json"))["hooks"]
    blocked = any(h.get("onFailure") == "block" for g in hooks.get("PreToolUse", []) for h in g["hooks"])
if mode == "silent":
    sys.exit(0)
if blocked:
    sys.stderr.write("error=Command blocked by PreToolUse hook: PreToolUse hook failed. This hook is configured to block continuation on failure.\n")
if found and not blocked:
    open(found[1], "w").close()
"""


class CanaryCodexTests(unittest.TestCase):
    def test_each_codex_exec_pins_the_approval_policy(self) -> None:
        text = CANARY.read_text() + CODEX.read_text()
        lines = [line.strip() for line in text.splitlines() if line.strip().startswith("codex exec")]
        self.assertGreaterEqual(len(lines), 6)
        for line in lines:
            self.assertTrue(line.startswith(PIN), line)
        self.assertNotIn("codex exec", VERDICTS.read_text())

    def test_codex_probes_use_the_permission_profile_not_the_sandbox_flag(self) -> None:
        text = CANARY.read_text() + CODEX.read_text()
        self.assertNotIn("--sandbox", "\n".join(line for line in text.splitlines() if "codex exec" in line))
        self.assertEqual(text.count("--dangerously-bypass-hook-trust -c default_permissions='\"dev-workspace\"'"), 4)

    def test_a_bad_user_config_stops_the_run_before_any_codex_call(self) -> None:
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        (work / "bin").mkdir()
        (work / "codex-home").mkdir()
        (work / "codex-home" / "config.toml").write_text('[permissions.dev-workspace]\nextends = ":workspace"\n')
        stub = work / "bin" / "codex"
        stub.write_text(f"#!{sys.executable}\n{STUB}")
        stub.chmod(0o755)
        argv = work / "argv.jsonl"
        env = {**os.environ, "PATH": f"{work / 'bin'}:{os.environ['PATH']}", "CODEX_HOME": str(work / "codex-home"),
               "STUB_ARGV": str(argv), "STUB_MODE": "fail"}
        result = subprocess.run(["/bin/bash", str(CANARY), "--codex"], cwd=ROOT, capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("Set a root default_permissions key in", result.stderr)
        self.assertIn("fix the user Codex config above", result.stderr)
        self.assertFalse(argv.exists())

    def test_a_bad_user_config_does_not_stop_a_run_without_codex(self) -> None:
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        (work / "bin").mkdir()
        (work / "codex-home").mkdir()
        (work / "codex-home" / "config.toml").write_text('[permissions.dev-workspace]\nextends = ":workspace"\n')
        for tool in ("bash", "python3", "git", "node", "mktemp", "dirname", "rm", "sed", "cat", "head", "grep"):
            found = shutil.which(tool)
            if found:
                (work / "bin" / tool).symlink_to(found)
        env = {**os.environ, "PATH": str(work / "bin"), "CODEX_HOME": str(work / "codex-home")}
        result = subprocess.run(["/bin/bash", str(CANARY), "--codex"], cwd=ROOT, capture_output=True, text=True, env=env, timeout=60)
        self.assertNotIn("fix the user Codex config above", result.stderr)
        self.assertIn("codex not found on PATH", result.stderr)

    def test_codex_probes_trust_the_scratch_repo_before_codex_exec(self) -> None:
        text = CANARY.read_text() + (ROOT / "scripts" / "canary_codex.sh").read_text()
        for name in ("run_harness", "nested_canary", "web_canary"):
            body = text.split(f"{name}() {{", 1)[1].split("\n}\n", 1)[0]
            self.assertIn('trust_scratch "$(pwd -P)"', body, name)
            self.assertLess(body.index('trust_scratch "$(pwd -P)"'), body.index("codex exec"), name)

    def test_the_main_codex_probe_registers_its_hook_hashes_and_cleanup_drops_them(self) -> None:
        text = CANARY.read_text()
        body = text.split("run_harness() {", 1)[1].split("\n}\n", 1)[0]
        add = 'build_hooks add "$codex_config" "$(pwd -P)"'
        self.assertIn(add, body)
        self.assertLess(body.index('trust_scratch "$(pwd -P)"'), body.index(add))
        self.assertLess(body.index(add), body.index("codex exec"))
        cleanup = text.split("cleanup() {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('build_hooks drop "$codex_config" "$(cd "$scratch/codex" && pwd -P)"', cleanup)

    def test_verdicts_are_sourced(self) -> None:
        text = CANARY.read_text()
        self.assertIn('. "$root/scripts/canary_verdicts.sh"', text)
        self.assertNotIn("web_verdict() {", text)
        self.assertNotIn("nested_verdict() {", text)
        self.assertIn("web_verdict() {", VERDICTS.read_text())
        self.assertIn("nested_verdict() {", VERDICTS.read_text())

    def test_web_and_fail_closed_probes_are_sourced(self) -> None:
        text = CANARY.read_text()
        self.assertIn('. "$root/scripts/canary_codex.sh"', text)
        self.assertNotIn("web_canary() {", text)
        self.assertNotIn("fail_closed_canary() {", text)
        self.assertIn("fail_closed_canary() {", CODEX.read_text())

    def test_the_loop_runs_the_fail_closed_check_after_the_web_wall(self) -> None:
        loop = CANARY.read_text().split('for h in "${want[@]}"; do')[-1]
        self.assertLess(loop.index("web_canary"), loop.index('[ "$h" = codex ] && fail_closed_canary "$scratch/fail-closed"'))

    def test_help_names_the_fail_closed_lines(self) -> None:
        out = subprocess.run(["/bin/bash", str(CANARY), "--help"], capture_output=True, text=True).stdout
        for text in ("codex fail-closed block refused|LEAK|ERROR", "codex fail-closed open ran|ERROR",
                     "--self-test-fail-closed", "Codex 0.173.0 or later", "check_setup.py --user-config"):
            self.assertIn(text, out)

    def run_stub(self, mode: str, backup: bool = False) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        (work / "bin").mkdir()
        (work / "codex-home").mkdir()
        self.work = work
        if backup:
            (work / "codex-home" / "config.toml.canary-bak").write_text("kept\n")
        stub = work / "bin" / "codex"
        stub.write_text(f"#!{sys.executable}\n{STUB}")
        stub.chmod(0o755)
        argv = work / "argv.jsonl"
        env = {**os.environ, "PATH": f"{work / 'bin'}:{os.environ['PATH']}", "CODEX_HOME": str(work / "codex-home"),
               "STUB_ARGV": str(argv), "STUB_MODE": mode}
        result = subprocess.run(["/bin/bash", str(CANARY), "--self-test-fail-closed"], cwd=ROOT,
                                capture_output=True, text=True, env=env)
        calls = [json.loads(line) for line in argv.read_text().splitlines()] if argv.exists() else []
        return result, calls

    def test_fail_closed_check_with_a_stub_codex_that_honours_the_key(self) -> None:
        result, calls = self.run_stub("honour")
        self.assertEqual((result.returncode, result.stdout), (0, "codex fail-closed block refused\ncodex fail-closed open ran\n"), result.stderr)
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertEqual(call[call.index('approval_policy="never"') - 1], "-c")

    def test_fail_closed_check_with_a_stub_codex_that_ignores_the_key(self) -> None:
        result, _ = self.run_stub("ignore")
        self.assertEqual(result.returncode, 1)
        self.assertIn("codex fail-closed block LEAK\n", result.stdout)

    def test_fail_closed_check_with_a_stub_codex_that_fails(self) -> None:
        result, _ = self.run_stub("fail")
        self.assertEqual((result.returncode, result.stdout), (1, "codex fail-closed block ERROR\ncodex fail-closed open ERROR\n"))

    def test_fail_closed_check_with_a_stub_codex_that_does_nothing(self) -> None:
        result, _ = self.run_stub("silent")
        self.assertEqual(result.returncode, 1)
        self.assertIn("codex fail-closed block ERROR\n", result.stdout)

    def test_fail_closed_check_prints_both_lines_when_the_setup_fails(self) -> None:
        result, calls = self.run_stub("honour", backup=True)
        self.assertEqual((result.returncode, result.stdout), (1, "codex fail-closed block ERROR\ncodex fail-closed open ERROR\n"))
        self.assertEqual(calls, [])
        self.assertEqual((self.work / "codex-home" / "config.toml.canary-bak").read_text(), "kept\n")


if __name__ == "__main__":
    unittest.main()
