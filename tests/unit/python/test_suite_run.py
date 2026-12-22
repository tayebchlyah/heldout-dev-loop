#!/usr/bin/env python3
"""Tests for the `search-wall` run match (`seal.suite_run`) and the shared command walk (`seal.search.walk`)."""

from __future__ import annotations

import json
import shlex
import tempfile
import time
import unittest
from pathlib import Path

from test_devloop import git, put
from test_seal_hooks import ROOT  # noqa: F401

from seal.search import suites, walk  # noqa: E402
from seal.suite_run import LEVELS, carrier, collects_suite, command_strings, mapped_argvs, peeled, suite_run  # noqa: E402

D = "python3 .agents/skills/dev-loop/scripts/devloop.py"
CONFIG = {"version": "3.0.0", "commands": {"acceptance": "make acceptance", "acceptance_failed": "make acceptance-failed"}}


MAPPED: dict[Path, list[list[str]]] = {}


def scratch_repo(root: Path, config: object = CONFIG) -> Path:
    MAPPED.pop(root, None)
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q")
    put(root / "dev-loop.json", config if isinstance(config, str) else json.dumps(config))
    put(root / "scripts/acceptance.sh", "#!/bin/sh\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    git(root, "update-ref", "refs/remotes/origin/main", "main")
    return root


def run(top: Path, command: str) -> bool:
    if top not in MAPPED:
        MAPPED[top] = mapped_argvs(top)
    return suite_run(command, str(top), "/nonexistent", str(top), MAPPED[top])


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
                        "x=$(y) 'a scripts/acceptance.sh", f"{D} --quiet acceptance",
                        "csh <<'X'\nscripts/acceptance.sh\nX", 'ls "$(scripts/acceptance.sh)"',
                        'make "$(echo x)" acceptance', "true #'\nscripts/acceptance.sh\n#'",
                        "echo $(date)#; scripts/acceptance.sh"):
            with self.subTest(command=command):
                self.assertTrue(run(self.top, command))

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
                        "head -3 scripts/acceptance.sh", "sed -n 1p scripts/acceptance.sh",
                        "cat > notes.md <<'EOF'\nscripts/acceptance.sh\nEOF"):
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

    def test_command_strings(self) -> None:
        self.assertEqual(command_strings(["sh", "-c", "cat x"]), ["cat x"])
        self.assertEqual(command_strings(["tool", "--command=cat x", "--x=y", "-c"]), ["cat x"])
        self.assertEqual(command_strings(["a", "b;c", "d|e", "f&g", "h(i", "j)k", "l\tm", "n\no", "p<q"]),
                         ["b;c", "d|e", "f&g", "h(i", "j)k", "l\tm", "n\no"])
        self.assertEqual(command_strings(["-e", "--name=value", "--a b"]), ["--a b"])
        self.assertEqual(command_strings(["env", "X=make acceptance", "PAGER=less", "bash"]), ["make acceptance"])
        self.assertIn("make acceptance", command_strings(["script", "-qcmake acceptance", "/dev/null"]))
        self.assertEqual(command_strings(["fish", "-cmake acceptance"])[0], "-cmake acceptance")
        self.assertNotIn("make acceptance", command_strings(["x", "--cmake acceptance"]))

    def test_carrier(self) -> None:
        for words in (["git", "commit", "-m", "a b"], ["/usr/bin/gh", "pr", "create"], ["echo", "a b"], ["printf", "%s", "a b"],
                      ["env", "GIT_EDITOR=true", "git", "commit"], ["env", "-i", "-u", "X", "gh", "pr"], ["FOO=1", "echo"],
                      [*D.split(), "logged", "--name", "c", "--", "git", "commit", "-m", "a b"],
                      ["env", "-i", "FOO=1", *D.split(), "logged", "--name", "c", "--", "env", "GIT_EDITOR=true", "git", "commit"],
                      [*D.split(), "decide", "--what", "a b"], ["python3", "-I", "x/devloop.py", "--quiet", "pause"],
                      ["python", "x/devloop.py", "decide"], ["skill/scripts/devloop.py", "decide"]):
            with self.subTest(words=words):
                self.assertTrue(carrier(words))
        for words in (["timeout", "60", "gh", "pr", "create"], ["command", "git", "commit"], ["python3", "tool.py", "a b"],
                      ["watch", "cat x", "x/devloop.py", "decide"], [*D.split(), "gate"], ["python3.15", "x/devloop.py", "decide"],
                      [*D.split(), "logged", "--name", "c", "git", "commit"], ["sh", "-c", "git commit"], ["env"], [],
                      ["watch", "make acceptance", "x/devloop.py", "logged", "--", "echo"],
                      ["timeout", "5", "x/devloop.py", "logged", "--", "echo", "make acceptance"]):
            with self.subTest(words=words):
                self.assertFalse(carrier(words))

    def test_peeled(self) -> None:
        self.assertEqual(peeled(["A=1", "env", "-i", "B=2", *D.split(), "logged", "--name", "c", "--", "env", "git", "x"]), ["git", "x"])
        self.assertEqual(peeled(["python3", "-I", "x/devloop.py", "logged", "--", "echo", "a b"]), ["echo", "a b"])
        for words in (["watch", "x/devloop.py", "logged", "--", "echo"], ["timeout", "5", "x/devloop.py", "logged", "--", "echo"]):
            with self.subTest(words=words):
                self.assertEqual(peeled(words), words)

    def test_command_strings_are_runs(self) -> None:
        for command in ("ssh host 'make acceptance'", "watch 'scripts/acceptance.sh'", f"su -c '{D} acceptance'",
                        "timeout 5 fish -c 'make acceptance'", "$SHELL -c 'make acceptance'", "tool --command='make acceptance'",
                        "ssh h \"ssh h2 'make acceptance'\"", "ssh host 'make \"acceptance'", "x 'cd e2e; make acceptance'",
                        "timeout 60 gh pr create --body 'make acceptance'",
                        "watch 'make acceptance' x/devloop.py logged -- echo",
                        "timeout 5 x/devloop.py logged -- echo 'make acceptance'",
                        "PAGER='make acceptance' man ls", "MANPAGER='make acceptance' man ls",
                        "X='make acceptance' bash -c '$X'", "env X='make acceptance' bash -c '$X'",
                        "X='make acceptance'; $X", "export X='make acceptance'; eval \"$X\"",
                        "fish -c'make acceptance'", "su -c'make acceptance'", "script -qc'make acceptance' /dev/null",
                        "timeout 5 fish -c'make acceptance'"):
            with self.subTest(command=command):
                self.assertTrue(run(self.top, command))

    def test_readers_and_carriers_hold_no_run(self) -> None:
        for command in ('grep -n "make acceptance" docs/plan.md', 'git commit -m "run make acceptance later"',
                        f'{D} logged --name commit -- git commit -m "run make acceptance later"',
                        f'{D} decide --kind discovery --what "ran scripts/acceptance.sh" --why x --evidence y',
                        'gh pr comment 1 --body "make acceptance is green"', "sh -c 'make test'", 'echo "make acceptance"',
                        "printf '%s\\n' 'make acceptance'", 'env GIT_EDITOR=true git commit -m "make acceptance"',
                        f'env -i FOO=1 {D} logged --name c -- env GIT_EDITOR=true git commit -m "make acceptance"',
                        "git commit -m 'make \"acceptance'", "x 'a b'",
                        "GIT_EDITOR=true git commit -m \"make acceptance\"", "FOO=1 make test",
                        "env LC_ALL=C grep -n 'make acceptance' docs/plan.md"):
            with self.subTest(command=command):
                self.assertFalse(run(self.top, command))

    def test_depth_of_command_strings(self) -> None:
        text = 'grep "make acceptance" docs/plan.md'
        for level in range(1, LEVELS + 2):
            text = "x " + shlex.quote(text)
            with self.subTest(level=level):
                self.assertEqual(run(self.top, text), level > LEVELS)

    def test_many_command_strings_stay_fast(self) -> None:
        command = "; ".join(f"x 'a{k} b'" for k in range(1000))
        started = time.perf_counter()
        self.assertEqual((run(self.top, command), time.perf_counter() - started < 5), (False, True))

    def test_walk_yields_words_and_folders(self) -> None:
        self.assertEqual(walk("cd tests && FOO=1 cat x; (cd /a; ls) ; pwd", "/r", "/h"),
                         [(["cat", "x"], "/r/tests"), (["ls"], "/a"), (["pwd"], "/r/tests")])
        with self.assertRaises(ValueError):
            walk("cat 'x", "/r", "/h")
        assigned: list[tuple[str, str]] = []
        walk("A='a b' B=c cat x; cd t; D=e; (F=g ls)", "/r", "/h", assigned)
        self.assertEqual(assigned, [("a b", "/r"), ("c", "/r"), ("e", "/r/t"), ("g", "/r/t")])


class CollectsSuiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.top = scratch_repo(Path(tmp.name).resolve() / "repo")
        for path in ("tests/acceptance/test_a.py", "tests/unit/test_u.py", "src/a.ts", "internal/a/a.go"):
            put(cls.top / path, "x\n")
        cls.tops = suites([str(cls.top)])

    def check(self, commands: tuple[str, ...], expected: bool) -> None:
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(collects_suite(command, str(self.top), "/nonexistent", self.tops), expected)

    def test_a_runner_over_the_suite_collects_it(self) -> None:
        self.check(("pytest", "pytest tests", "python3 -m pytest tests", "python -mpytest -q", "py.test .", ".venv/bin/pytest",
                    "pytest tests/acceptance", "pytest tests/acceptance --ignore=tests/acceptance", "pytest -k login",
                    "pytest --cov src", "pytest -n 4 --junitxml src/a.ts", "pytest --ignore=tests/unit", "pytest --co tests",
                    "uv run --with pytest pytest", "timeout -v 60 poetry run pytest tests/", "cd tests && pytest", "cd $X && pytest",
                    "pytest $T", "pytest tests/unit tests", "bash -c 'cd tests; pytest'", "coverage run -m pytest", "X=$(pytest tests)",
                    "python3 -m unittest", "python3 -m unittest discover -s tests", "python3 -m unittest tests.acceptance.test_a",
                    "npx vitest run", "npx vitest run login", "vitest run --exclude tests/acceptance", "npx jest --coverage",
                    "go test ./...", "go test ./tests/...", "go test ./tests/acceptance", "go test -run X ./...",
                    "cat > f <<EOF\nx\nEOF\npython3 -m pytest tests 2>&1 | tail -5"), True)

    def test_a_runner_outside_the_suite_does_not(self) -> None:
        self.check(("pytest tests/unit", "python3 -m pytest tests/unit/test_u.py::T::test_x -q", "pytest tests/unit/test_new.py",
                    "pytest --lf tests/unit", "pytest --ignore=tests/acceptance", "pytest tests --ignore tests/acceptance/",
                    "pytest -k tests tests/unit", "cd tests/unit && pytest", "cd $X && pytest tests/unit", "pytest tests/unit/$T",
                    "pytest $PWD/tests/unit", "pytest --version", "uv run --with pytest pytest tests/unit",
                    "python3 -m unittest discover -s tests/unit", "python3 -m unittest tests.unit.test_u", "python3 -m unittest test_u",
                    'npx vitest run --exclude "tests/acceptance/**"', "npx vitest run src/a.ts --coverage", "vitest related src/a.ts",
                    "npx jest --testPathIgnorePatterns=tests/acceptance", "go test ./internal/...", "go test", "go test .",
                    "go test $(go list ./... | grep -v /tests/acceptance)", "go build ./...", "pip install pytest", "uv add --dev pytest",
                    "command -v pytest", "grep -n pytest pyproject.toml", 'git commit -m "run pytest"', "python3 -c 'import pytest; x()'",
                    "cat > tests/unit/test_new.py <<EOF\nimport pytest\nEOF\npytest tests/unit/test_new.py 2>&1", "make test",
                    "python3 - <<'PY'\nimport pytest\nprint('pytest tests')\nPY"), False)


if __name__ == "__main__":
    unittest.main()
