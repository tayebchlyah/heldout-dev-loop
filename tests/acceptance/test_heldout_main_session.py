#!/usr/bin/env python3
"""Held-out tests of the Claude main session in a walled feature worktree (spec: Held-out Wall Main Session).

Fixture and seams: `heldout_main_session_support.py`.
"""

from __future__ import annotations

import shutil
import unittest

from heldout_main_session_support import (
    COMMIT_WITH_SUITE_PATH, HEADER_TABLE, MAIN_RUN_LINE, NOT_RUN_CALLS, OTHER_TEXT, READ_LINE, RUN_CALLS,
    SEARCH_DENIED, SEARCH_LINE, SEARCH_OPEN, SUITE_FILE, ALLOW_STUB, Project, bash, put, quoted, read_set, stub_cli,
)


class BeforeTheReviewTableTests(Project):
    def test_o1_to_o4_main_session_in_a_feature_worktree_before_the_review_table(self) -> None:
        """O1, O2, O3, O4: cwd `wt`, no review table. The read set gives the read line, other text that names the
        suite is no read, a repo-wide search gives the search line, the run set gives the main run line, other
        commands run."""
        def run(call):
            return self.claude(call, self.wt)

        self.expect("O1", self.batch(read_set(self.wt), run), READ_LINE)
        self.expect("O2", self.batch(OTHER_TEXT, run), None)
        self.expect("O3", self.batch(SEARCH_DENIED, run), SEARCH_LINE)
        self.expect("O3", self.batch(SEARCH_OPEN, run), None)
        self.expect("O4", self.batch(RUN_CALLS, run), MAIN_RUN_LINE)
        self.expect("O4", self.batch(NOT_RUN_CALLS, run), None)


class ReviewTableTests(Project):
    def test_o5_o6_only_a_review_table_opens_the_wall(self) -> None:
        """O6: `review-done` alone, or `review/notes.txt` alone, keeps O1 and O4. O5: after `review-save
        --reviewer code-review` with a header-only table, every call of O1, O3 and O4 gives exit 0, and a `Write`
        of the suite file still gives exit 2."""
        marker = self.git_dir(self.wt) / "dev-loop"
        out = self.review_save(self.wt, "--done")
        self.assertTrue((marker / "review-done").is_file(), out)
        self.expect_main_session_walled("O6", self.wt, where="review-done only")
        (marker / "review-done").unlink()

        put(marker / "review" / "notes.txt", HEADER_TABLE)
        self.expect_main_session_walled("O6", self.wt, where="review/notes.txt only")
        shutil.rmtree(marker / "review")

        self.after(self.wt)
        self.expect_main_session_open("O5", self.wt, where="after the review table")
        write = self.claude(("Write", {"file_path": str(self.wt / SUITE_FILE), "content": "x = 1\n"}), self.wt)
        self.assertEqual(write.returncode, 2, write.stdout + write.stderr)


class MidRebaseTests(Project):
    def test_o9_a_feature_worktree_mid_rebase_stays_walled(self) -> None:
        """O9: cwd `wt` stopped on a rebase conflict (detached, `head-name` `refs/heads/feat/x`), no review table:
        O1 and O4 hold."""
        side = self.worktree("side", "side-work")
        self.commit(side, {"docs/plan.md": "# Plan\n\nThe side line.\n"}, "Side plan")
        self.commit(self.wt, {"docs/plan.md": "# Plan\n\nThe feature line.\n"}, "Feature plan")
        rebase = self.git(self.wt, "rebase", "side-work", check=False)
        git_dir = self.git_dir(self.wt)
        self.assertTrue((git_dir / "rebase-merge").is_dir() or (git_dir / "rebase-apply").is_dir(), rebase)
        head_name = next(p for p in (git_dir / "rebase-merge" / "head-name", git_dir / "rebase-apply" / "head-name")
                         if p.is_file())
        self.assertEqual(head_name.read_text().strip(), "refs/heads/feat/x")
        self.assertEqual(self.git(self.wt, "symbolic-ref", "-q", "HEAD", check=False), "")
        self.expect_main_session_walled("O9", self.wt, where="mid-rebase")


class CliCopyTests(Project):
    def test_o15_o16_the_wall_uses_the_main_checkout_cli_and_suite(self) -> None:
        """O15: the kit CLI at the `wt` top replaced by a script that allows every call: O1 holds, with
        `$CLAUDE_PROJECT_DIR` the main checkout and with `$CLAUDE_PROJECT_DIR` `wt`. O16: cwd `wt`,
        `$CLAUDE_PROJECT_DIR` the main checkout: `cat` and `Read` of the main checkout suite file give the read
        line."""
        stub_cli(self.wt, ALLOW_STUB)
        for where, project_dir in (("EnterWorktree session", self.main), ("session started in wt", self.wt)):
            def run(call, project_dir=project_dir):
                return self.claude(call, self.wt, project_dir=project_dir)

            self.expect("O15", self.batch(read_set(self.wt), run), READ_LINE, where)

        main_suite = self.main / SUITE_FILE
        calls = [bash(f"cat {quoted(main_suite)}"), ("Read", {"file_path": str(main_suite)})]
        self.expect("O16", self.batch(calls, lambda call: self.claude(call, self.wt)), READ_LINE)


class TrackSFlowTests(Project):
    def test_f1_track_s_main_session_reads_and_runs_only_after_the_review_table(self) -> None:
        """F1: a Track S fix worktree in Stage 5: the main session's `grep -rn` on the suite and its `make
        acceptance` are denied, a `git commit` with a suite path in its message is allowed. The review wave saves
        a table; then the main session reads a test and runs the suite."""
        fix = self.worktree("fix", "fix/make-off-by-one")

        def run(call):
            return self.claude(call, fix)

        grep = self.claude(bash("grep -rn make tests/acceptance"), fix)
        self.assertEqual(grep.returncode, 2, grep.stdout + grep.stderr)
        self.assertIn(grep.stderr.strip(), (READ_LINE, SEARCH_LINE))
        self.expect("F1 Stage 5", self.batch([bash("make acceptance")], run), MAIN_RUN_LINE)
        self.expect("F1 Stage 5", self.batch([bash(COMMIT_WITH_SUITE_PATH)], run), None)

        self.after(fix)
        calls = [("Read", {"file_path": str(fix / SUITE_FILE)}), bash(f"cat {SUITE_FILE}"), bash("make acceptance"),
                 bash("grep -rn make tests/acceptance")]
        self.expect("F1 Stage 6", self.batch(calls, run), None)


if __name__ == "__main__":
    unittest.main()
