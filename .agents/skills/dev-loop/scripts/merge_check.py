"""`merge-check`: the Stage 7 merge decision, auto or human, with its reasons."""

from __future__ import annotations

import argparse
import collections
import fnmatch
import json
import os
import re
import subprocess
import unicodedata
from pathlib import Path

import devloop
from devloop import emit, find_plan, frontmatter, git, specs
from notes_path import NotesPathError, main_ref, resolve
from seal.skills import listed_names, skill_roots
from security_skill import audit_exempt_ok
from status import branch_pattern, feature_slug, names_branch, rebasing
import source_dirs


TEST_OR_DOC_NAMES = ("test_*.py", "*_test.py", "*_test.go", "*.test.*", "*.spec.*", "README.md", "CHANGELOG.md")
CONFIG_TYPES = (".yml", ".yaml", ".json", ".toml", ".ini", ".cfg", ".conf")
DOC_TYPES = (".md", ".rst", ".txt", ".adoc", ".png", ".jpg", ".jpeg", ".gif", ".svg")
HARNESS_NAMES = (".claude", ".codex", ".dev-loop", ".mcp.json")
CI_FOLDERS = (".github/workflows", ".github/actions", ".github/rulesets")


def apfs_fold(path: str) -> str:
    return unicodedata.normalize("NFD", path).casefold()


def is_harness_config(path: str) -> bool:
    parts = apfs_fold(path).split("/")
    return (any(p in HARNESS_NAMES for p in parts) or parts[-1] == ".agents"
            or any(a == ".agents" and b == "skills" for a, b in zip(parts, parts[1:])))


def is_ci_config(path: str) -> bool:
    path = apfs_fold(path)
    return any(path == f or path.startswith(f"{f}/") for f in CI_FOLDERS)


