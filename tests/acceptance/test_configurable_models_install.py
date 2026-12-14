#!/usr/bin/env python3
"""Held-out acceptance tests for configurable models (spec: 20261213 Configurable Models, issue #429), part 2:
`bin/install.mjs init` and `upgrade` write the Codex agent files from the kit and project layers (D6, D14).

Each docstring names the `## Acceptance oracle` lines (O<n>) it proves. Seam 3 of the spec: `node bin/install.mjs
init|upgrade` as a process in a scratch repo, the files it writes, its exit code. Fixtures and the choices the spec
leaves open: `configurable_models_support.py`; an `upgrade` runs on a branch after the install commit, as the kit
upgrade PR of D6 does.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from configurable_models_support import (CODEX_AGENT_ROLES, CODEX_MODEL, INSTALLER, REVIEWER_FILES, Scratch, run,
                                         table, toml_values, with_models, write_json)

NEW_MODEL = "gpt-6.3-astra"


class CodexAgentFileTests(Scratch):

    def project(self) -> Path:
        project = self.root / "kettle-works"
        project.mkdir()
        self.git(project, "init", "-q", "-b", "main")
        self.git(project, "config", "core.hooksPath", "/dev/null")
        return project

    def install(self, project: Path, *args: str) -> tuple[int, str]:
        """`node bin/install.mjs <args>` in `project`: exit code and stdout plus stderr (for a text search only)."""
        code, out, err = run(["node", str(INSTALLER), *args], project, self.env, timeout=300)
        return code, out + err

    def agents(self, project: Path) -> Path:
        return project / ".codex" / "agents"

    def snapshot(self, project: Path) -> dict[str, bytes]:
        return {path.name: path.read_bytes() for path in sorted(self.agents(project).glob("*.toml"))}

    def test_o9_o10_o11_codex_agent_files(self) -> None:
        """O9: `init` with harness `codex` and no `models` key writes the D12 Codex values into the planner,
        implementer and three reviewer files. O10: `models.codex.reviewer` `{"model": "gpt-6.3-astra", "effort":
        "medium"}`, then `upgrade` at the installed version: exit 0, the three reviewer files hold those values,
        the other agent files do not change. O11: a project `models.codex.planner` `{"model": null}`, then `upgrade`:
        `planner.toml` has no `model` line and keeps `model_reasoning_effort = "high"`; `models --harness codex
        --role planner` gives `model` null with source `project`."""
        project = self.project()
        code, _ = self.install(project, "init", "--yes", "--harness=codex", f"--notes={self.notes}")
        self.assertEqual(code, 0, msg="init failed")
        agents = self.agents(project)
        with self.subTest(oracle=9):
            for name, effort in (("planner.toml", "high"), ("implementer.toml", "medium"),
                                 *((reviewer, "high") for reviewer in REVIEWER_FILES)):
                values = toml_values(agents / name)
                self.assertEqual((values.get("model"), values.get("model_reasoning_effort")), (CODEX_MODEL, effort),
                                 msg=name)

        self.commit(project, "Install dev-loop")
        self.git(project, "checkout", "-q", "-b", "kit-models")
        before = self.snapshot(project)
        reviewer = {"model": NEW_MODEL, "effort": "medium"}
        with_models(project / "dev-loop.json", {"codex": {"reviewer": reviewer}})
        with self.subTest(oracle=10):
            code, _ = self.install(project, "upgrade", "--yes")
            self.assertEqual(code, 0, msg="upgrade at the installed version failed")
            after = self.snapshot(project)
            for name in REVIEWER_FILES:
                values = toml_values(agents / name)
                self.assertEqual((values.get("model"), values.get("model_reasoning_effort")), (NEW_MODEL, "medium"),
                                 msg=name)
            others = sorted(set(before) - set(REVIEWER_FILES))
            self.assertTrue(set(CODEX_AGENT_ROLES) - set(REVIEWER_FILES) <= set(others), msg=f"files: {others}")
            self.assertEqual([n for n in others if after.get(n) != before[n]], [], msg="other agent files changed")

        with_models(project / "dev-loop.json", {"codex": {"reviewer": reviewer, "planner": {"model": None}}})
        code, _ = self.install(project, "upgrade", "--yes")
        self.assertEqual(code, 0, msg="upgrade with a null planner model failed")
        with self.subTest(oracle=11, part="planner.toml"):
            text = (agents / "planner.toml").read_text()
            self.assertIsNone(re.search(r"(?m)^\s*model\s*=", text), msg="planner.toml still has a model line")
            self.assertEqual(toml_values(agents / "planner.toml").get("model_reasoning_effort"), "high")
        self.commit(project, "Kit upgrade: Codex models")
        self.git(project, "checkout", "-q", "main")
        self.git(project, "merge", "-q", "--ff-only", "kit-models")
        with self.subTest(oracle=11, part="models"):
            payload = self.models_ok(project, "--harness", "codex", "--role", "planner")
            row = table(payload).get("planner")
            self.assertIsNotNone(row, msg=json.dumps(payload)[:600])
            self.assertEqual((row[0], row[2]), (None, "project"), msg=json.dumps(payload)[:600])

    def test_o24_init_refuses_a_bad_models_value(self) -> None:
        """O24: `init` with a project `models.codex.reviewer.effort` `huge`: exit 1, the message names `models`, no
        `.codex/agents/` file is written."""
        project = self.project()
        write_json(project / "dev-loop.json", {"models": {"codex": {"reviewer": {"effort": "huge"}}}})
        code, output = self.install(project, "init", "--yes", "--harness=codex", f"--notes={self.notes}")
        self.assertEqual(code, 1, msg="init did not exit 1")
        self.assertTrue("models" in output, msg="the refusal does not name models")
        written = [p.name for p in self.agents(project).glob("*")] if self.agents(project).is_dir() else []
        self.assertEqual(written, [], msg="init wrote Codex agent files")


if __name__ == "__main__":
    unittest.main()
