"""scripts/canary.sh scratch folders (#439): a new folder per probe, init_repo refuses an existing one, host commands from the source kit."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from support import ROOT

CANARY = ROOT / "scripts" / "canary.sh"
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

    def test_probe_dir_gives_a_new_folder_each_call(self) -> None:
        script = f'scratch="$1"; eval "$(grep "^probe_dir() {{" "{CANARY}")"; probe_dir x; probe_dir x'
        result = subprocess.run(["bash", "-c", script, "x", str(self.work)], capture_output=True, text=True, check=True)
        first, second = result.stdout.split()
        self.assertNotEqual(first, second)
        for path in (first, second):
            self.assertEqual(Path(path).name, "repo")
            self.assertFalse(Path(path).exists())
            self.assertEqual(Path(path).parent.parent, self.work)
            self.assertRegex(Path(path).parent.name, r"^x\.")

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

    def test_the_fail_closed_modes_run_in_two_new_repos(self) -> None:
        body = CANARY.parent.joinpath("canary_codex.sh").read_text().split("fail_closed_canary() {", 1)[1].split("\n}\n", 1)[0]
        loop = body.split("for mode in block open; do", 1)[1]
        self.assertIn('probe_dir "fail-closed-$mode"', loop)
        self.assertIn("init_repo codex", loop)


if __name__ == "__main__":
    unittest.main()
