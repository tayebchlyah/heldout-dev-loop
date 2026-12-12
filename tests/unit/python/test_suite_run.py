#!/usr/bin/env python3
"""Tests for the `search-wall` run match (`seal.suite_run`) and the shared command walk (`seal.search.walk`)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from test_devloop import git, put
from test_seal_hooks import ROOT  # noqa: F401

from seal.search import walk  # noqa: E402
from seal.suite_run import mapped_argvs, suite_run  # noqa: E402

D = "python3 .agents/skills/dev-loop/scripts/devloop.py"
CONFIG = {"version": "3.0.0", "commands": {"acceptance": "make acceptance", "acceptance_failed": "make acceptance-failed"}}


def scratch_repo(root: Path, config: object = CONFIG) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q")
    put(root / "dev-loop.json", config if isinstance(config, str) else json.dumps(config))
    put(root / "scripts/acceptance.sh", "#!/bin/sh\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    git(root, "update-ref", "refs/remotes/origin/main", "main")
    return root


def run(top: Path, command: str) -> bool:
    return suite_run(command, str(top), "/nonexistent", str(top), mapped_argvs(top))


class SuiteRunTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.top = scratch_repo(Path(self.tmp.name).resolve() / "repo")

    def test_run_set_is_a_run(self) -> None:
        for command in ("make acceptance", "make acceptance-failed", "make -C . acceptance", "env CI=1 make acceptance",
                        "env -i -u X CI=1 make acceptance", 'bash -c "make acceptance"', "sh -c 'cd x && make acceptance'",
                        f"{D} acceptance", f"{D} acceptance --failed",
                        f"{D} logged --name acceptance-run -- {D} acceptance --failed", "scripts/acceptance.sh",
                        "./scripts/acceptance.sh", "bash scripts/acceptance.sh", "cd scripts && ./acceptance.sh",
                        "echo x; make acceptance", "CI=1 make acceptance",
                        "bash -o pipefail scripts/acceptance.sh", "bash -o pipefail -c scripts/acceptance.sh",
                        "bash -O extglob scripts/acceptance.sh", "bash --rcfile f scripts/acceptance.sh",
                        "sh +o noglob scripts/acceptance.sh", "bash --init-file f -c 'make acceptance'",
                        "env -S scripts/acceptance.sh", "env -S 'scripts/acceptance.sh'",
                        "env --split-string='CI=1 make acceptance'", "env -u NAME scripts/acceptance.sh",
                        "env -C dir scripts/acceptance.sh", "env --unset=X --chdir=d scripts/acceptance.sh"):
            with self.subTest(command=command):
                self.assertTrue(run(self.top, command))

    def test_run_match_has_no_word_position(self) -> None:
        for command in ("timeout 900 scripts/acceptance.sh", "nohup scripts/acceptance.sh &", "command scripts/acceptance.sh",
                        "exec scripts/acceptance.sh", "source scripts/acceptance.sh", ". scripts/acceptance.sh",
                        "xargs -n1 scripts/acceptance.sh", "$PWD/scripts/acceptance.sh",
                        "python3 -I skill/scripts/devloop.py acceptance", "python3.15 skill/scripts/devloop.py acceptance",
                        "skill/scripts/devloop.py acceptance", "uv run python skill/scripts/devloop.py acceptance",
                        "make -j4 acceptance", "timeout 60 make acceptance", "echo make acceptance",
                        "timeout 5 bash -c 'make acceptance'", "nohup zsh -c scripts/acceptance.sh", "eval make acceptance",
                        "time eval 'scripts/acceptance.sh'", "timeout 5 env -S 'make acceptance'",
                        "scripts/acceptance.sh # don't stop", "bash -c 'make acceptance",
                        "x=$(y) 'a scripts/acceptance.sh", f"{D} --quiet acceptance"):
            with self.subTest(command=command):
                self.assertTrue(run(self.top, command))

    def test_heredoc_substitution_and_comment_rules(self) -> None:
        self.assertTrue(run(self.top, "cat <<X\n$(scripts/acceptance.sh)\nX"))
        self.assertFalse(run(self.top, "cat > notes.md <<'EOF'\nscripts/acceptance.sh\nEOF"))
        self.assertTrue(run(self.top, 'ls "$(scripts/acceptance.sh)"'))
        self.assertTrue(run(self.top, "true #'\nscripts/acceptance.sh\n#'"))
        self.assertTrue(run(self.top, "echo $(date)#; scripts/acceptance.sh"))
        self.assertFalse(run(self.top, "echo $(date)#; ls"))

    def test_mapped_argv_wrappers_are_peeled(self) -> None:
        for name, value, typed in (("make", "make -C e2e test", "make -C e2e test"),
                                   ("env", "env CI=1 npx playwright test --last-failed", "env CI=1 npx playwright test --last-failed"),
                                   ("env-bare", "env CI=1 npx playwright test --last-failed", "npx playwright test --last-failed"),
                                   ("bash", "bash scripts/e2e.sh", "bash scripts/e2e.sh")):
            with self.subTest(name=name):
                top = scratch_repo(Path(self.tmp.name).resolve() / name, {"commands": {"acceptance": value}})
                self.assertTrue(run(top, typed))

    def test_other_commands_are_no_run(self) -> None:
        for command in ("make test", "make acceptance-report", f"{D} gate --summary", "cat scripts/acceptance.sh",
                        'git commit -m "make acceptance"', "grep acceptance Makefile", "git add scripts/acceptance.sh",
                        "git diff -- scripts/acceptance.sh", "shellcheck scripts/acceptance.sh", "cd e2e",
                        "python3 other.py acceptance", f"{D} logged --name acceptance-run -- {D} gate --summary",
                        "head -3 scripts/acceptance.sh", "sed -n 1p scripts/acceptance.sh"):
            with self.subTest(command=command):
                self.assertFalse(run(self.top, command))

    def test_main_ref_wins_over_the_branch_file(self) -> None:
        git(self.top, "checkout", "-q", "-b", "feat/x")
        put(self.top / "dev-loop.json", json.dumps({"commands": {"acceptance": "make e2e"}}))
        self.assertFalse(run(self.top, "make e2e"))
        self.assertTrue(run(self.top, "make acceptance"))
        git(self.top, "commit", "-q", "-am", "branch")
        self.assertFalse(run(self.top, "make e2e"))
        self.assertTrue(run(self.top, "make acceptance"))

    def test_no_commands_key_keeps_b_and_c(self) -> None:
        for name, config in (("no-key", {"version": "3.0.0"}), ("bad-json", "not json"),
                             ("bad-value", {"commands": {"acceptance": 5}})):
            with self.subTest(config=name):
                top = scratch_repo(Path(self.tmp.name).resolve() / name, config)
                self.assertEqual(mapped_argvs(top), [])
                self.assertFalse(run(top, "make acceptance"))
                self.assertTrue(run(top, f"{D} acceptance"))
                self.assertTrue(run(top, "scripts/acceptance.sh"))
        top = scratch_repo(Path(self.tmp.name).resolve() / "no-ref")
        git(top, "checkout", "-q", "-b", "other")
        git(top, "update-ref", "-d", "refs/remotes/origin/main")
        git(top, "branch", "-q", "-D", "main")
        self.assertEqual(mapped_argvs(top), [])
        self.assertFalse(run(top, "make acceptance"))
        self.assertTrue(run(top, f"{D} acceptance"))

    def test_last_simple_command_of_the_value(self) -> None:
        top = scratch_repo(Path(self.tmp.name).resolve() / "e2e",
                           {"commands": {"acceptance": "cd e2e && npx playwright test"}})
        self.assertIn(["npx", "playwright", "test"], mapped_argvs(top))
        self.assertTrue(run(top, "npx playwright test"))
        self.assertFalse(run(top, "cd e2e"))

    def test_mapped_prefix_and_extra_args(self) -> None:
        top = scratch_repo(Path(self.tmp.name).resolve() / "prefix", {"commands": {"acceptance": "CI=1 make acceptance"}})
        self.assertTrue(run(top, "make acceptance"))
        self.assertTrue(run(self.top, "make acceptance PYTEST_ADDOPTS=-x"))

    def test_no_top_keeps_b(self) -> None:
        self.assertFalse(suite_run("make acceptance", "/", "/x", None, []))
        self.assertTrue(suite_run(f"{D} acceptance", "/", "/x", None, []))

    def test_walk_yields_words_and_folders(self) -> None:
        self.assertEqual(walk("cd tests && FOO=1 cat x; (cd /a; ls) ; pwd", "/r", "/h"),
                         [(["cat", "x"], "/r/tests"), (["ls"], "/a"), (["pwd"], "/r/tests")])
        with self.assertRaises(ValueError):
            walk("cat 'x", "/r", "/h")


if __name__ == "__main__":
    unittest.main()
