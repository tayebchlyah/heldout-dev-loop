#!/usr/bin/env python3
"""Held-out acceptance test of the build follow-ups squash rule (spec: 20261214 Build Followups, issue #413): F3.

Seam 2 of the spec: `devloop.py merge-check` in a scratch repo with a local `origin`, a feature branch and a ledger
`Feature gate: green at <sha>` (`merge_check_binding_support.py`). The docstring names the oracle lines (O<n>).

Fixture choices the spec leaves open:
- The feature is Track M on `feat/demo`; its reviewed head `R` is three commits: the held-out test, a change of
  `src/app.py`, a new code file.
- "The branch rewritten to one commit" is `git commit-tree <tree> -p <origin/main>` and `git reset --hard` to it;
  the squash that changes one more line is a soft reset to `origin/main`, one more line in `src/app.py`, a commit.
- No reviewed head: the plan and a ledger with no `Feature gate: green at` line.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from feature_folders_support import write_ledger
from merge_check_binding_support import APP_FEATURE, SLUG, Project, config_text, put, reasons

MAIN = "refs/remotes/origin/main"


def same_sha(a: object, b: str) -> bool:
    return isinstance(a, str) and len(a) >= 7 and b.startswith(a)


class SquashAfterReviewTest(unittest.TestCase):

    def project(self, config: str | None = None) -> Project:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Project(Path(tmp.name).resolve(), config)

    def feature(self, config: str | None = None, reviewed: bool = True,
                code: dict[str, str] | None = None) -> tuple[Project, Path, str]:
        """A Track M worktree whose head `R` is three commits on `main`; `R` reviewed unless `reviewed` is false."""
        project = self.project(config)
        project.spec(SLUG, "M")
        wt = project.worktree(f"feat/{SLUG}")
        project.commit(wt, {"tests/acceptance/test_demo.py": "def test_flow():\n    assert True\n"},
                       "Add the acceptance tests")
        project.commit(wt, {"src/app.py": APP_FEATURE}, "Change the colour")
        head = project.commit(wt, code or {"src/shade.py": "def shade():\n    return 'dark'\n"}, "Add the shade")
        if reviewed:
            project.review(wt, head, "M")
        else:
            plan = project.folder(None, SLUG) / "Plan.md"
            put(plan, "---\ntype: plan\nspec: Spec.md\n---\n\n# Plan\n\n### Task 1: Build it\n")
            write_ledger(wt, plan, "# Ledger\nTask 1: complete (tests green)\n")
        return project, wt, head

    def squash_onto(self, project: Project, wt: Path, tree_of: str, parent: str) -> str:
        sha = project.git(wt, "commit-tree", f"{tree_of}^{{tree}}", "-p", parent, "-m", "Squash the feature")
        project.git(wt, "reset", "-q", "--hard", sha)
        return sha

    def check(self, project: Project, wt: Path) -> dict:
        code, out = project.merge_check(wt)
        self.assertEqual(code, 0, out)
        self.assertIn(out.get("merge"), ("auto", "human"), out)
        return out

    def test_flow3_squash_after_review(self) -> None:
        """F3: a squashed branch merges `auto`; a squash that reverts a new `main` commit or adds a line waits; a
        human path stays; no reviewed head. O9, O10, O11, O12, O13."""
        with self.subTest(oracle=9):
            project, wt, reviewed = self.feature()
            self.squash_onto(project, wt, reviewed, MAIN)
            self.assertEqual(project.git(wt, "rev-list", "--count", f"{MAIN}..HEAD"), "1")
            out = self.check(project, wt)
            self.assertEqual(reasons(out, "unreviewed"), [], out)
            self.assertEqual(reasons(out, "dropped"), [], out)
            self.assertIs(out.get("reviewed_range"), True, out)
            self.assertEqual(out.get("merge"), "auto", out)
            self.assertEqual(out.get("reasons"), [], out)

        with self.subTest(oracle=10):
            project, wt, reviewed = self.feature()
            main_commit = project.advance_main({"src/billing.py": "RATE = 3\n"}, "Add billing on main")
            project.git(wt, "fetch", "-q", "origin")
            self.assertEqual(project.git(wt, "rev-parse", MAIN), main_commit)
            squash = self.squash_onto(project, wt, reviewed, main_commit)
            out = self.check(project, wt)
            self.assertTrue(reasons(out, "unreviewed"), out)
            self.assertTrue([item for item in reasons(out, "unreviewed") if same_sha(item.get("commit"), squash)],
                            out)
            self.assertIs(out.get("reviewed_range"), False, out)
            self.assertEqual(out.get("merge"), "human", out)

        with self.subTest(oracle=11):
            project, wt, _ = self.feature()
            project.git(wt, "reset", "-q", "--soft", MAIN)
            put(wt / "src" / "app.py", APP_FEATURE + "\n\ndef tint():\n    return 'pale'\n")
            project.git(wt, "add", "src/app.py")
            project.git(wt, "commit", "-q", "-m", "Squash the feature with one more line")
            squash = project.head(wt)
            out = self.check(project, wt)
            self.assertTrue([item for item in reasons(out, "unreviewed") if same_sha(item.get("commit"), squash)],
                            out)
            self.assertIs(out.get("reviewed_range"), False, out)
            self.assertEqual(out.get("merge"), "human", out)

        with self.subTest(oracle=12):
            project, wt, reviewed = self.feature(config_text(merge_human_paths=["src/auth/*"]),
                                                 code={"src/auth/token.py": "def refresh(token):\n    return token\n"})
            self.squash_onto(project, wt, reviewed, MAIN)
            out = self.check(project, wt)
            found = reasons(out, "human-path")
            self.assertIn(("src/auth/token.py", "src/auth/*"), [(item.get("path"), item.get("pattern"))
                                                                 for item in found], out)
            self.assertEqual(reasons(out, "unreviewed"), [], out)
            self.assertEqual(reasons(out, "dropped"), [], out)
            self.assertEqual(out.get("merge"), "human", out)
            self.assertIs(out.get("reviewed_range"), True, out)

        with self.subTest(oracle=13):
            project, wt, _ = self.feature(reviewed=False)
            out = self.check(project, wt)
            self.assertTrue(reasons(out, "no-review"), out)
            self.assertIs(out.get("reviewed_range"), False, out)


if __name__ == "__main__":
    unittest.main()
