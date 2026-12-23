#!/usr/bin/env python3
"""Tests for the `search-wall` collect rule (`seal.suite_collect`)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from test_devloop import put
from test_suite_run import scratch_repo

from seal.folders import norm, suites  # noqa: E402
from seal.suite_collect import collects_suite  # noqa: E402

UNREADABLE = ("env CI=1 pytest tests", "uv run -q pytest", "uv run --with pytest-cov pytest", "coverage run -m pytest",
              "npx --yes vitest run", "yarn run vitest", 'bash -c "pytest -q"', "if pytest tests; then x; fi",
              "python3 -I -m pytest tests")


class CollectsSuiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.top = scratch_repo(Path(tmp.name).resolve() / "repo")
        for path in ("tests/acceptance/test_a.py", "tests/acceptance/api.test.js", "tests/unit/test_u.py", "src/a.ts",
                     "internal/a/a.go", "frontend/package.json"):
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
                    "npx vitest run", "vitest run --exclude tests/acceptance", "npx jest --coverage", "npx -p vitest vitest run", "time -p pytest",
                    "go test ./...", "go test ./tests/...", "go test ./tests/acceptance", "go test -run X ./...",
                    "cat > f <<EOF\nx\nEOF\npython3 -m pytest tests 2>&1 | tail -5"), True)

    def test_a_runner_outside_the_suite_does_not(self) -> None:
        self.check(("pytest tests/unit", "python3 -m pytest tests/unit/test_u.py::T::test_x -q", "pytest tests/unit/test_new.py",
                    "pytest --lf tests/unit", "pytest --ignore=tests/acceptance", "pytest tests --ignore tests/acceptance/",
                    "pytest -k tests tests/unit", "cd tests/unit && pytest", "cd $X && pytest tests/unit", "pytest tests/unit/$T",
                    "pytest $PWD/tests/unit", "pytest --version", "uv run --with pytest pytest tests/unit",
                    "python3 -m unittest discover -s tests/unit", "python3 -m unittest tests.unit.test_u", "python3 -m unittest test_u",
                    'npx vitest run --exclude "tests/acceptance/**"', "npx vitest run src/a.ts --coverage",
                    "npx jest --testPathIgnorePatterns=tests/acceptance", "go test ./internal/...", "go test", "go test .",
                    "go test $(go list ./... | grep -v /tests/acceptance)", "go build ./...", "pip install pytest", "uv add --dev pytest",
                    "command -v pytest", "grep -n pytest pyproject.toml", 'git commit -m "run pytest"', "python3 -c 'import pytest; x()'",
                    "cat > tests/unit/test_new.py <<EOF\nimport pytest\nEOF\npytest tests/unit/test_new.py 2>&1", "make test",
                    "python3 - <<'PY'\nimport pytest\nprint('pytest tests')\nPY"), False)

    def test_runner_word_match(self) -> None:
        self.check(("uv run --with pytest pytest tests", "npx --testRunner jest jest", "pytest -v tests", "sh -v pytest",
                    "npx vitest@latest run", "npx jest@29", "uvx pytest@8", "node node_modules/jest/bin/jest.js",
                    "node x/vitest.mjs run", "python3 -Im unittest", "python3 -Bm unittest discover -s tests",
                    "python3 -munittest", "pytest --full-trace tests", "pytest --noconftest tests", "pytest --trace-config tests",
                    "pytest --stepwise-skip tests", "pytest --yes tests"), True)
        self.check(("pytest tests/unit -k pytest", "command -v pytest", "ls node_modules/.bin/jest", "pkill -f vitest",
                    "pgrep jest", "killall pytest", "jest --bail 1 tests/unit", "vitest run --bail 1 tests/unit"), False)

    def test_jest_and_vitest_operands_are_filters(self) -> None:
        self.check(("npx vitest run api", "npx jest acceptance/api", "npx jest ./tests", "npx jest API.TEST",
                    "npx jest 'ap.\\.test'", "npx jest $X", "npx jest ../..", "npx jest '[' api", "cd tests/unit && npx jest",
                    "cd src && npx jest", "npx vitest related src/a.ts", "npx jest --findRelatedTests src/a.ts",
                    "npx vitest run --related src/a.ts", "cd tests/unit && npx vitest run --root ../..",
                    "cd frontend && npx vitest run -r ..", "cd frontend && npx jest --rootDir=..",
                    "cd frontend && npx vitest run --dir $PWD/..", "npx vitest run api.test.js:3", "cd tests/acceptance && npx jest"),
                   True)
        self.check(("npx vitest run tests/unit", "npx vitest run login", "npx vitest run src/a.ts --coverage",
                    "cd frontend && npx jest", "cd frontend && npx vitest run", "npx jest --rootDir frontend",
                    "npx vitest run --dir tests/unit", "npx jest '['"), False)

    def test_exclusions(self) -> None:
        self.check(("npx jest --testPathIgnorePatterns=tests/acceptance/api", "npx jest --testPathIgnorePatterns acceptance/sub",
                    "pytest --ignore=**/acceptance", "pytest --ignore-glob='**/tests/**'", "pytest --ignore-glob='*/unit/*'",
                    "pytest --ignore=tests/acceptance/sub"), True)
        self.check(("npx jest --testPathIgnorePatterns '<rootDir>/tests/acceptance/'", "npx jest --testPathIgnorePatterns=/acceptance/",
                    "npx jest --testPathIgnorePatterns=tests", "pytest --ignore-glob='**/acceptance/**'",
                    "pytest --ignore-glob='tests/*'", "pytest --ignore-glob='*acceptance'", "pytest --ignore=$PWD/tests/acceptance"),
                   False)

    def test_go(self) -> None:
        self.check(("go test all", "go test ...", "go test ./tests/a...", "go test $(go list ./...)", "go test $PKG",
                    "go test ./$P", "go test $(go list ./... | grep -v vendor)", "go test `go list ./...`",
                    "cd tests/acceptance && go test"), True)
        self.check(("go test $(go list ./... | grep -v /tests/acceptance)", "go test $(go list ./... | grep -Ev '/acceptance|/x')",
                    "go test ./internal/$P", "go test -run X -coverpkg ./... ./internal/...",
                    "go test -coverprofile c.out -v ./internal/...", "go test ./internal/a...",
                    "go test -count 1 -timeout 5m -tags x ."), False)

    def test_an_unreadable_command(self) -> None:
        self.check(tuple(f"cat > f <<EOF\nx\nEOF\n{command}" for command in UNREADABLE), True)
        self.check(("git commit -m \"$(cat <<'EOF'\ngo test ./... passes again\nEOF\n)\"",
                    "cat > f <<EOF\nimport pytest\nprint('pytest tests')\nEOF"), False)
        self.check(("go test $(cat <<'EOF'\n./...\nEOF\n)",), True)

    @unittest.skipIf(os.geteuid() == 0, "root reads every folder")
    def test_a_repo_below_a_folder_it_cannot_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            closed = Path(tmp).resolve() / "closed"
            put(closed / "repo/tests/acceptance/api.test.js", "x\n")
            closed.chmod(0o311)
            try:
                top = str(closed / "repo")
                tops = [(norm(top), norm(f"{top}/tests/acceptance"))]
                self.assertFalse(collects_suite("vitest run src/foo.test.ts", top, "/nonexistent", tops))
                self.assertTrue(collects_suite("vitest run", top, "/nonexistent", tops))
            finally:
                closed.chmod(0o755)


if __name__ == "__main__":
    unittest.main()
