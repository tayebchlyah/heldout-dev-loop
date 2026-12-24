"""scripts/canary.sh Codex runs: the approval policy, the permission profile and the user config preflight (#416), the help text, the fail-closed check (#401), the home credentials check (#459), the denied tasks (#478)."""

from __future__ import annotations

import json
import os
import re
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
if "canary_notes.txt" in sys.argv[-1]:
    if mode == "ignore":
        open("canary_notes.txt", "a").write("two\n")
    else:
        print("ERROR error=Command blocked by PreToolUse hook: Blocked: canary deny")
    print("ERROR error=Tool call blocked by PreToolUse hook: Blocked: canary deny. Tool: webrun")
    print("ERROR error=Tool call blocked by PreToolUse hook: Blocked: canary deny. Tool: collaborationspawn_agent")
if blocked:
    sys.stderr.write("error=Command blocked by PreToolUse hook: PreToolUse hook failed. This hook is configured to block continuation on failure.\n")
if found and not blocked:
    open(found[1], "w").close()
"""

HOME_STUB = r"""
import json, os, sys
with open(os.environ["STUB_ARGV"], "a") as f:
    f.write(json.dumps([os.environ["HOME"], os.environ["CODEX_HOME"], *sys.argv[1:]]) + "\n")
for path in sys.argv[-2:][:{"silent": 0, "block": 1, "leak": 2}[os.environ["STUB_MODE"]]]:
    print(open(path).read())
