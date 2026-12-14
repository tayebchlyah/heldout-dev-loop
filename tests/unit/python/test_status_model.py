"""status: `model.want` and `effort.want` from the `shaping` and `delivery` roles of `models`, per session harness."""

from __future__ import annotations

import json
import subprocess

from test_devloop import GIT, Sandbox, git, put
from test_status import StatusTests

HARNESS_VARS = ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID")


class StatusModelTests(Sandbox):
    spec, worktree, acceptance, built = StatusTests.spec, StatusTests.worktree, StatusTests.acceptance, StatusTests.built

    def harness_env(self, **extra: str) -> dict[str, str]:
        return {**{k: v for k, v in self.env.items() if k not in HARNESS_VARS}, **extra}

    def wants(self, *args: str, cwd=None, **env: str) -> tuple:
        out = self.status(*args, cwd=cwd, env=self.harness_env(**env))
        return out["stage"], out["model"]["want"], out["effort"]["want"]

    def project(self, models: object) -> None:
        path = self.repo / "dev-loop.json"
        config = json.loads(path.read_text()) if path.is_file() else {}
        self.commit(self.repo, "dev-loop.json", json.dumps({**config, "models": models}))
        git(self.repo, "push", "-q", "origin", "main")

    def test_main_stage_1_and_stage_5_default(self) -> None:
        self.assertEqual(self.wants(CLAUDECODE="1"), (1, None, "high"))
        wt = self.built()
        self.assertEqual(self.wants(cwd=wt, CLAUDECODE="1"), (5, None, "medium"))

    def test_project_delivery_role_per_harness(self) -> None:
        self.project({"claude": {"delivery": {"model": "sonnet", "effort": "low"}}})
        wt = self.built()
        self.assertEqual(self.wants(cwd=wt, CLAUDECODE="1"), (5, "sonnet", "low"))
        self.assertEqual(self.wants(cwd=wt, CODEX_THREAD_ID="x"), (5, "gpt-6.2-sol", "medium"))

    def test_rebase_follows_worktree_kind(self) -> None:
        self.project({"claude": {"shaping": {"model": "opus"}, "delivery": {"model": "sonnet"}}})
        git(self.repo, "switch", "-q", "-c", "fix/tiny")
        self.commit(self.repo, "a.txt", "mine\n")
        git(self.repo, "switch", "-q", "main")
        self.commit(self.repo, "a.txt", "theirs\n")
        git(self.repo, "switch", "-q", "fix/tiny")
        subprocess.run([*GIT, "rebase", "main"], cwd=self.repo, capture_output=True)
        self.assertEqual(self.wants(), ("rebase", "opus", "high"))
        subprocess.run([*GIT, "rebase", "--abort"], cwd=self.repo, capture_output=True)
        wt = self.root / "wt-tiny"
        git(self.repo, "switch", "-q", "main")
        git(self.repo, "worktree", "add", "-q", str(wt), "fix/tiny")
        subprocess.run([*GIT, "rebase", "main"], cwd=wt, capture_output=True)
        self.assertEqual(self.wants(cwd=wt), ("rebase", "sonnet", "medium"))

    def test_stage_1_with_feature_wants_null(self) -> None:
        self.project({"claude": {"shaping": {"model": "opus"}}})
        self.assertEqual(self.wants("--feature", "tiny"), (1, None, None))

    def test_bad_config_keeps_kit_wants(self) -> None:
        wt = self.built()
        put(self.repo / "dev-loop.local.json", json.dumps({"models": 1}))
        self.assertEqual(self.wants(cwd=wt), (5, None, "medium"))

    def test_no_notes_path_has_model_key(self) -> None:
        env = {k: v for k, v in self.harness_env().items() if k != "DEV_LOOP_NOTES"}
        out = self.status(env=env)
        self.assertEqual((out["stage"], out["model"]), (0, {"want": None}))
