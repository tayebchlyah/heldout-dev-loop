"""Gate `flaky`: ids red in an earlier gate run on the same working tree that pass now."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path


def run(top: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(top), *args], capture_output=True).stdout


def tree_hash(top: Path) -> str:
    """One hash of HEAD, every tracked change and every untracked file not ignored: the inputs of `tree-hash.sh`."""
    digest = hashlib.sha256(run(top, "rev-parse", "--verify", "--quiet", "HEAD"))
    digest.update(run(top, "diff", "HEAD", "--binary", "--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty"))
    for path in run(top, "ls-files", "--others", "--exclude-standard", "-z").split(b"\0"):
        if path:
            name = path.decode(errors="surrogateescape")
            digest.update(path + b" " + run(top, "hash-object", "--no-filters", "--", name).strip() + b"\n")
    return digest.hexdigest()


def check(reports: Path, tree: str, red: list[str], executed: set[str]) -> list[str]:
    """Write `run.json` of this run; the ids red in an earlier run of the same tree that this run executed and passed."""
    (reports / "run.json").write_text(json.dumps({"tree": tree, "red": sorted(set(red))}) + "\n")
    found: set[str] = set()
    for folder in reports.parent.glob("gate-*-reports"):
        if folder == reports:
            continue
        try:
            earlier = json.loads((folder / "run.json").read_text())
        except (OSError, ValueError):
            continue
        if isinstance(earlier, dict) and earlier.get("tree") == tree and isinstance(earlier.get("red"), list):
            found.update(i for i in earlier["red"] if isinstance(i, str))
    return sorted((found & executed) - set(red))
