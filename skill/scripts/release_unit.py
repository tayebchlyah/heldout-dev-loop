"""`release-record` of a unit audit: the checked run is stored in its run folder, then written into the project note."""

from __future__ import annotations

import contextlib
import fcntl
import functools
import json
from datetime import date
from pathlib import Path

import release
import release_carry
import release_unit_check
from devloop import AUDITS


def record(repo: Path, note: Path, run: Path, base: str | None) -> tuple[dict, int]:
    """Check a finished unit run, then write its files into `run` and its lines into the project note `note`. Exit 0,
    else 1 with `error` and the note untouched."""
    checked = release_unit_check.check(repo, run, base)
    if "error" in checked:
        return checked, 1
    today = date.today().isoformat()
    name, sha, findings = run.name, checked["sha"], checked["findings"]
    with open(release.note_lock(repo), "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        try:
            text = note.read_text()
        except (OSError, ValueError) as exc:
            return {"error": f"cannot read {note.name}: {type(exc).__name__}"}, 1
        if release.recorded(text, name):
            return {"error": "already-recorded"}, 1
        garden_prints = release.known_prints(text)[1]
        open_items = release.security_items(text)[0]
        deferred: list[str] = []
        block: list[str] = []
        carried: list[dict] = []
        reopened: list[dict] = []
        low: list[str] = []
        skipped: list[str] = []
        for finding in findings:
            fingerprint, verdict, is_low = finding["fingerprint"], finding["verdict"], finding["low"]
            same = functools.partial(recorded_as, run.parent, finding)
            hidden = any(item["fingerprint"] == fingerprint and (item["verdict"] == "confirmed" or verdict != "confirmed")
                         and same(item["source"]) for item in open_items)
            if hidden or is_low and fingerprint in garden_prints:
                skipped.append(fingerprint)
                continue
            rest = (f"{release.one_line(finding['title']) or 'untitled'}. Fingerprint `{fingerprint}`. "
                    f"Details: {AUDITS}/{name}/FINAL-REPORT.md.")
            if is_low:
                low.append(f"- {today} (security, low, {name}): {rest}")
                continue
            deferred.append(f"- {today} (security, {verdict}, {name}): {rest}")
            block.append(deferred[-1])
            found = release_carry.carry(repo, text, fingerprint, [{"file": finding["file"]}], sha, today,
                                        words=("accept", "close"), confirmed=verdict == "confirmed", same=same)
            if found is not None:
                (carried if found[0] == "carried" else reopened).append(found[1])
                block.extend([found[2]] if found[2] else [])
        hardening = checked["hardening"]
        gardener = (f"- {today} (security, hardening, {name}): {hardening} hardening notes, see "
                    f"{AUDITS}/{name}/FINAL-REPORT.md") if hardening else None
        confirmed = sum(f["verdict"] == "confirmed" for f in findings)
        line = (f"- {today} {name} at {sha}: confirmed {confirmed}, needs validation {len(findings) - confirmed}, "
                f"hardening {hardening}, profile unit, scope whole")
        metadata = run / "run-metadata.json"
        target = run
        done = False
        try:
            for stored, data in checked["files"].items():
                target = run / stored
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            target = metadata
            metadata.write_text(json.dumps({
                "run_id": name,
                "source_ref": {"commit": sha, "dirty": False},
                "profile": "unit",
                "budget": None,
                "scope_paths": {"scope": "whole", "exclude": checked["exclude"]},
                "allowed_gaps": checked["allowed_gaps"],
                "not_reviewed": checked["not_reviewed"],
                "kit_not_verified": checked["kit_not_verified"],
                "run_status": "complete",
            }))
            target = note
            release.write_run(note, text, name, today, block, [*low, *([gardener] if gardener else [])], line)
            done = True
        except (OSError, UnicodeError) as exc:
            return {"error": f"cannot write {target}: {type(exc).__name__}"}, 1
        finally:
            if not done and not holds_record(note, name):
                with contextlib.suppress(OSError):
                    metadata.unlink(missing_ok=True)
    return {"record": line, "deferred": deferred, "carried": carried, "reopened": reopened, "low": low,
            "skipped": skipped, "gardener": gardener, "allowed_gaps": checked["allowed_gaps"],
            "not_reviewed": checked["not_reviewed"], "kit_not_verified": checked["kit_not_verified"]}, 0


def holds_record(note: Path, name: str) -> bool:
    try:
        return release.recorded(note.read_text(), name)
    except (OSError, ValueError):
        return False


def recorded_as(audits: Path, finding: dict, source: str) -> bool:
    try:
        data = release_unit_check.plain_file(audits / source, "final.json")
        records = release_unit_check.parse(data, "final.json").get("findings")
    except (release_unit_check.Invalid, OSError, ValueError):
        return False
    wanted = identity(finding)
    return wanted is not None and isinstance(records, list) and any(
        isinstance(record, dict) and record.get("id") == finding["fingerprint"] and identity(record) == wanted
        for record in records)


def identity(record: dict) -> tuple[str, str | None, str] | None:
    file, category, title = (record.get(key) for key in ("file", "category", "title"))
    if not (isinstance(file, str) and isinstance(title, str) and (category is None or isinstance(category, str))):
        return None
    return release.one_line(file), None if category is None else release.one_line(category), release.one_line(title)
