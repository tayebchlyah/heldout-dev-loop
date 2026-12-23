#!/usr/bin/env python3
"""Shared fixtures of the held-out unit review release audit tests (spec: Unit Review Release Audit).

Seams: `devloop.py release-plan`, `release-record` and `release-check` (the kit source) as processes on a scratch git
repo, a scratch notes folder, a scratch `XDG_CACHE_HOME` and a stub skill folder (`DEVLOOP_TEST_SECURITY_AUDIT_DIR`).
Repo and note helpers: `release_security_audit_support.py`. Every name in the temp repos is invented.

Fixture choices the spec leaves open:
- Repo R: `src/app.py`, `tests/test_app.py`, `README.md`, `dev-loop.json`, and a kit copy: a skill file, a script, a
  hook, a link under `.claude/skills/` and `.dev-loop/MANIFEST.json` (entries `sha256:<hex>` and `link:<target>`).
- `PATH` holds `git` and `node` only, so no `docker info` runs.
- No upstream script runs. `UnitRepo.audit` writes the files the upstream scripts write (commit ff8913c), in the shape
  of `plan-units.cjs`, `merge-units.cjs`, `cross-unit.cjs` and `final-report.cjs`: it reads `--scope`, `--exclude`,
  `--baseline` and `--threat-model` from the `planner` line, makes one unit per file, and skips a file for the reasons
  of the upstream planner. A unit whose blob the baseline holds is carried, with `--stale-only`.
- The fingerprint of a finding is its upstream id (`F-` or `X-` and 10 hex digits).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import tempfile
import unittest
from pathlib import Path

from release_security_audit_support import (base_env, GitRepo, item_text, note_text, NOTES_NAME, put, reasons_named,
                                            section, tools_dir)

APP = "def colour(theme):\n    return theme or 'blue'\n"
KIT_SKILL = ".agents/skills/dev-loop/SKILL.md"
KIT_SCRIPT = ".agents/skills/dev-loop/scripts/status.py"
KIT_HOOK = ".dev-loop/hooks/claude/gate.sh"
KIT_LINK = ".claude/skills/dev-loop"
LINK_TARGET = "../../.agents/skills/dev-loop"
MANIFEST = ".dev-loop/MANIFEST.json"
KIT = {KIT_SKILL: "# dev-loop skill\n", KIT_SCRIPT: "STAGE = 1\n", KIT_HOOK: "#!/bin/sh\nexit 0\n"}
KIT_EXCLUDE = [".agents", ".claude", ".dev-loop/hooks", "tests"]
CONFIG = {"version": "2.1.1", "harnesses": ["claude", "codex"]}
F1, F2, F3, F4 = (f"F-{str(n) * 10}" for n in (1, 2, 3, 4))
SEVERITIES = ("low", "medium", "high", "critical")
LOCK = re.compile(r"(^|/)(package-lock\.json|yarn\.lock|uv\.lock|Cargo\.lock)$")
STEERS = re.compile(r"(^|/)(\.claude/|AGENTS\.md$|CLAUDE\.md$|SKILL\.md$)")
READ = re.compile(r"\.(py|js|cjs|mjs|ts|sh|json|ya?ml|toml)$")


def config_text(**extra: object) -> str:
    return json.dumps({**CONFIG, **extra}, indent=2) + "\n"


def dump(path: Path, data: object) -> None:
    put(path, json.dumps(data, indent=1) + "\n")


def finding(fid: str, severity: str = "medium", verdict: str | None = "confirmed", file: str = "src/app.py",
            title: str | None = None, check_severity: str | None = None) -> dict:
    """A finding as a reviewer gave it, with the verdict of the second check (`None`: not checked)."""
    out = {"id": fid, "title": title or f"No owner check on the colour route {fid[-3:]}", "severity": severity,
           "confidence": "high", "category": "broken-access-control", "file": file, "line": 1,
           "attacker": "a signed-in user", "path": f"request -> {file}:1", "missing_control": "the owner check",
           "impact": "reads the colours of another user", "fix": "check the owner"}
    if verdict is not None:
        out["check"] = {"verdict": verdict, "reason": "Read the handler.", "evidence": f"{file}:1",
                        **({"severity": check_severity} if check_severity else {})}
    return out


def primitive(fid: str) -> dict:
    out = finding(fid, "low", "primitive", title="The theme name reaches the log")
    out["check"].update(would_need="a second defect", would_give="a forged log line")
    return out


def owner_fact(n: int) -> dict:
    return {"id": f"O-00{n}", "verdict": "unresolved", "claim": f"Candidate {n}", "reason": "", "evidence": "src/app.py:1",
            "decides": f"Does the gateway number {n} drop the header?", "finding": "", "packet": "x001"}


def flags(planner: str, name: str) -> list[str]:
    words = shlex.split(planner)
    return [words[i + 1] for i, word in enumerate(words[:-1]) if word == name]


class UnitRepo(GitRepo):
    """Repo R in one commit, a project note, a scratch cache folder and the stub skill."""

    def __init__(self, root: Path, files: dict[str, str] | None = None, config: str | None = None) -> None:
        self.root = root
        self.home, self.tmp, self.cache = root / "home", root / "tmp", root / "cache"
        self.notes = root / "notes" / NOTES_NAME
        for folder in (self.home, self.tmp, self.cache, self.notes):
            folder.mkdir(parents=True)
        self.env = base_env(self.home, self.tmp)
        self.skill = root / "skill"
        put(self.skill / "unit-review" / "plan-units.cjs", "process.exit(2)\n")
        self.env.update({"DEV_LOOP_NOTES": str(self.notes), "XDG_CACHE_HOME": str(self.cache),
                         "PATH": str(tools_dir(root, "git", "node")),
                         "DEVLOOP_TEST_SECURITY_AUDIT_DIR": str(self.skill)})
        self.repo = root / "acme-widgets"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        for key, value in (("user.name", "Robin Quill"), ("user.email", "robin@example.invalid"),
                           ("commit.gpgsign", "false"), ("tag.gpgsign", "false"), ("core.hooksPath", "/dev/null")):
            self.git("config", key, value)
        link = self.repo / KIT_LINK
        link.parent.mkdir(parents=True)
        os.symlink(LINK_TARGET, link)
        for path, text in KIT.items():
            put(self.repo / path, text)
        (self.repo / KIT_HOOK).chmod(0o755)
        entries = {path: "sha256:" + hashlib.sha256(text.encode()).hexdigest() for path, text in KIT.items()}
        entries[KIT_LINK] = f"link:{LINK_TARGET}"
        put(self.repo / MANIFEST, json.dumps({"version": "2.1.1", "files": entries}, indent=2) + "\n")
        every = {"dev-loop.json": config or config_text(), "README.md": "# Acme widgets\n", "src/app.py": APP,
                 "tests/test_app.py": "def test_app():\n    assert 1 == 1\n", **(files or {})}
        for path, text in every.items():
            put(self.repo / path, text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "R")
        self.write_note(note_text([], [], []))

    @property
    def audits(self) -> Path:
        return self.notes / "Security Audit"

    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    def tracked(self) -> dict[str, tuple[str, str]]:
        """Path to (mode, blob id) at the index, which each test keeps equal to HEAD."""
        out = {}
        for row in self.git("ls-files", "-s", "-z").split("\0"):
            if row:
                meta, path = row.split("\t", 1)
                mode, blob, _ = meta.split(" ")
                out[path] = (mode, blob)
        return out

    def old_run(self, n: int, profile: str, status: str = "complete") -> Path:
        """An earlier run folder: a unit run with its baseline, or a six-phase run."""
        folder = self.run_folder(n, self.head(), status, profile)
        if profile == "unit":
            dump(folder / "report" / "baseline.json", {"version": 1, "commit": self.head(), "scope": [],
                                                       "threat_model": None, "files": {}, "findings": []})
        return folder

    def save(self) -> None:
        """Keep the notes and the cache as they are now, for `reset`."""
        for name in ("notes", "cache"):
            shutil.copytree(self.root / name, self.root / "saved" / name, symlinks=True)

    def reset(self) -> None:
        for name in ("notes", "cache"):
            shutil.rmtree(self.root / name)
            shutil.copytree(self.root / "saved" / name, self.root / name, symlinks=True)

    def rows(self, heading: str) -> list[str]:
        return [line for line in section(self.note_path().read_text(), heading) if line.startswith("- ")]


class UnitRun:
    """One `release-plan --mode unit` run: its stdout JSON, its run folder and its work folder."""

    def __init__(self, repo: UnitRepo, plan: dict) -> None:
        self.repo, self.plan = repo, plan
        self.path, self.work = Path(plan["output"]), Path(plan["work"])

    def skip_reason(self, path: str, mode: str, named: set[str]) -> str | None:
        """Why the upstream planner reads no unit for the file, or None."""
        file = self.repo.repo / path
        if mode == "120000":
            return "symbolic link"
        if LOCK.search(path):
            return "lockfile"
        if path.startswith("vendor/"):
            return "vendored"
        if not STEERS.search(path):
            if "tests/" in path:
                return "test"
            if path.endswith(".md"):
                return "doc"
            if not READ.search(path):
                return "not code"
        size = file.stat().st_size
        if size == 0:
            return "empty"
        if size > 32000 and not path.endswith((".py", ".js", ".sh")) and path not in named:
            return "large data file"
        return None

    def audit(self, findings: tuple[dict, ...] = (), cross: tuple[dict, ...] = (), facts: tuple[dict, ...] = (),
              gaps: tuple[str, ...] = (), skipped: dict[str, str] | None = None, omit: tuple[str, ...] = (),
              scope: list[str] | None = None) -> None:
        """Write what a whole upstream unit review leaves in the work folder. `gaps`: more gaps than the variant one.
        `skipped`: path to the planner's reason, in place of a review. `omit`: paths absent from the baseline."""
        planner = self.plan["planner"]
        scope = scope if scope is not None else (flags(planner, "--scope")
                                                 + [f"!{p}" for p in flags(planner, "--exclude")])
        inside = [s for s in scope if not s.startswith("!")]
        outside = [s[1:] for s in scope if s.startswith("!")]
        over = lambda path, tops: any(path == t or path.startswith(f"{t}/") for t in tops)
        old = json.loads(Path(flags(planner, "--baseline")[0]).read_text()) if flags(planner, "--baseline") else None
        head = self.plan["head"]
        units, files, skips = [], {}, {}
        for path, (mode, blob) in sorted(self.repo.tracked().items()):
            if not over(path, inside) or over(path, outside):
                continue
            reason = (skipped or {}).get(path) or self.skip_reason(path, mode, set(inside))
            if reason:
                skips.setdefault(reason, []).append(path)
                continue
            text = (self.repo.repo / path).read_text()
            uid = f"u{len(units) + 1:03d}"
            unit = {"id": uid, "files": [path], "bytes": len(text), "lines": text.count("\n")}
            if old is not None:
                unit["current"] = (old["files"].get(path) or {}).get("blob") == blob
            if not unit.get("current"):
                unit.update(packet=f"packets/{uid}.md", companions=[], frameworks=[])
            units.append(unit)
            files[path] = {"blob": blob, "bytes": len(text), "lines": text.count("\n"),
                           "kind": "config" if path.endswith((".json", ".md")) else "code", "unit": uid}
        model = flags(planner, "--threat-model")
        threat = {"path": os.path.relpath(model[0], self.repo.repo), "surfaces": 0, "unmatched_paths": [],
                  "sha256": hashlib.sha256(Path(model[0]).read_bytes()).hexdigest()} if model else None
        carried = [u["id"] for u in units if "packet" not in u]
        counts = {"total": len(units), "reviewed": len(units) - len(carried), "carried": len(carried), "failed": 0}
        dump(self.work / "plan" / "plan.json", {
            "version": 1, "skill_version": "0f0f0f0f0f0f", "commit": head, "scope": scope, "scope_source": "option",
            "file_source": "git", "symlinks": {"accepted": False, "skipped": True, "links": []}, "threat_model": threat,
            "limits": {"max_files": 12, "max_bytes": 96000, "budget": 12},
            "baseline": {"commit": old["commit"], "threat_model_changed": False} if old else None, "units": units,
            "files": files, "skipped": {r: {"count": len(p), "files": p[:50]} for r, p in skips.items()},
            "packets": counts["reviewed"]})

        report = self.work / "report"
        dump(report / "findings.json", {
            "version": 1, "health": {"model": "test-model", "effort": "high", "skill_version": "0f0f0f0f0f0f",
                                     "second_check": True},
            "commit": head, "scope": scope, "threat_model": threat, "summary": {"findings": len(findings), "units": counts},
            "units": {"total": len(units), "reviewed": [u["id"] for u in units if "packet" in u], "carried": carried,
                      "failed": []},
            "findings": list(findings), "not_seen_again": [], "leads": [], "open": [], "notes": []})
        dump(report / "baseline.json", {
            "version": 1, "commit": head, "scope": scope, "threat_model": threat,
            "files": {p: {"blob": f["blob"], "unit": f["unit"]} for p, f in files.items() if p not in omit},
            "findings": [{**f, "first_seen": head} for f in findings]})
        put(report / "report.md", f"# Security audit: {len(findings)} findings\n")
        dump(report / "cross-unit.json", {"version": 1, "kind": "round1", "commit": head, "after": [],
                                          "packets": ["x001"], "resolutions": list(facts), "groups": [],
                                          "findings": list(cross), "notes": [], "missing": []})
        self.final(head, scope, counts, (*[(f, "unit review") for f in findings], *[(f, "cross-unit pass") for f in cross]),
                   facts, gaps)

    def final(self, head: str, scope: list[str], counts: dict, listed: tuple, facts: tuple, more: tuple) -> None:
        verdict = lambda f: (f.get("check") or {}).get("verdict")
        findings, primitives, needs = [], [], []
        for f, step in listed:
            if verdict(f) == "primitive":
                primitives.append({"id": f["id"], "step": step, "title": f["title"], "file": f["file"], "line": 1,
                                   "severity": f["severity"], "would_need": f["check"]["would_need"],
                                   "would_give": f["check"]["would_give"], "reason": f["check"]["reason"]})
                continue
            entry = {**f, "step": step, "check": f.get("check"), "tracked": None, "holds_if": None, "also": [],
                     "location_check": {"status": "ok", "problems": []}}
            checked = (f.get("check") or {}).get("severity")
            if checked and checked != f["severity"]:
                entry.update(severity=checked, reported_severity=f["severity"])
            findings.append(entry)
            if verdict(f) == "confirmed" and entry["severity"] != "low":
                needs.append(f["id"])
        findings.sort(key=lambda f: -SEVERITIES.index(f["severity"]) if f["severity"] in SEVERITIES else 1)
        gaps = [variant_gap(*needs)] if needs else []
        gaps += more
        dump(self.work / "final.json", {
            "version": 1, "status": "incomplete" if gaps else "complete",
            "coverage": {"units_reviewed": counts["reviewed"], "units_total": counts["total"]}, "commit": head,
            "model": "test-model", "skill_version": "0f0f0f0f0f0f",
            "steps": {"unit": counts, "second_check": True, "passes": ["round1"], "dependency_check": False,
                      "not_run": ["lifecycle pass", "history lens", "dependency check"], "nothing_to_do": []},
            "lenses": {"companions": {"units": 0, "of": counts["reviewed"]}, "history": None, "invariants": 0},
            "scope": {"paths": scope, "out_of_scope": 0},
            "location_check": {"ok": len(findings), "soft": 0, "dependency": 0, "bad": 0}, "findings": findings,
            "primitives": primitives,
            "open": [{"id": o["id"], "step": "round1", "claim": o["claim"], "decides": o["decides"],
                      "evidence": o["evidence"]} for o in facts],
            "refuted": [], "gaps": gaps,
            "sources": {"unit": "report/findings.json", "passes": ["report/cross-unit.json"]}})
        put(self.work / "FINAL-REPORT.md", f"# Security audit: {len(findings)} findings\n")

    def edit(self, name: str, change: object) -> None:
        """Apply `change` to the JSON of one file of the work folder."""
        path = self.work / name
        data = json.loads(path.read_text())
        change(data)
        dump(path, data)

    def record(self, *extra: str) -> tuple[int, dict]:
        return self.repo.devloop("release-record", "--run", str(self.path), *extra)


