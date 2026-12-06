#!/usr/bin/env python3
"""Shared fixtures of the held-out garden-plan tests (spec: Garden Plan, issue #410).

Seam of the spec: `devloop.py garden-plan` (the kit source, `skill/scripts/devloop.py`) run as a process in a
scratch git repo, against a scratch notes folder (`DEV_LOOP_NOTES`) and a stub `gh` first on `PATH`. Repo and
note helpers: `release_security_audit_support.py`. Every name in here is invented.

Fixture choices the spec leaves open:
- The project note is `$NOTES/Project Note.md` (as `release-check` finds it); the log is `$NOTES/Gardener Log.md`
  with the Gardener Encode shape (frontmatter, `# Gardener Log`, the table), present before the first run.
- Slice numbers start at `G1`. A test maps its slices to ids by `title`, through the `plan` of `items`.
- The stub `gh` answers `gh pr view <url> --json ...` from a JSON file (`state`, `body`, `files` as
  `{path, additions, deletions}`), `gh issue view` with a closed issue, and exits 1 for anything else or while
  its `fail` file exists. It logs each argv.
- An error payload carries the error name in `error`, its detail beside it (`ids`, `slice`, `slices`, `url`).
- A log row is read by the header cells `Date`, `Item`, `Verdict`, `Check`, `Proof`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path

from release_security_audit_support import Case, GitRepo, note_text, put, section, todays

LOG_NAME = "Gardener Log.md"
LOG_HEADER = "| Date | Item | Verdict | Check | Proof |"
PLAN_NAME = "Gardener Plan.md"
STATE_NAME = "Gardener Plan.json"
PLAN_HEADER = "| Slice | Tier | Track | Items | Files | Wave | Depends on | Status |"
PR_URL = "https://github.com/o/r/pull/7"
LOG_TEXT = "---\ntype: log\n---\n\n# Gardener Log\n\n" + LOG_HEADER + "\n| --- | --- | --- | --- | --- |\n"

GH_STUB = r'''
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
with open(os.path.join(HERE, "calls.log"), "a") as log:
    log.write(json.dumps(args) + "\n")
if os.path.exists(os.path.join(HERE, "fail")):
    sys.stderr.write("gh: stub failure\n")
    sys.exit(1)
with open(os.path.join(HERE, "prs.json")) as handle:
    prs = json.load(handle)
if args[:2] == ["pr", "view"]:
    url = next((a for a in args[2:] if a in prs), None)
    if url is None:
        sys.stderr.write("GraphQL: Could not resolve to a PullRequest\n")
        sys.exit(1)
    pr = prs[url]
    print(json.dumps({"url": url, "number": int(url.rstrip("/").rsplit("/", 1)[1]), "state": pr["state"],
                      "body": pr.get("body", ""),
                      "files": [{"path": p, "additions": 1, "deletions": 0} for p in pr.get("files", [])]}))
    sys.exit(0)
if args[:2] == ["issue", "view"]:
    number = next((a for a in args[2:] if a.lstrip("#").isdigit()), "0")
    print(json.dumps({"number": int(number.lstrip("#")), "state": "CLOSED", "title": "x"}))
    sys.exit(0)
sys.exit(1)
'''


def expected_id(text: str) -> str:
    """D2: `g-` plus the first 12 hex characters of the SHA-256 of the line (no bullet, no prefix)."""
    return "g-" + hashlib.sha256(" ".join(text.split()).encode()).hexdigest()[:12]


def judgment(items: dict[str, tuple[str, str]], slices: list[dict] | None = None) -> dict:
    return {"items": {i: {"verdict": v, "tier": t, "reason": f"{v} at {t}"} for i, (v, t) in items.items()},
            "slices": slices or []}


def new_slice(key: str, title: str, items: list[str], files: list[str], depends_on: list[str] | None = None,
              track: str = "S") -> dict:
    return {"key": key, "title": title, "items": items, "files": files, "depends_on": depends_on or [],
            "track": track}


def table(text: str, header: str) -> list[dict[str, str]]:
    """The rows of the Markdown table whose header line is `header`, as dicts by header cell."""
    lines = text.splitlines()
    starts = [n for n, line in enumerate(lines) if line.strip() == header]
    if not starts:
        return []
    names = [cell.strip() for cell in header.strip().strip("|").split("|")]
    rows = []
    for line in lines[starts[0] + 2:]:
        if not line.strip().startswith("|"):
            break
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        rows.append({**dict(zip(names, cells)), "_line": line})
    return rows


def slice_id(cell: str) -> str | None:
    found = re.search(r"\bG\d+\b", cell)
    return found.group(0) if found else None


class Garden:
    """One scratch project: the git repo, its notes folder with the project note and the log, the stub `gh`."""

    def __init__(self, repo: GitRepo) -> None:
        self.r = repo
        self.notes = repo.notes
        self.stub = repo.root / "gh-stub"
        self.stub.mkdir()
        gh = self.stub / "gh"
        gh.write_text(f"#!{sys.executable}\n" + GH_STUB)
        gh.chmod(0o755)
        (self.stub / "prs.json").write_text("{}\n")
        repo.env["PATH"] = str(self.stub) + os.pathsep + os.environ.get("PATH", "")
        put(self.notes / LOG_NAME, LOG_TEXT)

    # notes

    @property
    def note_path(self) -> Path:
        return self.r.note_path()

    def note(self) -> str:
        return self.note_path.read_text()

    def write_note(self, text: str) -> None:
        self.r.write_note(text)

    def gardener(self) -> list[str]:
        return [line for line in section(self.note(), "## Gardener") if line.strip()]

    def deferred(self) -> list[str]:
        return [line for line in section(self.note(), "## Deferred") if line.strip()]

    def log_rows(self) -> list[dict[str, str]]:
        return table((self.notes / LOG_NAME).read_text(), LOG_HEADER)

    def plan_rows(self) -> list[dict[str, str]]:
        return table((self.notes / PLAN_NAME).read_text(), PLAN_HEADER)

    def snapshot(self) -> dict[str, bytes]:
        return {str(p.relative_to(self.notes)): p.read_bytes() for p in sorted(self.notes.rglob("*")) if p.is_file()}

    # stub gh

    def pr(self, url: str, state: str, body: str = "", files: list[str] | None = None) -> None:
        path = self.stub / "prs.json"
        prs = json.loads(path.read_text())
        prs[url] = {"state": state, "body": body, "files": files or []}
        path.write_text(json.dumps(prs) + "\n")

    def gh_fails(self) -> None:
        (self.stub / "fail").write_text("")

    # the command

    def run(self, *args: str) -> tuple[int, dict]:
        return self.r.devloop("garden-plan", *args)

    def items(self) -> dict:
        code, payload = self.run("items")
        if code != 0:
            raise AssertionError(f"garden-plan items: exit {code}: {payload}")
        return payload

    def write(self, data: dict) -> tuple[int, dict]:
        path = self.r.root / "judgment.json"
        path.write_text(json.dumps(data, indent=2) + "\n")
        return self.run("write", "--in", str(path))

    def item(self, needle: str, payload: dict | None = None) -> dict:
        found = [i for i in (payload or self.items()).get("items") or [] if needle in str(i.get("text"))]
        if len(found) != 1:
            raise AssertionError(f"{len(found)} items hold {needle!r}: {payload}")
        return found[0]

    def ids(self, *needles: str) -> list[str]:
        payload = self.items()
        return [self.item(needle, payload)["id"] for needle in needles]

    def plan(self) -> dict[str, dict]:
        """The slices of the plan by title."""
        return {s.get("title"): s for s in self.items().get("plan") or []}

    def slice_of(self, title: str) -> str:
        found = self.plan().get(title)
        if found is None:
            raise AssertionError(f"no slice titled {title!r} in the plan")
        return found["id"]


class GardenCase(Case):

    def garden(self, gardener: list[str], deferred: list[str] | None = None,
               records: list[str] | None = None) -> Garden:
        g = Garden(self.repo())
        g.write_note(note_text(records, deferred if deferred is not None else [], gardener))
        return g

    def ok(self, result: tuple[int, dict]) -> dict:
        code, payload = result
        self.assertEqual(code, 0, payload)
        self.assertNotIn("error", payload)
        return payload

    def fails(self, result: tuple[int, dict], error: str) -> dict:
        code, payload = result
        self.assertEqual(code, 1, payload)
        self.assertEqual(payload.get("error"), error, payload)
        return payload

    def assert_today(self, value: str) -> None:
        self.assertIn(value, todays())
