"""Scope and coverage of a unit audit: the paths the audit plans, and the paths it must have reviewed.

`entries` is `size.tree(top, commit)`. `outside` is what the audit leaves out: test and doc files of a test folder,
and unchanged kit copies. No path of a harness folder is a test or a document, and a skill named `test` or `tests` is
no test folder. `coverage` returns `(unreviewed, not_reviewed)`: paths that need a review, and code allowed
without one. `reviewed` maps a path to the blob id reviewed, `skipped` a skip reason to its paths. `overflow`: upstream
counted more `doc`, `not code` or `lockfile` files than it lists.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import subprocess
from pathlib import Path

import merge_check
import release
import security_skill
import size

CODE_LIMIT = 32000
SKIP_REASONS = ("doc", "not code", "lockfile")
FILE_MODES = ("100644", "100755")
LINK = "120000"
SUBMODULE = "160000"
HARNESS_FOLDERS = {".claude", ".codex", ".agents", ".dev-loop"}
TEST_FOLDERS = {"test", "tests"}


def test_folders(path: str) -> list[str]:
    dirs = path.split("/")[:-1]
    return [d for parent, d in zip(["", *dirs], dirs) if not (d in TEST_FOLDERS and parent == "skills")]


def is_test_or_doc(path: str) -> bool:
    if HARNESS_FOLDERS & set(merge_check.apfs_fold(path).split("/")[:-1]):
        return False
    return merge_check.is_test_or_doc("/".join([*test_folders(path), path.split("/")[-1]]))


def outside(top: Path, commit: str, entries: dict) -> set[str]:
    found = {p for p in entries
             if entries[p][0] != SUBMODULE and TEST_FOLDERS & set(test_folders(p)) and is_test_or_doc(p)}
    manifest = release.manifest_at(top, commit)
    files = manifest.get("files") if manifest else None
    if not isinstance(files, dict):
        return found
    kit = [p for p in files
           if p.startswith(release.KIT_ROOTS) and p in entries and entries[p][0] in (*FILE_MODES, LINK)]
    data = blobs(top, [entries[p][1] for p in kit])
    for path in kit:
        mode, blob, _ = entries[path]
        actual = f"link:{os.fsdecode(data[blob])}" if mode == LINK else f"sha256:{hashlib.sha256(data[blob]).hexdigest()}"
        if files[path] == actual:
            found.add(path)
    return found


def blobs(top: Path, ids: list[str]) -> dict[str, bytes]:
    result = subprocess.run(["git", "-C", str(top), "cat-file", "--batch"],
                            input="".join(f"{i}\n" for i in ids).encode(), capture_output=True)
    if result.returncode != 0:
        raise size.GitError(f"git cat-file --batch failed: {os.fsdecode(result.stderr).strip()}")
    data, at = {}, 0
    for obj in ids:
        end = result.stdout.index(b"\n", at)
        header = result.stdout[at:end].split()
        if len(header) != 3:
            raise size.GitError(f"git cat-file --batch failed: missing object {obj}")
        length = int(header[2])
        data[obj] = result.stdout[end + 1:end + 1 + length]
        at = end + length + 2
    return data


def planned(top: Path, commit: str, entries: dict) -> tuple[list[str], list[str]]:
    """`(scope, exclude)` of the unit planner, both sorted: the top entries and each large source file to plan, and the
    highest folders or files that hold only paths the audit leaves out."""
    left_out = outside(top, commit, entries)
    inside = set(entries) - left_out
    mixed = {folder for path in inside for folder in folders(path)}
    exclude = {next((f for f in folders(path) if f not in mixed), path) for path in left_out}
    scope = {p.split("/")[0] for p in entries} - exclude
    scope |= {p for p in inside if entries[p][2] > CODE_LIMIT and entries[p][0] not in (LINK, SUBMODULE)
              and not is_test_or_doc(p)}
    return sorted(scope), sorted(exclude)


def folders(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[:n]) for n in range(1, len(parts))]


def recorded(scope: list[str], exclude: list[str]) -> set[str]:
    """The `scope` entries of the upstream `plan/plan.json` for a `planned` result: an exclusion is `!<path>`."""
    return set(scope) | {"!" + e for e in exclude}


def coverage(top: Path, commit: str, entries: dict, reviewed: dict[str, str], skipped: dict[str, list[str]],
             in_units: set[str], overflow: bool) -> tuple[list[str], list[str]]:
    """`(unreviewed, not_reviewed)` of the paths of `commit` in scope, both sorted, as the module header defines."""
    patterns = (merge_check.read_config(top, commit) or {}).get("audit_exempt", [])
    if not security_skill.audit_exempt_ok(patterns):
        patterns = []
    listed = {p for paths in skipped.values() for p in paths}
    skippable = {p for reason in SKIP_REASONS for p in skipped.get(reason, [])}
    unreviewed, not_reviewed = [], []
    for path in sorted(set(entries) - outside(top, commit, entries)):
        mode, blob, length = entries[path]
        has_blob = mode != SUBMODULE
        if mode not in (LINK, SUBMODULE) and reviewed.get(path) == blob:
            continue
        test_or_doc = is_test_or_doc(path)
        allowed = any(fnmatch.fnmatchcase(path, p) for p in patterns) or has_blob and (
            test_or_doc or mode == LINK or length == 0 or path in skippable
            or (overflow and path.lower().endswith(merge_check.DOC_TYPES) and path not in listed and path not in in_units)
            or size.binary(size.cat(top, blob)))
        if not allowed:
            unreviewed.append(path)
        elif not test_or_doc:
            not_reviewed.append(path)
    return unreviewed, not_reviewed
