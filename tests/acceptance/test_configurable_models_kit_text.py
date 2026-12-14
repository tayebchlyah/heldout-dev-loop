#!/usr/bin/env python3
"""Held-out acceptance tests for configurable models (spec: 20261213 Configurable Models, issue #429), part 5:
the kit text and the kit agent files (seam 6).

Each docstring names the `## Acceptance oracle` lines (O<n>) it proves. O21 (the `SKILL.md` hand-off lines) is the
replacement of oracle 30 of One Session and Effort per Stage: `test_o30_hand_off_lines` of
`test_one_session_effort_install.py` proves it. Fixture choices the spec leaves open:
- A paragraph is a blank-line separated block, each list item its own block.
- A Codex agent file holds its values as top-level TOML keys `model` and `model_reasoning_effort`.
"""

from __future__ import annotations

import re
import unittest

from configurable_models_support import CODEX_AGENT_ROLES, CODEX_DEFAULTS, REPO_ROOT, toml_values

CLAUDE_REF = REPO_ROOT / "skill" / "references" / "claude.md"
CODEX_REF = REPO_ROOT / "skill" / "references" / "codex.md"
AGENT_ROLES = ("planner", "reviewer", "security_verifier", "layout_check", "implementer", "spec_tester")


def paragraphs(text: str) -> list[str]:
    out = []
    for block in re.split(r"\n\s*\n", text):
        out.extend(re.split(r"\n(?=\s*(?:[-*]|\d+\.) )", block))
    return out


def frontmatter(text: str) -> dict[str, str]:
    """The `key: value` lines of a Markdown file's YAML frontmatter."""
    if not text.startswith("---"):
        return {}
    head = text.split("---", 2)[1]
    return {m.group(1): m.group(2).strip().strip("\"'") for m in re.finditer(r"(?m)^([A-Za-z_]+):[ \t]*(.*)$", head)}


class KitAgentFileTests(unittest.TestCase):

    def test_o19_o25_kit_agent_files_hold_the_defaults(self) -> None:
        """O19: `claude/agents/implementer.md` and `spec-tester.md` `model` and `effort` equal the D12 Claude values
        of their roles. O25: `codex/agents/*.toml` `model` and `model_reasoning_effort` equal the D12 Codex values
        of their roles."""
        with self.subTest(oracle=19):
            for name, expected in (("implementer.md", ("sonnet", "medium")), ("spec-tester.md", ("opus", "high"))):
                fields = frontmatter((REPO_ROOT / "claude" / "agents" / name).read_text())
                self.assertEqual((fields.get("model"), fields.get("effort")), expected, msg=name)
        with self.subTest(oracle=25):
            for name, role in CODEX_AGENT_ROLES.items():
                values = toml_values(REPO_ROOT / "codex" / "agents" / name)
                self.assertEqual((values.get("model"), values.get("model_reasoning_effort")), CODEX_DEFAULTS[role],
                                 msg=name)


class KitTextTests(unittest.TestCase):

    def test_o20_claude_route_passes_the_role_values(self) -> None:
        """O20: `skill/references/claude.md` names `devloop.py models --harness claude`, says each Agent call passes
        the role `model` and `effort` for `planner`, `reviewer`, `security_verifier`, `layout_check`, `implementer`
        and `spec_tester`, and names no fixed `model: opus` or `effort: high` for these calls."""
        text = CLAUDE_REF.read_text()
        self.assertTrue("devloop.py models --harness claude" in text, msg="no devloop.py models --harness claude")
        self.assertTrue([b for b in paragraphs(text) if "Agent" in b and re.search(r"\brole\b", b)
                         and re.search(r"\bmodel\b", b) and re.search(r"\beffort\b", b)],
                        msg="no paragraph says an Agent call passes the role model and effort")
        for role in AGENT_ROLES:
            self.assertTrue(re.search(rf"\b{role}\b", text), msg=f"no role {role}")
        self.assertFalse("model: opus" in text, msg="claude.md names a fixed model: opus")
        self.assertFalse("effort: high" in text, msg="claude.md names a fixed effort: high")

    def test_o22_codex_route_hand_off_and_agent_files(self) -> None:
        """O22: `skill/references/codex.md` names `/reasoning <delivery effort>`, `/model <delivery model>` and says
        the agent files carry the configured values after `upgrade`."""
        text = CODEX_REF.read_text()
        self.assertTrue("/reasoning" in text, msg="no /reasoning line")
        self.assertTrue("/model" in text, msg="no /model line")
        self.assertTrue([b for b in paragraphs(text) if re.search(r"\bupgrade\b", b) and re.search(r"(?i)\bagent", b)
                         and re.search(r"(?i)\bmodels\b|configur", b)],
                        msg="codex.md does not say the agent files carry the configured values after upgrade")

    def test_o23_reference_index_and_docs(self) -> None:
        """O23: `reference/cli/models.md` exists. `AGENTS.md` has an index line that starts with `` - `models` ``.
        `docs/configuration.md` names `models`, `dev-loop.local.json`, `upgrade`, `CLAUDE_CODE_EFFORT_LEVEL` and
        `CLAUDE_CODE_SUBAGENT_MODEL_FORCE`."""
        self.assertTrue((REPO_ROOT / "reference" / "cli" / "models.md").is_file(), msg="no reference/cli/models.md")
        self.assertTrue(re.search(r"(?m)^- `models`", (REPO_ROOT / "AGENTS.md").read_text()),
                        msg="AGENTS.md has no - `models` index line")
        docs = (REPO_ROOT / "docs" / "configuration.md").read_text()
        for name in ("models", "dev-loop.local.json", "upgrade", "CLAUDE_CODE_EFFORT_LEVEL",
                     "CLAUDE_CODE_SUBAGENT_MODEL_FORCE"):
            self.assertTrue(name in docs, msg=f"docs/configuration.md does not name {name}")


if __name__ == "__main__":
    unittest.main()
