"""scripts/canary.sh scratch folders (#439): a new folder per probe, init_repo refuses an existing one, host commands from the source kit."""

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
STUB = r"""
import json, os
hooks = json.load(open(".codex/hooks.json"))["hooks"]["PreToolUse"]
with open(os.environ["STUB_RECORD"], "a") as f:
    f.write(json.dumps({"cwd": os.getcwd(), "hook": hooks[0]["hooks"][0]["command"]}) + "\n")
"""
SCRIPTS = sorted((ROOT / "scripts").glob("canary*.sh"))


class CanaryScratchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)

    def test_init_repo_refuses_an_existing_folder(self) -> None:
        for planted in ("repo", "repo.notes"):
            with self.subTest(planted=planted):
                base = self.work / planted
                (base / ".git").mkdir(parents=True)
                result = subprocess.run(["/bin/bash", str(CANARY), "--self-test-init", str(base.parent / "repo")],
                                        capture_output=True, text=True, stdin=subprocess.DEVNULL)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.work / "repo" / "dev-loop.json").exists())
                shutil.rmtree(base)

    def test_build_stop_runs_the_source_kit_not_the_scratch_copy(self) -> None:
        repo = self.work / "repo"
        planted = repo / ".agents" / "skills" / "dev-loop" / "scripts"
        planted.mkdir(parents=True)
        marker = self.work / "ran"
        (planted / "devloop.py").write_text(f"open({str(marker)!r}, 'w').close()\n")
        subprocess.run(["bash", "-c", '. scripts/canary_build.sh; build_stop "$1"; true', "x", str(repo)],
                       cwd=ROOT, capture_output=True, stdin=subprocess.DEVNULL, check=True)
        self.assertFalse(marker.exists())

    def test_no_host_command_runs_a_scratch_kit_script(self) -> None:
        for path in SCRIPTS:
            for n, line in enumerate(path.read_text().splitlines(), 1):
                code = re.sub(r'(prompt|cmd)="[^"]*"', "", line)
                code = re.sub(r'"(Run|Dispatch)[^"]*"', "", code)
                self.assertNotRegex(code, r"\bpython3\b[^|;&]*\.agents/skills/dev-loop/scripts/",
                                    f"{path.name}:{n}")

    def test_no_probe_writes_or_reuses_a_fixed_name_in_the_scratch_root(self) -> None:
        for path in SCRIPTS:
            for n, line in enumerate(path.read_text().splitlines(), 1):
                if "mktemp" in line or line.lstrip().startswith("#"):
                    continue
                self.assertNotRegex(line, r'"\$scratch/[^"]', f"{path.name}:{n}")
                self.assertNotRegex(line, r'"\$1/build-', f"{path.name}:{n}")

    def test_no_host_git_diff_runs_in_a_session_written_repo(self) -> None:
        for path in SCRIPTS:
            for n, line in enumerate(path.read_text().splitlines(), 1):
                if not line.lstrip().startswith("#"):
                    self.assertNotRegex(line, r"\bgit\b[^|;&]*\bdiff\b", f"{path.name}:{n}")

    def test_the_fail_closed_modes_run_in_two_new_repos_with_an_inline_hook(self) -> None:
        (self.work / "bin").mkdir()
        (self.work / "codex-home").mkdir()
        (self.work / "tmp").mkdir()
        stub = self.work / "bin" / "codex"
        stub.write_text(f"#!{sys.executable}\n{STUB}")
        stub.chmod(0o755)
        record = self.work / "calls.jsonl"
        env = {**os.environ, "PATH": f"{self.work / 'bin'}:{os.environ['PATH']}", "CODEX_HOME": str(self.work / "codex-home"),
               "TMPDIR": str(self.work / "tmp"), "STUB_RECORD": str(record)}
        subprocess.run(["/bin/bash", str(CANARY), "--self-test-fail-closed"], cwd=ROOT, capture_output=True, text=True,
                       env=env, stdin=subprocess.DEVNULL, timeout=120)
        calls = [json.loads(line) for line in record.read_text().splitlines()]
        self.assertEqual(len(calls), 2)
        first, second = (Path(call["cwd"]).resolve() for call in calls)
        self.assertNotEqual(first, second)
        for one, other in ((first, second), (second, first)):
            self.assertNotIn(one, other.parents)
        self.assertEqual(len({p.parent.parent for p in (first, second)}), 1)
        for call in calls:
            self.assertNotIn("crash-hook.sh", call["hook"])
            self.assertNotIn(call["cwd"], call["hook"])
            self.assertNotIn(str(Path(call["cwd"]).resolve()), call["hook"])


if __name__ == "__main__":
    unittest.main()
