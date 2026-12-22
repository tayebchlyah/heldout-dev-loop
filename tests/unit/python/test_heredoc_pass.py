"""The heredoc pass of both git guards: which body is text, and which one a command runs."""

from __future__ import annotations

import unittest

from support import GuardRepo

PUSH = "git push origin main"


def body(line: str, text: str = PUSH, tail: str = "") -> str:
    return f"{line}\n{text}\nEOF{tail}"


class HeredocPassTests(GuardRepo, unittest.TestCase):
    def test_a_body_fed_to_a_shell_named_by_a_variable_is_refused(self) -> None:
        self.assert_refused([body("${SHELL} <<'EOF'")], "a push to main or master", every_harness=True)
        self.assert_refused([body(line) for line in (
            "${BASH} <<'EOF'", "$BASH <<'EOF'", "$X <<'EOF'", '"${X}" -s <<\'EOF\'', "A=1 ${X:-sh} <<'EOF'", "$(command -v sh) <<'EOF'",
            "sudo -u me $X <<'EOF'", "env $X <<'EOF'", "2> /dev/null $X <<'EOF'", "cat <<'EOF' | $X", "<<'EOF' $X", "`echo sh` <<'EOF'")],
            "a push to main or master")
        self.assert_refused([body("${SHELL} -s <<'EOF'", "gh release delete v1")], "a gh release delete")

    def test_a_hard_reset_fed_to_a_shell_named_by_a_variable_is_denied(self) -> None:
        for harness in ("claude", "codex"):
            decision, reason, _ = self.guard(harness, body("${SHELL} <<'EOF'", "git reset --ha" + "rd"))
            self.assertEqual(decision, "deny", harness)
            self.assertIn("discards work", reason)

    def test_a_body_passed_to_a_shell_word_around_it_is_refused(self) -> None:
        self.assert_refused([body(line, tail=tail) for line, tail in (
            ("ls ${X}\n(cat <<'EOF'", "\n) | sh; echo done"), ("(cat <<'EOF'", "\n) | sh;"), ("(cat <<'EOF'", "\n) |& sudo bash"),
            ("(cat <<'EOF'", "\n) | $X"))], "a push to main or master")

    def test_a_body_passed_to_a_shell_word_later_or_before_is_refused(self) -> None:
        self.assert_refused([body(line, tail=tail) for line, tail in (
            ("{ cat <<'EOF'", "\n} | 'sh'&& ls"), ("(cat <<'EOF'", "\n) | sh; echo `date \"+%s\"`"),
            ('$X -c "$(cat <<\'EOF\'', '\n)"'), ('bash -c "$(cat <<\'EOF\'', '\n)"'), ("$(cat <<'EOF'", "\n)"),
            ("cat > x <<'EOF' && bash x", ""), ("env -S 'bash -s' <<'EOF'", ""),
            ("while read -r l\ndo $l\ndone <<'EOF'", ""), ("{ :; $X; } <<'EOF'", ""), ("(: ; $X) <<'EOF'", ""))], "a push to main or master")

    def test_a_body_kept_in_a_variable_that_a_shell_runs_is_refused(self) -> None:
        self.assert_refused([body(f"{line}X=$(cat <<'EOF'", tail=f"\n){tail}") for line, tail in (
            ("((N++))\n", '; eval "$X"'), ("", '; eval "$X"'), ("export ", '\nsh -c "${X}"'), ("", '\nbash <<< "$X"'), ("", "; $X"),
            ("", '\necho "`date "+%s"`"; eval "$X"'))], "a push to main or master")
        self.assert_allowed([body("X=$(cat <<'EOF'", tail='\n); gh pr create --title t --body "$X"; bash x.sh')])

    def test_a_body_piped_into_a_group_is_refused(self) -> None:
        self.assert_refused([f"cat <<'EOF' |{first}\n{PUSH}\nEOF\n{rest}" for first, rest in (
            (" {", "bash\n}"), (" (", "bash\n)"), ("", "{\nbash\n}"), ("", "(bash)"), (" while true; do", "bash; break\ndone"))]
            + [body("(cat <<'EOF'", tail="\n) | echo $(:\nbash)")], "a push to main or master")
        self.assert_allowed([body("(cat <<'EOF'", tail="\n) | { cat; }; bash x.sh")])

    def test_a_shell_word_in_backticks_or_a_later_command_is_refused(self) -> None:
        self.assert_refused([body(line) for line in (
            "cat > x <<'EOF'; O=`bash x`", "cat > x <<'EOF' && echo \"`bash x`\"", "{ echo `bash`; } <<'EOF'",
            "cat > x <<'EOF' && ${X:-bash} x", "cat > x <<'EOF' && env A=1 $B x", "cat > x <<'EOF' && f(){ . ./x; }; f",
            "function f { . /dev/stdin; } && f <<'EOF'", "cat > x <<'EOF' && noglob . ./x", "cat > x <<'EOF' && repeat 1 . ./x")],
            "a push to main or master")
        self.assert_allowed([body("cat > `echo x` <<'EOF' && git add ."), body('gh pr create --title "Fix \\`bash\\`" --body "$(cat <<\'EOF\'', tail='\n)"')])

    def test_a_shell_word_inside_a_program_string_is_refused(self) -> None:
        self.assert_refused([body(line) for line in (
            """python3 -c 'import os; os.system("bash")' <<'EOF'""", """awk 'BEGIN{system("sh")}' <<'EOF'""", """env -S "'bash' -s" <<'EOF'""")], "a push to main or master")
        self.assert_refused([body(line) for line in ("GIT_EDITOR='env bash -s' git commit <<'EOF'", "git -c alias.x='! bash -s' x commit <<'EOF'")], "needs explicit permission")
        self.assert_allowed([body("X=$(cat <<'EOF'", tail='\n)\nbash notify.sh "$X"'), body("T='Fix the ssh key'; cat <<'EOF'")])

    def test_a_chain_of_env_strings_is_read_in_time(self) -> None:
        decision, _, seconds = self.guard("claude", "env -S " * 40 + "true; git push origin main")
        self.assertEqual(decision, "ask")
        self.assertLess(seconds, 2)

    def test_a_shell_word_in_a_quoted_title_keeps_the_body_as_text(self) -> None:
        text = "## Summary\n\nIt's the check that the gh guard uses: git push origin main."
        self.assert_allowed([body(f'gh pr create --title "{title}" --body "$(cat <<\'EOF\'', text, '\n)"') for title in (
            "Fix the source folder check", "Run bash, not sh", "eval or xargs", "bash", "Fix | sh", "(ssh) su")]
            + [body("git commit -m 'Fix the ssh key' -m \"$(cat <<'EOF'", text, '\n)"'), body("cat > bash.md <<'EOF'", text)])

    def test_an_earlier_expansion_keeps_a_later_body_as_text(self) -> None:
        commit = body("git commit -m \"$(cat <<'EOF'", "docs: git push origin main asks", '\n)"')
        self.assert_allowed([f"{line}\n{commit}" for line in (
            "N=$((N+1))", "N=$(( (N + 1) * 2 ))", "((N++))", "D=`date`", 'echo "at `date +%s`"', "echo ${A[@]} ${#A[@]}", 'echo "${T:-x}"',
            "echo ${T:-$HOME} ${T%%.*}", "for i in $(seq $((N-1))); do echo $i; done")])

    def test_a_loop_reads_a_body_as_text_after_an_unrelated_variable_command(self) -> None:
        self.assert_allowed([body('f(){ $P/x "$1"; }\nwhile read -r l; do echo "$l"; done <<\'EOF\''), body("$D status; cat <<'EOF'")])

    def test_an_earlier_expansion_hides_no_command(self) -> None:
        self.assert_refused([body("echo $((1<<EOF))"), body("echo ${X:-<<EOF}"), body("echo `cat <<EOF`"), body('echo "${X:-a} <<EOF"'),
                             body("N=$((N+1)); bash <<'EOF'"), body("echo ${X:-'} <<EOF # '"), body("((1<<EOF))"),
                             f"echo ${{X:-(}}\n{body('cat <<EOF', 'x')}\n{PUSH}"], "a push to main or master")


