#!/usr/bin/env python3
"""Held-out tests of the heredoc scan rule on the source wall, the `audit` read report, the main-session read rule,
the subagent run rule and the Codex agent text (spec: Heredoc Scan Fail Closed), seams 2 to 5.

Fixtures and seams: `heredoc_fail_closed_support.py` (seams 4 and 5); `source_dirs_wall_support.SourceWallRepo`
(seam 2: `source-wall`, a spec-tester PreToolUse JSON, main ref key `["internal/"]`); `test_kit_and_search_walls.
WallRepo` (seam 3: `audit`, a SubagentStop JSON with a Claude transcript of one Bash call and its result, after the
SubagentStart snapshot), with `tests/acceptance/a.py` added to its base files.
"""

from __future__ import annotations

import json
import unittest

from heldout_main_session_support import READ_LINE, REPO_ROOT, SUB_RUN_LINE
from heredoc_fail_closed_support import SUITE_A, SUITE_A_TEXT, Seam
from source_dirs_wall_support import SourceWallRepo
from test_kit_and_search_walls import WallRepo, claude_transcript

SUITE_HIT = f"{SUITE_A}:SECRET = 1\n"


class SourceWallTests(SourceWallRepo):
    def source_wall(self, command: str) -> tuple[int, dict]:
        payload = self.payload("Bash", {"command": command}, "spec-tester", self.repo)
        return self.cli("source-wall", stdin=json.dumps(payload))

    def test_o19_the_source_wall_scans_all_but_a_quoted_heredoc_body(self) -> None:
        """F3, O19 (D4): main ref key `["internal/"]`. A quoted heredoc that writes a test with a source path in its
        body: `deny` false. The same with `<<EOF`: `deny` true. A source read in a process substitution beside a
        heredoc: `deny` true."""
        self.main_key(["internal/"])
        cases = (('cat > tests/acceptance/test_h.py <<\'EOF\'\nPATH = "internal/x.go"\nEOF', False),
                 ('cat > tests/acceptance/test_h.py <<EOF\nPATH = "internal/x.go"\nEOF', True),
                 ("cat <<X <(\ncat internal/x.go\n)\nX", True))
        for command, deny in cases:
            with self.subTest(oracle="O19", command=command):
                code, out = self.source_wall(command)
                self.assertEqual((code, out.get("deny")), (0, deny), out)


class AuditTests(WallRepo):
    BASE_FILES = {SUITE_A: SUITE_A_TEXT}

    def audit_one(self, agent_id: str, command: str) -> tuple[int, dict]:
        """`audit` of an implementer transcript of one Bash call `command` whose result is the suite hit line."""
        self.start(agent_id, "implementer")
        return self.audit(agent_id, "implementer", claude_transcript(("Bash", {"command": command}, SUITE_HIT)))

    def test_o20_a_hidden_search_the_hook_missed_is_tainted(self) -> None:
        """F2, O20 (D4): an unquoted heredoc body substitution and a double-quoted substitution, each with the
        result `tests/acceptance/a.py:SECRET = 1`: a taint record with `paths` `["tests/acceptance/a.py"]`."""
        for n, command in enumerate(("cat <<X\n$(grep -r SECRET .)\nX", 'echo "$(grep -r SECRET .)"')):
            with self.subTest(oracle="O20", command=command):
                code, out = self.audit_one(f"impl-o20-{n}", command)
                self.assertEqual(code, 0, out)
                record = out.get("taint")
                self.assertIsInstance(record, dict, out)
                self.assertEqual(record.get("paths"), [SUITE_A], record)

    def test_o21_a_quoted_heredoc_note_is_no_taint(self) -> None:
        """F4, O21: a `<<'EOF'` note whose body holds a suite search, with the suite hit as its result: no taint."""
        code, out = self.audit_one("impl-o21", "cat > notes.md <<'EOF'\ngrep -r SECRET tests/acceptance\nEOF")
        self.assertEqual((code, out.get("taint")), (0, None), out)


class CodexAgentTextTests(unittest.TestCase):
    def test_o22_codex_agents_name_the_quoted_heredoc(self) -> None:
        """O22 (D6): `codex/agents/implementer.toml` and `codex/agents/spec-tester.toml` each hold `<<'EOF'`."""
        for name in ("implementer.toml", "spec-tester.toml"):
            with self.subTest(oracle="O22", file=name):
                self.assertIn("<<'EOF'", (REPO_ROOT / "codex" / "agents" / name).read_text())


class MainSessionReadTests(Seam):
    def test_o28_main_session_read_hidden_in_a_substitution_or_comment(self) -> None:
        """F5, O28 (D4 with Held-out Wall Main Session): main session, cwd `wt`, no review table. A suite read in a
        double-quoted `$( )`, a double-quoted backtick pair, an unquoted heredoc body and after a comment quote:
        `deny` true with the read line. The same read in a `<<'EOF'` note body: `deny` false."""
        self.expect_out("O28", (f'ls "$(cat {SUITE_A})"', f'ls "`cat {SUITE_A}`"', f"cat <<X\n$(cat {SUITE_A})\nX",
                                f"true #'\ncat {SUITE_A}\n#'"),
                        {"deny": True, "reason": READ_LINE}, cwd=self.wt, agent=None)
        self.expect_out("O28", (f"cat > notes.md <<'EOF'\ncat {SUITE_A}\nEOF",), {"deny": False}, cwd=self.wt,
                        agent=None)


class SubagentRunTests(Seam):
    def test_o29_implementer_suite_run_hidden_in_a_substitution_or_comment(self) -> None:
        """F5, O29 (D4 with Held-out Wall Main Session): an implementer. `scripts/acceptance.sh` in a double-quoted
        `$( )`, an unquoted heredoc body and after a comment quote: `deny` true with the subagent run line. The same
        run in a `<<'EOF'` note body: `deny` false."""
        self.expect_out("O29", ('ls "$(scripts/acceptance.sh)"', "cat <<X\n$(scripts/acceptance.sh)\nX",
                                "true #'\nscripts/acceptance.sh\n#'"),
                        {"deny": True, "reason": SUB_RUN_LINE})
        self.expect_allowed("O29", "cat > notes.md <<'EOF'\nscripts/acceptance.sh\nEOF")


if __name__ == "__main__":
    unittest.main()
