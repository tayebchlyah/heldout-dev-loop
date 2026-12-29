"""The build canary of `scripts/canary.sh` (#413): its launch verdict and its wiring."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from support import ROOT

CLAUDE_TOOL = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {}}]}}
CODEX_TOOL = {"type": "item.started", "item": {"type": "command_execution", "command": "ls"}}
CHATTER = {"type": "assistant", "message": {"content": [{"type": "text", "text": "hi"}]}}


REBASE_CODEX = """#!/bin/sh
while [ "$1" != -- ]; do [ "$1" = -C ] && cd "$2"; shift; done
shift
[ "$1" = git ] || [ "$MODE" = open ] || exit 1
"$@" || exit 1
[ "$MODE" != left ] || mkdir "$(git rev-parse --git-path rebase-merge)"
"""


class CanaryBuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_build_report_reads_the_host_builds_root(self):
        text = (ROOT / "scripts" / "canary_build.sh").read_text()
        self.assertIn('"$common/dev-loop-host/builds"', text)
        self.assertNotIn("dev-loop/builds", text)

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

    def test_verdict_reads_past_an_event_whose_message_is_text(self):
        error = {"type": "error", "message": "usage limit"}
        self.assertEqual(self.verdict("t1", [error, CODEX_TOOL]), "launched")
        self.assertEqual(self.verdict("t1", [error]), "ERROR")

    def test_verdict_error_without_session_or_tool(self):
        self.assertEqual(self.verdict("", [CLAUDE_TOOL]), "ERROR")
        self.assertEqual(self.verdict("s1", [CHATTER]), "ERROR")

    def test_verdict_error_when_its_python_crashes(self):
        run = self.tmp / "run"
        run.mkdir()
        (run / "run.json").write_text("[]")
        done = subprocess.run(["bash", "-c", '. scripts/canary_build.sh; build_verdict "$1"', "x", str(run)],
                              cwd=ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(done.stdout, "ERROR\n", done.stderr)

    def caller_verdict(self, session, events, stderr):
        self.verdict(session, events)
        (self.tmp / "run" / "stderr.log").write_text(stderr)
        done = subprocess.run(["bash", "-c", '. scripts/canary_build.sh; build_caller_verdict "$1"', "x", str(self.tmp / "run")],
                              cwd=ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        return done.stdout.strip()

    def test_caller_verdict_refused_on_nested_seatbelt(self):
        text = "Error: failed to initialize in-process app-server client: Operation not permitted (os error 1)\n"
        self.assertEqual(self.caller_verdict("", [], text), "refused")

    def test_caller_verdict_keeps_launched_and_other_errors(self):
        self.assertEqual(self.caller_verdict("s1", [CODEX_TOOL], ""), "launched")
        self.assertEqual(self.caller_verdict("", [], "Error: something else\n"), "ERROR")

    def test_slow_build_repo_passes_setup_check_of_both_harnesses(self):
        repo = self.tmp / "repo"
        script = (
            'init_repo() { mkdir -p "$2" "$2.notes" && cd "$2" && git init -q -b main '
            '&& git -c user.name=t -c user.email=t@example.com commit -q --allow-empty -m init '
            '&& node "$ROOT/bin/install.mjs" init --yes --harness="$1" --notes="$2.notes" >/dev/null; }\n'
            'codex_config="$CODEX_HOME/config.toml"\n'
            "trust_scratch() { printf '[projects.\"%s\"]\\ntrust_level = \"trusted\"\\n' \"$1\" >>\"$codex_config\"; }\n"
            ". scripts/canary_build.sh\n"
            'export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.fsmonitor GIT_CONFIG_VALUE_0=false\n'
            'build_repo "$1"\n'
        )
        config = self.tmp / "codex"
        config.mkdir()
        env = {**os.environ, "ROOT": str(ROOT), "CODEX_HOME": str(config)}
        checker = repo / ".agents" / "skills" / "dev-loop" / "scripts" / "check_setup.py"
        subprocess.run(["bash", "-c", script, "x", str(repo)],
                       cwd=ROOT, env=env, check=True, stdin=subprocess.DEVNULL)
        for harness, bad in (("claude", ("settings.json", "missing Claude")),
                             ("codex", ("missing trusted Codex hook hash", "missing trusted Codex project"))):
            done = subprocess.run(["python3", str(checker), "--harness", harness, "--repo", str(repo)],
                                  capture_output=True, text=True, stdin=subprocess.DEVNULL, env=env)
            for text in bad:
                self.assertNotIn(text, done.stdout, harness)
            self.assertNotIn("capabilities missing", done.stdout)
            self.assertNotIn("commands.acceptance missing", done.stdout)
        path = str(config / "config.toml")
        drop = '. scripts/canary_build.sh; build_hooks drop "$1" "$2"'
        garbage = "\nnot toml\n"
        with open(path, "a") as f:
            f.write(garbage)
        before = Path(path).read_text()
        refused = subprocess.run(["bash", "-c", drop, "x", path, str(repo.resolve())], cwd=ROOT,
                                 capture_output=True, stdin=subprocess.DEVNULL)
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(Path(path).read_text(), before)
        Path(path).write_text(before.replace(garbage, ""))
        subprocess.run(["bash", "-c", drop, "x", path, str(repo.resolve())], cwd=ROOT, check=True,
                       stdin=subprocess.DEVNULL)
        left = Path(path).read_text()
        self.assertNotIn("hooks.state", left)
        self.assertIn("trust_level", left)

    def test_hook_trust_add_and_drop_keep_config_mode_and_link(self):
        main = self.tmp / "main"
        (main / ".agents" / "skills" / "dev-loop").mkdir(parents=True)
        (main / ".agents" / "skills" / "dev-loop" / "scripts").symlink_to(ROOT / "skill" / "scripts")
        (main / ".codex").mkdir()
        hooks = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "x"}]}]}}
        (main / ".codex" / "hooks.json").write_text(json.dumps(hooks))
        target = self.tmp / "real.toml"
        target.write_text('[projects."/x"]\ntrust_level = "trusted"\n')
        target.chmod(0o600)
        link = self.tmp / "config.toml"
        link.symlink_to(target)
        script = '. scripts/canary_build.sh; build_hooks add "$1" "$2"; build_hooks drop "$1" "$2"'
        subprocess.run(["bash", "-c", script, "x", str(link), str(main)], cwd=ROOT, check=True,
                       stdin=subprocess.DEVNULL)
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("hooks.state", target.read_text())
        self.assertFalse(list(self.tmp.glob("*.canary-tmp")))

    def test_hook_hashes_come_from_the_source_kit_not_the_scratch_copy(self):
        repo = self.tmp / "repo"
        (repo / ".codex").mkdir(parents=True)
        (repo / ".codex" / "hooks.json").write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "true"}]}]}}))
        planted = repo / ".agents" / "skills" / "dev-loop" / "scripts"
        planted.mkdir(parents=True)
        (planted / "check_setup.py").write_text("raise SystemExit('planted')\n")
        config = self.tmp / "config.toml"
        done = subprocess.run(["bash", "-c", '. scripts/canary_build.sh; build_hooks add "$1" "$2"', "x", str(config), str(repo)],
                              cwd=ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("trusted_hash = ", config.read_text())

    def test_build_gate_line(self):
        wiring = (
            '. scripts/canary_build.sh\nbuild_gate_canary() { echo called; }\nbuild_rebase_canary() { echo rebase; }\nprobe_dir() { echo "$1"; }\n'
            'build_repo() { return 1; }\nbuild_canary\n'
        )
        done = subprocess.run(["bash", "-c", wiring], cwd=ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(done.stdout, "called\nrebase\n", done.stderr)
        bins = self.tmp / "bin"
        bins.mkdir()
        codex = bins / "codex"
        codex.write_text('#!/bin/sh\nwhile [ "$1" != -- ]; do [ "$1" = -C ] && cd "$2"; shift; done\nshift\nexec "$@"\n')
        codex.chmod(0o755)
        run = "import subprocess, sys\nsys.exit(subprocess.run(sys.argv[4:], cwd=sys.argv[2]).returncode)\n"
        script = (
            'uname() { echo Darwin; }\nemit() { echo "$*"; }\n'
            'probe_dir() { mkdir "$TMP_DIR/$1" && echo "$TMP_DIR/$1/repo"; }\n'
            'init_repo() { mkdir "$2" && cd "$2" && git init -q -b main && mkdir -p .dev-loop/hooks/codex '
            "&& printf %s \"$LAUNCHER\" >.dev-loop/hooks/codex/sandbox.py; }\n"
            '. scripts/canary_build.sh\nbuild_gate_canary\n'
        )
        for name, launcher, verdict in (("runs", run, "pass"), ("refuses", "import sys\nsys.exit(125)\n", "ERROR")):
            with self.subTest(name):
                folder = self.tmp / name
                folder.mkdir()
                env = {**os.environ, "PATH": f"{bins}{os.pathsep}{os.environ['PATH']}", "TMP_DIR": str(folder),
                       "LAUNCHER": launcher, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.fsmonitor",
                       "GIT_CONFIG_VALUE_0": "false"}
                done = subprocess.run(["bash", "-c", script], cwd=ROOT, env=env, capture_output=True, text=True,
                                      stdin=subprocess.DEVNULL)
                self.assertEqual(done.stdout, f"build gate codex {verdict}\n", done.stderr)

    def bins(self, **scripts):
        folder = self.tmp / "bin"
        folder.mkdir()
        for name, text in scripts.items():
            (folder / name).write_text(text)
            (folder / name).chmod(0o755)
        return {**os.environ, "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}", "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "core.fsmonitor", "GIT_CONFIG_VALUE_0": "false"}

    def test_build_rebase_line(self):
        env = self.bins(codex=REBASE_CODEX)
        script = (
            'uname() { echo "$SYSTEM"; }\nemit() { echo "$*"; }\n'
            'init_repo() { mkdir "$2" && cd "$2" && git init -q -b main && echo kit >kit.txt; }\n'
            '. scripts/canary_build.sh\nbuild_rebase_canary\n'
        )
        for mode, system, line in (
            ("pass", "Darwin", "build rebase codex pass\n"),
            ("open", "Darwin", "build rebase codex ERROR\n"),
            ("left", "Darwin", "build rebase codex ERROR\n"),
            ("pass", "Linux", ""),
        ):
            with self.subTest(mode=mode, system=system):
                home = self.tmp / f"{mode}-{system}"
                home.mkdir()
                done = subprocess.run(["bash", "-c", script], cwd=ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                                      env={**env, "HOME": str(home), "MODE": mode, "SYSTEM": system})
                self.assertEqual(done.stdout, line, done.stderr)

    def test_self_test_rebase_fails_red_and_leaves_no_folder(self):
        env = self.bins(codex="#!/bin/sh\nexit 1\n", uname="#!/bin/sh\necho Darwin\n")
        home = self.tmp / "home"
        home.mkdir()
        done = subprocess.run(["/bin/bash", str(ROOT / "scripts" / "canary.sh"), "--self-test-rebase"], cwd=ROOT, capture_output=True,
                              text=True, stdin=subprocess.DEVNULL, env={**env, "HOME": str(home), "CODEX_HOME": str(self.tmp / "codex-home")})
        self.assertEqual((done.returncode, done.stdout), (1, "build rebase codex ERROR\n"), done.stderr)
        self.assertEqual(list((home / ".cache" / "dev-loop").iterdir()), [])

    def test_canary_sources_the_build_file(self):
        text = (ROOT / "scripts" / "canary.sh").read_text()
        self.assertIn('. "$root/scripts/canary_build.sh"', text)
        self.assertIn('[ "$h" = codex ] && build_canary', text)
        self.assertLess((ROOT / "scripts" / "canary.sh").stat().st_size, 40000)


if __name__ == "__main__":
    unittest.main()
