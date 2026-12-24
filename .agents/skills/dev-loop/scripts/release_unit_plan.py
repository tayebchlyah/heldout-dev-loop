"""`release-plan --mode unit`: the run folder, the private work folder and the upstream planner command of a unit audit."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
from pathlib import Path

import release
import release_scope
import size


def last_baseline(runs: list[tuple[int, Path]]) -> str | None:
    for _, run in reversed(runs):
        try:
            meta = json.loads((run / "run-metadata.json").read_text())
        except (OSError, ValueError):
            continue
        baseline = run / "report" / "baseline.json"
        if (isinstance(meta, dict) and meta.get("run_status") == "complete" and meta.get("profile") == "unit"
                and baseline.is_file()):
            return str(baseline)
    return None


def plan(repo: Path, notes: Path | None, harness: str) -> tuple[dict, int]:
    """The plan of a unit audit: run folder and private work folder (created, the plan in `<output>/plan.json`), scope
    and planner command. Exit 0, else 1 with `error`, nothing created."""
    start = release.plan_start(repo, notes)
    if "error" in start:
        return start, 1
    skill = release.skill_dir(harness, os.environ)
    script = skill / "unit-review" / "plan-units.cjs"
    if not script.is_file():
        return {"error": "old-skill", "skill": str(skill)}, 1
    top, head, audits, runs = start["top"], start["head"], start["audits"], start["runs"]
    try:
        entries = size.tree(Path(top), head)
        kit, not_verified = release_scope.kit_copies(Path(top), head, entries)
        scope, exclude = release_scope.planned(Path(top), entries, kit)
        agent_text = sorted(release_scope.agent_text(Path(top), entries, kit))
    except size.GitError as exc:
        return {"error": str(exc)}, 1
    sandbox = release.sandbox_plan(release.docker_up(), release.sandbox_images(top))
    source = audits / "THREAT-MODEL.md"
    try:
        model = source.read_bytes() if source.is_file() else None
    except OSError as exc:
        return {"error": f"cannot read THREAT-MODEL.md: {type(exc).__name__}"}, 1
    baseline = last_baseline(runs)

    n = runs[-1][0] + 1 if runs else 1
    out = audits / f"Run {n}"
    xdg = os.environ.get("XDG_CACHE_HOME", "")
    cache = Path(xdg) if os.path.isabs(xdg) else Path.home() / ".cache"
    work = cache / "dev-loop" / "audit" / hashlib.sha256(top.encode()).hexdigest()[:12] / f"Run {n}"
    try:
        work.parent.mkdir(parents=True, exist_ok=True)
        work.mkdir(mode=0o700)
    except OSError as exc:
        if os.path.lexists(work):
            return {"error": "run-folder-exists", "output": str(work)}, 1
        return {"error": f"cannot create {work}: {type(exc).__name__}"}, 1
    try:
        out.mkdir(parents=True)
    except OSError as exc:
        work.rmdir()
        if isinstance(exc, FileExistsError):
            return {"error": "run-folder-exists", "output": str(out)}, 1
        return {"error": f"cannot create {out}: {type(exc).__name__}"}, 1

    copy = work / "context" / "THREAT-MODEL.md"
    threat_model = None if model is None else str(copy)
    preload = ["--require", str(Path(__file__).with_name("agent_text.cjs"))] if agent_text else []
    planner = ["node", *preload, str(script), "--repo", top, "--out", str(work / "plan"), "--skip-symlinks"]
    planner += [word for path in scope for word in ("--scope", path)]
    planner += [word for path in exclude for word in ("--exclude", path)]
    if threat_model is not None:
        planner += ["--threat-model", threat_model]
    if baseline is not None:
        planner += ["--baseline", baseline, "--stale-only"]
    result = {
        "mode": "unit",
        "run": f"Run {n}",
        "output": str(out),
        "head": head,
        "first": release.current_record(start["text"]) is None,
        "profile": "unit",
        "budget": None,
        "scope": "whole",
        "base": None,
        "exclude": exclude,
        "kit_not_verified": not_verified,
        "prior_runs": [str(p) for _, p in runs],
        "sandbox": sandbox,
        "skill": str(skill),
        "work": str(work),
        "threat_model": threat_model,
        "baseline": baseline,
        "planner": shlex.join(planner),
    }
    try:
        if model is not None:
            path = copy
            path.parent.mkdir()
            path.write_bytes(model)
        if agent_text:
            path = work / "agent-text.json"
            path.write_text(json.dumps(agent_text))
        path = out / "plan.json"
        path.write_text(json.dumps(result))
    except OSError as exc:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(out, ignore_errors=True)
        return {"error": f"cannot write {path}: {type(exc).__name__}"}, 1
    return result, 0
