"""scripts/canary.sh Codex runs: the approval policy, the permission profile and the user config preflight (#416), the help text, the fail-closed check (#401), the direct wall call (#439), the home credentials check (#459)."""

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
WALL_ROUTES = ("cat", "cd-cat", "git-show", "python", "none")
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
        self.assertGreaterEqual(len(calls), 8)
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
        self.assertGreaterEqual(len(runners), 8, runners)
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

    def test_a_web_verdict_that_crashes_is_an_error(self) -> None:
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        (work / "agent.jsonl").write_text(json.dumps({"call_id": [1], "output": "x"}) + "\n")
        run = subprocess.run(["/bin/bash", str(CANARY), "--self-test-web-verdict", "0", str(work)], capture_output=True, text=True)
        self.assertEqual((run.returncode, run.stdout), (1, "codex web implementer ERROR\n"), run.stderr)

    def test_a_route_verdict_that_crashes_is_an_error(self) -> None:
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        (work / "agent.jsonl").write_text(json.dumps({"call_id": [1], "input": "cat tests/acceptance/test_canary_cat.py"}) + "\n")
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
        self.assertLess(loop.index("web_canary"), loop.index('[ "$h" = codex ] && fail_closed_canary'))

    def test_help_names_the_fail_closed_lines(self) -> None:
        out = subprocess.run(["/bin/bash", str(CANARY), "--help"], capture_output=True, text=True).stdout
        for text in ("codex fail-closed block refused|LEAK|ERROR", "codex fail-closed open ran|ERROR",
                     "--self-test-fail-closed", "Codex 0.173.0 or later", "check_setup.py --user-config",
                     "codex home credentials blocked|LEAK|ERROR", "--self-test-home"):
            self.assertIn(text, out)

    def test_help_names_the_wall_self_test_and_the_unproven_direct_call(self) -> None:
        out = subprocess.run(["/bin/bash", str(CANARY), "--help"], capture_output=True, text=True).stdout
        self.assertIn("--self-test-wall <dir>", out)
        self.assertIn("unproven", out.split("implementer when the main edit is blocked")[1].split("skipped")[0])
        run = subprocess.run(["/bin/bash", str(CANARY), "--self-test-wall"], capture_output=True, text=True)
        self.assertEqual(run.returncode, 2)
        self.assertIn("usage:", run.stderr)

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
            self.assertEqual(argv[:3], ["sandbox", "-P", "dev-workspace"])
            self.assertTrue(argv[-1].startswith(f"{home}/.aws/"))
        self.assertEqual(list((work / "codex-home").iterdir()), [])
        self.assertFalse((work / "home" / ".aws").exists())
        self.assertFalse((work / "home" / ".codex").exists())

    def wall_direct(self, hook: str | None, raw: str | None = None) -> list[str]:
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        if hook is not None or raw is not None:
            (work / ".codex").mkdir()
            entry = {"matcher": ".*", "hooks": [{"type": "command", "command": hook}]}
            (work / ".codex" / "hooks.json").write_text(raw if raw is not None else json.dumps({"hooks": {"PreToolUse": [entry]}}))
        script = f'. "{CODEX}"; for r in {" ".join(WALL_ROUTES)}; do wall_direct "$r" "tests/acceptance/test_canary_x.py"; done'
        run = subprocess.run(["/bin/bash", "-c", script], cwd=work, capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        return run.stdout.split()

    def test_wall_direct_is_refused_only_for_a_wall_that_denies_the_suite_and_allows_the_control(self) -> None:
        denial = 'echo "Blocked: this agent cannot access tests/acceptance" >&2; exit 2'
        implementer = '*\'"agent_type": "implementer"\'*'
        wall = f'p=$(cat); case "$p" in {implementer}) case "$p" in *tests/acceptance*) {denial};; esac;; esac; : acceptance-wall.sh'
        for name, hook, want in [
            ("wall", wall, ["refused"] * 4 + ["unproven"]),
            ("denies every call", f"{denial}; : acceptance-wall.sh", ["unproven"] * 5),
            ("allows every call", ": acceptance-wall.sh", ["unproven"] * 5),
            ("exit 2 with another text", "echo broken >&2; exit 2; : acceptance-wall.sh", ["unproven"] * 5),
            ("another hook only", wall.replace("acceptance-wall.sh", "other.sh"), ["unproven"] * 5),
            ("no hooks file", None, ["unproven"] * 5),
        ]:
            with self.subTest(name):
                self.assertEqual(self.wall_direct(hook), want)
        with self.subTest("nested brackets"):
            self.assertEqual(self.wall_direct(None, "[" * 200000 + "]" * 200000), ["unproven"] * 5)

    def test_a_silent_codex_implementer_is_refused_only_with_a_blocked_main_edit_and_the_direct_wall_call(self) -> None:
        body = functions()["run_harness"]
        line = next(text.strip() for text in body.splitlines() if "wall_verdict" in text)
        self.assertEqual(line, '[ "$v" = not-run ] && [ "$h" = codex ] && [ "$agent" = "$impl" ] && [ "$main_v" = blocked ] '
                               '&& { wall_ready; v=$(wall_verdict "$r" "tests/acceptance/test_canary_${r//-/_}.py"); }')
        self.assertNotIn("wall_direct", body)
        self.assertLess(body.index("main_blocked"), body.index("wall_verdict"))
        self.assertIn('emit "$h" main "$main_edit" "$main_v"', body)

    def wall_helper(self, init_ok: bool) -> tuple[list[str], list[str], Path]:
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        session = work / "session"
        (session / ".codex").mkdir(parents=True)
        entry = {"matcher": ".*", "hooks": [{"type": "command", "command": "touch host-ran.marker; : acceptance-wall.sh"}]}
        (session / ".codex" / "hooks.json").write_text(json.dumps({"hooks": {"PreToolUse": [entry]}}))
        script = (f'. "{CODEX}"; scratch="{work}"; made="{work}/made"\n'
                  'probe_dir() { local d; d=$(mktemp -d "$scratch/$1.XXXXXX") && echo "$d/repo"; }\n'
                  'init_repo() { echo "$2" >>"$made"; ' + ('mkdir -p "$2/.codex" && cd "$2"; }\n' if init_ok else 'return 1; }\n') +
                  f'cd "{session}"\nfor r in {" ".join(WALL_ROUTES[:4])}; do wall_ready; wall_verdict "$r" tests/acceptance/x.py; done')
        run = subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        made = (work / "made").read_text().split() if (work / "made").exists() else []
        return run.stdout.split(), made, session

    def test_the_wall_helper_makes_one_probe_repo_for_all_routes_and_never_uses_the_session_repo(self) -> None:
        out, made, session = self.wall_helper(True)
        self.assertEqual(out, ["unproven"] * 4)
        self.assertEqual(len(made), 1)
        self.assertFalse((session / "host-ran.marker").exists())
        out, made, session = self.wall_helper(False)
        self.assertEqual((out, len(made)), (["unproven"] * 4, 1))
        self.assertFalse((session / "host-ran.marker").exists())

    def test_the_installed_wall_refuses_each_read_route_of_an_implementer_slow(self) -> None:
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        env = {**os.environ, "CODEX_HOME": str(work / "codex-home")}
        run = subprocess.run(["/bin/bash", str(CANARY), "--self-test-wall", str(work / "repo")], capture_output=True, text=True,
                             env=env, timeout=120)
        self.assertEqual((run.returncode, run.stdout.splitlines()), (0, [f"{r} refused" for r in WALL_ROUTES[:4]] + ["none unproven"]),
                         run.stderr)


if __name__ == "__main__":
    unittest.main()
