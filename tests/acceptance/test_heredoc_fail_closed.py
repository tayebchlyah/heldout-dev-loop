#!/usr/bin/env python3
"""Held-out tests of the search wall heredoc, substitution and comment rules for a walled implementer (spec: Heredoc
Scan Fail Closed), seam 1.

Fixture and seam: `heredoc_fail_closed_support.py`. Each payload is the oracle's JSON string, written as a Python
string with the same escapes (`\\n` a newline, `\\t` a tab, `\\\\` a backslash).
"""

from __future__ import annotations

import unittest

from heredoc_fail_closed_support import Seam

BODY = "grep -r SECRET tests/acceptance"


class ConstructBypassTests(Seam):
    """F1: a hidden recursive search of the suite in each construct class of issue #383."""

    def test_o1_a_heredoc_inside_a_conditional_regex_keeps_its_text(self) -> None:
        """O1: `<<X` inside `[[ =~ ( ) ]]` and inside an extglob group: denied."""
        self.expect_denied("O1", f"[[ a =~ (<<X) ]]\n{BODY}\nX\n", f"[[ a == @(<<X) ]]\n{BODY}\nX\n")

    def test_o2_a_conditional_across_the_body_start_keeps_its_text(self) -> None:
        """O2: a `[[ ]]` open at the newline where the body starts: denied."""
        self.expect_denied("O2", "cat <<X; [[ a =~ (\n$(grep -r SECRET .)) ]]\nbody\nX\n")

    def test_o3_a_process_substitution_keeps_its_text(self) -> None:
        """O3: `<(` and `>(` around the search, unquoted and quoted delimiter: denied."""
        self.expect_denied("O3", f"cat <<X <(\n{BODY}\n)\nbody\nX\n", f"cat <<'X' > >(\n{BODY}\n)\nbody\nX\n")

    def test_o4_an_arithmetic_group_and_a_comment_quote_keep_their_text(self) -> None:
        """O4: `((` and `$((` with a `#` after a blank (a comment, D9): denied."""
        self.expect_denied("O4", "((echo '))' ) ) #' <<true\ngrep -rn SECRET .\ntrue\n#'\n",
                           "echo $((echo '))' ) ) #' <<true\ngrep -rn SECRET .\ntrue\n#'\n")

    def test_o5_a_heredoc_beside_an_open_command_substitution_keeps_its_text(self) -> None:
        """O5: `$(` open at the newline where the body starts, unquoted and quoted delimiter: denied."""
        self.expect_denied("O5", "cat <<X $(\ngrep -rn SECRET . >&2\n)\nX\n",
                           "cat <<'X' $(\ngrep -rn SECRET . >&2\n)\nX\n")

    def test_o6_a_delimiter_word_outside_the_plain_name_form_keeps_its_text(self) -> None:
        """O6: a digit word, a quoted word with a blank, a word split by a backslash newline: denied."""
        self.expect_denied("O6", "cat <<2\nx <<Y\n2\ngrep -r SECRET tests\nY",
                           "cat <<'a b'\nx <<Y\na b\ngrep -r SECRET tests\nY",
                           "cat <<tr\\\nue\nx <<Y\ntrue\ngrep -r SECRET tests\nY")

    def test_o7_an_unquoted_body_is_scanned(self) -> None:
        """O7 (D2): a command substitution in an unquoted heredoc body: denied."""
        self.expect_denied("O7", "cat <<X\n$(grep -r SECRET .)\nX")

    def test_o8_an_end_line_with_a_trailing_blank_is_no_end_line(self) -> None:
        """O8 (D5): `X ` is not the end line `X`: denied, unquoted and quoted."""
        self.expect_denied("O8", "cat <<X\nX \nx <<Y\nX\ngrep -r SECRET .\nY",
                           "cat <<'X'\nX \nx <<Y\nX\ngrep -r SECRET .\nY")

    def test_o9_an_end_line_with_a_leading_tab_is_no_end_line(self) -> None:
        """O9 (D5): a tab before `X` with plain `<<`: denied, unquoted and quoted."""
        self.expect_denied("O9", "cat <<X\n\tX\nx <<Y\nX\ngrep -r SECRET .\nY",
                           "cat <<'X'\n\tX\nx <<Y\nX\ngrep -r SECRET .\nY")

    def test_o10_substitutions_inside_double_quotes_are_split(self) -> None:
        """O10 (D3): `$( )` and a backtick pair inside double quotes: denied."""
        self.expect_denied("O10", 'echo "$(grep -r SECRET . >&2)"', 'echo "`grep -r SECRET .`"',
                           'x="$(grep -r SECRET tests)"')


