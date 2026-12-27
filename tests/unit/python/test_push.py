#!/usr/bin/env python3
"""Tests for `devloop.py push`: plain and lease argv, remote choice, refusals, push failure, linked worktree."""

from __future__ import annotations

import os
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_devloop import Sandbox, git, put, run_cli  # noqa: E402


class PushTests(Sandbox):
    def push(self, *args: str, cwd: Path | None = None) -> tuple[int, dict]:
        return run_cli("push", *args, cwd=cwd or self.repo, env=self.env)

    def remote_refs(self, bare: Path | None = None) -> str:
        return git(self.repo, "ls-remote", str(bare or self.origin))

    def head(self, cwd: Path | None = None) -> str:
        return git(cwd or self.repo, "rev-parse", "HEAD").strip()

    def remote_sha(self, ref: str, bare: Path | None = None) -> str:
        out = git(self.repo, "ls-remote", str(bare or self.origin), ref).split()
        return out[0] if out else ""

    def branch(self, name: str, *start: str) -> None:
        git(self.repo, "checkout", "-q", "-b", name, *start)
        self.commit(self.repo, f"{name.replace('/', '-')}.txt", "work\n")

    def hook(self, body: str) -> None:
        path = self.repo / ".git" / "hooks" / "pre-push"
        put(path, "#!/bin/sh\n" + body)
        os.chmod(path, 0o755)

    def assert_refused(self, args: tuple[str, ...], error: str, branch: str | None) -> None:
        before = self.remote_refs()
        code, payload = self.push(*args)
        self.assertEqual(code, 1, payload)
        self.assertEqual(payload, {"pushed": False, "error": error, "branch": branch})
        self.assertEqual(self.remote_refs(), before)

    def test_first_push_sets_the_upstream(self) -> None:
        self.branch("fix/a")
        code, payload = self.push()
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload, {"pushed": True, "branch": "fix/a", "remote": "origin", "mode": "plain",
                                   "head": self.head()})
        self.assertEqual(self.remote_sha("refs/heads/fix/a"), self.head())
        self.assertEqual(git(self.repo, "rev-parse", "--abbrev-ref", "fix/a@{upstream}").strip(), "origin/fix/a")

    def test_the_upstream_remote_wins(self) -> None:
        fork = self.root / "fork.git"
        git(self.root, "init", "-q", "--bare", str(fork))
        git(self.repo, "remote", "add", "fork", str(fork))
        self.branch("fix/b")
        git(self.repo, "config", "branch.fix/b.remote", "fork")
        git(self.repo, "config", "branch.fix/b.merge", "refs/heads/fix/b")
        code, payload = self.push()
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["remote"], "fork")
        self.assertEqual(self.remote_sha("refs/heads/fix/b", fork), self.head())
        self.assertEqual(self.remote_sha("refs/heads/fix/b"), "")

    def test_option_like_remote_is_refused_before_push(self) -> None:
        self.branch("fix/a")
        git(self.repo, "config", "branch.fix/a.merge", "refs/heads/fix/a")
        self.env["GIT_ALLOW_PROTOCOL"] = "file"
        git(self.repo, "config", f"url.{self.origin}.insteadOf", "HEAD:refs/heads/fix/a")
        self.hook("touch push-started\n")
        for remote, args in (("-n", ()), ("--dry-run", ("--lease",))):
            with self.subTest(remote=remote, args=args):
                git(self.repo, "config", "--", "branch.fix/a.remote", remote)
                self.assert_refused(args, "invalid-remote", "fix/a")
                self.assertFalse((self.repo / "push-started").exists())

    def test_follow_tags_pushes_no_tag(self) -> None:
        self.branch("fix/a")
        git(self.repo, "config", "push.followTags", "true")
        git(self.repo, "tag", "-a", "v9.9.9", "-m", "t")
        code, payload = self.push()
        self.assertEqual(code, 0, payload)
        self.assertEqual(git(self.repo, "ls-remote", "--tags", str(self.origin)), "")

    def test_a_remote_push_refspec_does_not_widen(self) -> None:
        main_before = self.remote_sha("refs/heads/main")
        git(self.repo, "config", "remote.origin.push", "refs/heads/*:refs/heads/*")
        self.commit(self.repo, "ahead.txt", "ahead\n")
        self.branch("fix/a")
        code, payload = self.push()
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.remote_sha("refs/heads/main"), main_before)
        self.assertEqual(self.remote_sha("refs/heads/fix/a"), self.head())

    def test_lease_push_after_a_rebase(self) -> None:
        self.branch("fix/a")
        self.assertEqual(self.push()[0], 0)
        git(self.repo, "commit", "-q", "--amend", "-m", "x")
        code, payload = self.push("--lease")
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["mode"], "lease")
        self.assertEqual(self.remote_sha("refs/heads/fix/a"), self.head())

    def lease_after_a_remote_commit(self, fetch: bool) -> None:
        self.branch("fix/a")
        self.assertEqual(self.push()[0], 0)
        clone = self.root / "clone"
        git(self.root, "clone", "-q", "-b", "fix/a", str(self.origin), str(clone))
        self.commit(clone, "theirs.txt", "theirs\n")
        git(clone, "push", "-q", "origin", "HEAD:refs/heads/fix/a")
        theirs = self.head(clone)
        shutil.rmtree(clone)
        if fetch:
            git(self.repo, "fetch", "-q", "origin")
        git(self.repo, "commit", "-q", "--amend", "-m", "mine")
        code, payload = self.push("--lease")
        self.assertEqual(code, 1, payload)
        self.assertEqual(payload["error"], "push-failed")
        self.assertIsInstance(payload["exit"], int)
        self.assertNotEqual(payload["exit"], 0)
        self.assertIsInstance(payload["stderr"], str)
        self.assertEqual(self.remote_sha("refs/heads/fix/a"), theirs)

    def test_lease_refuses_a_remote_commit_with_a_stale_tracking_ref(self) -> None:
        self.lease_after_a_remote_commit(fetch=False)

    def test_lease_refuses_a_fetched_remote_commit_it_does_not_include(self) -> None:
        self.lease_after_a_remote_commit(fetch=True)

    def assert_not_feature(self, cases: list[tuple[str | None, str | None]]) -> None:
        for start, expected in cases:
            git(self.repo, "checkout", "-q", "main")
            if start is None:
                git(self.repo, "checkout", "-q", "--detach")
            elif start != "main":
                git(self.repo, "checkout", "-q", "-B", start)
            for args in ((), ("--lease",)):
                with self.subTest(branch=start, args=args):
                    self.assert_refused(args, "not-a-feature-branch", expected)

    def test_main_and_master_are_refused(self) -> None:
        self.assert_not_feature([("main", "main"), ("master", "master")])

    def test_a_plain_name_and_a_detached_head_are_refused(self) -> None:
        self.assert_not_feature([("topic", "topic"), (None, None)])

    def test_a_tag_named_like_main_does_not_hide_the_branch(self) -> None:
        git(self.repo, "tag", "main")
        self.assert_refused((), "not-a-feature-branch", "main")

    def test_a_tag_named_like_the_branch_pushes_the_plain_branch(self) -> None:
        self.branch("feat/x")
        git(self.repo, "tag", "feat/x")
        code, payload = self.push()
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["branch"], "feat/x")
        self.assertEqual(self.remote_sha("refs/heads/feat/x"), self.head())
        self.assertEqual(self.remote_sha("refs/heads/heads/feat/x"), "")

    def test_lease_needs_a_matching_upstream(self) -> None:
        self.branch("fix/a")
        self.assert_refused(("--lease",), "no-upstream", "fix/a")
        self.branch("fix/c")
        git(self.repo, "config", "branch.fix/c.remote", "origin")
        git(self.repo, "config", "branch.fix/c.merge", "refs/heads/other")
        self.assert_refused(("--lease",), "upstream-mismatch", "fix/c")

    def test_usage_errors_exit_2(self) -> None:
        self.branch("fix/a")
        for args in (("origin", "main"), ("--tags",), ("fix/a",)):
            with self.subTest(args=args):
                code, payload = self.push(*args)
                self.assertEqual(code, 2, payload)
                self.assertIn("error", payload)
        self.assertEqual(self.remote_sha("refs/heads/fix/a"), "")

    def test_not_a_repo(self) -> None:
        empty = self.root / "empty"
        empty.mkdir()
        code, payload = self.push("--repo", str(empty), cwd=empty)
        self.assertEqual(code, 1, payload)
        self.assertEqual(payload, {"pushed": False, "error": "not-a-repo", "branch": None})

    def test_a_branch_tracking_main_pushes_only_itself(self) -> None:
        main_before = self.remote_sha("refs/heads/main")
        self.branch("fix/t", "origin/main")
        code, payload = self.push()
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.remote_sha("refs/heads/fix/t"), self.head())
        self.assertEqual(self.remote_sha("refs/heads/main"), main_before)
        self.assertEqual(git(self.repo, "rev-parse", "--abbrev-ref", "fix/t@{upstream}").strip(), "origin/main")
        self.assert_refused(("--lease",), "upstream-mismatch", "fix/t")

    def test_hook_output_keeps_one_json_object(self) -> None:
        self.branch("fix/a")
        self.hook("echo noise\nexit 0\n")
        code, payload = self.push()
        self.assertEqual(code, 0, payload)

    def test_repo_option_pushes_a_linked_worktree(self) -> None:
        wt = self.root / "wt"
        git(self.repo, "worktree", "add", "-q", "-b", "feat/wt", str(wt), "main")
        self.commit(wt, "wt.txt", "wt\n")
        code, payload = self.push("--repo", str(wt))
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["branch"], "feat/wt")
        self.assertEqual(self.remote_sha("refs/heads/feat/wt"), self.head(wt))

    def test_failure_keeps_the_last_20_stderr_lines(self) -> None:
        self.branch("fix/a")
        self.hook("i=1\nwhile [ $i -le 50 ]; do echo \"line $i\" >&2; i=$((i+1)); done\nexit 1\n")
        code, payload = self.push()
        self.assertEqual(code, 1, payload)
        self.assertEqual(payload["error"], "push-failed")
        lines = payload["stderr"].splitlines()
        self.assertEqual(len(lines), 20)
        self.assertIn("line 50", lines)
        self.assertNotIn("line 1", lines)
        self.assertEqual(self.remote_sha("refs/heads/fix/a"), "")


if __name__ == "__main__":
    unittest.main()
