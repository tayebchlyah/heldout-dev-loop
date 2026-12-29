"""`push`: the Stage 7 push of the checked-out feature branch, plain or lease, nothing else."""

from __future__ import annotations

import argparse
import subprocess

from devloop import emit


def run(repo: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)


def value(repo: str, *args: str) -> str | None:
    result = run(repo, *args)
    return result.stdout.strip() if result.returncode == 0 else None


def refuse(error: str, branch: str | None) -> int:
    return emit({"pushed": False, "error": error, "branch": branch}, 1)


def cmd_push(args: argparse.Namespace) -> int:
    repo = args.repo
    if value(repo, "rev-parse", "--git-dir") is None:
        return refuse("not-a-repo", None)
    ref = value(repo, "symbolic-ref", "--quiet", "HEAD") or ""
    branch = ref.removeprefix("refs/heads/") if ref.startswith("refs/heads/") else None
    if not branch or "/" not in branch:
        return refuse("not-a-feature-branch", branch)
    remote = value(repo, "config", f"branch.{branch}.remote") or "origin"
    if remote.startswith("-"):
        return refuse("invalid-remote", branch)
    merge = value(repo, "config", f"branch.{branch}.merge")
    refspec = f"HEAD:refs/heads/{branch}"
    if args.lease:
        if not merge:
            return refuse("no-upstream", branch)
        if merge != f"refs/heads/{branch}":
            return refuse("upstream-mismatch", branch)
        argv = ["push", "--no-follow-tags", "--force-with-lease", "--force-if-includes", remote, refspec]
    else:
        argv = ["push", "--no-follow-tags", *([] if merge else ["-u"]), remote, refspec]
    result = run(repo, *argv)
    if result.returncode != 0:
        tail = "\n".join(result.stderr.splitlines()[-20:])
        return emit({"pushed": False, "error": "push-failed", "exit": result.returncode, "stderr": tail}, 1)
    head = value(repo, "rev-parse", "HEAD")
    return emit({"pushed": True, "branch": branch, "remote": remote, "mode": "lease" if args.lease else "plain",
                 "head": head}, 0)
