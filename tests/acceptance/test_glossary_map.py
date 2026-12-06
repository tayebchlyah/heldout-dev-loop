#!/usr/bin/env python3
"""Held-out acceptance flows of the glossary map (spec: Glossary Map).

One test per `## Acceptance flows` item (F<n>); each docstring names the `## Acceptance oracle` lines (O<n>) it
proves, one subtest per oracle case. Seams: `devloop.py status` and `devloop.py size-check --all` (the kit source,
`skill/scripts/devloop.py`) as processes, and the kit source text read as files: `skill/SKILL.md`,
`skill/references/maps.md`, `skill/references/pause.md`, `claude/agents/spec-tester.md`,
`codex/agents/spec-tester.toml`. Every name in the temp repos is invented.

Fixture choices the spec leaves open:
- Each `status` case is a fresh git repo `acme-shop` on `main` with one commit: `dev-loop.json` and a
  `.dev-loop/MANIFEST.json` at the `package.json` version, a `README.md`, and the glossary files of the case.
  The notes path is `DEV_LOOP_NOTES`, an empty folder; HOME is a temporary folder.
- A map has the Pocock layout: a heading, then one bullet per bounded context with a Markdown link to the
  context glossary, relative to the repo root.
- The Glossary line of `SKILL.md` is the line that keeps "New repos write `GLOSSARY.md`"; the map trigger is the
  line that names `$NOTES/Maps/<Effort Title>/handoff.md`. A rule is found on its one line (the kit writes one
  rule per line).
- "The wake rule" of `pause.md`: the file says when to wake (a form of the word `wake`).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEVLOOP = REPO_ROOT / "skill" / "scripts" / "devloop.py"
SKILL = REPO_ROOT / "skill" / "SKILL.md"
REFS = REPO_ROOT / "skill" / "references"
MAPS = REFS / "maps.md"
PAUSE = REFS / "pause.md"
SPEC_TESTERS = (REPO_ROOT / "claude" / "agents" / "spec-tester.md", REPO_ROOT / "codex" / "agents" / "spec-tester.toml")
KIT_VERSION = json.loads((REPO_ROOT / "package.json").read_text())["version"]

NO_GLOSSARY_CHECK = "no glossary: GLOSSARY.md, GLOSSARY-MAP.md or CONTEXT.md"
BOOTSTRAP_NEXT = "Stage 0 Bootstrap: write GLOSSARY.md"
HANDOFF_PATH = "$NOTES/Maps/<Effort Title>/handoff.md"
WRITTEN_LINE = "Written: <YYYY-MM-DD>"
STALE_LINE = "Claims may be stale: check branches, PRs and issues before you act"
NEVER_DISPATCH = r"(?i)never[^.\n]{0,80}dispatch[^.\n]{0,40}new agent[^.\n]{0,60}unfinished work"
GIT_QUIET = {"GIT_CONFIG_COUNT": "3", "GIT_CONFIG_KEY_0": "core.fsmonitor", "GIT_CONFIG_VALUE_0": "false",
             "GIT_CONFIG_KEY_1": "maintenance.auto", "GIT_CONFIG_VALUE_1": "false",
             "GIT_CONFIG_KEY_2": "gc.auto", "GIT_CONFIG_VALUE_2": "0"}

ORDERING = "# Ordering\n\n**Cart**:\nThe items a shopper holds before checkout.\n"
BILLING = "# Billing\n\n**Invoice**:\nThe bill sent after an order ships.\n"


def put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def map_text(title: str, links: dict[str, str]) -> str:
    """A Pocock map: one bullet per context, its link to the context glossary."""
    lines = [f"# {title}", "", "## Contexts", ""]
    lines += [f"- [{name}]({path}): the {name.lower()} context." for name, path in links.items()]
    return "\n".join(lines) + "\n"


def scratch_env(root: Path) -> dict[str, str]:
    home, tmp, notes = root / "home", root / "tmp", root / "notes"
    for folder in (home, tmp, notes):
        folder.mkdir(parents=True, exist_ok=True)
    put(home / ".gitconfig", "[user]\n\tname = Robin Quill\n\temail = robin@example.invalid\n"
                             "[commit]\n\tgpgsign = false\n[init]\n\tdefaultBranch = main\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DEV_LOOP", "DEVLOOP", "CLAUDE", "CODEX", "GIT_"))}
    env.update(HOME=str(home), TMPDIR=str(tmp), XDG_CONFIG_HOME=str(home / ".config"), DEV_LOOP_NOTES=str(notes),
               GIT_CONFIG_NOSYSTEM="1", GIT_EDITOR="true", GIT_TERMINAL_PROMPT="0", PYTHONDONTWRITEBYTECODE="1",
               GIT_CEILING_DIRECTORIES=str(root), **GIT_QUIET)
    return env


def run_json(args: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, dict]:
    result = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, timeout=180)
    try:
        payload = json.loads(result.stdout)
    except ValueError:
        raise AssertionError(f"{args[1:3]}: stdout is not one JSON object (exit {result.returncode}): "
                             f"{result.stdout[-600:]!r} {result.stderr[-600:]!r}")
    if not isinstance(payload, dict):
        raise AssertionError(f"{args[1:3]}: stdout is not a JSON object: {result.stdout[-600:]!r}")
    return result.returncode, payload


def section(text: str, title: str) -> str:
    match = re.search(rf"^## {re.escape(title)}\s*$.*?(?=^## |\Z)", text, re.M | re.S)
    assert match, f"no `## {title}` section"
    return match.group(0)


def lines_with(text: str, *needles: str) -> list[str]:
    return [line for line in text.splitlines() if all(needle in line for needle in needles)]


class StatusCase(unittest.TestCase):
    """`status` on `main` of a fresh repo with one commit and the given files."""

    def status(self, files: dict[str, str]) -> dict:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        env = scratch_env(root)
        repo = root / "acme-shop"
        repo.mkdir()
        base = {"dev-loop.json": json.dumps({"version": KIT_VERSION, "harnesses": ["claude"]}) + "\n",
                ".dev-loop/MANIFEST.json": json.dumps({"version": KIT_VERSION, "files": {}}) + "\n",
                "README.md": "# Acme shop\n"}
        for path, text in {**base, **files}.items():
            put(repo / path, text)
        for args in (("init", "-q", "-b", "main"), ("add", "-A"), ("commit", "-q", "-m", "base")):
            done = subprocess.run(["git", *args], cwd=repo, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, f"git {' '.join(args)}: {done.stdout}{done.stderr}")
        code, payload = run_json([sys.executable, str(DEVLOOP), "status"], repo, env)
        self.assertEqual(code, 0, payload)
        self.assertIn("stage", payload)
        return payload

    def assert_not_stage_0(self, files: dict[str, str]) -> None:
        payload = self.status(files)
        self.assertNotEqual(payload.get("stage"), 0, payload)
        self.assertNotEqual(payload.get("check"), NO_GLOSSARY_CHECK, payload)


class MultiContextRepoTests(StatusCase):

    def test_f1_map_only_repo_runs_status(self) -> None:
        """F1, O1, O2, O5: a repo whose root holds only a map, no root glossary, is not sent to Stage 0."""
        with self.subTest(oracle=1, root="GLOSSARY-MAP.md"):
            self.assert_not_stage_0({
                "GLOSSARY-MAP.md": map_text("Glossary Map", {"Ordering": "src/ordering/GLOSSARY.md",
                                                             "Billing": "src/billing/GLOSSARY.md"}),
                "src/ordering/GLOSSARY.md": ORDERING,
                "src/billing/GLOSSARY.md": BILLING,
            })
        with self.subTest(oracle=2, root="CONTEXT-MAP.md"):
            self.assert_not_stage_0({
                "CONTEXT-MAP.md": map_text("Context Map", {"Ordering": "src/ordering/CONTEXT.md",
                                                           "Billing": "src/billing/CONTEXT.md"}),
                "src/ordering/CONTEXT.md": ORDERING,
                "src/billing/CONTEXT.md": BILLING,
            })
        with self.subTest(oracle=5, root="GLOSSARY-MAP.md", linked="missing"):
            self.assert_not_stage_0({
                "GLOSSARY-MAP.md": map_text("Glossary Map", {"Ordering": "src/ordering/GLOSSARY.md",
                                                             "Shipping": "src/shipping/GLOSSARY.md"}),
                "src/ordering/GLOSSARY.md": ORDERING,
            })


class GlossarylessRepoTests(StatusCase):

    def test_f2_glossaryless_repo_still_bootstraps(self) -> None:
        """F2, O3, O4: a root glossary alone still leaves Stage 0; none of the four files gives Stage 0 with the
        new `check` and the unchanged `next`."""
        for name in ("GLOSSARY.md", "CONTEXT.md"):
            with self.subTest(oracle=3, root=name):
                self.assert_not_stage_0({name: ORDERING})
        with self.subTest(oracle=4):
            payload = self.status({"docs/notes.md": "# Notes\n\nNo glossary here.\n"})
            self.assertEqual(payload.get("stage"), 0, payload)
            self.assertEqual(payload.get("check"), NO_GLOSSARY_CHECK, payload)
            self.assertEqual(payload.get("next"), BOOTSTRAP_NEXT, payload)


class KitTextTests(unittest.TestCase):
    longMessage = False

    def test_f3_kit_text_reader_finds_glossary_map_rules(self) -> None:
        """F3, O6 to O10: the glossary set and the dispatch rule in the Glossary line, the spec-tester line, the
        dated handoff, the pause pointer and `pause.md`, and `size-check --all` ok."""
        skill = SKILL.read_text()

        with self.subTest(oracle=6):
            glossary = [line for line in skill.splitlines() if re.search(r"New repos write `?GLOSSARY\.md", line)]
            self.assertTrue(glossary, "no Glossary line keeps 'New repos write GLOSSARY.md'")
            needles = (r"GLOSSARY-MAP\.md", r"CONTEXT-MAP\.md", r"(?<!-)CONTEXT\.md", r"spec-tester",
                       r"(?i)\bevery\b[^\n]{0,60}\bdispatch", r"(?i)\bpasted?\b", r"(?i)\btext\b", r"(?i)\bprompt\b")
            missing = [[n for n in needles if not re.search(n, line)] for line in glossary]
            self.assertIn([], missing, f"the Glossary line misses {missing}")

        for agent in SPEC_TESTERS:
            with self.subTest(oracle=7, file=agent.name):
                self.assertIn("GLOSSARY-MAP.md", agent.read_text(), f"{agent.name} does not name GLOSSARY-MAP.md")

        with self.subTest(oracle=8, file="maps.md"):
            maps = MAPS.read_text()
            for line in (WRITTEN_LINE, STALE_LINE):
                self.assertIn(line, maps, f"maps.md does not give {line!r}")
        with self.subTest(oracle=8, file="SKILL.md"):
            trigger = lines_with(skill, HANDOFF_PATH)
            self.assertTrue(trigger, f"no SKILL.md line names {HANDOFF_PATH}")
            self.assertTrue([line for line in trigger if "dated" in line and "references/maps.md" in line],
                            "the map trigger does not name 'dated' and references/maps.md")

        with self.subTest(oracle=9, file="pause.md"):
            self.assertTrue(PAUSE.is_file(), "no skill/references/pause.md")
            pause = PAUSE.read_text()
            for what, pattern in (("devloop.py pause", r"devloop\.py pause"), ("the pause note", r"(?i)pause note"),
                                  ("the wake rule", r"(?i)\bwak(?:e|es|ing)\b|\bwoken\b")):
                self.assertRegex(pause, pattern, f"pause.md does not hold {what}")
        with self.subTest(oracle=9, file="SKILL.md"):
            self.assertRegex(skill, r"(?m)^## Pause and continue\s*$", "SKILL.md has no `## Pause and continue`")
            pointer = section(skill, "Pause and continue")
            for name in ("references/pause.md", "/pause", "/continue", "paused"):
                self.assertIn(name, pointer, f"the Pause and continue pointer does not name {name}")
            self.assertRegex(pointer, NEVER_DISPATCH, "the pointer has no rule never to dispatch a new agent on "
                                                      "unfinished work")

        with self.subTest(oracle=10):
            env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "DEV_LOOP", "DEVLOOP"))}
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            code, payload = run_json([sys.executable, str(DEVLOOP), "size-check", "--all"], REPO_ROOT, env)
            over = [(v.get("path"), v.get("bytes")) for v in payload.get("violations") or [] if isinstance(v, dict)]
            self.assertIs(payload.get("ok"), True, f"size-check --all: {over}")
            self.assertEqual(code, 0, f"size-check --all exit {code}: {over}")


if __name__ == "__main__":
    unittest.main()