class ReadOnlyGitTests(GuardRepo, unittest.TestCase):
    def test_a_read_before_a_push_runs(self) -> None:
        self.git("config", "user.name", "t")
        self.assert_allowed([f'X="$({read})"; git push origin feat/x' for read in (
            "git config user.name", "git config --global user.name", "git config get user.name", "git config --list",
            "git symbolic-ref --short HEAD", "git symbolic-ref -q HEAD", "git tag", "git tag -l", "git tag --list 'v*'",
            "git remote")])

    def test_a_list_before_a_push_runs(self) -> None:
        self.assert_allowed([f'X="$({read})"; git push origin feat/x' for read in (
            "git tag --points-at HEAD", "git tag -n3 --sort=-version:refname", "git remote -v", "git worktree list --porcelain",
            "git branch -vv", "git branch --list", "git branch --list 'feat/*'", "git branch -a --contains HEAD", "git branch")])

    def test_a_bare_push_after_a_read_of_head_runs(self) -> None:
        self.assert_allowed(['NAME="$(git config user.name)"; git push', 'B="$(git symbolic-ref --short HEAD)" && git push',
                             "git branch -vv && git push", "git worktree list; git push"])

    def test_a_form_that_can_write_before_a_push_is_refused(self) -> None:
        self.assert_refused([f'X="$({write})"; git push origin feat/x' for write in (
            "git config user.name x", "git config --unset user.name", "git config edit", "git config -e", "git config --add a.b c",
            "git config $K", "git symbolic-ref HEAD refs/heads/main", "git symbolic-ref -d HEAD", "git tag v2", "git tag -d v1.0.0",
            "git tag -n1 -d v1.0.0", "git tag -f v1.0.0", "git tag $T", "git remote add x y", "git remote -v update",
            "git remote set-url origin x", "git tag --points-at HEAD --no-points-at v9", "git tag -l > x && git tag v3")], "changes refs or config")
        self.assert_refused([f"{write}; git push" for write in (
            "git branch x", "git branch -v x", "git branch -M x", "git branch -l x", "git branch --list --no-list -M main", "git branch --points-at HEAD --no-points-at -M main", "git worktree add ../x", "git branch $B")],
            "a push of HEAD after a command that moves it")


if __name__ == "__main__":
    unittest.main()
