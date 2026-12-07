"""Tests for build_run/events.py: stamp, read, tool calls, session, last message, log lines."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401
from build_run import events

CLAUDE_TOOL = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}}
CLAUDE_TEXT = {"type": "assistant", "message": {"content": [{"type": "text", "text": "hello"}]}}
CODEX_CMD = {"type": "item.started", "item": {"type": "command_execution", "command": "ls -l"}}
CODEX_MSG = {"type": "item.completed", "item": {"type": "agent_message", "text": "done here"}}


class EventsTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_stamp_keeps_raw_text_of_a_non_json_line(self) -> None:
        path = self.dir / "events.jsonl"
        path.write_text(events.stamp("oops\n", 1.0) + events.stamp(json.dumps(CODEX_MSG), 2.0) + "{bad\n")
        self.assertEqual(events.read(path), [{"t": 1.0, "e": "oops"}, {"t": 2.0, "e": CODEX_MSG}])
        self.assertEqual(events.read(self.dir / "missing"), [])

    def test_tool_calls_of_both_harnesses(self) -> None:
        for event, want in [(CLAUDE_TOOL, True), (CLAUDE_TEXT, False), (CODEX_CMD, True), (CODEX_MSG, False), ("raw", False)]:
            self.assertEqual(events.is_tool_call(event), want, event)
        done = {"type": "item.completed", "item": {"type": "web_search", "query": "q"}}
        self.assertTrue(events.is_tool_call(done))

    def test_session_of_both_harnesses(self) -> None:
        self.assertEqual(events.session_of({"type": "thread.started", "thread_id": "T1"}), "T1")
        self.assertEqual(events.session_of({"type": "system", "session_id": "S1"}), "S1")
        self.assertEqual(events.session_of({"type": "result", "session_id": "S2"}), "S2")
        self.assertIsNone(events.session_of(CLAUDE_TEXT))
        self.assertIsNone(events.session_of("raw"))

    def test_last_tool_time_is_the_stamp_of_the_last_tool_call(self) -> None:
        records = [{"t": 1.0, "e": CLAUDE_TOOL}, {"t": 2.0, "e": CODEX_CMD}, {"t": 3.0, "e": CLAUDE_TEXT}]
        self.assertEqual(events.last_tool_time(records), 2.0)
        self.assertIsNone(events.last_tool_time([{"t": 3.0, "e": CLAUDE_TEXT}]))

    def test_last_message_prefers_last_md_then_result_then_text(self) -> None:
        md = self.dir / "last.md"
        result = {"type": "result", "result": "final"}
        records = [{"t": 1.0, "e": CLAUDE_TEXT}, {"t": 2.0, "e": result}, {"t": 3.0, "e": CODEX_MSG}]
        md.write_text("  from file \n")
        self.assertEqual(events.last_message(records, md), "from file")
        md.write_text("  \n")
        self.assertEqual(events.last_message(records, md), "final")
        self.assertEqual(events.last_message(records[:1], md), "hello")
        self.assertEqual(events.last_message(records[2:], self.dir / "none.md"), "done here")
        self.assertIsNone(events.last_message([], md))
        md.write_text("stale")
        self.assertEqual(events.last_message(records, None), "final")

    def test_log_lines_text_only_one_line_each(self) -> None:
        long = {"type": "assistant", "message": {"content": [{"type": "text", "text": "a\n  b " * 200}]}}
        lines = events.log_lines([{"t": 1.0, "e": long}], 10)
        self.assertEqual(len(lines), 1)
        self.assertEqual(len(lines[0]), 300)
        self.assertNotIn("\n", lines[0])
        records = [{"t": 1.0, "e": CLAUDE_TOOL}, {"t": 2.0, "e": CLAUDE_TEXT}, {"t": 3.0, "e": {"type": "result", "result": "ok"}}]
        self.assertEqual(events.log_lines(records, 2), ["text: hello", "result: ok"])
        change = {"type": "item.started", "item": {"type": "file_change", "changes": [{"path": "a"}, {"path": "b"}]}}
        mcp = {"type": "item.started", "item": {"type": "mcp_tool_call", "server": "s", "tool": "t"}}
        web = {"type": "item.started", "item": {"type": "web_search", "query": "q"}}
        started_msg = {"type": "item.started", "item": {"type": "agent_message", "text": "x"}}
        done_cmd = {"type": "item.completed", "item": {"type": "command_execution", "command": "ls -l"}}
        records = [{"t": 0, "e": e} for e in (CODEX_CMD, done_cmd, change, mcp, web, started_msg, CODEX_MSG, CLAUDE_TOOL)]
        self.assertEqual(
            events.log_lines(records, 20),
            ["tool command: ls -l", "tool file_change: a, b", "tool s.t", "tool web_search: q", "text: done here", 'tool Bash: {"command": "ls"}'],
        )


if __name__ == "__main__":
    unittest.main()
