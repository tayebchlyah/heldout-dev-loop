#!/usr/bin/env python3
"""Shared fixtures of the held-out tests for the heredoc scan rule (spec: Heredoc Scan Fail Closed).

Each test docstring names the `## Acceptance oracle` line (O<n>) it checks and the `## Acceptance flows` item (F<n>)
it belongs to. Seams (the spec's):
- Seam 1: `devloop.py search-wall`, PreToolUse JSON on stdin (`tool_name` `Bash`, `agent_id` set, `agent_type`
  `implementer`), in a scratch repo with `dev-loop.json` and `tests/acceptance/a.py`. "Denied": `deny` true;
  "allowed": `deny` false.
- Seam 4: `search-wall`, a main-session hook JSON (no `agent_id`), cwd the linked worktree `wt` on `feat/x` of the
  scratch repo, no review table, `scripts/acceptance.sh` in the repo.
- Seam 5: seam 1 with `scripts/acceptance.sh` in the scratch repo.
- Seam 2 (`source-wall`) runs on the Source Dirs Wall fixture, seam 3 (`audit`) on the Kit And Search Walls fixture.

Fixture: the Held-out Wall Main Session oracle fixture (`heldout_main_session_support.Project`: main checkout
`acme-gizmos` on `main`, `scripts/acceptance.sh`, linked worktrees `wt` on `feat/x` and `rel`), plus
`tests/acceptance/a.py` committed on `main` and fast-forwarded into `feat/x`.

Fixture choices the spec leaves open:
- Seam 1 and seam 5 run with cwd the main checkout and `$CLAUDE_PROJECT_DIR` the main checkout.
- `tests/acceptance/a.py` holds `SECRET = 1`.
Every name in the scratch repos is invented.
"""

from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from heldout_main_session_support import DEVLOOP, Project, bash

SUITE_A = "tests/acceptance/a.py"
SUITE_A_TEXT = "SECRET = 1\n"
IMPLEMENTER = "implementer"


class Seam(Project):
    """The oracle fixture of Held-out Wall Main Session with `tests/acceptance/a.py` on `main` and `feat/x`."""

    def setUp(self) -> None:
        super().setUp()
        self.commit(self.main, {SUITE_A: SUITE_A_TEXT}, "Add a held-out test")
        self.git(self.main, "update-ref", "refs/remotes/origin/main", "refs/heads/main")
        self.git(self.wt, "merge", "-q", "--ff-only", "main")

    def decide(self, command: str, cwd: Path, agent: str | None) -> subprocess.CompletedProcess[str]:
        env = {**self.env, "CLAUDE_PROJECT_DIR": str(self.main)}
        return subprocess.run([sys.executable, str(DEVLOOP), "search-wall"], cwd=cwd, env=env,
                              input=json.dumps(self.payload(bash(command), cwd, agent)), capture_output=True,
                              text=True, timeout=120)

    def expect_out(self, oracle: str, commands: tuple[str, ...], want: dict, cwd: Path | None = None,
                   agent: str | None = IMPLEMENTER) -> None:
        """Each command's `search-wall` JSON (exit 0, one object) holds every key and value of `want`."""
        cwd = cwd or self.main
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(zip(commands, pool.map(lambda command: self.decide(command, cwd, agent), commands)))
        for command, done in results:
            with self.subTest(oracle=oracle, agent=agent, command=command):
                detail = f"exit {done.returncode}: {done.stdout[-400:]!r} {done.stderr[-400:]!r}"
                self.assertEqual(done.returncode, 0, detail)
                try:
                    out = json.loads(done.stdout)
                except ValueError:
                    self.fail(f"stdout is not JSON: {detail}")
                self.assertIsInstance(out, dict, detail)
                self.assertEqual({key: out.get(key) for key in want}, want, detail)

    def expect_denied(self, oracle: str, *commands: str) -> None:
        """Seam 1: each command `deny` true."""
        self.expect_out(oracle, commands, {"deny": True})

    def expect_allowed(self, oracle: str, *commands: str) -> None:
        """Seam 1: each command `deny` false."""
        self.expect_out(oracle, commands, {"deny": False})
