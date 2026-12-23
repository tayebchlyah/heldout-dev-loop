"""Both git guards on every kind of command substitution and shell runner (#465)."""

from __future__ import annotations

import contextlib
import io
import os
import runpy
import subprocess
import sys
import time
import unittest
from unittest import mock

from support import PACKAGE_ROOT, GuardRepo

RESET = "git re" + "set --hard"
WIPE = "rm -rf " + "/"
MAIN = "a push to main or master"
FED = "a git command whose subcommand comes from another command"
EXPANDED = "a push with an argument the shell expands"
UNREAD = "a gh command the guard cannot read"
FORCED = "a force, delete, mirror, all, prune or tag push"
PIPED = "a push whose arguments come from another command"
RESET_WORD = RESET.removesuffix(" --hard")


class SubstitutionTests(GuardRepo, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        run, reads = subprocess.run, {}

        def read_once(args: list[str], **options: object) -> subprocess.CompletedProcess:
            if tuple(args) not in reads:
                reads[tuple(args)] = run(args, **options)
            return reads[tuple(args)]

        self.git_reads = mock.patch.object(subprocess, "run", read_once)

    def rule(self, command: str, harness: str = "claude") -> str:
        out = io.StringIO()
        env = {"CMD": command, "CWD": str(self.repo), "RAW": "", "AGENT_ID": ""}
        sys.modules.pop("shell_text", None)
        with mock.patch.dict(os.environ, env), mock.patch.object(sys, "path", list(sys.path)), \
                self.git_reads, contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
            runpy.run_path(str(PACKAGE_ROOT / harness / "hooks" / "git-guard.py"), run_name="__main__")
        return out.getvalue().partition("\n")[0]

    def assert_rules(self, rows: list[tuple[str, str]]) -> None:
        for harness in ("claude", "codex"):
            for command, want in rows:
                with self.subTest(harness=harness, command=command):
                    self.assertEqual(self.rule(command, harness), want)

    def test_a_substitution_before_the_subcommand_cuts_no_command(self) -> None:
        folder = "a push from a folder the guard cannot follow"
        self.assert_rules([
            ("git -C $(pwd) push origin main", folder), ("git -C `pwd` push origin main", folder),
            ("git -C $(pwd) push --force origin feat/x", folder), ("git -C $(echo $(pwd)) push origin main", folder),
            ("git -c user.name=$(whoami) push origin main", "a push with config overrides"),
            ("git $(echo push) origin main", FED), ("git `echo push` --force", FED), ('git "$(echo push)" origin main', FED),
            ("git <(true) push origin main", FED)])

    def test_a_substitution_in_the_arguments_is_an_argument(self) -> None:
        self.assert_rules([
            ("git push origin `echo main`", EXPANDED), ("git push `echo --force` origin feat/x", EXPANDED),
            ("git push origin $(echo main)", EXPANDED),
            ("gh pr merge `gh pr view --json number -q .number` --admin", UNREAD),
            ("gh api `echo x` -X DELETE", "a gh api write"), ("gh api $(echo x) -X DELETE", "a gh api write")])

    def test_a_command_inside_a_substitution_is_checked(self) -> None:
        self.assert_rules([
            ("echo $(git push origin main)", MAIN), ("echo `git push origin main`", MAIN), ("diff <(git push origin main) x", MAIN),
            ("X=$(: # it's\ngit push origin main)", MAIN), ("echo $(echo `git push origin main`)", MAIN),
            ("bash -c 'echo $(git push origin main)'", MAIN), ('bash -c "echo $(git push origin main)"', MAIN)])

    def test_a_program_named_by_a_substitution_is_that_program(self) -> None:
        self.assert_rules([
            ("$(which git) push origin main", MAIN), ("`command -v git` push origin main", MAIN),
            ('"$(which git 2>/dev/null)" push origin main', MAIN), ("$(which gh) release delete v1", "a gh release delete"),
            ("$(which bash) -c 'git push origin main'", MAIN)])

    def test_every_shell_runs_its_string(self) -> None:
        self.assert_rules([(f"{shell} -c 'git push origin main'", MAIN) for shell in ("dash", "ksh", "$SHELL", '"${SHELL}"', "$BASH")])

    def test_an_apostrophe_in_a_heredoc_body_hides_no_substitution(self) -> None:
        self.assert_rules([("cat <<EOF\nit's $(git push origin main) it's\nEOF", MAIN),
                           ("echo $(cat <<EOF\nit's $(git push origin main) it's\nEOF)", MAIN),
                           ("echo $(cat <<EOF\nx\nEOF); git push origin main; echo $(cat <<EOF\nit's\nEOF)", MAIN),
                           ("cat <<EOF\nit's $(git push origin main) it's", MAIN),
                           ('cat <<EOF\n5" `git push origin main` 6"\nEOF', MAIN)])

    def test_everyday_substitutions_ask_nothing(self) -> None:
        self.assert_rules([(command, "") for command in (
            "git -C $(git rev-parse --show-toplevel) status", "git log $(git merge-base origin/main HEAD)..HEAD",
            "git diff `git merge-base origin/main HEAD`", "cd $(git rev-parse --show-toplevel) && git status",
            "B=$(git branch --show-current); git push origin feat/x", "X=$(which git); echo $X push origin main",
            "gh pr view $(git branch --show-current)", "[ -n $(which gh) ] && echo ok", "diff <(git show HEAD:a) <(cat a)",
            "echo $((1 + $(git rev-list --count HEAD)))", "eval $(ssh-agent -s)", "$(git rev-parse --show-toplevel)/x.sh push",
            "for f in $(git ls-files); do echo $f; done; git push origin feat/x", "git push origin feat/x > >(tee log)")])

    def test_a_name_glued_to_a_substitution_is_that_name(self) -> None:
        self.assert_rules([
            ("$(true)git push origin main", MAIN), ("gi$(true)t push origin main", MAIN),
            ("echo x $(true)git push origin main", MAIN), ("$(brew --prefix)/bin/git push origin main", MAIN),
            ("$(readlink -f $(which git)) push origin main", MAIN), ("/usr/bin/$(echo git) push origin main", MAIN),
            ("$(true)gh release delete v1", "a gh release delete"), ("sudo -u a $(true)gh release delete v1", "a gh release delete"),
            ("$(true)cd /tmp && git push", "a push from an unknown repository")])

    def test_a_wrapper_keeps_the_command_position(self) -> None:
        wrappers = ("doas -u root", "builtin", "stdbuf -o L", "stdbuf -oL", "caffeinate -t 5", "setsid", "noglob", "nocorrect", "coproc")
        self.assert_rules([
            *((f"{wrapper} $(which git) push origin main", MAIN) for wrapper in wrappers),
            *((f"{wrapper} dash -c 'git push origin main'", MAIN) for wrapper in (*wrappers, "doas -C f")),
            ("xargs -I {} $(which git) push origin main", PIPED), ("xargs -n 1 dash -c 'git push origin main'", MAIN),
            ("find . -exec $(which git) push origin main \\;", PIPED), ("find . -execdir $(which git) push origin main \\;", PIPED),
            ("find . -ok $(which git) push origin main \\;", PIPED), ("find . -okdir dash -c 'git push origin main' \\;", MAIN)])

    def test_a_git_word_that_is_an_argument_asks_nothing(self) -> None:
        self.assert_rules([(command, "") for command in (
            'grep -rn git "$(git rev-parse --show-toplevel)"', 'echo git "$(date)"', "which git $(echo x)",
            "grep -rn 'git push --force' src/dash", "grep -l 'git push origin main' $(git ls-files bash)", "make 'a' &>logs/ssh")])

    def test_a_shell_string_is_read_as_the_shell_joins_it(self) -> None:
        self.assert_rules([
            ("eval git 'push --force'", FORCED), ("dash -c 'git push origin main'", MAIN), ("su -c 'git push origin main' root", MAIN),
            ("bash -o pipefail -c 'git push origin main'", MAIN), ("echo $(( #a )) `git push --force` ", FORCED),
            ("bash -c $'git push origin main'", MAIN), ("$'git' push --force", FORCED), ('$"git" push --force', FORCED),
            ("bash -c $'git push \\x6frigin m\\141in'", MAIN), ("echo $'it\\'s'; git push origin main", MAIN)])

    def test_a_heredoc_body_is_read_on_its_own(self) -> None:
        body = "cat <<EOF\nit's $(date)\nEOF"
        self.assert_rules([
            (f"{body}\ngit push --force\n{body}", FORCED),
            (f'git commit -m "$({body}\n)" && git push origin feat/x', ""),
            ('bash <<EOF\necho "\\$(git push origin main)"\nEOF', MAIN),
            ("bash <<EOF\necho \\`git push origin main\\`\nEOF", MAIN),
            ('$SHELL <<EOF\necho "\\$(git push origin main)"\nEOF', MAIN),
            ("cat <<EOF\nD=/tmp\nEOF\ngit -C $D push", "a push from a folder the guard cannot follow")])

    def test_the_flat_lines_the_text_rules_read(self) -> None:
        rows = [
            ("bash -c '" + RESET.replace(" --", " \\\n --") + "'", [RESET]),
            (f"git -C $(git rev-parse --show-toplevel) {RESET[4:]}", [f"git -C $_ {RESET[4:]}"]), (f"({WIPE})", [WIPE]),
            (f"$(which git) {RESET[4:]}", [RESET]), (f"eval git '{RESET[4:]}'", [RESET]), (f"env -S '{RESET}'", [RESET]),
            (f"bash <<EOF\n{RESET}\nEOF", [RESET]), ("echo $(echo $(pwd))", ["echo $_", "echo $_", "pwd"]),
            ('echo $(pwd) "', ['echo $_ "', "pwd"]), ("diff <(cat a) b", ["diff /dev/fd/63 b"]),
            ('''git commit -m "block 'rm -rf /' in subshells"''', ["git commit -m 'block \u2019rm -rf /\u2019 in subshells'"]),
            (f'''grep -n "'{RESET_WORD}' --hard" docs/usage.md''', [f"grep -n '\u2019{RESET_WORD}\u2019 --hard' docs/usage.md"]),
            ("[ $(wc -c < skill/scripts/devloop.py) -lt $MAX ]", ["[ $_ -lt $MAX ]"]),
            ("wc -l $(ls skill/scripts/devloop*) $(ls lib)", ["wc -l $_ $_"]),
            ('python3 "$(ls x/devloop.py)" seal', ["python3 devloop.py seal"]), ("$(ls x/devloop.py) seal", ["devloop.py seal"]),
            ("uv run $(ls x/devloop.py) seal", ["uv run devloop.py seal"]),
        ]
        for harness in ("claude", "codex"):
            text = runpy.run_path(str(PACKAGE_ROOT / harness / "hooks" / "shell_text.py"), run_name="shell_text_table")
            for command, lines in rows:
                with self.subTest(harness=harness, command=command):
                    got = text["flat"](text["scan"](command)[0]).split("\n")
                    for line in lines:
                        self.assertGreaterEqual(got.count(line), lines.count(line), got)

    def test_nested_shell_strings_take_near_linear_time(self) -> None:
        command = "true"
        for _ in range(40):
            command = f'$(bash -c "x {command}")'
        start = time.process_time()
        self.assertEqual(self.rule(f"echo {command}; git push origin main"), MAIN)
        self.assertLess(time.process_time() - start, 1)

    def test_the_text_rules_read_a_command_however_it_is_spelled(self) -> None:
        rows = [("claude", f"$(which git) {RESET[4:]}", "discards work"), ("codex", f"env -S '{RESET}'", "discards work"),
                ("claude", f"({WIPE})", "never allowed")]
        for harness, command, part in rows:
            with self.subTest(harness=harness, command=command):
                decision, reason, _ = self.guard(harness, command)
                self.assertEqual(decision, "deny")
                self.assertIn(part, reason)
        gate = 'python3 devloop.py gate --summary > "$TMPDIR/g.json" 2>$TMPDIR/g.err; echo "exit $?"'
        diff = r"diff <(sed '$a\' /tmp/devloop-a.md) <(sed '$a\' /tmp/devloop-b.md)"
        for command in (gate, diff):
            self.assertEqual(self.guard("claude", command, agent_id="a1")[0], "allow", command)
        self.assert_allowed([f"echo '{WIPE}'", f"git commit -m 'no ({WIPE})' `pwd`"])


if __name__ == "__main__":
    unittest.main()
