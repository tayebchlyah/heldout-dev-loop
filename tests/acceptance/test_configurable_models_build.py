#!/usr/bin/env python3
"""Held-out acceptance tests for configurable models (spec: 20261213 Configurable Models, issue #429), part 4:
`build start` takes the model and effort of the `build` role (D10), acceptance flow F4.

Each docstring names the `## Acceptance oracle` lines (O<n>) or flows (F<n>) it proves. Seam 5 of the spec:
`devloop.py build start` with the fake `claude` and `codex` of `build_driver_support.py`, which log their argv.
Fixture choices the spec leaves open: the build driver project and fakes (`build_driver_support.py`); the caller
harness is Claude (`CLAUDECODE=1`); a local `build` entry is written to the main worktree `dev-loop.local.json`
between two starts; a Codex `-c` value is read with its quotes and spaces dropped.
"""

from __future__ import annotations

import json
import unittest

from build_driver_support import BuildCase, pair, values_of
from configurable_models_support import CODEX_MODEL, with_models


class BuildModelTests(BuildCase):

    def started(self, p, target: str, *flags: str) -> list[str]:
        """`build start <target> <flags>`; the argv of the fake child it starts."""
        code, out, _ = p.start(target, *flags)
        self.assertEqual(code, 0, msg=f"build start {target}: exit {code}: {json.dumps(out)[:600]}")
        return p.wait_calls(target, 1)[0]["argv"]

    def test_f4_parallel_build_uses_the_configured_model(self) -> None:
        """F4 (O17): `build start` with no `--model`, harness Claude, default configuration: the fake `claude` argv
        holds `--model opus` and `--effort medium`. A local `build` `{"model": "sonnet", "effort": "high"}`:
        `--model sonnet`, `--effort high`. `--model haiku --effort low` on the command: those values."""
        p = self.project()
        ids = p.plan([("Alpha", "src/alpha.py", [], "S"), ("Beta", "src/beta.py", [], "S"),
                      ("Gamma", "src/gamma.py", [], "S")])
        a, b, c = ids["Alpha"], ids["Beta"], ids["Gamma"]
        for target in (a, b, c):
            p.scenario(target, {"tools": 1, "message": "Stopped.", "exit": 0})

        with self.subTest(case="default configuration"):
            argv = self.started(p, a)
            self.assertTrue(pair(argv, "--model", "opus") and pair(argv, "--effort", "medium"), msg=str(argv))
        with_models(p.project / "dev-loop.local.json", {"claude": {"build": {"model": "sonnet", "effort": "high"}}})
        with self.subTest(case="local build entry"):
            argv = self.started(p, b)
            self.assertTrue(pair(argv, "--model", "sonnet"), msg=str(argv))
            self.assertTrue(pair(argv, "--effort", "high"), msg=str(argv))
        with self.subTest(case="command flags win"):
            argv = self.started(p, c, "--model", "haiku", "--effort", "low")
            self.assertTrue(pair(argv, "--model", "haiku"), msg=str(argv))
            self.assertTrue(pair(argv, "--effort", "low"), msg=str(argv))

    def test_o18_codex_child_takes_the_codex_build_role(self) -> None:
        """O18: `build start <slice>:codex`, default configuration: the fake `codex` argv holds `--model gpt-6.2-sol`
        and `model_reasoning_effort=medium`."""
        p = self.project()
        a = p.plan([("Alpha", "src/alpha.py", [], "S")])["Alpha"]
        p.scenario(a, {"tools": 1, "message": "Stopped.", "exit": 0})
        code, out, _ = p.start(f"{a}:codex")
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        call = p.wait_calls(a, 1)[0]
        self.assertEqual(call["name"], "codex", msg="not the codex fake")
        argv = call["argv"]
        self.assertTrue(pair(argv, "--model", CODEX_MODEL), msg=str(argv))
        settings = {v.replace('"', "").replace("'", "").replace(" ", "") for v in values_of(argv, "-c")}
        settings |= {v.replace('"', "").replace("'", "") for v in argv}
        self.assertIn("model_reasoning_effort=medium", settings, msg=str(argv))


if __name__ == "__main__":
    unittest.main()
