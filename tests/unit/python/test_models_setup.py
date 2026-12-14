"""models_setup.setup: the check_setup.py lines of the `models` key: bad values, Codex agent drift, notices."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from source_fixtures import set_main, source_repo
from support import CHECKER, checker_env, write

import models
import models_setup

BAD = {"claude": {"planner": {"model": "gpt-6.2-sol"}}}


def project(value: object) -> str:
    return json.dumps({"version": "0.0.0", "models": value})


class ModelsSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = source_repo(self.root)

    def local(self, value: object) -> None:
        write(self.repo / "dev-loop.local.json", json.dumps({"models": value}))

    def agents(self, override: dict[str, dict] | None = None) -> None:
        for name, role in models.AGENT_ROLES.items():
            entry = {**models.kit("codex")[role], **(override or {}).get(role, {})}
            lines = [f'name = "{name[:-5]}"']
            lines += [f'{key} = "{entry[field]}"' for key, field in (("model", "model"), ("model_reasoning_effort", "effort"))
                      if entry[field] is not None]
            write(self.repo / ".codex" / "agents" / name, "\n".join(lines + ['developer_instructions = """\nx\n"""']) + "\n")

    def test_bad_project_value_one_failure_line(self) -> None:
        set_main(self.repo, project(BAD))
        write(self.repo / "dev-loop.json", project(BAD))
        run = subprocess.run([sys.executable, str(CHECKER), "--harness", "claude", "--home", str(self.root / "home"),
                              "--repo", str(self.repo)], capture_output=True, text=True, env=checker_env(self.root / "bin"))
        self.assertEqual(run.returncode, 1)
        named = [line for line in run.stdout.splitlines() if "models" in line and "dev-loop.json" in line]
        self.assertEqual(len(named), 1, run.stdout)

    def test_bad_values_by_layer(self) -> None:
        set_main(self.repo, project(BAD))
        failures, notices = models_setup.setup(self.repo, "codex")
        self.assertEqual(len(failures), 1)
        self.assertIn("dev-loop.json", failures[0])
        self.assertIn("refs/heads/main", failures[0])
        set_main(self.repo, project({}))
        self.local(BAD)
        failures, notices = models_setup.setup(self.repo, "claude")
        self.assertEqual(len(failures), 1)
        self.assertIn("models", failures[0])
        self.assertIn("dev-loop.local.json", failures[0])

    def test_codex_drift_names_file_and_upgrade(self) -> None:
        self.agents()
        self.assertEqual(models_setup.setup(self.repo, "codex"), ([], []))
        write(self.repo / "dev-loop.json", project({"codex": {"reviewer": {"model": "gpt-6.3-astra"}}}))
        failures, _ = models_setup.setup(self.repo, "codex")
        named = sorted(name for name in models.AGENT_ROLES if any(name in line for line in failures))
        self.assertEqual(named, ["final-reviewer.toml", "security-reviewer.toml", "task-reviewer.toml"])
        self.assertTrue(all("run upgrade" in line for line in failures))
        self.assertEqual(models_setup.setup(self.repo, "claude")[0], [])
        self.agents({"reviewer": {"model": "gpt-6.3-astra"}})
        (self.repo / ".codex" / "agents" / "planner.toml").unlink()
        self.assertEqual(models_setup.setup(self.repo, "codex"), ([], []))

    def test_local_codex_agent_role_notice(self) -> None:
        self.local({"codex": {"implementer": {"effort": "high"}}})
        failures, notices = models_setup.setup(self.repo, "claude")
        self.assertEqual(failures, [])
        self.assertEqual(len([line for line in notices if "implementer" in line and "dev-loop.local.json" in line]), 1)
        self.local({"codex": {"build": {"effort": "high"}}})
        self.assertEqual(models_setup.setup(self.repo, "claude"), ([], []))

    def test_fable_notice(self) -> None:
        self.assertEqual(models_setup.setup(self.repo, "claude"), ([], []))
        self.local({"claude": {"planner": {"model": "fable"}}})
        failures, notices = models_setup.setup(self.repo, "codex")
        self.assertEqual(failures, [])
        self.assertEqual(len([line for line in notices if "fable" in line and "usage credits" in line]), 1)

    def test_bad_config_skips_other_lines(self) -> None:
        self.agents()
        write(self.repo / "dev-loop.json", project(BAD))
        self.local({"claude": {"planner": {"model": "fable"}}})
        failures, notices = models_setup.setup(self.repo, "codex")
        self.assertEqual((len(failures), notices), (1, []))


if __name__ == "__main__":
    unittest.main()