def variant_gap(*ids: str) -> str:
    count = f"{len(ids)} finding needs" if len(ids) == 1 else f"{len(ids)} findings need"
    return f"The variant search did not run: {count} it (UNIT-REVIEW.md, Variant search): {', '.join(ids)}."


class UnitCase(unittest.TestCase):
    """One temp root per class; `shared` gives one planned repo per class, its notes and cache reset per call."""

    SHARED_FILES: dict[str, str] = {}

    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        cls.count = 0
        cls.kept: UnitRun | None = None

    def repo(self, files: dict[str, str] | None = None, config: str | None = None) -> UnitRepo:
        type(self).count += 1
        return UnitRepo(self.root / f"r{self.count}", files, config)

    def plan(self, r: UnitRepo) -> UnitRun:
        code, payload = r.devloop("release-plan", "--mode", "unit")
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload.get("mode"), "unit", payload)
        return UnitRun(r, payload)

    def shared(self) -> UnitRun:
        cls = type(self)
        if cls.kept is None:
            run = self.plan(self.repo(self.SHARED_FILES))
            run.repo.save()
            cls.kept = run
        cls.kept.repo.reset()
        return cls.kept

    def recorded(self, run: UnitRun) -> dict:
        code, payload = run.record()
        self.assertEqual(code, 0, payload)
        self.assertNotIn("error", payload)
        return payload

    def refused(self, run: UnitRun, error: str, *extra: str) -> dict:
        """The record is refused with `error` and the project note keeps its bytes (oracle 15)."""
        note = run.repo.note_path()
        before = note.read_bytes()
        code, payload = run.record(*extra)
        self.assertEqual((code, payload.get("error")), (1, error), payload)
        self.assertEqual(note.read_bytes(), before, "the note changed on a refused record")
        return payload

    def open_items(self, r: UnitRepo) -> list[str]:
        """The open items of `release-check`, which has no other reason."""
        _, check = r.devloop("release-check", "--sha", "HEAD")
        self.assertIn("reasons", check, check)
        self.assertLessEqual({x.get("reason") for x in check["reasons"]}, {"open-security"}, check)
        return [item_text(i) for x in reasons_named(check, "open-security") for i in x.get("items") or []]
