"""Scope and coverage of a unit audit: the paths the audit plans, and the paths it must have reviewed.

`entries` is `size.tree(top, commit)`. `outside` is what the audit leaves out: test and doc files of a test folder that
are no `agent_text`, and unchanged kit copies. No path of a harness folder is a test or a document, and a skill named
`test` or `tests` is no test folder. `agent_text` is the text an agent loads as instructions: always planned, and it goes
without review only when empty or matched by `audit_exempt`. A `doc` skip or an unlisted doc file is allowed only for a
plain file with a document name outside the harness folders, a `not code` skip only for a plain file: mode 100644 and no
`#!`. `coverage` returns `(unreviewed, not_reviewed)`: paths that need a review, and code allowed without one. `reviewed`
maps a path to the blob id reviewed, `skipped` a skip reason to its paths. `overflow`: upstream counted more `doc`,
`not code` or `lockfile` files than it lists.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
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
TEXT_TYPES = (".md", ".mdc", ".mdx", ".markdown", ".rst", ".txt", ".text", ".adoc", ".org")
AGENT_NAME = re.compile(r"(agents|claude|gemini)(\.[^.]*)*\.md")
AGENT_FOLDERS = {"agents", "commands"}
LINK_HOPS = 40
DOC_NAME = re.compile(r"(licen[sc]e|notice|copying|authors|contributors|changelog|changes|history|news)([-_][^./]*)?",
                      re.IGNORECASE)


def test_folders(path: str) -> list[str]:
    dirs = path.split("/")[:-1]
    return [d for parent, d in zip(["", *dirs], dirs) if not (d in TEST_FOLDERS and parent == "skills")]


def in_harness(path: str) -> bool:
    return bool(HARNESS_FOLDERS & set(merge_check.apfs_fold(path).split("/")[:-1]))


def doc_name(path: str) -> bool:
    name = path.split("/")[-1]
    return name.lower().endswith(merge_check.DOC_TYPES) or bool(DOC_NAME.fullmatch(name))


def out_of_audit(path: str) -> bool:
    if in_harness(path):
        return False
    return merge_check.is_test_or_doc("/".join([*test_folders(path), path.split("/")[-1]]))


def outside(top: Path, commit: str, entries: dict) -> set[str]:
    return split(top, commit, entries)[0]


def agent_text(top: Path, commit: str, entries: dict) -> set[str]:
    """The regular files, no unchanged kit copy, that an agent loads as instructions: by name, anywhere (`AGENT_NAME`); a
    text file in a harness folder, in an `AGENT_FOLDERS` folder or in the folder of a `SKILL.md`, at any depth; or the
    target of a symlink that has such a name or place, or the name of such a folder (a target folder: each text file
    under it). Test files have no place."""
    return split(top, commit, entries)[1]


def split(top: Path, commit: str, entries: dict) -> tuple[set[str], set[str]]:
    tests = {p for p in entries
             if entries[p][0] != SUBMODULE and TEST_FOLDERS & set(test_folders(p)) and out_of_audit(p)}
    kit = kit_copies(top, commit, entries)
    folded = {p: merge_check.apfs_fold(p) for p in entries}
    name = {p: f.split("/")[-1] for p, f in folded.items()}
    skills = {folded[p].rpartition("/")[0] for p in set(entries) - tests
              if name[p] == "skill.md" and entries[p][0] in (*FILE_MODES, LINK)}

    def placed(path: str) -> bool:
        parents = ["", *folders(folded[path])]
        return path not in tests and (
            in_harness(path) or any(f in skills or f.split("/")[-1] in AGENT_FOLDERS for f in parents))

    text = {p for p in entries if "." not in name[p] or name[p].endswith(TEXT_TYPES)}
    found = {p for p in entries if AGENT_NAME.fullmatch(name[p]) or p in text and placed(p)}
    links = [p for p in entries if entries[p][0] == LINK]
    data = blobs(top, [entries[p][1] for p in links])
    targets = {folded[p]: merge_check.apfs_fold(os.fsdecode(data[entries[p][1]])) for p in links}
    todo = [p for p in links
            if AGENT_NAME.fullmatch(name[p]) or name[p] in HARNESS_FOLDERS | AGENT_FOLDERS or placed(p)]
    seen = set(todo)
    while todo:
        link = todo.pop()
        end = link_end(targets, folded[link])
        if end is None:
            continue
        for path, at in folded.items():
            if at == end and link in text or path in text and (at == end or not end or at.startswith(end + "/")):
                found.add(path)
                if entries[path][0] == LINK and path not in seen:
                    seen.add(path)
                    todo.append(path)
    agent = {p for p in found - kit if entries[p][0] in FILE_MODES}
    return kit | (tests - agent), agent


def link_end(targets: dict[str, str], link: str) -> str | None:
    parts, todo, hops = link.split("/"), [], 0
    while True:
        target = targets.get("/".join(parts))
        if target is not None:
            hops += 1
            if hops > LINK_HOPS or target.startswith("/"):
                return None
            parts.pop()
            todo[:0] = target.split("/")
        if not todo:
            return "/".join(parts)
        part = todo.pop(0)
        if part == "..":
            if not parts:
                return None
            parts.pop()
        elif part not in ("", "."):
            parts.append(part)


def kit_copies(top: Path, commit: str, entries: dict) -> set[str]:
    manifest = release.manifest_at(top, commit)
    files = manifest.get("files") if manifest else None
    if not isinstance(files, dict):
        return set()
    kit = [p for p in files
           if p.startswith(release.KIT_ROOTS) and p in entries and entries[p][0] in (*FILE_MODES, LINK)]
    data = blobs(top, [entries[p][1] for p in kit])
    found = set()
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
    left_out, agent = split(top, commit, entries)
    inside = set(entries) - left_out
    mixed = {folder for path in inside for folder in folders(path)}
    exclude = {next((f for f in folders(path) if f not in mixed), path) for path in left_out}
    scope = {p.split("/")[0] for p in entries} - exclude
    scope |= {p for p in inside if entries[p][2] > CODE_LIMIT and entries[p][0] not in (LINK, SUBMODULE)
              and (p in agent or not out_of_audit(p))}
    return sorted(scope), sorted(exclude)


def folders(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[:n]) for n in range(1, len(parts))]


def upstream_scope(scope: list[str], exclude: list[str]) -> set[str]:
    """The `scope` entries of the upstream `plan/plan.json` for a `planned` result: an exclusion is `!<path>`."""
    return set(scope) | {"!" + e for e in exclude}


def coverage(top: Path, commit: str, entries: dict, reviewed: dict[str, str], skipped: dict[str, list[str]],
             in_units: set[str], overflow: bool) -> tuple[list[str], list[str]]:
    """`(unreviewed, not_reviewed)` of the paths of `commit` in scope, both sorted, as the module header defines."""
    patterns = (merge_check.read_config(top, commit) or {}).get("audit_exempt", [])
    if not security_skill.audit_exempt_ok(patterns):
        patterns = []
    listed = {p for paths in skipped.values() for p in paths}
    docs, not_code, lockfiles = (set(skipped.get(reason, [])) for reason in SKIP_REASONS)
    unreviewed, not_reviewed = [], []
    left_out, agent = split(top, commit, entries)
    for path in sorted(set(entries) - left_out):
        mode, blob, length = entries[path]
        has_blob = mode != SUBMODULE
        if mode not in (LINK, SUBMODULE) and reviewed.get(path) == blob:
            continue
        test_or_doc = path not in agent and out_of_audit(path)
        allowed = any(fnmatch.fnmatchcase(path, p) for p in patterns) or has_blob and (
            test_or_doc or mode == LINK or length == 0 or path in lockfiles and path not in agent)
        if not allowed and has_blob:
            data = size.cat(top, blob)
            doc = path in docs or overflow and path not in listed and path not in in_units
            allowed = path not in agent and (size.binary(data) or mode == "100644" and not data.startswith(b"#!") and (
                path in not_code or doc and doc_name(path) and not in_harness(path)))
        if not allowed:
            unreviewed.append(path)
        elif not test_or_doc:
            not_reviewed.append(path)
    return unreviewed, not_reviewed
