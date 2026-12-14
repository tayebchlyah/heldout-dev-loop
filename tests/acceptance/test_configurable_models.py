#!/usr/bin/env python3
"""Held-out acceptance tests for configurable models (spec: 20261213 Configurable Models, issue #429), part 1:
the `devloop.py models` CLI and the `status` session lines, acceptance flows F1 and F5.

Each docstring names the `## Acceptance oracle` lines (O<n>) or flows (F<n>) it proves. F2: the setup file
`test_configurable_models_setup.py`; F3: there too; F4: `test_configurable_models_build.py`. Fixtures and the choices
the spec leaves open: `configurable_models_support.py`.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

from configurable_models_support import (CLAUDE_DEFAULTS, CLAUDE_ROLES, CODEX_MODEL, DEVLOOP, Scratch, as_object,
                                         kit_table, put, run, table, with_models)


class ModelsTableTests(Scratch):

    def test_o1_defaults_come_from_the_kit(self) -> None:
        """O1: no `models` key anywhere: `models --harness claude` gives the D12 Claude values, each `source` field
        `kit`, or null for a missing field."""
        repo = self.repo()
        payload = self.models_ok(repo, "--harness", "claude")
        self.assertEqual(payload.get("harness"), "claude", msg=json.dumps(payload)[:600])
        self.assertEqual(sorted(table(payload)), sorted(CLAUDE_ROLES), msg=json.dumps(payload)[:600])
        self.assertEqual(table(payload), kit_table(CLAUDE_DEFAULTS))

    def test_f1_team_pins_its_models(self) -> None:
        """F1 (O2, O3): a team sets `models` in `dev-loop.json` on `main`, runs `models`, and sees the merged table
        with sources; a branch commit that changes `models` does not change the output on that branch."""
        repo = self.repo()
        with_models(repo / "dev-loop.json", {"claude": {"implementer": {"model": "opus"}}})
        self.commit(repo, "Pin the implementer model")
        with self.subTest(oracle=2):
            rows = table(self.models_ok(repo, "--harness", "claude"))
            self.assertEqual(rows.get("implementer"), ("opus", "medium", "project", "kit"))
            expected = kit_table(CLAUDE_DEFAULTS)
            self.assertEqual({r: v for r, v in rows.items() if r != "implementer"},
                             {r: v for r, v in expected.items() if r != "implementer"})

        self.git(repo, "checkout", "-q", "-b", "feat/kettle-timer")
        with_models(repo / "dev-loop.json", {"claude": {"implementer": {"model": "haiku", "effort": "low"}}})
        self.commit(repo, "Try a smaller implementer")
        with self.subTest(oracle=3):
            rows = table(self.models_ok(repo, "--harness", "claude"))
            self.assertEqual(rows.get("implementer"), ("opus", "medium", "project", "kit"))

    def test_o5_bad_configuration_names_its_layer_file(self) -> None:
        """O5: each bad value, in the project layer and in the local layer: exit 1, `error` `bad-config`, `file`
        names the layer file."""
        cases = [
            ("claude model claude-opus-5-5", "claude", {"claude": {"planner": {"model": "claude-opus-5-5"}}}),
            ("claude model inherit", "claude", {"claude": {"planner": {"model": "inherit"}}}),
            ("claude model gpt-6.2-sol", "claude", {"claude": {"planner": {"model": CODEX_MODEL}}}),
            ("codex model --oss", "codex", {"codex": {"planner": {"model": "--oss"}}}),
            ("codex model a b", "codex", {"codex": {"planner": {"model": "a b"}}}),
            ("claude effort ultra", "claude", {"claude": {"planner": {"effort": "ultra"}}}),
            ("codex effort minimal", "codex", {"codex": {"planner": {"effort": "minimal"}}}),
            ("codex role security_verifier", "codex", {"codex": {"security_verifier": {"effort": "high"}}}),
            ("extra key temp", "claude", {"claude": {"planner": {"model": "opus", "temp": "x"}}}),
            ("non-object role value", "claude", {"claude": {"planner": "opus"}}),
        ]
        repo = self.repo()
        project, local = repo / "dev-loop.json", repo / "dev-loop.local.json"
        clean_project, clean_local = project.read_text(), local.read_text()
        for layer, path in (("project", project), ("local", local)):
            for name, harness, models in cases:
                with self.subTest(layer=layer, case=name):
                    put(project, clean_project)
                    put(local, clean_local)
                    with_models(path, models)
                    if layer == "project":
                        self.commit(repo, f"Bad models: {name}")
                    code, payload, out = self.models(repo, "--harness", harness)
                    self.assertEqual(code, 1, msg=f"exit {code}: {out}")
                    self.assertIsNotNone(payload, msg=f"stdout is not one JSON object: {out}")
                    self.assertEqual(payload.get("error"), "bad-config", msg=out)
                    self.assertEqual(Path(str(payload.get("file"))).name, path.name, msg=out)
                    self.assertTrue(isinstance(payload.get("detail"), str) and payload["detail"], msg=out)
            put(project, clean_project)
            self.commit(repo, "Clean models")

    def test_o6_o7_one_role(self) -> None:
        """O7: `models --harness codex --role build`: `roles` holds only `build`, `gpt-6.2-sol`, `medium`.
        O6: `models --harness claude --role nope`: exit 2."""
        repo = self.repo()
        with self.subTest(oracle=7):
            payload = self.models_ok(repo, "--harness", "codex", "--role", "build")
            self.assertEqual(payload.get("harness"), "codex", msg=json.dumps(payload)[:600])
            rows = table(payload)
            self.assertEqual(list(rows), ["build"], msg=json.dumps(payload)[:600])
            self.assertEqual(rows["build"][:2], (CODEX_MODEL, "medium"))
        with self.subTest(oracle=6):
            self.models_ok(repo, "--harness", "claude", "--role", "planner")
            code, _, out = self.models(repo, "--harness", "claude", "--role", "nope")
            self.assertEqual(code, 2, msg=out)


class SessionLineTests(Scratch):
    """`status` in a scratch repo: Stage 1 on `main`, a Track M feature in Stage 5 in its worktree."""

    def status(self, cwd: Path, harness: str, effort: str | None = None) -> dict:
        env = dict(self.env)
        if harness == "claude":
            env["CLAUDECODE"] = "1"
        else:
            env["CODEX_THREAD_ID"] = "thread-5a1e"
        if effort is not None:
            env["CLAUDE_EFFORT"] = effort
        code, out, _ = run([sys.executable, str(DEVLOOP), "status"], cwd, env, timeout=120)
        payload = as_object(out)
        self.assertEqual(code, 0, msg=f"status: exit {code}: {out[-600:]}")
        self.assertIsNotNone(payload, msg=f"status: stdout is not one JSON object: {out[-600:]}")
        return payload

    def stage5(self, repo: Path, slug: str, title: str) -> Path:
        folder = self.notes / "Features" / f"20261210 {title}"
        put(folder / "Spec.md", f"---\ntype: spec\nfeature: {slug}\ntrack: M\nacceptance:\nreview_status: approved\n"
                                f"issue:\nshipped:\npr:\n---\n\n# {title}\n\n## Goal\n\n{title} for the kettle.\n")
        put(folder / "Plan.md", "---\ntype: plan\nspec: Spec.md\n---\n\n# Plan\n\n### Task 1: Timer\n\n"
                                "### Task 2: Alarm\n")
        wt = self.root / "worktrees" / f"kettle-works-{slug}"
        self.git(repo, "worktree", "add", "-q", "-b", f"feat/{slug}", str(wt))
        put(wt / "tests" / "acceptance" / f"test_{slug.replace('-', '_')}.py", "def test_timer():\n    pass\n")
        self.commit(wt, f"Acceptance tests of {slug}")
        return wt

    @staticmethod
    def want(payload: dict, key: str) -> object:
        value = payload.get(key)
        return value.get("want", "missing") if isinstance(value, dict) else "missing"

    def test_o15_default_session_lines(self) -> None:
        """O15: `status` on `main`, Stage 1, default configuration, `CLAUDECODE=1`: `model.want` null,
        `effort.want` `high`. A feature in Stage 5: `effort.want` `medium`."""
        repo = self.repo()
        on_main = self.status(repo, "claude")
        self.assertEqual(on_main.get("stage"), 1, msg=json.dumps(on_main)[:600])
        self.assertIsNone(self.want(on_main, "model"), msg=json.dumps(on_main)[:600])
        self.assertEqual(self.want(on_main, "effort"), "high", msg=json.dumps(on_main)[:600])

        wt = self.stage5(repo, "kettle-timer", "Kettle Timer")
        feature = self.status(wt, "claude")
        self.assertEqual(feature.get("stage"), 5, msg=json.dumps(feature)[:600])
        self.assertEqual(self.want(feature, "effort"), "medium", msg=json.dumps(feature)[:600])

    def test_f5_delivery_shows_the_configured_session_model(self) -> None:
        """F5 (O16), with the `effort.level` of One Session and Effort per Stage: project `models.claude.delivery`
        `{"model": "sonnet", "effort": "low"}`; `status` of a feature in Stage 5 with `CLAUDECODE=1` and
        `CLAUDE_EFFORT=medium` gives `model.want` `sonnet`, `effort` `{"level": "medium", "want": "low"}`; with only
        `CODEX_THREAD_ID` set: `model.want` `gpt-6.2-sol`, `effort.want` `medium`."""
        repo = self.repo()
        with_models(repo / "dev-loop.json", {"claude": {"delivery": {"model": "sonnet", "effort": "low"}}})
        self.commit(repo, "Deliver with sonnet at low effort")
        wt = self.stage5(repo, "kettle-alarm", "Kettle Alarm")

        claude = self.status(wt, "claude", effort="medium")
        self.assertEqual(claude.get("stage"), 5, msg=json.dumps(claude)[:600])
        with self.subTest(harness="claude"):
            self.assertEqual(self.want(claude, "model"), "sonnet", msg=json.dumps(claude)[:600])
            self.assertEqual(claude.get("effort"), {"level": "medium", "want": "low"}, msg=json.dumps(claude)[:600])
        codex = self.status(wt, "codex")
        with self.subTest(harness="codex"):
            self.assertEqual(self.want(codex, "model"), CODEX_MODEL, msg=json.dumps(codex)[:600])
            self.assertEqual(self.want(codex, "effort"), "medium", msg=json.dumps(codex)[:600])


if __name__ == "__main__":
    unittest.main()
