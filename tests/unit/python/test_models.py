"""models.py test: the kit file, the validator, the layer merge with sources, the `models` CLI, the install entry."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from source_fixtures import set_branch, set_main, source_repo
from support import ROOT, SKILL_ROOT, git_in, write

import models

SCRIPTS = SKILL_ROOT / "scripts"
KIT = SKILL_ROOT / "models.json"
AGENTS = ROOT / "claude" / "agents"
D12 = {
    "claude": {
        "shaping": {"effort": "high"}, "delivery": {"effort": "medium"},
        "planner": {"model": "opus", "effort": "high"}, "spec_tester": {"model": "opus", "effort": "high"},
        "implementer": {"model": "sonnet", "effort": "medium"}, "reviewer": {"model": "opus", "effort": "high"},
        "security_verifier": {"model": "opus", "effort": "high"}, "layout_check": {"model": "sonnet"},
        "build": {"model": "opus", "effort": "medium"},
    },
    "codex": {role: {"model": "gpt-6.2-sol", "effort": effort} for role, effort in (
        ("shaping", "high"), ("delivery", "medium"), ("planner", "high"), ("spec_tester", "high"),
        ("implementer", "medium"), ("reviewer", "high"), ("build", "medium"))},
}
CLEAN_ENV = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID")}


def project(value: object) -> str:
    return json.dumps({"version": "0.0.0", "models": value})


def frontmatter(path: Path) -> dict[str, str]:
    lines = path.read_text().split("---")[1].strip().splitlines()
    return dict(line.split(": ", 1) for line in lines if ": " in line)


class ModelsTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = source_repo(self.root)

    def cli(self, *args: str) -> tuple[int, dict]:
        run = subprocess.run([sys.executable, str(SCRIPTS / "devloop.py"), "models", "--repo", str(self.repo), *args],
                             capture_output=True, text=True, env=CLEAN_ENV)
        return run.returncode, json.loads(run.stdout) if run.stdout.strip() else {}

    def local(self, value: object) -> None:
        write(self.repo / "dev-loop.local.json", json.dumps({"models": value}))

    def test_kit_file_is_valid_and_holds_d12(self) -> None:
        self.assertIsNone(models.validate(json.loads(KIT.read_text())))

    def test_agent_frontmatter_matches_kit(self) -> None:
        for name, role in (("implementer.md", "implementer"), ("spec-tester.md", "spec_tester")):
            with self.subTest(name=name):
                head = frontmatter(AGENTS / name)
                self.assertEqual((head["model"], head["effort"]),
                                 (D12["claude"][role]["model"], D12["claude"][role]["effort"]))

    def test_no_models_key_gives_kit_sources(self) -> None:
        code, out = self.cli("--harness", "claude")
        self.assertEqual(code, 0)
        self.assertEqual(out["harness"], "claude")
        self.assertEqual(list(out["roles"]), list(D12["claude"]))
        self.assertEqual(out["roles"]["shaping"],
                         {"model": None, "effort": "high", "source": {"model": None, "effort": "kit"}})
        self.assertEqual(out["roles"]["implementer"]["source"], {"model": "kit", "effort": "kit"})

    def test_main_ref_layer_and_branch_ignored(self) -> None:
        set_main(self.repo, project({"claude": {"implementer": {"model": "opus"}}}))
        set_branch(self.repo, project({"claude": {"implementer": {"model": "haiku"}}}))
        code, out = self.cli("--harness", "claude", "--role", "implementer")
        self.assertEqual(code, 0)
        self.assertEqual(out["roles"]["implementer"],
                         {"model": "opus", "effort": "medium", "source": {"model": "project", "effort": "kit"}})

    def test_local_layer_wins_field_by_field(self) -> None:
        set_main(self.repo, project({"claude": {"planner": {"effort": "xhigh"}}}))
        self.local({"claude": {"planner": {"model": "fable", "effort": "medium"}}})
        planner = models.resolve_sources(self.repo, "claude")["planner"]
        self.assertEqual(planner, {"model": "fable", "effort": "medium", "source": {"model": "local", "effort": "local"}})

    def test_null_clears_with_layer_source(self) -> None:
        set_main(self.repo, project({"codex": {"planner": {"model": None}}}))
        code, out = self.cli("--harness", "codex", "--role", "planner")
        self.assertEqual(code, 0)
        self.assertEqual(out["roles"]["planner"],
                         {"model": None, "effort": "high", "source": {"model": "project", "effort": "kit"}})

    def test_validate_rejects_bad_values(self) -> None:
        cases = [{"claude": {"planner": {"model": "claude-opus-5-5"}}}, {"claude": {"planner": {"model": "inherit"}}},
                 {"claude": {"planner": {"model": "gpt-6.2-sol"}}}, {"codex": {"planner": {"model": "--oss"}}},
                 {"codex": {"planner": {"model": "a b"}}}, {"claude": {"planner": {"effort": "ultra"}}},
                 {"codex": {"planner": {"effort": "minimal"}}}, {"codex": {"security_verifier": {}}},
                 {"claude": {"planner": {"temp": "x"}}}, {"claude": {"temp": {}}}, {"claude": {"planner": "opus"}},
                 [], {"gemini": {}}, {"codex": {"planner": {"model": "x" * 65}}}]
        for value in cases:
            with self.subTest(value=value):
                self.assertIsInstance(models.validate(value), str)
        for value in ({}, {"codex": {}}, {"claude": {"planner": {}}}, {"codex": {"reviewer": {"effort": "ultra"}}},
                      {"claude": {"planner": {"model": None, "effort": None}}}):
            with self.subTest(value=value):
                self.assertIsNone(models.validate(value))

    def test_bad_config_names_the_layer_file(self) -> None:
        bad = {"claude": {"planner": {"model": "inherit"}}}
        set_main(self.repo, project(bad))
        code, out = self.cli("--harness", "claude")
        self.assertEqual((code, out["error"], out["file"]), (1, "bad-config", "dev-loop.json"))
        set_main(self.repo, project({}))
        write(self.repo / "dev-loop.local.json", '{"models": {},}')
        code, out = self.cli("--harness", "codex")
        self.assertEqual((code, out["error"], out["file"]), (1, "bad-config", "dev-loop.local.json"))
        self.local(bad)
        with self.assertRaises(models.BadConfig) as caught:
            models.resolve(self.repo, "claude")
        self.assertEqual(caught.exception.file, "dev-loop.local.json")
        (self.repo / "dev-loop.local.json").write_bytes(b'{"models": {"claude": {}}, "x": "\xe9"}')
        code, out = self.cli("--harness", "claude")
        self.assertEqual((code, out["error"], out["file"]), (1, "bad-config", "dev-loop.local.json"))

    def test_no_main_ref_reads_kit_and_local(self) -> None:
        git_in(self.repo, "branch", "-m", "main", "trunk")
        self.local({"claude": {"build": {"effort": "high"}}})
        build = models.resolve_sources(self.repo, "claude")["build"]
        self.assertEqual(build, {"model": "opus", "effort": "high", "source": {"model": "kit", "effort": "local"}})

    def test_empty_objects_change_nothing(self) -> None:
        set_main(self.repo, project({"codex": {}, "claude": {"planner": {}}}))
        roles = models.resolve_sources(self.repo, "claude")
        self.assertEqual(roles["planner"]["source"], {"model": "kit", "effort": "kit"})

    def test_role_filter_and_unknown_role(self) -> None:
        code, out = self.cli("--harness", "codex", "--role", "build")
        self.assertEqual(code, 0)
        self.assertEqual(list(out["roles"]), ["build"])
        self.assertEqual((out["roles"]["build"]["model"], out["roles"]["build"]["effort"]), ("gpt-6.2-sol", "medium"))
        for harness, role in (("claude", "nope"), ("codex", "layout_check")):
            with self.subTest(role=role):
                self.assertEqual(self.cli("--harness", harness, "--role", role)[0], 2)

    def test_install_entry(self) -> None:
        config = self.root / "dev-loop.json"
        config.write_text(project({"codex": {"reviewer": {"model": "gpt-6.3-astra"}}}))
        run = subprocess.run([sys.executable, str(SCRIPTS / "models.py"), "--install", "--config", str(config)],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0)
        self.assertEqual(json.loads(run.stdout)["codex"]["reviewer"], {"model": "gpt-6.3-astra", "effort": "high"})
        config.write_text(project({"codex": {"reviewer": {"effort": "huge"}}}))
        run = subprocess.run([sys.executable, str(SCRIPTS / "models.py"), "--install", "--config", str(config)],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 1)
        self.assertIn("models", run.stderr)
        config.write_bytes(b'{"models": {}, "x": "\xe9"}')
        run = subprocess.run([sys.executable, str(SCRIPTS / "models.py"), "--install", "--config", str(config)],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 1)
        self.assertIn("models in dev-loop.json is invalid:", run.stderr)
        self.assertEqual(models.from_file(None, "codex")["planner"], {"model": "gpt-6.2-sol", "effort": "high"})

    def test_session_harness(self) -> None:
        cases = [({}, "claude"), ({"CODEX_THREAD_ID": "x"}, "codex"), ({"CODEX_THREAD_ID": "x", "CLAUDECODE": "1"}, "claude"),
                 ({"CLAUDE_CODE_SESSION_ID": "s"}, "claude")]
        for env, want in cases:
            with self.subTest(env=env):
                self.assertEqual(models.session_harness(env), want)


if __name__ == "__main__":
    unittest.main()
