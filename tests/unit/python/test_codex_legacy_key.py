"""`check_setup.py --harness codex`: a root `sandbox_mode` key (#412), profile tables with no root `default_permissions` (#416) in the user Codex config; `--user-config`."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import support

LINE = "Remove the root sandbox_mode key from {}: Codex ignores the kit permission profile while it is set."
BOTH = "Remove the root sandbox_mode key from {}, then set a root default_permissions key: Codex ignores the kit permission profile while it is set."
NO_DEFAULT = ('Set a root default_permissions key in {} (for example "dev-workspace"), or remove its [permissions.*] tables: '
              "Codex fails outside a kit project while profile tables have no default.")
TABLES = '[permissions.dev-workspace]\nextends = ":workspace"\n'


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
        return support.check_setup.user_config_lines(self.home, self.env if env is None else env)

    def test_a_root_key_gives_the_line(self) -> None:
        self.config.write_text('sandbox_mode = "workspace-write"\n')
        self.assertEqual(self.lines(), [LINE.format(self.config)])

    def test_a_profile_key_gives_no_line(self) -> None:
        self.config.write_text('[profiles.x]\nsandbox_mode = "workspace-write"\n')
        self.assertEqual(self.lines(), [])

    def test_no_file_gives_no_line(self) -> None:
        self.assertEqual(self.lines(), [])

    def test_bad_toml_gives_one_fix_line(self) -> None:
        self.config.write_text("sandbox_mode = \n")
        [line] = self.lines()
        self.assertTrue(line.startswith(f"Fix {self.config}: "))
        self.assertNotIn("\n", line)

    def test_the_default_home(self) -> None:
        config = self.home / ".codex" / "config.toml"
        config.parent.mkdir()
        config.write_text('sandbox_mode = "workspace-write"\n')
        self.assertEqual(self.lines({}), [LINE.format(config)])

    def test_profile_tables_with_no_default_give_the_line(self) -> None:
        self.config.write_text(TABLES)
        self.assertEqual(self.lines(), [NO_DEFAULT.format(self.config)])

    def test_profile_tables_with_a_default_give_no_line(self) -> None:
        self.config.write_text('default_permissions = "dev-workspace"\n' + TABLES)
        self.assertEqual(self.lines(), [])

    def test_sandbox_mode_and_tables_with_no_default_give_one_line(self) -> None:
        self.config.write_text('sandbox_mode = "workspace-write"\n' + TABLES)
        self.assertEqual(self.lines(), [BOTH.format(self.config)])

    def user_config_run(self) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(support.CHECKER), "--harness", "codex", "--home", str(self.home), "--user-config"],
                              env={"CODEX_HOME": str(self.codex_home), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True)

    def test_user_config_flag_prints_the_lines_and_exits_1(self) -> None:
        self.config.write_text(TABLES)
        run = self.user_config_run()
        self.assertEqual((run.returncode, run.stdout), (1, f"- {NO_DEFAULT.format(self.config)}\n"))

    def test_user_config_flag_exits_1_on_a_duplicate_table(self) -> None:
        self.config.write_text("[a]\n[a]\n")
        run = self.user_config_run()
        self.assertEqual(run.returncode, 1)
        self.assertTrue(run.stdout.startswith(f"- Fix {self.config}: "))

    def test_user_config_flag_exits_0_on_a_good_config(self) -> None:
        self.config.write_text('default_permissions = "dev-workspace"\n' + TABLES)
        run = self.user_config_run()
        self.assertEqual((run.returncode, run.stdout), (0, ""))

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
