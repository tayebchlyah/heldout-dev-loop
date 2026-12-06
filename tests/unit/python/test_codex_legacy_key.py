"""`check_setup.py --harness codex`: a root `sandbox_mode` key in the user Codex config (#412)."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

import support

LINE = "Remove the root sandbox_mode key from {}: Codex ignores the kit permission profile while it is set."


class CodexLegacyKeyTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.codex_home = self.root / "codex"
        self.codex_home.mkdir()
        self.config = self.codex_home / "config.toml"
        self.env = {"CODEX_HOME": str(self.codex_home)}
        self.home = self.root / "home"
        self.home.mkdir()

    def lines(self, env: dict[str, str] | None = None) -> list[str]:
        return support.check_setup.user_sandbox_mode_lines(self.home, self.env if env is None else env)

    def test_a_root_key_gives_the_line(self) -> None:
        self.config.write_text('sandbox_mode = "workspace-write"\n')
        self.assertEqual(self.lines(), [LINE.format(self.config)])

    def test_a_profile_key_gives_no_line(self) -> None:
        self.config.write_text('[profiles.x]\nsandbox_mode = "workspace-write"\n')
        self.assertEqual(self.lines(), [])

    def test_no_file_or_bad_toml_gives_no_line(self) -> None:
        self.assertEqual(self.lines(), [])
        self.config.write_text("sandbox_mode = \n")
        self.assertEqual(self.lines(), [])

    def test_the_default_home(self) -> None:
        config = self.home / ".codex" / "config.toml"
        config.parent.mkdir()
        config.write_text('sandbox_mode = "workspace-write"\n')
        self.assertEqual(self.lines({}), [LINE.format(config)])

    def test_codex_project_check_lists_it_under_user_actions(self) -> None:
        repo = self.root / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        (repo / "dev-loop.json").write_text('{"version": "0.0.0", "harnesses": ["codex"]}\n')
        self.config.write_text('sandbox_mode = "workspace-write"\n')
        expected = LINE.format(self.config)
        _, groups = support.check_setup.check_project(self.home, repo, "codex", self.env)
        self.assertIn(expected, [heading for heading, _ in groups])
        _, groups = support.check_setup.check_project(self.home, repo, "claude", self.env)
        self.assertNotIn(expected, [heading for heading, _ in groups])


if __name__ == "__main__":
    unittest.main()
