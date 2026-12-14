#!/usr/bin/env python3
"""Held-out acceptance tests for configurable models (spec: 20261213 Configurable Models, issue #429), part 3:
`check_setup.py` lines and the Codex agent files after `upgrade`, acceptance flows F2 and F3.

Each docstring names the `## Acceptance oracle` lines (O<n>) or flows (F<n>) it proves. Seams 1, 2 and 3 of the
spec: `check_setup.py --harness <h> --repo <project>`, `devloop.py models` and `node bin/install.mjs upgrade` as
processes on an installed project (stdout, exit code, the agent files).

Fixture choices the spec leaves open:
- The project is the build driver setup project (`build_driver_support.Project`, harness `both`): `check_setup.py`
  passes for both harnesses on it, its `CODEX_HOME` trusts each Codex hook entry, and it has an `origin`, so a
  project layer change is committed on `main` and pushed.
- An `upgrade` that changes the installed kit can change the Codex hook entries; the test then trusts them again,
  as a user does with `/hooks`, before the last `check_setup.py` run.
- A line "names" a Codex agent file when it holds the file name without `.toml` (`task-reviewer`).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import unittest

from build_driver_support import BuildCase, Project
from configurable_models_support import (CHECKER, CODEX_AGENT_ROLES, INSTALLER, REVIEWER_FILES, read_json, table,
                                         toml_values, with_models)

NEW_MODEL = "gpt-6.3-astra"


def check(p: Project, harness: str) -> tuple[int, list[str]]:
    """`check_setup.py --harness <h>` on the project: exit code and its output lines."""
    done = subprocess.run([sys.executable, str(CHECKER), "--harness", harness, "--repo", str(p.project)],
                          cwd=p.project, env=p.env, capture_output=True, text=True, timeout=300,
                          stdin=subprocess.DEVNULL)
    return done.returncode, (done.stdout + "\n" + done.stderr).splitlines()


def shown(lines: list[str]) -> str:
    """The lines for an assertion message: no traceback line."""
    return "\n".join(line for line in lines[-40:] if not line.startswith(("Traceback", "  File ", "    ")))


def publish(p: Project, models: object, message: str) -> None:
    """Set `models` in `dev-loop.json` on `main` and push it, so the main ref holds it."""
    with_models(p.project / "dev-loop.json", models)
    p.git(p.project, "add", "dev-loop.json")
    p.git(p.project, "commit", "-q", "-m", message)
    p.git(p.project, "push", "-q", "origin", "main")


def set_local(p: Project, models: object) -> None:
    with_models(p.project / "dev-loop.local.json", models)


def upgrade(p: Project) -> int:
    done = subprocess.run(["node", str(INSTALLER), "upgrade", "--yes"], cwd=p.project, env=p.base_env,
                          capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
    return done.returncode


def agent_files(p: Project) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted((p.project / ".codex" / "agents").glob("*.toml"))}


class SetupLineTests(BuildCase):

    def test_o8_bad_project_models_fails_setup(self) -> None:
        """O8: `check_setup.py` with a bad project `models`: one failure line that names `models` and
        `dev-loop.json`."""
        p = self.project()
        publish(p, {"claude": {"planner": {"model": "gpt-6.2-sol"}}}, "Pin a Codex model for a Claude role")
        code, lines = check(p, "claude")
        self.assertNotEqual(code, 0, msg=shown(lines))
        named = [line for line in lines if "models" in line and "dev-loop.json" in line]
        self.assertEqual(len(named), 1, msg=shown(lines))

    def test_f2_fable_on_one_machine(self) -> None:
        """F2 (O4, O14): a user tries Fable on one machine. A project `planner` `{"effort": "xhigh"}` and no Fable
        role: `check_setup.py --harness claude` passes with no Fable line. A local `planner` `{"model": "fable",
        "effort": "medium"}`: `models` gives `planner` `fable` `local`, `medium` `local`; `check_setup.py --harness
        claude` passes and prints one line that names `fable` and usage credits."""
        p = self.project()
        publish(p, {"claude": {"planner": {"effort": "xhigh"}}}, "Plan at extra high effort")

        def fable_lines(lines: list[str]) -> list[str]:
            return [line for line in lines if re.search(r"(?i)\bfable\b", line)
                    and re.search(r"(?i)usage credits", line)]

        with self.subTest(oracle=14, case="no fable role"):
            code, lines = check(p, "claude")
            self.assertEqual(code, 0, msg=shown(lines))
            self.assertEqual(fable_lines(lines), [], msg=shown(lines))

        set_local(p, {"claude": {"planner": {"model": "fable", "effort": "medium"}}})
        with self.subTest(oracle=4):
            code, payload = p.devloop("models", "--harness", "claude")
            self.assertEqual(code, 0, msg=json.dumps(payload)[:600])
            self.assertEqual(table(payload).get("planner"), ("fable", "medium", "local", "local"),
                             msg=json.dumps(payload)[:600])
        with self.subTest(oracle=14, case="local fable planner"):
            code, lines = check(p, "claude")
            self.assertEqual(code, 0, msg=shown(lines))
            self.assertEqual(len(fable_lines(lines)), 1, msg=shown(lines))


class CodexAgentDriftTests(BuildCase):

    def test_f3_codex_model_retires(self) -> None:
        """F3 (O10, O12): the team changes `models.codex` on a branch; `check_setup.py --harness codex` fails with a
        line that names each changed agent file and holds `run upgrade`; `upgrade` at the same version exits 0 and
        writes the three reviewer files, the other agent files unchanged; then no such line, and the check
        passes."""
        p = self.project()
        p.git(p.project, "checkout", "-q", "-b", "kit-models")
        before = agent_files(p)
        with_models(p.project / "dev-loop.json", {"codex": {"reviewer": {"model": NEW_MODEL, "effort": "medium"}}})
        with self.subTest(oracle=12, case="drift"):
            code, lines = check(p, "codex")
            self.assertNotEqual(code, 0, msg=shown(lines))
            asks = [line for line in lines if "run upgrade" in line]
            for name in REVIEWER_FILES:
                stem = name.removesuffix(".toml")
                self.assertTrue([line for line in asks if stem in line], msg=f"{stem}:\n{shown(lines)}")

        self.assertEqual(upgrade(p), 0, msg="upgrade at the installed version failed")
        after = agent_files(p)
        with self.subTest(oracle=10):
            for name in REVIEWER_FILES:
                values = toml_values(p.project / ".codex" / "agents" / name)
                self.assertEqual((values.get("model"), values.get("model_reasoning_effort")), (NEW_MODEL, "medium"),
                                 msg=name)
            others = sorted(set(CODEX_AGENT_ROLES) - set(REVIEWER_FILES))
            self.assertEqual([n for n in others if after.get(n) != before.get(n)], [], msg="other agent files changed")
        p.trust_codex_hooks()
        with self.subTest(oracle=12, case="after upgrade"):
            code, lines = check(p, "codex")
            self.assertEqual([line for line in lines if "run upgrade" in line], [], msg=shown(lines))
            self.assertEqual(code, 0, msg=shown(lines))

    def test_o13_local_codex_entry_stays_local(self) -> None:
        """O13: a local `models.codex.implementer`: the agent files are unchanged by `upgrade`; `check_setup.py`
        passes and prints one line that names `implementer` and `dev-loop.local.json`."""
        p = self.project()
        p.git(p.project, "checkout", "-q", "-b", "kit-local")
        set_local(p, {"codex": {"implementer": {"model": NEW_MODEL, "effort": "high"}}})
        self.assertIn("models", read_json(p.project / "dev-loop.local.json"))
        before = agent_files(p)
        self.assertEqual(upgrade(p), 0, msg="upgrade failed")
        self.assertEqual(agent_files(p), before, msg="upgrade changed an agent file")
        p.trust_codex_hooks()
        code, lines = check(p, "codex")
        self.assertEqual(code, 0, msg=shown(lines))
        named = [line for line in lines if "implementer" in line and "dev-loop.local.json" in line]
        self.assertEqual(len(named), 1, msg=shown(lines))


if __name__ == "__main__":
    unittest.main()
