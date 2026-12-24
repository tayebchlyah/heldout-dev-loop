"""Check of a finished unit audit run before it is recorded: the files of its work folder, the commit, the upstream
steps, the scope and the coverage. Every file is untrusted. Writes nothing.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import release_scope
import size

REQUIRED = ("final.json", "FINAL-REPORT.md", "plan/plan.json", "report/findings.json", "report/baseline.json",
            "report/report.md")
OPTIONAL = ("report/cross-unit.json", "report/chains/cross-unit.json")
UNIT_REPORTS = ("report/findings.json", *OPTIONAL)
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]*")
SHA_RE = re.compile(r"[0-9a-f]{40}")
SEVERITIES = ("low", "medium", "high", "critical")
VARIANT_GAP = "The variant search did not run:"
STOP_WORDS = frozenset("a an and are as at be by can for from in into is it its no not of on or that the this to via "
                       "when with without".split())
NEAR_LINES, SAME_CATEGORY_LINES, TITLE_OVERLAP = 3, 15, 0.7


class Invalid(Exception):
    pass


def check(repo: Path, run: Path, base: str | None) -> dict:
    """The checked result of the finished unit run `run`, else `{"error": ...}`: `bad-base`, `invalid-run`,
    `run-incomplete`, `bad-scope` or `unreviewed`."""
    if base is not None:
        return {"error": "bad-base"}
    try:
        repo = Path(os.fsdecode(size.git(repo, "rev-parse", "--show-toplevel")).strip())
        head, files, docs = load(run)
        final = read_final(docs["final.json"])
        scope, skipped, in_units, overflow = read_plan(docs["plan/plan.json"])
        reviewed = read_baseline(docs["report/baseline.json"])
        reports = {name: report_findings(docs[name], name) for name in UNIT_REPORTS if name in docs}
        records = [record for found in reports.values() for record in found]
        for name, found in reports.items():
            for record in found:
                if record["id"] not in final["ids"] and not joined(record, records, final["kept"]):
                    raise Invalid(f"final.json: no finding {record['id']} of {name}")
        final["gaps"] += [f"Findings rejected by the output contract in {name}: {count}."
                          for name in reports if (count := rejected(docs[name], name))]
        entries = size.tree(repo, head)
        if final["gaps"]:
            return {"error": "run-incomplete", "gaps": final["gaps"]}
        kit, not_verified = release_scope.kit_copies(repo, head, entries)
        planned = release_scope.planned(repo, entries, kit)
        expected = release_scope.upstream_scope(*planned)
        if scope != expected:
            return {"error": "bad-scope", "expected": sorted(expected), "found": sorted(scope)}
        unreviewed, not_reviewed = release_scope.coverage(repo, head, entries, kit, reviewed, skipped, in_units,
                                                          overflow)
    except (Invalid, OSError, size.GitError) as exc:
        return {"error": "invalid-run", "tail": str(exc)}
    if unreviewed:
        return {"error": "unreviewed", "paths": unreviewed}
    return {"sha": head, "exclude": planned[1], "findings": final["findings"], "hardening": final["hardening"],
            "files": files, "allowed_gaps": final["allowed_gaps"], "not_reviewed": not_reviewed,
            "kit_not_verified": not_verified}


def load(run: Path) -> tuple[str, dict[str, bytes], dict[str, dict]]:
    meta = parse(plain_file(run, "plan.json"), "plan.json")
    work = need(meta.get("work"), str, "plan.json", "work")
    if not os.path.isabs(work):
        raise Invalid("plan.json: work is no absolute path")
    work = Path(work)
    names = [*REQUIRED, *(name for name in OPTIONAL if os.path.lexists(work / name))]
    files = {name: plain_file(work, name) for name in names}
    docs = {name: parse(data, name) for name, data in files.items() if name.endswith(".json")}
    head = meta.get("head")
    commits = {"plan.json": head, **{name: doc.get("commit") for name, doc in docs.items()}}
    for name, commit in commits.items():
        if not (isinstance(commit, str) and SHA_RE.fullmatch(commit) and commit == head):
            raise Invalid(f"{name}: not the 40 digit commit of the run")
    return head, files, docs


def plain_file(folder: Path, name: str) -> bytes:
    """The bytes of the file `name` of `folder`; `Invalid` when it is missing, linked or no file."""
    path = folder / name
    if not path.is_file() or path.resolve() != folder.resolve() / name:
        raise Invalid(f"{name}: missing, or no plain file")
    return path.read_bytes()


def parse(data: bytes, name: str) -> dict:
    """The JSON object in `data`, else `Invalid` naming `name`."""
    try:
        value = json.loads(data.decode())
    except (ValueError, RecursionError) as exc:
        raise Invalid(f"{name}: {type(exc).__name__}") from None
    return need(value, dict, name, "top value")


def need(value: object, kind: type, name: str, key: str):
    if not isinstance(value, kind) or kind is int and (isinstance(value, bool) or not 0 <= value < 2 ** 63):
        raise Invalid(f"{name}: bad {key}")
    if kind is str:
        try:
            value.encode()
        except UnicodeEncodeError:
            raise Invalid(f"{name}: bad {key}") from None
    return value


def texts(value: object, name: str, key: str) -> list[str]:
    return [need(item, str, name, key) for item in need(value, list, name, key)]


def read_final(doc: dict) -> dict:
    name = "final.json"
    steps = need(doc.get("steps"), dict, name, "steps")
    unit = need(steps.get("unit"), dict, name, "steps.unit")
    total, reviewed, carried, failed = (need(unit.get(k), int, name, f"steps.unit.{k}")
                                        for k in ("total", "reviewed", "carried", "failed"))
    second_check = need(steps.get("second_check", False), bool, name, "steps.second_check")
    passes = texts(steps.get("passes", []), name, "steps.passes")
    nothing = texts(steps.get("nothing_to_do", []), name, "steps.nothing_to_do")
    primitives, facts = (len(need(doc.get(k, []), list, name, k)) for k in ("primitives", "open"))
    records = [item for k in ("primitives", "refuted") for item in need(doc.get(k, []), list, name, k)
               if isinstance(item, dict)]
    ids = {item["id"] for item in records if isinstance(item.get("id"), str)}
    kept = set(ids)
    upstream = texts(doc.get("gaps"), name, "gaps")

    findings, unchecked = [], []
    for item in need(doc.get("findings"), list, name, "findings"):
        need(item, dict, name, "findings")
        ident, title, file, severity = (need(item.get(k), str, name, f"findings.{k}")
                                        for k in ("id", "title", "file", "severity"))
        if not ID_RE.fullmatch(ident):
            raise Invalid(f"{name}: bad findings.id")
        if any(found["fingerprint"] == ident for found in findings):
            raise Invalid(f"{name}: finding id {ident} twice")
        also = texts(item.get("also", []), name, "findings.also")
        also_ids = [entry.split()[0] for entry in also if entry.split()]
        ids.update([ident, *also_ids])
        if ident in also_ids:
            kept.add(ident)
        verdict, checked = None, None
        if item.get("check") is not None:
            result = need(item["check"], dict, name, "findings.check")
            verdict = need(result.get("verdict"), str, name, "findings.check.verdict")
            checked = result.get("severity")
            if checked is not None:
                need(checked, str, name, "findings.check.severity")
        if verdict not in ("confirmed", "unclear"):
            unchecked.append(ident)
        findings.append({"fingerprint": ident, "title": title, "file": file, "category": item.get("category"),
                         "verdict": "confirmed" if verdict == "confirmed" else "needs-validation",
                         "low": (checked if checked in SEVERITIES else severity) in ("low", "informational")})

    gaps = [gap for gap in upstream if not gap.startswith(VARIANT_GAP)]
    if failed > 0 or reviewed + carried < total:
        gaps.append(f"Units not reviewed: {failed} failed, {reviewed + carried} of {total} reviewed or carried.")
    absent = []
    if not second_check:
        absent.append("The second check did not run.")
    if "round1" not in passes and not any(entry.startswith("cross-unit pass (") for entry in nothing):
        absent.append("The cross-unit pass did not run.")
    if primitives >= 2 and "chains" not in passes:
        absent.append("The chain step did not run.")
    gaps += [gap for gap in absent if gap not in gaps]
    if unchecked:
        gaps.append(f"Findings without a check verdict of confirmed or unclear: {', '.join(unchecked)}.")
    return {"findings": findings, "ids": ids, "kept": kept, "hardening": primitives + facts, "gaps": gaps,
            "allowed_gaps": [gap for gap in upstream if gap.startswith(VARIANT_GAP)]}


def report_findings(doc: dict, name: str) -> list[dict]:
    records = []
    for item in need(doc.get("findings"), list, name, "findings"):
        need(item, dict, name, "findings")
        record = {key: need(item.get(key), str, name, f"findings.{key}") for key in ("id", "file")}
        for key, kind, absent in (("line", int, 0), ("category", str, ""), ("title", str, "")):
            value = item.get(key)
            record[key] = absent if value is None else need(value, kind, name, f"findings.{key}")
        check = item.get("check")
        verdict = None if check is None else need(check, dict, name, "findings.check").get("verdict")
        record["verdict"] = None if verdict is None else need(verdict, str, name, "findings.check.verdict")
        records.append(record)
    return records


def rejected(doc: dict, name: str) -> int:
    summary = need(doc.get("summary", {}), dict, name, "summary")
    return need(summary.get("rejected", 0), int, name, "summary.rejected")


def joined(lost: dict, records: list[dict], kept: set[str]) -> bool:
    todo, rest = [lost], records
    while todo:
        at = todo.pop()
        if at["id"] in kept and rank(at) >= rank(lost):
            return True
        todo += [other for other in rest if same_defect(at, other)]
        rest = [other for other in rest if not same_defect(at, other)]
    return False


def rank(record: dict) -> int:
    return {"confirmed": 2, "refuted": 0, "not-security": 0}.get(record["verdict"], 1)


# sameDefect of unit-review/merge-units.cjs at ff8913ca900023b4b50b7d0db54fb9c321d7d29f: allow-comment: dependency
def same_defect(a: dict, b: dict) -> bool:
    if a["file"] != b["file"]:
        return False
    apart = abs(a["line"] - b["line"])
    other_category = a["category"] and b["category"] and a["category"] != b["category"]
    if apart <= NEAR_LINES and not other_category and not a["verdict"] == b["verdict"] == "confirmed":
        return True
    first, second = title_words(a["title"]), title_words(b["title"])
    if first and first == second:
        return True
    near = apart <= NEAR_LINES or bool(a["category"]) and a["category"] == b["category"] and apart <= SAME_CATEGORY_LINES
    if not near or not first or not second:
        return False
    return len(set(first) & set(second)) / min(len(set(first)), len(set(second))) >= TITLE_OVERLAP


def title_words(title: str) -> list[str]:
    return [word for word in re.split(r"[^a-z0-9]+", title.lower()) if word and word not in STOP_WORDS]


def read_plan(doc: dict) -> tuple[set[str], dict[str, list[str]], set[str], bool]:
    name = "plan/plan.json"
    scope = set(texts(doc.get("scope"), name, "scope"))
    skipped, overflow = {}, False
    for reason, entry in need(doc.get("skipped"), dict, name, "skipped").items():
        need(entry, dict, name, "skipped")
        skipped[reason] = texts(entry.get("files"), name, "skipped.files")
        count = need(entry.get("count"), int, name, "skipped.count")
        overflow |= reason in release_scope.SKIP_REASONS and count > len(skipped[reason])
    files = need(doc.get("files"), dict, name, "files")
    for entry in files.values():
        need(entry, dict, name, "files")
    return scope, skipped, set(files), overflow


def read_baseline(doc: dict) -> dict[str, str]:
    name = "report/baseline.json"
    return {path: need(need(entry, dict, name, "files").get("blob"), str, name, "files.blob")
            for path, entry in need(doc.get("files"), dict, name, "files").items()}