def slug_branches(repo: Path, slug: str) -> list[str]:
    names = (git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads") or "").splitlines()
    pattern = branch_pattern(repo, slug)
    return sorted(n for n in names if names_branch(n, pattern))


def branch_worktree(repo: Path, branch: str) -> Path | None:
    worktree: Path | None = None
    for line in (git(repo, "worktree", "list", "--porcelain") or "").splitlines():
        if line.startswith("worktree "):
            worktree = Path(line[len("worktree "):])
        elif line == f"branch refs/heads/{branch}" or (line == "detached" and worktree
                                                         and rebasing(worktree) == branch):
            return worktree
    return None


def is_test_or_doc(path: str) -> bool:
    """In order: a folder `.github`: code. A folder `tests` or `test`: test. A config file type: code. A folder
    `docs` and a doc file type: doc. A test or doc file name: test or doc. Else code, kit Markdown too: it is
    behaviour. Folder matches are case-sensitive, file types are not."""
    *dirs, name = path.split("/")
    if ".github" in dirs:
        return False
    if {"tests", "test"} & set(dirs):
        return True
    if name.lower().endswith(CONFIG_TYPES):
        return False
    if "docs" in dirs and name.lower().endswith(DOC_TYPES):
        return True
    return any(fnmatch.fnmatchcase(name, p) for p in TEST_OR_DOC_NAMES)


def read_config(repo: Path, rev: str) -> dict | None:
    """`dev-loop.json` at `rev` as an object, or None when absent, not JSON or not an object."""
    try:  # Bytes: a copy that is not UTF-8 does not parse (UnicodeDecodeError is a ValueError).
        config = json.loads(subprocess.run(["git", "-C", str(repo), "show", f"{rev}:dev-loop.json"],
                                           capture_output=True, check=True).stdout)
    except (subprocess.CalledProcessError, ValueError):
        return None
    return config if isinstance(config, dict) else None


MERGE_VALUES = ("auto", "human")


ABSENT = object()


TRUSTED_DEFAULTS = {"merge": "auto", "merge_human_paths": [], "file_size_exempt": [], "commands": None,
                    "walled_skills": [], "source_dirs": ABSENT, "test_time": ABSENT, "inert_paths": [], "audit_exempt": []}


def trusted_values(config: dict) -> dict:
    return {k: config.get(k, default) for k, default in TRUSTED_DEFAULTS.items()}


def config_shape_ok(config: dict) -> bool:
    """A known `merge`, and `merge_human_paths` items non-empty after strip and not ending in `/` (a directory
    pattern never matches under fnmatchcase: write `src/auth/*`)."""
    paths = config.get("merge_human_paths", [])
    return (config.get("merge", "auto") in MERGE_VALUES and isinstance(paths, list)
            and ("source_dirs" not in config or source_dirs.validate(config["source_dirs"]) is None)
            and all(isinstance(p, str) and p.strip() and not p.endswith("/") for p in paths))


class GitFailed(Exception):
    """A git call failed (fail closed): `merge-check` exits 1 with `error`, `release-check` counts a code change."""


def git_out(repo: Path, *args: str) -> str:
    """Like `git`, for merge-check: a failure raises GitFailed instead of reading as empty, and bytes that are not
    UTF-8 (a branch path name) read as U+FFFD instead of crashing."""
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if result.returncode != 0:
        raise GitFailed(f"git {' '.join(args)} failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout.decode(errors="replace")


def changed_paths(repo: Path, *revs: str) -> list[str]:
    """`git diff --name-only --no-renames`, sorted: a rename counts as both paths. `--ignore-submodules=none`: a
    `.gitmodules` or user `ignore = all` cannot hide a submodule pointer move."""
    out = git_out(repo, "diff", "--name-only", "--no-renames", "--ignore-submodules=none", "--no-relative", "-z", *revs)
    return sorted(p for p in out.split("\0") if p)


DIFF_FLAGS = ("--no-ext-diff", "--no-textconv", "--no-color", "--no-renames", "--ignore-submodules=none", "--no-relative", "-a")


def diff_patch_id(repo: Path, *revs: str) -> str | None:
    diff = subprocess.run(["git", "-C", str(repo), "diff", *DIFF_FLAGS, *revs], capture_output=True)
    if diff.returncode != 0:
        return None
    out = subprocess.run(["git", "-C", str(repo), "patch-id", "--verbatim"], input=diff.stdout,
                         capture_output=True)
    if out.returncode != 0:
        return None
    return out.stdout.split()[0].decode() if out.stdout.split() else ""


def patch_id(repo: Path, commit: str) -> str | None:
    return diff_patch_id(repo, f"{commit}^1", commit)


def mode_changes(repo: Path, *revs: str) -> list[tuple[str, str, str]] | None:
    raw = subprocess.run(["git", "-C", str(repo), "diff", "--raw", "-z", *DIFF_FLAGS, *revs], capture_output=True)
    if raw.returncode != 0:
        return None
    parts = raw.stdout.decode(errors="surrogateescape").split("\0")
    return sorted((path, meta.split()[0], meta.split()[1])
                  for meta, path in zip(parts[0::2], parts[1::2]) if meta)


def range_matches(repo: Path, ref: str, head: str, reviewed: str) -> bool:
    landing = diff_patch_id(repo, f"{ref}...{head}")
    if not landing or landing != diff_patch_id(repo, f"{ref}...{reviewed}"):
        return False
    modes = mode_changes(repo, f"{ref}...{head}")
    return modes is not None and modes == mode_changes(repo, f"{ref}...{reviewed}")


def reviewed_head(worktree: Path | None, notes: Path, spec: Path | None) -> str | None:
    """The sha of the last `Feature gate: green at` ledger line (Tracks M and L), else of the `review-done` marker."""
    if worktree is None:
        return None
    if spec is not None:
        plan = find_plan(notes, spec)
        ledger = devloop.ledger(worktree, plan) if plan else None
        found = re.findall(r"^Feature gate: green at (\S+)", ledger.read_text(errors="replace"), re.MULTILINE) \
            if ledger and ledger.is_file() else []
        return found[-1] if found else None
    git_dir = git(worktree, "rev-parse", "--absolute-git-dir")
    marker = Path(git_dir) / "dev-loop" / "review-done" if git_dir else None
    lines = marker.read_text(errors="replace").splitlines() if marker and marker.is_file() else []
    return (lines[0].strip() or None) if lines else None


def cmd_merge_check(args: argparse.Namespace) -> int:
    try:
        return merge_check(args)
    except GitFailed as exc:
        return emit({"error": str(exc)}, 1)


def merge_check(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    slug = args.feature.lower() if args.feature else None
    worktree: Path | None
    if slug is None:
        top = git(repo, "rev-parse", "--show-toplevel")
        branch = git(repo, "symbolic-ref", "--short", "-q", "HEAD") or ""
        if not top or "/" not in branch:
            return emit({"error": "no feature: run merge-check on a feature branch or pass --feature"}, 1)
        worktree, slug = Path(top), feature_slug(repo, branch.rsplit("/", 1)[1])
    else:
        branches = slug_branches(repo, slug)
        if not branches:
            return emit({"error": f"no feature {slug}: no branch <prefix>/{slug}"}, 1)
        if len(branches) > 1:
            return emit({"error": f"feature {slug} matches more than one branch: {', '.join(branches)}"}, 1)
        branch = branches[0]
        worktree = branch_worktree(repo, branch)
    head = (git_out(worktree, "rev-parse", "HEAD") if worktree
            else git_out(repo, "rev-parse", f"refs/heads/{branch}")).strip()
    try:
        notes = resolve(repo, os.environ, Path.home())
    except NotesPathError as exc:
        return emit({"error": str(exc)}, 1)
    matches = [path for name, path in specs(notes) if name == slug]
    spec = matches[-1] if matches else None
    track = (frontmatter(spec).get("track") or None) if spec else "S"
    ref = main_ref(repo)
    if ref is None:
        return emit({"error": "no refs/remotes/origin/main and no refs/heads/main"}, 1)

    reasons: list[dict] = []
    config = read_config(repo, ref)
    if config is not None and not config_shape_ok(config):
        config = None  # Fail closed: an unknown value must not merge without a human.
    if config is None:
        reasons.append({"reason": "config-unreadable"})
    elif config.get("merge") == "human":
        reasons.append({"reason": "merge-human"})
    if (track or "").upper() == "L":
        reasons.append({"reason": "track-l"})
    landing_paths = changed_paths(repo, f"{ref}...{head}")
    if config is not None:
        patterns = config.get("merge_human_paths", [])
        for path in landing_paths:
            pattern = next((p for p in patterns if fnmatch.fnmatchcase(path, p)
                            or fnmatch.fnmatchcase(apfs_fold(path), apfs_fold(p))), None)
            if pattern is not None:
                reasons.append({"reason": "human-path", "path": path, "pattern": pattern})
        head_config = read_config(repo, head)
        if head_config is None or trusted_values(head_config) != trusted_values(config):
            reasons.append({"reason": "config-changed"})
        if (head_config or {}).get("audit_exempt", []) != config.get("audit_exempt", []):
            reasons.append({"reason": "audit-exempt", "key": "audit_exempt"})
        exempt = config.get("audit_exempt", [])
        if audit_exempt_ok(exempt):
            reasons.extend({"reason": "audit-exempt", "path": p} for p in landing_paths
                           if any(fnmatch.fnmatchcase(p, glob) for glob in exempt))
        roots = [apfs_fold(root) for name in listed_names(config) for root in skill_roots(repo, ref, name)]
        reasons.extend({"reason": "walled-skill", "path": p} for p in landing_paths
                       if any(apfs_fold(p) == root or apfs_fold(p).startswith(f"{root}/") for root in roots))
    reasons.extend({"reason": "harness-config", "path": p} for p in landing_paths if is_harness_config(p))
    reasons.extend({"reason": "ci-config", "path": p} for p in landing_paths if is_ci_config(p))
    import ratchet

    reasons.extend({"reason": "test-time-waived", "commit": w["commit"], "waiver": w["reason"]}
                   for w in ratchet.waivers(repo, ref, head))
    slow = ratchet.slow_marked(repo, ref, head)
    if slow:
        reasons.append({"reason": "slow-marked", "ids": slow})

    reviewed = reviewed_head(worktree, notes, spec)
    # Only a sha counts, resolved to the full sha in the feature worktree: a ref name would follow later commits.
    if reviewed is not None:
        reviewed = git(worktree, "rev-parse", "--verify", "-q", f"{reviewed}^{{commit}}") \
            if re.fullmatch(r"[0-9a-f]{7,40}", reviewed) else None
    minor: list[dict] = []
    reviewed_range = reviewed is not None and range_matches(repo, ref, head, reviewed)
    if reviewed is None:
        reasons.append({"reason": "no-review"})
    elif not reviewed_range:
        base = git(repo, "merge-base", reviewed, ref)
        reviewed_pids = {c: patch_id(repo, c) for c in
                         git_out(repo, "rev-list", "--reverse", f"{base}..{reviewed}" if base else reviewed).split()}
        left = collections.Counter(p for p in reviewed_pids.values() if p)
        landing: collections.Counter[str | None] = collections.Counter()
        for commit in git_out(repo, "rev-list", "--reverse", f"{ref}..{head}").split():
            pid = patch_id(repo, commit)
            landing[pid] += 1
            if pid == "":
                continue
            if pid is not None and left[pid] > 0:
                left[pid] -= 1
                continue
            if pid is None:  # Fail closed: a diff git cannot compute is unreviewed, whatever its paths.
                try:
                    paths = changed_paths(repo, f"{commit}^1", commit)
                except GitFailed:
                    paths = []
                reasons.append({"reason": "unreviewed", "commit": commit, "paths": paths})
                continue
            paths = changed_paths(repo, f"{commit}^1", commit)
            code = [p for p in paths if not is_test_or_doc(p)]
            if code:
                reasons.append({"reason": "unreviewed", "commit": commit, "paths": code})
            else:
                minor.append({"commit": commit, "paths": paths})
        # `git cherry` marks `-` a reviewed commit main already holds: dropping it in a rebase is fine.
        cherry_out = git_out(repo, "cherry", ref, reviewed, *([base] if base else []))
        upstream = {line[2:] for line in cherry_out.splitlines() if line.startswith("- ")}
        for commit, pid in reviewed_pids.items():
            if not pid:
                continue
            if landing[pid] > 0:
                landing[pid] -= 1
            elif commit not in upstream:
                reasons.append({"reason": "dropped", "commit": commit})
    return emit({"merge": "human" if reasons else "auto", "reasons": reasons, "reviewed": reviewed,
                 "head": head, "branch": branch, "unreviewed_minor": minor, "reviewed_range": reviewed_range, "feature": slug, "track": track}, 0)
