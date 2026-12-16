"""Stream events of a headless Claude (`claude -p --output-format stream-json`) or Codex (`codex exec --json`) child.

Public API: `stamp`, `read`, `is_tool_call`, `session_of`, `last_tool_time`, `last_message`, `log_lines`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

CODEX_TOOLS = ("command_execution", "file_change", "mcp_tool_call", "web_search")
LINE_LIMIT = 300


def stamp(line: str, now: float) -> str:
    text = line.strip()
    try:
        event = json.loads(text)
    except ValueError:
        event = text
    return json.dumps({"t": now, "e": event}) + "\n"


def read(path: Path) -> list[dict]:
    try:
        text = path.read_text()
    except FileNotFoundError:
        return []
    records = []
    for line in text.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and "e" in record:
            records.append(record)
    return records


def _parts(event: dict) -> list[dict]:
    if event.get("type") != "assistant":
        return []
    content = (event.get("message") or {}).get("content")
    return [p for p in content if isinstance(p, dict)] if isinstance(content, list) else []


def _item(event: dict | str, started: bool, completed: bool) -> dict:
    if not isinstance(event, dict):
        return {}
    kinds = ("item.started",) * started + ("item.completed",) * completed
    item = event.get("item")
    return item if event.get("type") in kinds and isinstance(item, dict) else {}


def is_tool_call(event: dict | str) -> bool:
    if not isinstance(event, dict):
        return False
    return any(p.get("type") == "tool_use" for p in _parts(event)) or _item(event, True, True).get("type") in CODEX_TOOLS


def session_of(event: dict | str) -> str | None:
    if not isinstance(event, dict):
        return None
    if event.get("type") == "thread.started":
        return event.get("thread_id")
    if event.get("type") in ("system", "result"):
        return event.get("session_id")
    return None


def last_tool_time(records: list[dict]) -> float | None:
    times = [r["t"] for r in records if is_tool_call(r["e"])]
    return times[-1] if times else None


def _texts(event: dict | str) -> list[str]:
    if not isinstance(event, dict):
        return []
    texts = [p.get("text", "") for p in _parts(event) if p.get("type") == "text"]
    item = _item(event, False, True)
    if item.get("type") == "agent_message":
        texts.append(item.get("text", ""))
    return texts


def last_message(records: list[dict], last_md: Path | None) -> str | None:
    try:
        text = last_md.read_text().strip() if last_md else ""
    except FileNotFoundError:
        text = ""
    if text:
        return text
    events = [r["e"] for r in records]
    for event in reversed(events):
        if isinstance(event, dict) and event.get("type") == "result" and isinstance(event.get("result"), str):
            return event["result"]
    for event in reversed(events):
        texts = _texts(event)
        if texts:
            return texts[-1]
    return None


def _tool_line(item: dict) -> str | None:
    kind = item.get("type")
    if kind == "command_execution":
        return f"tool command: {item.get('command', '')}"
    if kind == "file_change":
        paths = ", ".join(str(c.get("path", "")) for c in item.get("changes") or [])
        return f"tool file_change: {paths}"
    if kind == "mcp_tool_call":
        return f"tool {item.get('server', '')}.{item.get('tool', '')}"
    if kind == "web_search":
        return f"tool web_search: {item.get('query', '')}"
    return None


def _lines_of(event: dict | str) -> list[str]:
    if not isinstance(event, dict):
        return []
    lines = []
    for part in _parts(event):
        if part.get("type") == "tool_use":
            lines.append(f"tool {part.get('name', '')}: {json.dumps(part.get('input', {}))}")
        elif part.get("type") == "text":
            lines.append(f"text: {part.get('text', '')}")
    if event.get("type") == "result" and isinstance(event.get("result"), str):
        lines.append(f"result: {event['result']}")
    line = _tool_line(_item(event, True, False))
    if line:
        lines.append(line)
    lines += [f"text: {t}" for t in _texts(event) if _item(event, False, True)]
    return lines


def log_lines(records: list[dict], count: int) -> list[str]:
    lines = [re.sub(r"\s+", " ", line)[:LINE_LIMIT] for r in records for line in _lines_of(r["e"])]
    return lines[-count:] if count > 0 else []
