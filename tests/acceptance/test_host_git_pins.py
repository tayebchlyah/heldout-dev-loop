#!/usr/bin/env python3
"""Held-out acceptance tests for the host git pins (spec: Host Git Pins).

One test per `## Acceptance flows` item (F<n>), one subtest per `## Acceptance oracle` line (O<n>) it proves.
Seams and fixture choices: `host_git_pins_support.py`.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from host_git_pins_support import NOTES_REFUSAL, REDIRECT, Project, config_text, denied, init_repo, put


class Case(unittest.TestCase):

    def project(self, config: str | None = None, local_notes: bool = True) -> Project:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Project(Path(tmp.name).resolve(), config, local_notes)

    def assert_redirect(self, code: int, out: dict, git_dir: Path | None = None, common: Path | None = None) -> None:
        self.assertEqual(code, 1, out)
        self.assertEqual(out.get("error"), REDIRECT, out)
        for field in ("repo", "git_dir", "common"):
            self.assertTrue(out.get(field), f"no `{field}` field: {out}")
        if git_dir is not None:
            self.assertEqual(Path(out["git_dir"]).resolve(), git_dir.resolve(), out)
        if common is not None:
            self.assertEqual(Path(out["common"]).resolve(), common.resolve(), out)

    def assert_runs(self, code: int, out: dict) -> None:
        self.assertNotEqual(out.get("error"), REDIRECT, out)
        self.assertEqual(code, 0, out)
        self.assertIn("stage", out)

    def assert_not_redirect(self, out: dict) -> None:
        self.assertNotEqual(out.get("error"), REDIRECT, out)


class RedirectTests(Case):

    def test_f1_commondir_rewritten_to_a_copy_repo(self) -> None:
        """F1, O1, O3: a `commondir` that names another git folder is refused; the main checkout and a normal
        linked worktree run as before."""
        project = self.project()
        wt = project.worktree()

        with self.subTest(oracle=3):
            for cwd in (project.repo, wt):
                code, out, _ = project.devloop(cwd, "status", "--repo", str(cwd))
                self.assert_runs(code, out)

        git_dir = project.git_dir(wt)
        copy = project.redirect_commondir(wt)
        self.assertEqual(project.common_of(wt), copy.resolve(), "fixture: git follows the rewritten commondir")

        with self.subTest(oracle=1, command="status"):
            code, out, _ = project.devloop(wt, "status", "--repo", str(wt))
            self.assert_redirect(code, out, git_dir, copy)

        with self.subTest(oracle=1, command="merge-check"):
            code, out, _ = project.devloop(wt, "merge-check", "--repo", str(wt))
            self.assert_redirect(code, out, git_dir, copy)

        with self.subTest(oracle=3, after=True):
            code, out, _ = project.devloop(project.repo, "status", "--repo", str(project.repo))
            self.assert_runs(code, out)

    def test_f2_git_dir_planted_inside_the_worktree(self) -> None:
        """F2, O2: a `.git` file that names a git dir inside the worktree, whose common dir is inside it too."""
        project = self.project()
        wt = project.worktree()
        planted = project.plant_inside(wt)
        self.assertEqual(project.common_of(wt), planted.resolve(), "fixture: git follows the planted git dir")

        with self.subTest(oracle=2):
            code, out, _ = project.devloop(wt, "status", "--repo", str(wt))
            self.assert_redirect(code, out)


class PinTests(Case):

    def test_f3_repo_fsmonitor_program_never_runs(self) -> None:
        """F3, O4: `core.fsmonitor` in `.git/config` names a marker script; `status` and `merge-check` leave no
        marker."""
        project = self.project()
        wt = project.worktree()
        marker = project.root / "fsmonitor-ran.log"
        script = project.root / "fsmonitor.sh"
        put(script, f"#!/bin/sh\necho \"$*\" >> '{marker}'\nexit 1\n")
        script.chmod(0o755)
        project.git(project.repo, "config", "core.fsmonitor", str(script))
        project.git(wt, "status", "--porcelain")
        self.assertTrue(marker.exists(), "fixture: a plain git status runs the fsmonitor script")
        marker.unlink()

        for cwd in (project.repo, wt):
            for command in ("status", "merge-check"):
                with self.subTest(oracle=4, command=command, worktree=cwd != project.repo):
                    marker.unlink(missing_ok=True)
                    project.devloop(cwd, command, "--repo", str(cwd))
                    ran = marker.read_text() if marker.exists() else ""
                    self.assertEqual(ran, "", f"{command} ran the repo fsmonitor program")

    def test_f4_replace_ref_over_the_main_tip(self) -> None:
        """F4, O5: a replace ref over the main tip names a commit with another `notes`; `notes_path.py` prints the
        folder of the real main tip."""
        project = self.project(config_text(notes="real-notes"), local_notes=False)
        real, fake = project.repo / "real-notes", project.repo / "fake-notes"
        real.mkdir()
        fake.mkdir()
        tip = project.git(project.repo, "rev-parse", "refs/remotes/origin/main")
        project.git(project.repo, "checkout", "-q", "-b", "decoy")
        decoy = project.commit(project.repo, {"dev-loop.json": config_text(notes="fake-notes")}, "Decoy notes")
        project.git(project.repo, "checkout", "-q", "main")
        project.git(project.repo, "replace", "-f", tip, decoy)
        self.assertIn("fake-notes", project.git(project.repo, "show", "refs/remotes/origin/main:dev-loop.json"),
                      "fixture: the replace ref changes what a plain read of the main ref sees")

        with self.subTest(oracle=5):
            code, out, err = project.notes_path(project.repo)
            self.assertEqual(code, 0, out + err)
            self.assertIn(str(real), out)
            self.assertNotIn("fake-notes", out)

    def test_f5_notes_folder_inside_a_git_folder_or_a_worktree(self) -> None:
        """F5, O6, O7: `notes` on main under `.git`, then under a linked worktree, is refused; under the main
        checkout it resolves as before."""
        project = self.project(local_notes=False)

        with self.subTest(oracle=6, place="git common dir"):
            (project.common / "vault").mkdir()
            project.push_main({"dev-loop.json": config_text(notes=".git/vault")}, "Notes under the git folder")
            code, out, err = project.notes_path(project.repo)
            self.assertEqual(code, 1, out + err)
            self.assertIn(NOTES_REFUSAL, err)

        with self.subTest(oracle=6, place="linked worktree"):
            wt = project.worktree()
            vault = wt / "vault"
            vault.mkdir()
            project.push_main({"dev-loop.json": config_text(notes=str(vault))}, "Notes under a worktree")
            code, out, err = project.notes_path(project.repo)
            self.assertEqual(code, 1, out + err)
            self.assertIn(NOTES_REFUSAL, err)

        with self.subTest(oracle=7):
            real = project.repo / "real-notes"
            real.mkdir()
            project.push_main({"dev-loop.json": config_text(notes="real-notes")}, "Notes in the main checkout")
            code, out, err = project.notes_path(project.repo)
            self.assertEqual(code, 0, out + err)
            self.assertIn(str(real), out)

    def test_f6_subprocess_keeps_caller_pairs_and_gets_the_pins(self) -> None:
        """F6, O8: a `logged` command sees the caller `GIT_CONFIG_*` pair and `core.fsmonitor=false`."""
        project = self.project()
        caller = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.name", "GIT_CONFIG_VALUE_0": "x"}
        for key, expected in (("user.name", "x"), ("core.fsmonitor", "false")):
            with self.subTest(oracle=8, key=key):
                code, out, _ = project.devloop(project.repo, "logged", "--name", "x", "--",
                                               "git", "config", "--get", key, env=caller)
                self.assertEqual(code, 0, out)
                log = Path(str(out.get("log") or ""))
                if not log.is_absolute():
                    log = project.repo / log
                text = log.read_text() if log.is_file() else str(out.get("tail") or "")
                self.assertIn(expected, [line.strip() for line in text.splitlines()], out)
                self.assertEqual(out.get("exit"), 0, out)


class ExpectedCommonTests(Case):

    def test_f7_expected_common_dir_wrong_right_and_standalone(self) -> None:
        """F7, O9, O10: `DEVLOOP_EXPECT_COMMON` set to another repo's common dir refuses, set to the repo's own runs
        as before; a worktree `.git` file to a standalone git folder is refused under the right value."""
        project = self.project()
        wt = project.worktree()
        other = project.root / "other"
        init_repo(other, project.env)
        project.commit(other, {"README.md": "# Other\n"}, "Other base")
        wrong = {"DEVLOOP_EXPECT_COMMON": str((other / ".git").resolve())}
        right = {"DEVLOOP_EXPECT_COMMON": str(project.common.resolve())}

        with self.subTest(oracle=9, value="wrong"):
            for command in ("status", "merge-check"):
                code, out, _ = project.devloop(project.repo, command, "--repo", str(project.repo), env=wrong)
                self.assert_redirect(code, out)

        with self.subTest(oracle=9, value="right"):
            base_code, base, _ = project.devloop(project.repo, "status", "--repo", str(project.repo))
            code, out, _ = project.devloop(project.repo, "status", "--repo", str(project.repo), env=right)
            self.assert_runs(code, out)
            self.assertEqual((code, out), (base_code, base))
            for cwd in (project.repo, wt):
                _, out, _ = project.devloop(cwd, "merge-check", "--repo", str(cwd), env=right)
                self.assert_not_redirect(out)

        loose = project.point_at_standalone(wt)
        self.assertEqual(project.git_dir(wt), loose.resolve(), "fixture: git follows the gitfile to the loose repo")

        with self.subTest(oracle=10):
            code, out, _ = project.devloop(wt, "merge-check", "--repo", str(wt), env=right)
            self.assert_redirect(code, out)


class RedirectCallerTests(Case):

    def test_f8_notes_path_and_seal_hooks_in_a_redirected_worktree(self) -> None:
        """F8, O11, O12: `notes_path.py` refuses with `worktree redirect:`; the Stop hook `seal.sh` of both
        harnesses blocks the turn."""
        project = self.project()
        project.install_kit(project.repo)
        wt = project.worktree()
        project.install_kit(wt)
        project.redirect_commondir(wt)

        with self.subTest(oracle=11):
            code, out, err = project.notes_path(wt)
            self.assertEqual(code, 1, out + err)
            self.assertTrue(err.lstrip().startswith("worktree redirect:"), err[-600:])

        for harness in ("claude", "codex"):
            with self.subTest(oracle=12, harness=harness):
                result = project.stop_hook(harness, wt)
                self.assertTrue(denied(result), f"seal.sh ({harness}) passed: exit {result.returncode}, "
                                                f"{result.stdout[-400:]!r}")


if __name__ == "__main__":
    unittest.main()
