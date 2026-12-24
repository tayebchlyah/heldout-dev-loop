"""The ruling carry of `release-record`: a finding found again with unchanged trace files.

Used by `release.py` (`release-record`).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import release


def carry(repo: Path, text: str, fingerprint: str, trace: object, new_sha: str, today: str,
          words: tuple[str, ...] = ("accept",), confirmed: bool = False,
          same: Callable[[str], bool] | None = None) -> tuple[str, dict, str | None] | None:
    """The carry of a ruling onto one record found again, against the project note `text`.

    None: the last `## Deferred` item of `fingerprint` has no last ruling in `words`, or there is none.
    `("carried", {fingerprint, from, ruling}, <ruling sub-bullet>)`: every trace file is the same at the record commit of
    the baseline item's run and at `new_sha`; the sub-bullet repeats the baseline ruling word. The baseline is the nearest
    item at or before the last one whose last ruling is in `words` and is not itself a carry, so a chain of carries keeps
    the commit of the human ruling. A baseline word `close` also needs that no commit between the two touched a trace
    file: a reverted fix leaves the same content. `confirmed`: the record found again is a confirmed finding, so the ruling
    of a `needs-validation` baseline item does not carry. `same`: says whether the run of the baseline item recorded the
    defect found again. Else `("reopened", {fingerprint, why, files}, None)`, `why` `other-finding`, `no-commit`,
    `confirmed`, `bad-trace` or `changed`.
    """
    prior = [i for i in release.deferred_items(text)[0] if i["fingerprint"] == fingerprint]
    if not prior or prior[-1]["ruling"] is None or prior[-1]["ruling"]["word"] not in words:
        return None
    item = next((i for i in reversed(prior) if i["ruling"] and i["ruling"]["word"] in words and not i["ruling"]["carried"]), None)

    def reopened(why: str, files: list[str] | None = None) -> tuple[str, dict, None]:
        return "reopened", {"fingerprint": fingerprint, "why": why, "files": sorted(files or [])}, None

    if item is not None and same is not None and not same(item["source"]):
        return reopened("other-finding")
    top = Path(release.run_git(repo, "rev-parse", "--show-toplevel").stdout.strip() or repo)
    old = None
    for line in release.section(text, "Release audits"):
        match = release.RECORD_RE.match(line.rstrip())
        if item and match and match.group(2) == item["source"]:
            old = match.group(3)
    if item is None or old is None or release.run_git(top, "cat-file", "-e", f"{old}^{{commit}}").returncode != 0:
        return reopened("no-commit")
    if confirmed and item["verdict"] == "needs-validation":
        return reopened("confirmed")
    files = trace_files(top, trace, new_sha)
    if files is None:
        return reopened("bad-trace")
    def touched(file: str) -> bool:
        listed = release.run_git(top, "--literal-pathspecs", "rev-list", "--full-history", f"{old}..{new_sha}", "--", file)
        return listed.returncode != 0 or bool(listed.stdout)

    closed = item["ruling"]["word"] == "close"
    changed = [f for f in files if release.run_git(top, "--literal-pathspecs", "diff", "--quiet", old, new_sha, "--", f).returncode != 0
               or (closed and touched(f))]
    if changed:
        return reopened("changed", changed)
    ruling = item["ruling"]["date"]
    return "carried", {"fingerprint": fingerprint, "from": item["source"], "ruling": ruling}, (
        f"  - Ruling {today}: {item['ruling']['word']} carried from the {ruling} ruling ({item['source']}): "
        f"fingerprint and trace files unchanged since {old[:7]}."
    )


def trace_files(top: Path, trace: object, sha: str) -> list[str] | None:
    if not isinstance(trace, list) or not trace:
        return None
    files: list[str] = []
    for entry in trace:
        file = entry.get("file") if isinstance(entry, dict) else None
        if not isinstance(file, str) or not file or file.startswith("/") or "\0" in file or ".." in file.split("/"):
            return None
        if file not in files:
            files.append(file)
    for file in files:
        try:
            listed = release.run_git(top, "--literal-pathspecs", "ls-tree", sha, "--", file)
        except UnicodeEncodeError:
            return None
        if listed.returncode != 0 or not listed.stdout.startswith(("100644 blob ", "100755 blob ")):
            return None
    return files
