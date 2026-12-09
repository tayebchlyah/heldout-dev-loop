#!/usr/bin/env python3
"""Held-out tests of the CLI copy fail-closed rule with the Kit And Search Walls search rule, and the kit texts
(spec: Held-out Wall Main Session).

Fixture and seams: `heldout_main_session_support.py`; the kit text of `skill/SKILL.md`, `skill/references/claude.md`,
`skill/references/codex.md` and `reference/cli/search-wall.md`.
"""

from __future__ import annotations

import re
import unittest

from heldout_main_session_support import (
    GUARD_LINE, REPO_ROOT, SKILL, SUITE_FILE, Project, bash, near, stub_cli,
)

BROKEN_CLIS = (("exits 1", "#!/usr/bin/env python3\nimport sys\nsys.exit(1)\n"),
               ("prints not json", "#!/usr/bin/env python3\nprint('not json')\n"))


class NoKitCliTests(Project):
    KIT = False

    def test_ksw13_no_kit_cli_fails_closed(self) -> None:
        """Kit And Search Walls O13 as replaced (D10): a scratch repo with no kit CLI in its main checkout and no
        `$CLAUDE_PROJECT_DIR`: a Claude implementer's `grep -rn make .` and `cat src/app.py` give exit 2 with the
        guard line; `cat` of the suite file is still denied."""
        def run(call):
            return self.claude(call, self.main, "implementer", project_dir=None)

        self.expect("KSW O13", self.batch([bash("grep -rn make ."), bash("cat src/app.py")], run), GUARD_LINE)
        suite = run(bash(f"cat {SUITE_FILE}"))
        self.assertEqual(suite.returncode, 2, suite.stdout + suite.stderr)


class BrokenKitCliTests(Project):
    def test_ksw14_a_broken_main_checkout_cli_fails_closed_on_every_subagent_bash(self) -> None:
        """Kit And Search Walls O14 as replaced (D10): the kit CLI the wall uses (Claude: the main checkout copy,
        while the `wt` copy is whole; Codex: the kit copy) replaced by a script that exits 1, or one that prints
        `not json`: an implementer's `grep -rn make .` and `cat src/app.py`, cwd `wt`, give exit 2 with the guard
        line, on both harnesses."""
        calls = [bash("grep -rn make ."), bash("cat src/app.py")]
        for where, text in BROKEN_CLIS:
            stub_cli(self.main, text)
            for project_dir in (self.main, self.wt):
                def run(call, project_dir=project_dir):
                    return self.claude(call, self.wt, "implementer", project_dir=project_dir)

                self.expect("KSW O14", self.batch(calls, run), GUARD_LINE,
                            f"Claude, CLI {where}, CLAUDE_PROJECT_DIR {project_dir.name}")
            codex = self.batch(calls, lambda call: self.codex(call, self.wt, "implementer"))
            self.expect("KSW O14", codex, GUARD_LINE, f"Codex, CLI {where}")


STAGE_MARK = re.compile(r"^(?:#+\s*(?:\*\*)?\s*(?:Stage\s+(\d)\b|(\d)\b)|\*\*Stage\s+(\d)\b)")


def stages_of(text: str, phrase: str) -> list[int | None]:
    """For each line that holds `phrase` (any case): the stage of the nearest stage mark at or above it (a heading
    `Stage <n>` or `<n>`, or a line that starts with a bold `Stage <n>`), None when there is none."""
    lines = text.splitlines()
    stages: list[int | None] = []
    for n, line in enumerate(lines):
        if phrase in line.lower():
            mark = next((m for m in (STAGE_MARK.match(lines[k]) for k in range(n, -1, -1)) if m), None)
            stages.append(int(next(g for g in mark.groups() if g)) if mark else None)
    return stages


class KitTextTests(unittest.TestCase):
    def test_o18_the_kit_texts_name_the_main_session_rules(self) -> None:
        """O18: SKILL.md Stage 5 holds "a brief never grants it"; `skill/references/claude.md` no longer holds
        "reads stay open"; `claude.md`, `codex.md` and `reference/cli/search-wall.md` name the main-session rules
        and the review table."""
        skill = (SKILL / "SKILL.md").read_text()
        found = [STAGE_MARK.match(line) for line in skill.splitlines()]
        marks = sorted({int(next(g for g in m.groups() if g)) for m in found if m})
        self.assertIn(5, marks, f"stage marks found in skill/SKILL.md: {marks}")
        stages = stages_of(skill, "a brief never grants it")
        self.assertIn(5, stages, f"stage of each line with the phrase in skill/SKILL.md: {stages}")
        claude = (SKILL / "references" / "claude.md").read_text()
        self.assertNotIn("reads stay open", claude.lower())
        for path in (SKILL / "references" / "claude.md", SKILL / "references" / "codex.md",
                     REPO_ROOT / "reference" / "cli" / "search-wall.md"):
            with self.subTest(file=path.name):
                self.assertRegex(path.read_text(), near(r"main[ -]session", r"review table|review-save"))


if __name__ == "__main__":
    unittest.main()
