"""The `## Gardener` and `## Deferred` items of the project note: ids, groups, open rule, removal, ruling insert.

Public API: `parse`, `remove`, `add_ruling`, `item_key`, `PREFIX_RE`. Reuses the ruling grammar of `release_rulings`.
"""

from __future__ import annotations

import hashlib
import re

from release_rulings import CHECKBOX_RE, CLOSING_WORDS, FENCE_RE, LEGACY_RE, RULING_RE

PREFIX_RE = re.compile(r"^(encode|fix|keep|drop) \((\d{4}-\d{2}-\d{2})(?:, (https://\S+))?\): ")
LINE_RE = re.compile(r"[^\n]*\n|[^\n]+")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
FIX_REASON_RE = re.compile(r"#(\d+)\b")
SOURCES = {"Gardener": "gardener", "Deferred": "deferred"}


def _content(line: str) -> str:
    return line.rstrip("\r\n")


def _blank(line: str) -> bool:
    return not _content(line).strip()


def _split(text: str) -> tuple[dict | None, str]:
    rest = CHECKBOX_RE.sub("", text)
    match = PREFIX_RE.match(rest)
    if not match:
        return None, rest
    return {"verdict": match.group(1), "pr": match.group(3)}, rest[match.end():]


def item_key(first_line: str) -> str:
    text = first_line.lstrip()
    if text.startswith("- "):
        text = text[2:]
    body = _split(text.strip())[1]
    return "g-" + hashlib.sha256(" ".join(body.split()).encode()).hexdigest()[:12]


def _closes(stripped: str, fence: str) -> bool:
    return bool(stripped) and stripped[0] == fence[0] and len(stripped) >= len(fence) and not stripped.strip(fence[0])


def _rulings(lines: list[str]) -> tuple[bool, int | None]:
    fence = ""
    last: tuple[str, str] | None = None
    newest = ""
    newest_closes = False
    for line in lines:
        content = _content(line)
        stripped = content.strip()
        if fence:
            if _closes(stripped, fence):
                fence = ""
            continue
        opener = FENCE_RE.match(stripped)
        if opener:
            fence = opener.group(1)
            continue
        ruling = RULING_RE.match(content)
        if not ruling:
            continue
        word = ruling.group(2)
        reason = content[ruling.end(2):].strip()
        closes = word in CLOSING_WORDS
        if closes and LEGACY_RE.search(reason):
            continue
        last = (word, reason)
        if ruling.group(1) >= newest:
            newest = ruling.group(1)
            newest_closes = closes
    if last is None:
        return False, None
    fix = FIX_REASON_RE.match(last[1]) if last[0] == "fix" else None
    return last[0] in CLOSING_WORDS and newest_closes, int(fix.group(1)) if fix else None


def _span(lines: list[str], start: int, fenced: bool = False) -> tuple[int, int]:
    end = start + 1
    fence = ""
    while end < len(lines):
        content = _content(lines[end])
        if fence:
            if content.startswith(("- ", "## ")):
                break
            if _closes(content.strip(), fence):
                fence = ""
        elif fenced and (opener := FENCE_RE.match(content.strip())):
            fence = opener.group(1)
        elif not (_blank(lines[end]) or content[0] in " \t"):
            break
        end += 1
    scan = end
    while scan > start + 1 and _blank(lines[scan - 1]):
        scan -= 1
    return scan, end


def _scan(text: str) -> tuple[list[str], list[dict]]:
    lines = LINE_RE.findall(text)
    entries: list[dict] = []
    seen: dict[str, int] = {}
    source = None
    index = 0

    def add(start: int, end: int, first: str, group: str | None, gline: int | None) -> dict:
        base = item_key(first)
        seen[base] = seen.get(base, 0) + 1
        prefix, body = _split(first)
        date = DATE_RE.match(body) or DATE_RE.match(group or "")
        entry = {
            "id": base if seen[base] == 1 else f"{base}-{seen[base]}",
            "source": source,
            "group": group,
            "date": date.group(0) if date else None,
            "text": first,
            "body": body,
            "prefix": prefix,
            "full": "\n".join(_content(line) for line in lines[start:end]),
            "start": start,
            "end": end,
            "gline": gline,
            "closed": False,
            "fix": None,
        }
        if source == "deferred":
            entry["closed"], entry["fix"] = _rulings(lines[start + 1:end])
        entries.append(entry)
        return entry

    while index < len(lines):
        content = _content(lines[index])
        if content.startswith("## "):
            source = SOURCES.get(content[3:].strip())
        elif source and content.startswith("- "):
            end, after = _span(lines, index, source == "deferred")
            first = content[2:].rstrip()
            kids = [k for k in range(index + 1, end) if not _blank(lines[k])][:1]
            child = _content(lines[kids[0]]) if kids else ""
            if source == "gardener" and first.endswith(":") and re.match(r"[ \t]+- ", child):
                pad = len(child) - len(child.lstrip())
                starts = [
                    k for k in range(kids[0], end)
                    if len(_content(lines[k])) - len(_content(lines[k]).lstrip()) == pad and _content(lines[k]).lstrip().startswith("- ")
                ]
                for n, k in enumerate(starts):
                    stop = starts[n + 1] if n + 1 < len(starts) else end
                    while stop > k + 1 and _blank(lines[stop - 1]):
                        stop -= 1
                    add(k, stop, _content(lines[k]).lstrip()[2:].rstrip(), first.strip(), index)
            else:
                add(index, end, first, None, None)
            index = after - 1
        index += 1
    return lines, entries


def parse(text: str) -> dict:
    _, entries = _scan(text)
    keys = ("id", "source", "group", "date", "text", "body", "prefix", "full")
    items = [
        {key: e[key] for key in keys}
        for e in entries
        if e["source"] == "gardener" or (not e["closed"] and e["fix"] is None)
    ]
    fixes = [{"id": e["id"], "text": e["text"], "issue": e["fix"]} for e in entries if e["fix"] is not None]
    return {"items": items, "fix_rulings": fixes}


def remove(text: str, ids: set[str]) -> str:
    lines, entries = _scan(text)
    drop: set[int] = set()
    groups: dict[int, list[dict]] = {}
    for e in entries:
        if e["source"] != "gardener":
            continue
        if e["gline"] is not None:
            groups.setdefault(e["gline"], []).append(e)
        if e["id"] in ids:
            drop.update(range(e["start"], e["end"]))
    for gline, kids in groups.items():
        if all(k["id"] in ids for k in kids):
            drop.add(gline)
    return "".join(line for n, line in enumerate(lines) if n not in drop)


def add_ruling(text: str, item_id: str, line: str) -> str:
    lines, entries = _scan(text)
    entry = next((e for e in entries if e["source"] == "deferred" and e["id"] == item_id), None)
    if entry is None:
        raise ValueError(f"no Deferred item {item_id}")
    last = lines[entry["end"] - 1]
    ending = last[len(_content(last)):]
    if ending:
        lines.insert(entry["end"], line + ending)
    else:
        lines[entry["end"] - 1] = last + "\n"
        lines.insert(entry["end"], line)
    return "".join(lines)
