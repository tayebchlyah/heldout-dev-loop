#!/usr/bin/env python3
"""Held-out tests of the suite run wall, the Codex wall and `search-wall` (spec: Held-out Wall Main Session).

Fixture and seams: `heldout_main_session_support.py`.
"""

from __future__ import annotations

import unittest

from heldout_main_session_support import (
    COMMIT_WITH_SUITE_PATH, D, MAIN_RUN_LINE, NOT_RUNS, READ_LINE, RUN_CALLS, RUN_SET, SEARCH_LINE, SUB_RUN_LINE,
    SUITE_FILE, Project, bash, monitor,
)


class ClaudeSubagentRunTests(Project):
    def test_o10_o12_only_spec_tester_runs_the_suite(self) -> None:
        """O10: Claude `implementer` and `general-purpose`, cwd `wt` and the main checkout, `Bash` and `Monitor`:
        the run set gives the subagent run line; `make test`, `make acceptance-report`, `cat
        scripts/acceptance.sh` and `D gate --summary` get no run deny. O12, Claude part: `spec-tester` gets no run
        deny."""
        runs = [wrap(command) for command in RUN_SET for wrap in (bash, monitor)]
        others = [wrap(command) for command in (*NOT_RUNS, "cat scripts/acceptance.sh") for wrap in (bash, monitor)]
        for agent in ("implementer", "general-purpose"):
            for where, cwd in (("wt", self.wt), ("main checkout", self.main)):
                def run(call, agent=agent, cwd=cwd):
                    return self.claude(call, cwd, agent)

                self.expect("O10", self.batch(runs, run), SUB_RUN_LINE, f"{agent} in {where}")
                self.expect_no_run_deny("O10", self.batch(others, run), f"{agent} in {where}")
        tester = self.batch(RUN_CALLS, lambda call: self.claude(call, self.wt, "spec-tester"))
        self.expect_no_run_deny("O12", tester, "spec-tester in wt")


class MainRefCommandsTests(Project):
    def test_o11_the_run_match_reads_commands_at_the_main_ref(self) -> None:
        """O11: an implementer in `wt`. The branch maps `commands.acceptance` to `make e2e`, `main` keeps `make
        acceptance`: `make e2e` gets no run deny, `make acceptance` exit 2. No `commands` key at the main ref:
        `make acceptance` gets no run deny, `D acceptance` exit 2. Main ref `cd e2e && npx playwright test`: `npx
        playwright test` exit 2, `cd e2e` no run deny."""
        def run(call):
            return self.claude(call, self.wt, "implementer")

        self.commit(self.wt, {"dev-loop.json": (self.wt / "dev-loop.json").read_text().replace(
            '"make acceptance"', '"make e2e"')}, "Map the suite to make e2e")
        self.expect_no_run_deny("O11", self.batch([bash("make e2e")], run), "branch make e2e")
        self.expect("O11", self.batch([bash("make acceptance")], run), SUB_RUN_LINE, "branch make e2e")

        self.main_config(None)
        self.expect_no_run_deny("O11", self.batch([bash("make acceptance")], run), "no commands key")
        self.expect("O11", self.batch([bash(f"{D} acceptance")], run), SUB_RUN_LINE, "no commands key")

        self.main_config({"acceptance": "cd e2e && npx playwright test"})
        self.expect("O11", self.batch([bash("npx playwright test")], run), SUB_RUN_LINE, "cd e2e && npx")
        self.expect_no_run_deny("O11", self.batch([bash("cd e2e")], run), "cd e2e && npx")