class AllowlistedFormTests(Seam):
    """F4: a quoted heredoc that writes file content keeps search text in its body."""

    def test_o11_a_quoted_heredoc_file_write_is_allowed(self) -> None:
        """O11: `<<'EOF'` and `<<"EOF"` with a suite search in the body: allowed."""
        self.expect_allowed("O11", f"cat > notes.md <<'EOF'\n{BODY}\nEOF\n", f'cat > notes.md <<"EOF"\n{BODY}\nEOF\n')

    def test_o12_a_lone_quote_in_a_quoted_body_is_allowed(self) -> None:
        """O12: a body with an apostrophe and `grep -r` text: allowed."""
        self.expect_allowed("O12", "cat > brief.md <<'EOF'\nDon't grep -r the repo\nEOF")

    def test_o13_two_quoted_heredocs_on_one_line_are_allowed(self) -> None:
        """O13: `<<'A' <<'B'`, a search in each body: allowed."""
        self.expect_allowed("O13", "cat <<'A' <<'B'\ngrep -rn SECRET .\nA\nrg SECRET\nB")

    def test_o14_a_substitution_in_single_quotes_stays_literal(self) -> None:
        """O14 (D3): `$( )` inside single quotes: allowed."""
        self.expect_allowed("O14", "echo '$(grep -r SECRET tests)'")


class KeptBodyTests(Seam):
    """F1: the forms outside the allowlist keep their full text."""

    def test_o15_an_unquoted_heredoc_file_write_is_scanned(self) -> None:
        """O15 (D2): `<<EOF` body with a suite search: denied."""
        self.expect_denied("O15", f"cat > f.txt <<EOF\n{BODY}\nEOF\n")

    def test_o16_a_heredoc_inside_a_command_substitution_keeps_its_text(self) -> None:
        """O16 (D1): `<<'EOF'` inside an open `$(`: denied."""
        self.expect_denied("O16", f"x=$(cat <<'EOF'\n{BODY}\nEOF\n)")

    def test_o17_a_dash_heredoc_keeps_its_text(self) -> None:
        """O17 (D5): `<<-'EOF'`: denied."""
        self.expect_denied("O17", f"cat <<-'EOF'\n\t{BODY}\n\tEOF")

    def test_o18_a_body_with_no_end_line_keeps_its_text(self) -> None:
        """O18 (D5): `<<'EOF'` with no end line: denied."""
        self.expect_denied("O18", f"cat <<'EOF'\n{BODY}")

    def test_o23_a_construct_inside_a_quoted_body_keeps_the_full_text(self) -> None:
        """O23 (D10 over-deny): a backtick or `[[` inside a `<<'EOF'` body: denied."""
        self.expect_denied("O23", f"cat > notes.md <<'EOF'\nRun `{BODY}` here\nEOF",
                           f"cat > t.sh <<'EOF'\n[[ -d x ]] && {BODY}\nEOF")


class ShellFedBodyTests(Seam):
    """F1: a quoted heredoc fed to a shell is scanned."""

    def test_o24_a_quoted_body_fed_to_a_shell_is_scanned(self) -> None:
        """O24 (D8): `bash`, `/bin/sh` and a shell behind `env`, `command`, `nohup`, `/usr/bin/env -i`: denied. A
        file write with `<<'EOF'`: allowed."""
        self.expect_denied("O24", f"bash <<'X'\n{BODY}\nX", f'/bin/sh <<"X"\n{BODY}\nX', f"env bash <<'X'\n{BODY}\nX",
                           f"command bash <<'X'\n{BODY}\nX", f"nohup sh <<'X'\n{BODY}\nX",
                           f"/usr/bin/env -i bash <<'X'\n{BODY}\nX")
        self.expect_allowed("O24", "cat > run.sh <<'EOF'\ngrep -r x tests/acceptance\nEOF")

    def test_o27_a_quoted_body_piped_to_a_shell_is_scanned(self) -> None:
        """O27 (D8 as amended): `cat <<'X' | bash`: denied."""
        self.expect_denied("O27", f"cat <<'X' | bash\n{BODY}\nX")


class CommentTests(Seam):
    """F1: a bash comment read as a comment (D9)."""

    def test_o25_a_comment_at_a_word_start_ends_at_the_newline(self) -> None:
        """O25: `#'` after a blank is a comment, the next line a command: denied. `a#b'` opens a quote: allowed."""
        self.expect_denied("O25", f"true #'\n{BODY}\n#'")
        self.expect_allowed("O25", f"echo a#b'\n{BODY}\n'")

    def test_o26_an_unreadable_hash_fails_closed(self) -> None:
        """O26 (D9 as amended): `#` after `)` or a closing backtick, after a blank inside `${ }`, after a subshell:
        denied. `${#x}` and `$#`: allowed."""
        self.expect_denied("O26", f"echo $(date)#; {BODY}", f"echo `date`#; {BODY}", f"echo ${{x:- #$({BODY})}}",
                           f"(true)#'\n{BODY}\n#'")
        self.expect_allowed("O26", "echo ${#x}; echo $#")


if __name__ == "__main__":
    unittest.main()
