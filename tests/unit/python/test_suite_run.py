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

from seal.folders import checkouts  # noqa: E402
from seal.search import walk  # noqa: E402
from seal.suite_run import LEVELS, carrier, command_strings, mapped_argvs, peeled, suite_run  # noqa: E402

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
    return suite_run(command, str(top), "/nonexistent", [str(top)], MAPPED[top])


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

    def test_a_mapped_script_is_matched_by_its_path(self) -> None:
        for name, value in (("plain", "tools/held.sh"), ("dot", "./tools/held.sh"), ("shell", "bash tools/held.sh"),
                            ("cd", "cd tools && ./held.sh")):
            top = Path(self.tmp.name).resolve() / f"mapped-{name}"
            put(top / "tools/held.sh", "#!/bin/sh\n")
            put(top / "tools/other.sh", "#!/bin/sh\n")
            scratch_repo(top, {"commands": {"acceptance": value}})
            for command, expected in (("tools/held.sh", True), ("./tools/held.sh", True), (f"bash {top}/tools/held.sh", True),
                                      ("cd tools && ./held.sh", True), ("cd tools; sh held.sh", True), ("$PWD/tools/held.sh", True),
                                      ("sh -c 'cd tools && ./held.sh'", True), ("timeout 9 tools/../tools/held.sh", True),
                                      ('cd "$X" && ./held.sh', True), ("x=$(y) 'a cd tools; ./held.sh", True),
                                      ("tools/other.sh", False), ("cat tools/held.sh", False), ("git add tools/held.sh", False),
                                      ("cd tools && ./other.sh", False), ("held.sh", False)):
                with self.subTest(value=value, command=command):
                    self.assertEqual(run(top, command), expected)

    def test_a_mapped_interpreter_and_script(self) -> None:
        for name, value in (("python", "python3 tools/held.py"), ("options", "python3 -W ignore tools/held.py")):
            top = Path(self.tmp.name).resolve() / f"mapped-{name}"
            put(top / "tools/held.py", "print(1)\n")
            put(top / "src/held.py", "print(1)\n")
            scratch_repo(top, {"commands": {"acceptance": value}})
            for command, expected in ((value, True), ("./tools/held.py", True), ("cd tools && ./held.py", True), ("CI=1 ./tools/held.py", True),
                                      ("timeout 9 ./tools/held.py", True), (f"python3.13 {value[8:]}", True),
                                      (f"cd tools; python {value[8:].replace('tools/', './')}", True),
                                      ("ruff check tools/held.py", False), ("stat tools/held.py", False), ("python3 src/held.py", False),
                                      ("git commit -F - <<'EOF'\nFix src/held.py with python3\nEOF", False)):
                with self.subTest(value=value, command=command):
                    self.assertEqual(run(top, command), expected)

    def test_a_wildcard_cd_of_a_mapped_value_reads_no_disk(self) -> None:
        top = scratch_repo(Path(self.tmp.name).resolve() / "glob", {"commands": {"acceptance": "cd /*/*/*/*/*/*/* && ./run"}})
        start = time.monotonic()
        self.assertEqual(mapped_argvs(top), [["./run"]])
        self.assertLess(time.monotonic() - start, 2)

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
        self.assertFalse(suite_run("make acceptance", "/", "/x", [], []))
        self.assertTrue(suite_run(f"{D} acceptance", "/", "/x", [], []))

    def test_a_script_in_an_unknown_or_other_folder_is_a_run(self) -> None:
        other = scratch_repo(self.top.parent / "other")
        for command, expected in (('cd "$(git rev-parse --show-toplevel)" && ./scripts/acceptance.sh', True),
                                  ("cd $X/scripts && ./acceptance.sh", True), ("cd $X && make test", False),
                                  ("cd $X && cat scripts/acceptance.sh", False), (f"cd {other} && ./scripts/acceptance.sh", True),
                                  (f"bash {other}/scripts/acceptance.sh", True)):
            with self.subTest(command=command):
                self.assertEqual(suite_run(command, str(self.top), "/nonexistent", [str(self.top), str(other)], []), expected)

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
        top, scripts = str(self.top), f"{self.top}/scripts"
        self.assertEqual(walk("cd scripts && FOO=1 cat x; (cd /; ls) ; pwd", top, "/h"),
                         [(["cat", "x"], scripts), (["ls"], "/"), (["pwd"], scripts)])
        with self.assertRaises(ValueError):
            walk("cat 'x", "/r", "/h")
        assigned: list[tuple[str, str]] = []
        walk("A='a b' B=c cat x; cd scripts; D=e; (F=g ls)", top, "/h", assigned)
        self.assertEqual(assigned, [("a b", top), ("c", top), ("e", scripts), ("g", scripts)])

    def test_walk_follows_the_outcome_of_a_cd(self) -> None:
        old, new, gone = str(self.top), f"{self.top}/scripts", f"{self.top}/gone"
        for command, folders in (("cd gone; pwd", [gone, old]), ("cd gone && pwd", [gone]), ("cd gone || pwd", [old]),
                                 ("cd gone &&\npwd", [gone]), ("cd gone && x | pwd", [gone]), ("cd scripts || pwd", []),
                                 ("cd scripts; pwd", [new]), ("cd scripts gone; pwd", [new, old]), ("! cd gone && pwd", [old]),
                                 ("x && cd scripts; pwd", [new, old]), ("cd scripts & pwd", [old]),
                                 ("cd gone || { echo no; exit 1; }; pwd", [gone, old]), ("cd gone || exit 1; pwd", [gone]),
                                 ("f() { x=$(a); cd scripts; }; pwd", [new, old]), ("{ cd scripts }; pwd", [new]),
                                 ("f() { cd scripts }; pwd", [new, old]), ("x || { cd scripts }; pwd", [new, old]),
                                 ("exit; pwd", [old]), ("x && exit || exit; pwd", [old]), ("if ! cd $(a); then pwd; fi", [old]),
                                 ("builtin cd scripts; pwd", [new]), ("command pushd scripts; pwd", [new]), ("command -v cd; pwd", [old]),
                                 ("mkdir -p gone; cd gone; pwd", [gone]), ("mkdir -p other; cd gone; pwd", [gone, old]),
                                 ("cd gone; mkdir gone; pwd", [gone, old]), ("mkdir $X; cd $X; pwd", ["$", old]),
                                 ("mkdir -p scripts/../gone; cd gone/; pwd", [gone]), ("cd gone || { echo no; }; pwd", [gone, old]),
                                 ("{ exit; } | x; pwd", [old]), ("(exit 1); pwd", [old]), ("f() { exit; }; pwd", [old]),
                                 ("function f { exit; }; pwd", [old]), ("{ cd scripts; }; pwd", [new]),
                                 ("if x; then cd scripts; fi; pwd", [new, old]), ("if cd gone; then pwd; fi", [gone]),
                                 ("if cd gone; then x; else pwd; fi", [old]), ("if x; then exit; fi; pwd", [old]),
                                 ("while x; do cd scripts; done; pwd", [old, new]), ("for a in b; do cd scripts; pwd; done", [new]),
                                 ("for a in b; do exit; done; pwd", [old]), ("until cd gone; do pwd; done", [old]),
                                 ("case x in a) cd scripts;; b) exit;; esac; pwd", [new, old]),
                                 ("(case x in a) cd scripts;; esac); pwd", [old]), ("cd $X; pwd", ["$", old]),
                                 ("cd s*; pwd", [new]), ("; ".join(f"cd g{k}" for k in range(8)) + "; pwd", ["$"])):
            with self.subTest(command=command):
                self.assertCountEqual([where for words, where in walk(command, old, "/h") if words == ["pwd"]], folders)

    def test_a_relative_worktree_link_is_read_from_its_entry(self) -> None:
        tree = self.top / "trees" / "wt"
        git(self.top, "worktree", "add", "-q", "-b", "feat/x", str(tree))
        put(self.top / ".git/worktrees/wt/gitdir", "../../../trees/wt/.git\n")
        self.assertEqual(checkouts([str(self.top / "trees"), str(self.top)]), [str(self.top), str(tree)])

    def test_a_path_the_system_cannot_take_is_no_checkout(self) -> None:
        self.assertEqual(checkouts(["/a\x00b", "/\ud800", str(self.top)]), [str(self.top)])


if __name__ == "__main__":
    unittest.main()