class CodexMainSessionTests(Project):
    def test_o13_codex_main_session_in_a_feature_worktree(self) -> None:
        """O13: Codex main session (no `agent_id`). Cwd the main checkout or `rel`: each call exit 0. Cwd `wt`
        before the review table: `cat` of the suite gives the read line, `rg make` the search line, `make
        acceptance` the main run line, a `git commit` with a suite path in its message exit 0. After: exit 0."""
        cat, rg, make, commit = (bash(f"cat {SUITE_FILE}"), bash("rg make"), bash("make acceptance"),
                                 bash(COMMIT_WITH_SUITE_PATH))
        calls = [cat, rg, make, commit]
        for where, cwd in (("main checkout", self.main), ("rel", self.rel)):
            self.expect("O13", self.batch(calls, lambda call, cwd=cwd: self.codex(call, cwd)), None, where)

        def run(call):
            return self.codex(call, self.wt)

        self.expect("O13", self.batch([cat], run), READ_LINE, "wt before")
        self.expect("O13", self.batch([rg], run), SEARCH_LINE, "wt before")
        self.expect("O13", self.batch([make], run), MAIN_RUN_LINE, "wt before")
        self.expect("O13", self.batch([commit], run), None, "wt before")
        self.after(self.wt)
        self.expect("O13", self.batch(calls, run), None, "wt after")


class CodexSubagentRunTests(Project):
    def test_o12_o14_codex_subagents_but_spec_tester_cannot_run_the_suite(self) -> None:
        """O14: Codex `implementer` and `task_reviewer`, cwd `wt` and the main checkout: the run set gives the
        subagent run line. O12, Codex part: `spec_tester` gets no run deny."""
        for agent in ("implementer", "task_reviewer"):
            for where, cwd in (("wt", self.wt), ("main checkout", self.main)):
                results = self.batch(RUN_CALLS, lambda call, agent=agent, cwd=cwd: self.codex(call, cwd, agent))
                self.expect("O14", results, SUB_RUN_LINE, f"{agent} in {where}")
        tester = self.batch(RUN_CALLS, lambda call: self.codex(call, self.wt, "spec_tester"))
        self.expect_no_run_deny("O12", tester, "spec_tester in wt")


class FixRoundFlowTests(Project):
    def test_f2_fix_round_implementer_denied_controller_runs(self) -> None:
        """F2: in the Track M fix round (the review wave saved its table), a brief tells an `implementer` to run
        `make acceptance`: denied with the subagent run line. The controller runs `D acceptance`: allowed."""
        self.after(self.wt)
        implementer = self.claude(bash("make acceptance"), self.wt, "implementer")
        self.assertEqual((implementer.returncode, implementer.stderr.strip()), (2, SUB_RUN_LINE),
                         implementer.stdout)
        self.expect("F2", self.batch([bash(f"{D} acceptance"), bash(f"{D} acceptance --failed")],
                                     lambda call: self.claude(call, self.wt)), None, "controller")


class SearchWallTests(Project):
    def test_o17_search_wall_decides_the_main_session_rules(self) -> None:
        """O17: `D search-wall`, main session, cwd `wt` before the review table: `grep -rn make .`, `cat` of the
        suite and `make acceptance` give `deny` true with the search, read and main run lines; cwd the main
        checkout and, after the table, cwd `wt`: `deny` false. An implementer's `make acceptance`, cwd the main
        checkout: `deny` true."""
        cases = ((bash("grep -rn make ."), SEARCH_LINE), (bash(f"cat {SUITE_FILE}"), READ_LINE),
                 (bash("make acceptance"), MAIN_RUN_LINE))
        for call, line in cases:
            with self.subTest(oracle="O17", where="wt before", call=call[1]["command"]):
                self.assertEqual(self.search_wall(call, self.wt), {"deny": True, "reason": line})
            with self.subTest(oracle="O17", where="main checkout", call=call[1]["command"]):
                self.assertIs(self.search_wall(call, self.main).get("deny"), False)
        with self.subTest(oracle="O17", where="implementer in the main checkout"):
            out = self.search_wall(bash("make acceptance"), self.main, "implementer")
            self.assertEqual(out, {"deny": True, "reason": SUB_RUN_LINE})
        self.after(self.wt)
        for call, _ in cases:
            with self.subTest(oracle="O17", where="wt after", call=call[1]["command"]):
                self.assertIs(self.search_wall(call, self.wt).get("deny"), False)


if __name__ == "__main__":
    unittest.main()
