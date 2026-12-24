#!/usr/bin/env python3
"""Tests for the `search-wall` git content rule (`seal.suite_git`)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from test_devloop import git, put
from test_search_wall import HELD, search_repo

from seal.folders import suites  # noqa: E402
from seal.suite_git import prints_suite  # noqa: E402

OUT = f"':!{HELD}'"


class SuiteGitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.top = search_repo(Path(tmp.name).resolve() / "repo", cli=None)
        git(cls.top, "add", "-A")
        git(cls.top, "commit", "-q", "-m", "init")
        cls.tops = suites([str(cls.top)])

    def check(self, commands: tuple[str, ...], expected: bool, folder: str = "") -> None:
        for command in commands:
            with self.subTest(command=command, folder=folder):
                self.assertEqual(prints_suite(command, str(self.top / folder), "/nonexistent", self.tops), expected)

    def test_a_command_that_prints_the_suite(self) -> None:
        self.check(("git diff main...HEAD", "git diff main", "git show", "git show HEAD", "git log -p -1", "git log -u", "git log --patch",
                    "git log --stat -p", "git log -U5", "git format-patch --stdout main", "git stash show -p", "git diff-tree -p HEAD",
                    "git diff main -- tests", "git diff main -- .", "git diff main -- '*.py'", "git diff main 'tests/*.py'",
                    f"git show HEAD:{HELD}/test_x.py", f"git show --stat HEAD:{HELD}/test_x.py", f"git cat-file -p HEAD:{HELD}/test_x.py",
                    f"git log -L1,5:{HELD}/test_x.py", "git diff HEAD~1:tests HEAD:tests", "git show ':/fix the bug'",
                    "git --no-pager diff main", "git -C src diff main", "cd src && git diff main", "cd $X && git diff main",
                    "git diff main -- $F", "timeout 5 git diff main", "bash -c 'git diff main'", "echo hi | xargs git show",
                    "git diff main | head", "git diff main -- . ':!src'", f"git diff main -- . ':(exclude,glob){HELD}/*'",
                    "git diff --no-index src tests", "git diff main && echo \"it's", "GIT_PAGER=cat git show HEAD",
                    f"git diff main -- . ':!TESTS/ACCEPTANCE'"), True)

    def test_revisions_and_option_values_are_no_pathspec(self) -> None:
        self.check(("git show src --", "git show 'HEAD^{/[Ss]uite}'", "git show 'HEAD^{/fix: bug}'", "git diff 'main@{2020-12-01 10:00}'",
                    "git show :/src", f"git show 'main@{{2020-12-01 10:00}}:{HELD}/test_x.py'",
                    "git diff --skip-to src/app.py main", "git diff --rotate-to src/app.py main", "git diff -I src main",
                    "git log -p --glob 'refs/*'", "git log -p --exclude 'refs/*' --all", "git log -p --decorate-refs src",
                    "git log -p --decorate-refs-exclude src", "git diff --new-option src main", "git diff --new-option src/app.py HEAD~1",
                    "git format-patch --stdout --cc src main"), True)
        self.check(("git diff --word-diff main -- src", "git diff --cached main src", "git show 'main@{2020-12-01 10:00}:src/app.py'",
                    "git log -p --all src", "git diff --new-option src main -- src", f"git diff --new-option src main . {OUT}",
                    "git log -p --decorate-refs src -- src", "git diff --exit-code main src"), False)

    def test_stash_and_blame(self) -> None:
        self.check(("git stash list -p", "git stash list --patch", "git stash show -v", f"git blame {HELD}/test_x.py",
                    "git -C tests blame acceptance/test_x.py", "cd tests && git annotate acceptance/test_x.py", "git blame 'tests/*/test_x.py'",
                    "git blame -L 1,5 HEAD -- tests/acceptance/test_x.py", "cd $X && git blame tests/acceptance/test_x.py"), True)
        self.check(("git blame src/app.py", "git -C tests blame unit/test_app.py", "git blame -L 1,2 main -- src/app.py",
                    "git stash list --stat", "git blame $F"), False)

    def test_the_folder_of_a_git_dir_or_work_tree_option(self) -> None:
        for where in ("--git-dir={0}/.git", "--git-dir {0}/.git", "--work-tree={0}", "--git-dir=x/.git --work-tree {0}",
                      "-C {0} --git-dir=.git", "-C {0} --work-tree=."):
            line = f"cd / && git {where.format(self.top)}"
            self.check((f"{line} show HEAD",), True)
            self.check((f"{line} show HEAD -- src", f"{line} show HEAD -- . {OUT}"), False)

    def test_the_body_of_a_text_heredoc_is_no_command(self) -> None:
        body = "<<'EOF'\nthe `x` row\ngit show HEAD\nEOF"
        self.check((f"cat > notes.md {body}", f"mkdir -p \"docs\" && cat > docs/n.md {body}", f"tee notes.md {body}", f"git commit -F - {body}",
                    f"cat > notes.md {body}\ngit status"), False)
        self.check((f"bash {body}", f"cat x; bash {body}",f"cat > notes.md {body}\ngit show HEAD", f"cat {body.replace(chr(10), ' | bash' + chr(10), 1)}",
                    f"cat > >(bash) {body}", f"bash <(cat {body}\n)", "cat > notes.md <<EOF\n`x`\ngit show HEAD\nEOF",
                    f"git show HEAD; cat {body}"), True)

    def test_a_command_that_leaves_the_suite_out(self) -> None:
        self.check((f"git diff main...HEAD -- . {OUT}", f"git diff main . {OUT}", f"git show HEAD -- . {OUT}", f"git log -p -- {OUT}",
                    f"git diff main -- . ':(exclude){HELD}'", f"git diff main -- . ':!{HELD}/**'", f"git diff main -- . ':!{HELD}/'",
                    "git diff main -- . ':!tests'", "git diff main -- src", "git diff main -- src README.md", "git show HEAD -- 'src/*.py'",
                    "git diff main README.md", "git diff --stat main", "git diff --name-only main...HEAD", "git diff --name-status main",
                    "git show --stat HEAD", "git show -s --format=%B HEAD", "git log --oneline -5", "git log -1 --stat", "git log -S make",
                    "git show HEAD:src/app.py", "git show HEAD:./README.md", "git show HEAD:tests", "git cat-file -p HEAD",
                    "git log -L1,2:src/app.py", "git stash show", "git stash show -u", "git stash list", "git format-patch -1", "git status",
                    "git diff HEAD:README.md HEAD:src/app.py", "git commit -m 'git show HEAD'", "echo git diff main",
                    "grep -n 'git diff' README.md", "man git diff", f"cd $X && git diff main -- . {OUT}", "cd $X && git diff main -- src",
                    "git diff --no-index src README.md", "git diff main -- src && echo \"it's"), False)
        self.check(("git diff main -- .", f"git diff main -- . {OUT}", "git show HEAD:./app.py"), False, "src")

    def test_a_plain_diff_follows_the_state_of_the_suite(self) -> None:
        plain = ("git diff", "git diff --cached", "git diff --staged", "git diff HEAD", "git add -A && git diff --cached")
        self.check(plain, False)
        path = self.top / HELD / "test_x.py"
        text = path.read_text()
        self.addCleanup(path.write_text, text)
        put(path, "changed\n")
        self.check(plain, True)
        self.check((f"git diff -- . {OUT}", "git diff src", "git diff --stat", "git diff --cached src"), False)
        path.write_text(text)
        fresh = self.top / HELD / "test_new.py"
        self.addCleanup(fresh.unlink, missing_ok=True)
        put(fresh, "new\n")
        self.check(("git add -A && git diff --cached",), True)
        fresh.unlink()
        self.check(("git reset --soft main && git diff --cached", "git checkout main~1 -- . ; git diff", "git -C src stash pop && git diff",
                    "bash -c 'git reset --soft main'; git diff --cached", "git reset --soft main && bash -c 'git diff --cached'",
                    "git reset --soft main && git diff --cached && echo \"it's"), True)
        self.check(("git diff --find-copies-harder", "git diff -C -C", "git --git-dir .git diff", "git --work-tree=. diff HEAD"), True)
        self.check(("git diff --cached && git reset -q", "git stash list && git diff", "git reset -q && git diff src",
                    "git log -1 && git diff"), False)
        self.check(('git diff > "$T/p.diff"; echo "it\'s\necho "', "git diff main -- src >x; wc x; echo 'a"), False)


if __name__ == "__main__":
    unittest.main()
