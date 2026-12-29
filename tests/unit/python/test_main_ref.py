#!/usr/bin/env python3
"""Tests that a tag or a local branch named `origin/main` never stands in for the remote main branch."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_devloop import ROOT, Sandbox, git, run_cli  # noqa: E402
from test_repo_rules import repo_rules  # noqa: E402
import seal  # noqa: E402
import status  # noqa: E402
from build_run import prepare  # noqa: E402


class MainRefTests(Sandbox):
    def setUp(self) -> None:
        super().setUp()
        self.main = self.sha("refs/remotes/origin/main")
        self.tree = self.root / "wt"
        git(self.repo, "worktree", "add", "-q", "-b", "feat/open", str(self.tree), "main")
        self.commit(self.tree, "open.txt", "not merged\n")
        self.open = self.sha("refs/heads/feat/open")
        git(self.repo, "update-ref", "refs/tags/origin/main", self.open)
        git(self.repo, "update-ref", "refs/heads/origin/main", self.open)

    def sha(self, ref: str) -> str:
        return git(self.repo, "rev-parse", ref).strip()

    def test_cleanup_keeps_the_open_branch_and_the_main_checkout(self) -> None:
        code, payload = run_cli("cleanup", "--branch", "feat/open", cwd=self.repo, env=self.env)
        self.assertEqual((code, payload["worktree"], payload["branch"], payload["main"], payload["reasons"]),
                         (1, "skipped", "skipped", "current", ["worktree: not-merged", "branch: worktree-kept"]))
        self.assertEqual((self.sha("HEAD"), self.tree.is_dir()), (self.main, True))

    def test_cleanup_rebases_onto_the_remote_branch(self) -> None:
        scratch = self.root / "scratch"
        git(self.root, "clone", "-q", str(self.origin), str(scratch))
        self.commit(scratch, "upstream.txt", "merged\n")
        git(scratch, "push", "-q", "origin", "HEAD:main")
        _, payload = run_cli("cleanup", "--branch", "feat/none", cwd=self.repo, env=self.env)
        self.assertEqual((payload["main"], self.sha("HEAD")),
                         ("rebased", git(scratch, "rev-parse", "HEAD").strip()))

    def test_seal_base_is_the_remote_branch(self) -> None:
        self.assertEqual(seal.merge_base(self.tree), self.main)

    def test_repo_rules_base_is_the_remote_branch(self) -> None:
        self.assertEqual(repo_rules.merge_base(self.tree), self.main)

    def test_seal_base_without_a_remote_is_the_local_branch(self) -> None:
        for ref in ("refs/remotes/origin/main", "refs/tags/origin/main", "refs/heads/origin/main"):
            git(self.repo, "update-ref", "-d", ref)
        git(self.repo, "update-ref", "refs/tags/main", self.open)
        self.assertEqual(seal.merge_base(self.tree), self.main)

    def test_status_sees_the_open_commit(self) -> None:
        self.assertEqual(status.cherry(self.repo, "feat/open"), [f"+ {self.open}"])

    def test_status_reads_the_feature_branch_not_a_tag_of_its_name(self) -> None:
        git(self.repo, "update-ref", "refs/tags/feat/open", self.main)
        self.assertEqual(self.status("--feature", "open")["stage"], 6)

    def test_status_ships_no_feature_from_a_tag(self) -> None:
        for path, message in (("tests/acceptance/test_widget.py", None),
                              ("tests/acceptance/test_other.py", "Extend\n\nAcceptance: gadget")):
            self.commit(self.tree, path, "x\n", message)
        for name in ("main", "origin/main"):
            git(self.repo, "update-ref", f"refs/tags/{name}", self.sha("refs/heads/feat/open"))
        for slug in ("widget", "gadget"):
            with self.subTest(slug=slug):
                self.assertFalse(status.shipped_without_branch(self.repo, slug))

    def test_build_branch_starts_at_the_remote_branch(self) -> None:
        made = prepare.prepare(self.repo, {"kind": "spec", "issue": None, "no_issue": True, "target": "new",
                                           "slug": "new", "run": "new"})
        self.assertEqual(self.sha(f"refs/heads/{made['branch']}"), self.main)


class KitTextTests(unittest.TestCase):
    def test_a_git_command_names_the_remote_branch_in_full(self) -> None:
        short = re.compile(r"`git [^`]*(?<!refs/remotes/)origin/main[^`]*`|`origin/main\.\.\.")
        found = [f"{path.relative_to(ROOT)}: {match.group(0)}" for top in ("skill", "skills", "claude", "codex")
                 for path in sorted((ROOT / top).rglob("*.md")) for match in short.finditer(path.read_text())]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
