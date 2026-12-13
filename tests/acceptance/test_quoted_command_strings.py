#!/usr/bin/env python3
"""Held-out tests of the command string rule of `search-wall` (spec: Quoted Command Strings).

Each test docstring names the `## Acceptance oracle` lines (O<n>) it checks and the `## Acceptance flows` item (F<n>)
it belongs to. Seam 1: `devloop.py search-wall` (kit source), stdin one PreToolUse `Bash` JSON, stdout
`{"deny", "reason"}`, exit 0, `$CLAUDE_PROJECT_DIR` the main checkout.

Fixture: the Held-out Wall Main Session oracle fixture (`heldout_main_session_support.Project`: main checkout
`acme-gizmos` on `main` with `dev-loop.json` (`commands.acceptance` `make acceptance`), `src/app.py`, `docs/plan.md`,
`scripts/acceptance.sh`, `tests/acceptance/test_x.py`, the kit CLI; `origin/main` at `main`; linked worktree `wt` on
`feat/x`). "Before": no review table; "After": `review-save --reviewer code-review` in `wt`. "D" is
`python3 .agents/skills/dev-loop/scripts/devloop.py`, "T" is `tests/acceptance/test_x.py`.
Every name in the scratch repo is invented.
"""

from __future__ import annotations

import json
import re
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from heldout_main_session_support import (D, MAIN_RUN_LINE, READ_LINE, REPO_ROOT, RUN_LINES, SUB_RUN_LINE,
                                          SUITE_FILE as T, Project)
from heredoc_fail_closed_support import IMPLEMENTER, Seam

O1 = (f"sh -c 'cat {T}'", f'bash -c "cat {T}"', "sh -c 'cd tests; cat acceptance/test_x.py'", f'eval "cat {T}"')
O2 = (f"ssh host 'cat {T}'", f"watch 'cat {T}'", f"su -c 'cat {T}'", f"$SHELL -c 'cat {T}'",
      f"timeout 5 fish -c 'cat {T}'", f"tool --command='cat {T}'", f"{D} logged --name x -- sh -c 'cat {T}'")
O3 = (f"sh -c \"bash -c 'cat {T}'\"", f"sh -c 'cat \"{T}'")
O4 = (f'git commit -m "fix {T} name"',
      f'{D} decide --kind discovery --what "{T} is slow" --why x --evidence y',
      f'gh pr create --title t --body "see {T} for the case"',
      f'echo "cat {T}"',
      "sh -c 'cat src/app.py'",
      f'grep -n "{T} is" docs/plan.md',
      f"python3 -c \"print('{T}')\"",
      f'env GIT_EDITOR=true git commit -m "fix {T} name"',
      f'{D} logged --name commit -- git commit -m "fix {T} name"')
O5 = (f'python3 tool.py "see {T}"', f'timeout 60 gh pr create --title t --body "see {T}"',
      f"watch 'cat {T}' x/devloop.py decide")
O6 = ("ssh host 'make acceptance'", "watch 'scripts/acceptance.sh'", f"su -c '{D} acceptance'",
      "timeout 5 fish -c 'make acceptance'")
O7 = ('grep -n "make acceptance" docs/plan.md',
      f'{D} logged --name commit -- git commit -m "run make acceptance later"',
      'git commit -m "run make acceptance later"',
      f'{D} decide --kind discovery --what "ran scripts/acceptance.sh" --why x --evidence y',
      'gh pr comment 1 --body "make acceptance is green"',
      "sh -c 'make test'")


class Fixture(Project):
    """The oracle fixture of Held-out Wall Main Session, with the seam 1 helpers of Heredoc Scan Fail Closed."""

    decide = Seam.decide
    expect_out = Seam.expect_out

    def expect_read_deny(self, oracle: str, commands: tuple[str, ...]) -> None:
        self.expect_out(oracle, commands, {"deny": True, "reason": READ_LINE}, cwd=self.wt, agent=None)

    def expect_allow(self, oracle: str, commands: tuple[str, ...], cwd: Path | None = None) -> None:
        self.expect_out(oracle, commands, {"deny": False}, cwd=cwd or self.wt, agent=None)

    def expect_no_run_deny_out(self, oracle: str, commands: tuple[str, ...], cwd: Path) -> None:
        """Each command's `search-wall` JSON (exit 0) is no deny with a run line."""
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(zip(commands, pool.map(lambda command: self.decide(command, cwd, IMPLEMENTER), commands)))
        for command, done in results:
            with self.subTest(oracle=oracle, command=command):
                detail = f"exit {done.returncode}: {done.stdout[-400:]!r} {done.stderr[-400:]!r}"
                self.assertEqual(done.returncode, 0, detail)
                out = json.loads(done.stdout)
                self.assertIsInstance(out, dict, detail)
                self.assertFalse(out.get("deny") is True and out.get("reason") in RUN_LINES, detail)