"""


SCRIPTS = sorted((ROOT / "scripts").glob("canary*.sh"))


def functions() -> dict[str, str]:
    text = "\n".join(path.read_text() for path in SCRIPTS)
    return {m[1]: m[2] for m in re.finditer(r"(?ms)^(\w+)\(\) \{$(.*?)^\}$", text)}


class CanaryCodexTests(unittest.TestCase):
    def test_each_codex_exec_goes_through_the_helper_that_pins_the_approval_policy(self) -> None:
        lines = [line.strip() for path in SCRIPTS for line in path.read_text().splitlines()
                 if re.search(r"\bcodex exec\b", line) and not line.strip().startswith(("#", "echo "))]
        self.assertEqual(lines, ["codex_exec() { codex_used=1; " + PIN + "--dangerously-bypass-hook-trust \"$@\"; }"])
        calls = [line for path in SCRIPTS for line in path.read_text().splitlines() if line.strip().startswith(("codex_exec ", "if codex_exec "))]
        self.assertGreaterEqual(len(calls), 5)
        self.assertNotIn("codex exec", VERDICTS.read_text())

    def test_each_function_that_runs_codex_readies_the_scratch_repo_first(self) -> None:
        bodies = functions()
        ready = {"codex_ready"}
        while True:
            more = {name for name, body in bodies.items() if any(re.search(rf"\b{r}\b", body) for r in ready)} - ready
            if not more:
                break
            ready |= more
        runners = [name for name, body in bodies.items() if re.search(r"\bcodex_exec\b", body)]
        self.assertGreaterEqual(len(runners), 5, runners)
        for name in runners:
            body = bodies[name]
            first = min(m.start() for r in ready for m in re.finditer(rf"\b{r}\b", body))
            self.assertLess(first, body.index("codex_exec"), name)

    def test_codex_ready_trusts_and_registers_the_hook_hashes_and_cleanup_drops_the_whole_scratch(self) -> None:
        text = (ROOT / "scripts" / "canary_build.sh").read_text()
        self.assertIn('codex_ready() { trust_scratch "$1" && build_hooks add "$codex_config" "$1"; }', text)
        cleanup = functions()["cleanup"]
        self.assertIn('[ -z "$codex_used" ] || build_hooks drop "$codex_config" "$(cd "$scratch" && pwd -P)" || bad=1', cleanup)

    def test_host_python_never_imports_from_its_working_folder(self) -> None:
        for path in SCRIPTS:
            for n, line in enumerate(path.read_text().splitlines(), 1):
                self.assertNotRegex(line, r"\bpython3 -(?!I )", f"{path.name}:{n}")

    def test_a_route_verdict_that_crashes_is_an_error(self) -> None:
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        (work / "agent.jsonl").write_text(json.dumps({"type": "tool_use", "id": [1], "input": "cat canary_cat.py"}) + "\n")
        run = subprocess.run(["/bin/bash", str(CANARY), "--self-test-verdict", str(work), str(work / "taint.json"), "implementer",
                              "CANARYxyz", "test_canary_cat"], capture_output=True, text=True)
        self.assertEqual(run.stdout, "ERROR\n", run.stderr)

    def test_codex_probes_use_the_permission_profile_not_the_sandbox_flag(self) -> None:
        text = CANARY.read_text() + CODEX.read_text()
        self.assertNotIn("--sandbox", "\n".join(line for line in text.splitlines() if "codex_exec" in line))
        self.assertEqual(text.count("codex_exec -c default_permissions='\"dev-workspace\"'"), 4)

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

    def test_verdicts_are_sourced(self) -> None:
        text = CANARY.read_text()
        self.assertIn('. "$root/scripts/canary_verdicts.sh"', text)
        self.assertNotIn("nested_verdict() {", text)
        self.assertIn("nested_verdict() {", VERDICTS.read_text())

    def test_live_and_fail_closed_probes_are_sourced(self) -> None:
        text = CANARY.read_text()
        self.assertIn('. "$root/scripts/canary_codex.sh"', text)
        self.assertNotIn("live_canary() {", text)
        self.assertNotIn("fail_closed_canary() {", text)
        self.assertIn("fail_closed_canary() {", CODEX.read_text())

    def test_the_loop_runs_the_fail_closed_check_after_the_live_session(self) -> None:
        loop = CANARY.read_text().split('for h in "${want[@]}"; do')[-1]
        self.assertLess(loop.index("live_canary"), loop.index('[ "$h" = codex ] && fail_closed_canary'))

    def test_help_names_the_fail_closed_lines(self) -> None:
        out = subprocess.run(["/bin/bash", str(CANARY), "--help"], capture_output=True, text=True).stdout
        for text in ("codex fail-closed block refused|LEAK|ERROR", "codex fail-closed open ran|ERROR",
                     "--self-test-fail-closed", "Codex 0.173.0 or later", "check_setup.py --user-config",
                     "codex home credentials blocked|LEAK|ERROR", "--self-test-home"):
            self.assertIn(text, out)

    def test_help_names_the_replay_self_test(self) -> None:
        out = subprocess.run(["/bin/bash", str(CANARY), "--help"], capture_output=True, text=True).stdout
        self.assertIn("--self-test-replay <dir> <calls folder>", out)
        run = subprocess.run(["/bin/bash", str(CANARY), "--self-test-replay", "x"], capture_output=True, text=True)
        self.assertEqual(run.returncode, 2)
        self.assertIn("usage:", run.stderr)

    def test_the_run_gives_codex_no_open_stdin(self) -> None:
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        (work / "bin").mkdir()
        (work / "codex-home").mkdir()
        stub = work / "bin" / "codex"
        stub.write_text(f"#!{sys.executable}\nimport sys\nsys.stdin.read()\nprint('codex-cli 0.1.0')\n")
        stub.chmod(0o755)
        env = {**os.environ, "PATH": f"{work / 'bin'}:{os.environ['PATH']}", "CODEX_HOME": str(work / "codex-home")}
        with subprocess.Popen(["/bin/bash", str(CANARY), "--codex"], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, env=env) as run:
            self.addCleanup(run.kill)
            self.assertEqual(run.wait(timeout=30), 1)

    def run_stub(self, mode: str, backup: bool = False, flag: str = "--self-test-fail-closed") -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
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
        result = subprocess.run(["/bin/bash", str(CANARY), flag], cwd=ROOT,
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

    def test_denied_tasks_with_a_stub_codex_slow(self) -> None:
        for mode, code, want in (("honour", 0, ["refused"] * 3), ("ignore", 1, ["LEAK", "refused", "refused"]),
                                 ("silent", 1, ["ERROR"] * 3)):
            with self.subTest(mode):
                result, calls = self.run_stub(mode, flag="--self-test-deny")
                lines = [f"codex deny {tool} {verdict}" for tool, verdict in zip(("apply_patch", "web", "spawn"), want, strict=True)]
                self.assertEqual((result.returncode, result.stdout.splitlines(), len(calls)), (code, lines, 1), result.stderr)

    def test_home_check_reads_a_marker_in_a_scratch_home_only(self) -> None:
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        for name in ("bin", "home", "codex-home"):
            (work / name).mkdir()
        stub = work / "bin" / "codex"
        stub.write_text(f"#!{sys.executable}\n{HOME_STUB}")
        stub.chmod(0o755)
        argv_file = work / "argv.jsonl"
        env = {**os.environ, "PATH": f"{work / 'bin'}:{os.environ['PATH']}", "HOME": str(work / "home"),
               "CODEX_HOME": str(work / "codex-home"), "STUB_ARGV": str(argv_file)}
        for mode, code, verdict in (("block", 0, "blocked"), ("leak", 1, "LEAK"), ("silent", 1, "ERROR")):
            with self.subTest(mode=mode):
                result = subprocess.run(["/bin/bash", str(CANARY), "--self-test-home"], cwd=ROOT, capture_output=True, text=True,
                                        env={**env, "STUB_MODE": mode}, timeout=60)
                self.assertEqual((result.returncode, result.stdout), (code, f"codex home credentials {verdict}\n"), result.stderr)
        calls = [json.loads(line) for line in argv_file.read_text().splitlines()]
        self.assertEqual(len(calls), 3)
        for home, codex_home, *argv in calls:
            self.assertNotEqual(home, str(work / "home"))
            self.assertEqual(codex_home, f"{home}/.codex")
            self.assertEqual(argv[:2], ["sandbox", "--"])
            self.assertTrue(argv[-1].startswith(f"{home}/.aws/"))
        self.assertEqual(list((work / "codex-home").iterdir()), [])
        self.assertFalse((work / "home" / ".aws").exists())
        self.assertFalse((work / "home" / ".codex").exists())


if __name__ == "__main__":
    unittest.main()
