"""check_setup.py: the Codex fail-closed walls, the onFailure line and the trust hash with onFailure (#401), the home credential rules (#459)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import CHECKER, PACKAGE_ROOT, check_setup, checker_env, ready_config, write

KIT = '"$f/.dev-loop/hooks/codex/{}"; exec sh x'
PINNED = (
    '{"event_name":"pre_tool_use","hooks":[{"async":false,"command":"x.sh",'
    '"statusMessage":"m","timeout":30,"type":"command"}],"matcher":"Bash"}'
)


def sha(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def upstream_hash(event: str, group: dict, hook: dict, on_failure: bool) -> str:
    """The rust-v0.174.0 hook_hash identity, written apart from check_setup.py (#401)."""
    handler = {"type": "command", "command": hook["command"], "timeout": hook.get("timeout", 600), "async": bool(hook.get("async", False))}
    if hook.get("statusMessage") is not None:
        handler["statusMessage"] = hook["statusMessage"]
    if on_failure and hook.get("onFailure") is not None:
        handler["onFailure"] = hook["onFailure"]
    ident: dict = {"event_name": check_setup.snake_case(event), "hooks": [handler]}
    if group.get("matcher") is not None:
        ident["matcher"] = group["matcher"]
    return sha(json.dumps(ident, sort_keys=True, separators=(",", ":"), ensure_ascii=False))


def group(script: str, event_hook: dict | None = None, matcher: str = "Bash") -> dict:
    return {"matcher": matcher, "hooks": [{"type": "command", "command": KIT.format(script), **(event_hook or {})}]}


class CodexOnFailureRowsTests(unittest.TestCase):
    def test_on_failure_rows(self) -> None:
        guard, wall = KIT.format("git-guard.sh"), KIT.format("acceptance-wall.sh")
        rows = [
            ("block", {"PreToolUse": [group("git-guard.sh", {"onFailure": "block"})]}, []),
            ("missing", {"PreToolUse": [group("git-guard.sh")]}, [f'missing onFailure: "block" on {guard}']),
            ("continue", {"PreToolUse": [group("acceptance-wall.sh", {"onFailure": "continue"}, ".*")]}, [f'missing onFailure: "block" on {wall}']),
            ("both-missing", {"PreToolUse": [group("git-guard.sh"), group("acceptance-wall.sh", None, ".*")]},
             [f'missing onFailure: "block" on {guard}', f'missing onFailure: "block" on {wall}']),
            ("user-named-guard", {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "/usr/local/bin/git-guard.sh"}]}]}, []),
            ("other-script", {"PreToolUse": [group("gate.sh")]}, []),
            ("other-event", {"Stop": [group("git-guard.sh")]}, []),
            ("not-a-list", {"PreToolUse": {}}, []),
            ("group-not-dict", {"PreToolUse": ["x"]}, []),
            ("no-hooks", {"PreToolUse": [{"matcher": "Bash"}]}, []),
            ("hook-not-dict", {"PreToolUse": [{"hooks": ["x"]}]}, []),
        ]
        for name, hooks, expected in rows:
            with self.subTest(name=name):
                self.assertEqual(check_setup.check_codex_on_failure(hooks), expected)


class CodexOnFailureHashTests(unittest.TestCase):
    group = {"matcher": "Bash", "hooks": []}
    hook = {"type": "command", "command": "x.sh", "timeout": 30, "statusMessage": "m"}

    def test_hash_with_on_failure_block_is_pinned(self) -> None:
        literal = PINNED.replace('"command":"x.sh",', '"command":"x.sh","onFailure":"block",')
        self.assertEqual(check_setup.codex_hook_hash("PreToolUse", self.group, {**self.hook, "onFailure": "block"}), sha(literal))

    def test_hash_with_on_failure_continue(self) -> None:
        literal = PINNED.replace('"command":"x.sh",', '"command":"x.sh","onFailure":"continue",')
        self.assertEqual(check_setup.codex_hook_hash("PreToolUse", self.group, {**self.hook, "onFailure": "continue"}), sha(literal))

    def test_hash_treats_null_on_failure_as_absent(self) -> None:
        self.assertEqual(check_setup.codex_hook_hash("PreToolUse", self.group, {**self.hook, "onFailure": None}), sha(PINNED))
        self.assertEqual(check_setup.codex_hook_hash("PreToolUse", self.group, self.hook), sha(PINNED))


class CodexFailClosedProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._template = tempfile.TemporaryDirectory()
        base = Path(cls._template.name)
        (base / "home").mkdir()
        (base / "repo").mkdir()
        (base / "notes").mkdir()
        subprocess.run(["git", "init", "-q"], cwd=base / "repo", check=True)
        result = subprocess.run(
            ["node", str(PACKAGE_ROOT / "bin" / "install.mjs"), "init", "--yes", "--harness=codex", f"--notes={base / 'notes'}"],
            cwd=base / "repo", env={**os.environ, "HOME": str(base / "home")}, text=True, capture_output=True, check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        ready_config(base / "repo")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._template.cleanup()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        shutil.copytree(self._template.name, self._tmp.name, symlinks=True, dirs_exist_ok=True)
        self.home = Path(self._tmp.name) / "home"
        self.repo = Path(self._tmp.name) / "repo"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_checker(self, *extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(CHECKER), "--harness", "codex", "--home", str(self.home), "--repo", str(self.repo), *extra],
            text=True, capture_output=True, check=False, env=checker_env(Path(self._tmp.name) / "bin"),
        )

    def hooks(self) -> dict:
        return json.loads((self.repo / ".codex" / "hooks.json").read_text())

    def main_checkout(self) -> str:
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                cwd=self.repo, text=True, capture_output=True, check=True).stdout.strip()
        return str(Path(common).parent)

    def trust(self, on_failure: bool) -> None:
        main = self.main_checkout()
        lines = [f'[projects."{main}"]', 'trust_level = "trusted"']
        for event, groups in self.hooks()["hooks"].items():
            for i, grp in enumerate(groups):
                for j, hook in enumerate(grp["hooks"]):
                    key = f"{main}/.codex/hooks.json:{check_setup.snake_case(event)}:{i}:{j}"
                    lines += [f'[hooks.state."{key}"]', f'trusted_hash = "{upstream_hash(event, grp, hook, on_failure)}"']
        write(self.home / ".codex" / "config.toml", "\n".join(lines) + "\n")

    def test_init_output_has_no_on_failure_line(self) -> None:
        self.assertNotIn("missing onFailure", self.run_checker().stdout)

    def assert_wall_named(self, script: str, other: str) -> None:
        data = self.hooks()
        hook = next(h for g in data["hooks"]["PreToolUse"] for h in g["hooks"] if script in h["command"])
        self.assertEqual(hook.pop("onFailure"), "block")
        (self.repo / ".codex" / "hooks.json").write_text(json.dumps(data, indent=2))
        result = self.run_checker()
        self.assertEqual(result.returncode, 1)
        self.assertIn(f'- missing onFailure: "block" on {hook["command"]}\n', result.stdout)
        named = [line for line in result.stdout.splitlines() if "missing onFailure" in line]
        self.assertEqual(len(named), 1, result.stdout)
        self.assertNotIn(other, named[0])

    def test_an_acceptance_wall_without_on_failure_is_named(self) -> None:
        self.assert_wall_named("acceptance-wall.sh", "git-guard.sh")

    def test_a_git_guard_without_on_failure_is_named(self) -> None:
        self.assert_wall_named("git-guard.sh", "acceptance-wall.sh")

    def test_home_credential_rules(self) -> None:
        root = self.repo / ".codex"
        kit = (root / "config.toml").read_text()
        kube, gnupg = '"~/.kube" = "deny"\n', '"~/.gnupg" = "deny"\n'
        below = ["unsupported Codex filesystem rule below ~/.kube: ~/.kube/config", 'open the whole path instead: "~/.kube" = "read"']
        inline = 'default_permissions = "dev-workspace"\n[permissions.dev-workspace]\nextends = ":workspace"\nfilesystem = { "~/.aws" = "deny" }\n'
        others = ["~/.azure", "~/.config/gcloud", "~/.kube", "~/.gnupg", "~/.netrc", "~/.docker/config.json", "~/.npmrc"]
        rows = [
            ("kit", kit, []),
            ("missing", kit.replace(gnupg, ""), ["missing Codex filesystem rule: ~/.gnupg"]),
            ("opened", kit.replace(gnupg, '"~/.gnupg" = "read"\n'), []),
            ("below", kit.replace(kube, kube + '"~/.kube/config" = "read"\n'), below),
            ("sub-table", kit.replace(kube, "") + '\n[permissions.dev-workspace.filesystem."~/.kube"]\n"." = "deny"\n"config" = "read"\n', below),
            ("absolute paths", kit.replace(kube, f'"{Path.home()}/.kube" = "deny"\n"{Path.home()}/.kube/config" = "read"\n'), below),
            ("two below", kit.replace(kube, kube + '"~/.kube/config" = "read"\n"~/.kube/cache" = "read"\n'),
             [below[0], "unsupported Codex filesystem rule below ~/.kube: ~/.kube/cache", below[1]]),
            ("denied below",kit.replace(kube, kube + '"~/.kube/config" = "deny"\n'), []),
            ("opened above", kit.replace(kube, '"~/.kube" = "read"\n"~/.kube/config" = "read"\n'), []),
            ("inline", inline, [f"missing Codex filesystem rule: {path}" for path in others]),
        ]
        for name, config, expected in rows:
            with self.subTest(name=name):
                (root / "config.toml").write_text(config)
                lines = check_setup.check_codex_root(root, root / "rules" / "dev-loop.rules")
                self.assertEqual([line for line in lines if "filesystem rule" in line or "open the whole path" in line], expected)

    def test_trust_hash_covers_on_failure(self) -> None:
        self.trust(on_failure=True)
        self.assertEqual(self.run_checker("--hooks-trust").stdout, "\n")
        self.trust(on_failure=False)
        self.assertEqual(self.run_checker("--hooks-trust").stdout.strip(), "pre_tool_use")
        self.assertIn("missing trusted Codex hook hash: pre_tool_use", self.run_checker().stdout)


if __name__ == "__main__":
    unittest.main()