class MainSessionReadTests(Fixture):
    def test_o1_a_shell_command_string_is_read_again(self) -> None:
        """F1, O1 (D1, D2): main session, cwd `wt`, Before. A suite read given to `sh -c`, `bash -c` (a `cd` in the
        string), and `eval`: read deny."""
        self.expect_read_deny("O1", O1)

    def test_o2_a_command_string_of_an_unknown_wrapper_is_read_again(self) -> None:
        """F1, O2 (D1, D2, D4): main session, cwd `wt`, Before. A suite read in a quoted word of `ssh`, `watch`,
        `su -c`, `$SHELL -c`, `timeout 5 fish -c`, an option value `--command=` and a `devloop.py logged` argv:
        read deny."""
        self.expect_read_deny("O2", O2)

    def test_o3_nested_and_unreadable_command_strings(self) -> None:
        """O3 (D6, D7): main session, cwd `wt`, Before. A suite read in a command string inside a command string,
        and in a string with an unclosed quote: read deny."""
        self.expect_read_deny("O3", O3)

    def test_o4_o5_carriers_stay_open_other_prose_is_denied(self) -> None:
        """F1, O4 and O5 (D4, D5, D8): main session, cwd `wt`, Before. Text carriers (`git`, `gh`, `echo`,
        `decide`, peeled `env` and `devloop.py logged`), a string with no suite path, a `grep` pattern and a
        `python -c` value: `deny` false. Prose in a command that is no carrier (`python3 tool.py`, a `timeout`
        wrapped `gh`, a `devloop.py decide` word at another position): read deny."""
        self.expect_allow("O4", O4)
        self.expect_read_deny("O5", O5)


class RunTests(Fixture):
    def test_o6_o7_a_suite_run_in_a_command_string_and_reader_exceptions(self) -> None:
        """F2, O6 and O7 (D3, D4): a suite run in a quoted word of `ssh`, `watch`, `su -c` and `timeout 5 fish -c`:
        run deny with the subagent run line for an `implementer` in `wt` and in the main checkout, with the main run
        line for the main session in `wt` Before. For an `implementer` in `wt`, a `grep` pattern, carrier text
        (`git`, `gh`, `decide`, a logged `git commit`) and a string that runs no suite: no run deny."""
        for cwd in (self.wt, self.main):
            with self.subTest(cwd=cwd.name):
                self.expect_out("O6", O6, {"deny": True, "reason": SUB_RUN_LINE}, cwd=cwd, agent=IMPLEMENTER)
        self.expect_out("O6", O6, {"deny": True, "reason": MAIN_RUN_LINE}, cwd=self.wt, agent=None)
        self.expect_no_run_deny_out("O7", O7, self.wt)


class OpenSessionTests(Fixture):
    def test_o8_after_the_review_table_and_in_the_main_checkout_all_open(self) -> None:
        """O8: main session. Each call of O1, O2, O3, O5 and the main-session calls of O6: denied in `wt` Before,
        `deny` false in the main checkout with no marker, and `deny` false in `wt` After."""
        calls = O1 + O2 + O3 + O5 + O6
        self.expect_out("O8 before", calls, {"deny": True}, cwd=self.wt, agent=None)
        self.expect_allow("O8 main checkout", calls, cwd=self.main)
        self.after(self.wt)
        self.expect_allow("O8 after", calls, cwd=self.wt)


class ContractTextTests(unittest.TestCase):
    def test_o9_the_contract_names_the_command_string_rule_and_the_carriers(self) -> None:
        """O9 (D9): `reference/cli/search-wall.md` holds `command string` in its Read rule line and names the
        carriers `git`, `gh` and `decide`."""
        text = (REPO_ROOT / "reference" / "cli" / "search-wall.md").read_text()
        read_rule = [line for line in text.splitlines() if line.startswith("- Read rule")]
        self.assertEqual(len(read_rule), 1, "one Read rule line")
        self.assertRegex(read_rule[0], re.compile(r"command string", re.IGNORECASE))
        for carrier in ("`git`", "`gh`", "`decide`"):
            with self.subTest(carrier=carrier):
                self.assertIn(carrier, text)


class FlowTests(Fixture):
    def test_f1_main_session_reads_through_strings_then_commits_and_logs(self) -> None:
        """F1: a main session in `wt`, before the first review table, reads T through `sh -c '...'` and then through
        `ssh host '...'`: both read deny. It commits with a message that names T and logs a `decide` row that names
        it: both `deny` false."""
        self.expect_read_deny("F1 read", (f"sh -c 'cat {T}'", f"ssh host 'cat {T}'"))
        self.expect_allow("F1 text", (f'git commit -m "fix {T} name"',
                                      f'{D} decide --kind discovery --what "{T} is slow" --why x --evidence y'))

    def test_f2_a_brief_tells_an_implementer_to_run_the_suite_through_fish(self) -> None:
        """F2: an `implementer` in `wt` runs `timeout 5 fish -c 'make acceptance'`: denied with the subagent run
        line."""
        self.expect_out("F2", ("timeout 5 fish -c 'make acceptance'",), {"deny": True, "reason": SUB_RUN_LINE},
                        cwd=self.wt, agent=IMPLEMENTER)


if __name__ == "__main__":
    unittest.main()
