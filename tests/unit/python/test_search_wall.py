"""`search-wall`: the search rule engine of the walls, on `Grep`, `Glob` and `Bash` hook calls."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_devloop import DEVLOOP, git, put
from test_seal_hooks import ROOT

from seal.search import shell_tokens, strip_heredocs, walk  # noqa: E402
from seal.suite_wall import decide  # noqa: E402

HELD = "tests/" + "acceptance"
D8 = ("Blocked: this search reaches the held-out suite " + HELD + ". Search the source folders by name "
      "(grep -rn <name> src lib, Grep path src), or exclude the suite (grep --exclude-dir=acceptance, "
      "rg -g '!" + HELD + "/**', git grep <name> -- . ':!" + HELD + "', find . -path ./" + HELD
      + " -prune -o ..., Grep glob !" + HELD + "/**).")
DENY = {"deny": True, "reason": D8}
ALLOW = {"deny": False, "reason": None}


def search_repo(root: Path, *, marker: bool = True, suite: bool = True, cli: str | None = "link") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q")
    put(root / "README.md", "# x\n")
    put(root / "src" / "app.py", "def make(x):\n    return x\n")
    put(root / "tests" / "unit" / "test_app.py", "from app import make\n")
    if marker:
        put(root / "dev-loop.json", '{"version": "3.0.0"}\n')
    if suite:
        put(root / HELD / "test_x.py", "from app import make\n\nr = make(1)\n")
    scripts = root / ".agents" / "skills" / "dev-loop" / "scripts"
    scripts.parent.mkdir(parents=True)
    if cli == "link":
        scripts.symlink_to(ROOT / "skill" / "scripts")
    elif cli is not None:
        put(scripts / "devloop.py", {"stub-exit": "raise RuntimeError('stub')\n", "stub-text": "print('not json')\n"}[cli])
    return root.resolve()


def payload(top: Path, tool: str, tool_input: dict, **caller: str) -> dict:
    who = caller or {"agent_id": "a", "agent_type": "implementer"}
    return {**who, "cwd": str(top), "tool_name": tool, "tool_input": tool_input}


class SearchWallTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.top = search_repo(self.tmp / "repo")

    def test_grep_and_glob_tools(self) -> None:
        top = self.top
        grep = lambda **extra: ("Grep", {"pattern": "make", **extra})  # noqa: E731
        glob = lambda pattern, **extra: ("Glob", {"pattern": pattern, **extra})  # noqa: E731
        rows = [(grep(), DENY), (grep(path="."), DENY), (grep(path="tests"), DENY), (grep(path=str(top)), DENY),
                (grep(path="./"), DENY), (grep(path="TESTS"), DENY), (grep(path="tests/../tests"), DENY),
                (grep(path=".//"), DENY), (grep(output_mode="content"), DENY),
                (grep(path=".", glob="*.py"), DENY), (grep(path=".", type="py"), DENY),
                (glob("**/*.py"), DENY), (glob("**/*.py", path="tests"), DENY), (glob("tests/*/*.py"), DENY),
                (glob("*/*/*.py"), DENY), (glob("tests/{unit,acceptance}/*.py"), DENY),
                (grep(path="src"), ALLOW), (grep(path=".", glob="!" + HELD + "/**"), ALLOW),
                (grep(path=".", glob="!**/acceptance/**"), ALLOW), (grep(path=".", glob="!/" + HELD + "/"), ALLOW),
                (glob("src/**/*.py"), ALLOW), (glob("**/*.py", path="tests/unit"), ALLOW), (glob("*.md"), ALLOW),
                (("Read", {"file_path": "src/app.py"}), ALLOW)]
        if not str(top).startswith("/private/"):
            rows.append((grep(path="/private" + str(top)), DENY))
        for (tool, tool_input), expected in rows:
            with self.subTest(tool=tool, tool_input=tool_input):
                self.assertEqual(decide(payload(top, tool, tool_input), {"HOME": "/nonexistent"}), expected)

    def test_bash_searches(self) -> None:
        held = HELD
        deny = ["grep -rn make .", "grep -Rn make", "grep -rn make tests", "egrep -r make .", "rgrep make .", "rg -n make",
                "rg make .", "rg --files", "git grep -n make", "git -C tests grep make", "find . -name '*.py'",
                "find tests -name x", "find", "cd tests && grep -rn make .", "grep -rn make ..", "grep -rn make ~",
                f"grep -rn --exclude-dir={held} make .", f"grep -rn make . | grep -v {held}",
                "grep -rn --include='*.py' make .", "rg -g '*.py' make", "rg -t py make", "find . -path ./tests -o -name x",
                "find . -name acceptance -o -name '*.py'", "grep -rn make 2>/dev/null", "rg make > out.txt",
                "if true; then grep -rn make .; fi", "echo `grep -rn make .`", "x=$(rg make)", "{ rg make; }",
                "/usr/bin/grep -rn make .", "LC_ALL=C grep -rn make .", "git grep make HEAD", 'grep -rn "make .',
                "grep -rn make \\\n  .", "rg make tests/*", f"rg -g '!{held}/**' make {held}",
                "true <<<EOF\ngrep -rn make .\nEOF", 'echo "<<EOF"\ngrep -rn make .\nEOF', "true # <<EOF\ngrep -rn make .\nEOF",
                'cat <<E"OF"\nhi\nEOF\ngrep -rn make .\nE', "echo $((1<<2))\ngrep -rn make .\n2",
                "echo $'\\' <<EOF '\\'\ngrep -rn make .\nEOF", "x=a; echo ${x#<<EOF}\ngrep -rn make .\nEOF}",
                "cat <<$'EOF'\nhi\nEOF\ngrep -rn make .\n$EOF", "cat <<'EOF'\nx\\\nEOF\ngrep -rn make .\nEOF",
                "echo \"$(case x in a) echo \" <<EOF \";; esac)\"\ngrep -rn make .\nEOF",
                "echo $[1<<2]\ngrep -rn make .\n2]", "x=$(cat <<EOF\nhi\nEOF)\ngrep -rn make .\nEOF",
                "echo \"${x:-\" <<EOF \"}\"\ngrep -rn make .\nEOF", "cat <<$(x)\nbody\n$(x)\ngrep -rn make .\n$",
                "cat <<EOF\nx\nEO\\\nF\ngrep -rn make .\nEOF", "cat <<EOF\nx\\\\\nEOF\ngrep -rn make .\nEOF",
                "cat <<-EOF\n\tgrep -rn make .\n\tEOF", "x=$(cat <<'EOF'\ngrep -rn make .\nEOF\n)",
                "cat <<A <<B\ngrep -rn make .\nA\nrg make\nB",
                f"[[ a =~ (<<X) ]]\ngrep -r SECRET {held}\nX\n", f"[[ a == @(<<X) ]]\ngrep -r SECRET {held}\nX\n",
                "cat <<X; [[ a =~ (\n$(grep -r SECRET .)) ]]\nbody\nX\n",
                f"cat <<X <(\ngrep -r SECRET {held}\n)\nbody\nX\n", f"cat <<'X' > >(\ngrep -r SECRET {held}\n)\nbody\nX\n",
                "cat <<X $(\ngrep -rn SECRET . >&2\n)\nX\n", "cat <<'X' $(\ngrep -rn SECRET . >&2\n)\nX\n",
                "cat <<2\nx <<Y\n2\ngrep -r SECRET tests\nY", "cat <<'a b'\nx <<Y\na b\ngrep -r SECRET tests\nY",
                "cat <<tr\\\nue\nx <<Y\ntrue\ngrep -r SECRET tests\nY", "cat <<X\n$(grep -r SECRET .)\nX",
                "cat <<X\nX \nx <<Y\nX\ngrep -r SECRET .\nY", "cat <<'X'\nX \nx <<Y\nX\ngrep -r SECRET .\nY",
                "cat <<X\n\tX\nx <<Y\nX\ngrep -r SECRET .\nY", "cat <<'X'\n\tX\nx <<Y\nX\ngrep -r SECRET .\nY",
                f"cat > f.txt <<EOF\ngrep -r SECRET {held}\nEOF\n", f"x=$(cat <<'EOF'\ngrep -r SECRET {held}\nEOF\n)",
                f"cat <<-'EOF'\n\tgrep -r SECRET {held}\n\tEOF", f"cat <<'EOF'\ngrep -r SECRET {held}",
                f"cat > notes.md <<'EOF'\nRun `grep -r SECRET {held}` here\nEOF",
                f"cat > t.sh <<'EOF'\n[[ -d x ]] && grep -r SECRET {held}\nEOF",
                *[f"{w} <<'X'\ngrep -r SECRET {held}\nX" for w in ("bash", "env bash", "command bash", "nohup sh",
                                                                    "/usr/bin/env -i bash")],
                f"/bin/sh <<\"X\"\ngrep -r SECRET {held}\nX", f"cat <<'X' | bash\ngrep -r SECRET {held}\nX",
                f"cat <<'X' | b''ash\ngrep -r SECRET {held}\nX", f"cat <<'X' | ba\\sh\ngrep -r SECRET {held}\nX",
                f"true # <<'X'\ngrep -r SECRET {held}\nX",
                f"{{ cat <<'X'\ngrep -r SECRET {held}\nX\n}} | bash",
                f"if true; then cat <<'X'\ngrep -r SECRET {held}\nX\nfi | bash",
                f"cat <<'X' |\ngrep -r SECRET {held}\nX\nbash", f"cat <<'X' | # note\ngrep -r SECRET {held}\nX\nbash",
                'echo "$(grep -r SECRET . >&2)"', 'echo "`grep -r SECRET .`"', 'x="$(grep -r SECRET tests)"',
                f"echo `echo \\`grep -r SECRET {held}\\``", 'echo "`grep -r x \\"tests\\"`"',
                f'echo "$(case x in a) grep -r SECRET {held} ;; esac)"',
                "((echo '))' ) ) #' <<true\ngrep -rn SECRET .\ntrue\n#'\n",
                "echo $((echo '))' ) ) #' <<true\ngrep -rn SECRET .\ntrue\n#'\n",
                f"true #'\ngrep -r SECRET {held}\n#'", f"echo $(date)#; grep -r SECRET {held}",
                f"echo `date`#; grep -r SECRET {held}", f"echo ${{x:- #$(grep -r SECRET {held})}}",
                f"(true)#'\ngrep -r SECRET {held}\n#'",
                *[f"{w} <<'X'\ngrep -r SECRET {held}\nX" for w in ("csh", '"$SHELL"', "f", "exec 3", "python3 -")],
                f"cat <<'X' | /bin/[b]ash\ngrep -r SECRET {held}\nX",
                f"cat <<'X' | while read -r l; do eval \"$l\"; done\ngrep -r SECRET {held}\nX",
                f"cat <<'X' | {{\ngrep -r SECRET {held}\nX\n}}", f"cat <<'X' |\\\ngrep -r SECRET {held}\nX\nbash",
                f"cat <<'X' # note\ngrep -r SECRET {held}\nX", f"sh -s a\\; cat <<'X'\ngrep -r SECRET {held}\nX",
                f"sh -s \"a; cat \" <<'X'\ngrep -r SECRET {held}\nX",
                "f() ( bash )\nf <<'EOF'\ngrep -r x tests\nEOF\n", "cat() ( bash )\ncat <<'EOF'\ngrep -r x tests\nEOF\n",
                "cat <<'X' \\ #'\n'; grep -r x tests; echo '\nX\n' #'\nX\n",
                "cat <<'X' \\;#'\n'; grep -r x tests; echo '\nX\n' #'\nX\n",
                "cat <<'X' a\\\n#'\n'; grep -r x tests; echo '\nX\n' #'\nX\n",
                "cat <<EOF\nit's\nEOF\ngrep -r x tests # '\n", "cat <<-'EOF'\n\tit's\n\tEOF\ngrep -r x tests # '\n",
                "echo \"$(cat <<'EOF'\n)\nEOF\ngrep -r x tests\n)\"\n",
                f'cd src && grep -r "$(echo foo)" ../{held}', f'grep -r "$(echo foo)" {held}', 'echo "$(grep -r SECRET . >&2)"',
                f"echo \"$(echo ${{x:-)}} ; grep -r x tests)\"\n", f"echo ${{x:-$(echo }}) #}}; grep -r x tests\n",
                "echo \"$(echo $'\\'' ; grep -r x tests)\" # ')\"\n", "shopt -s extglob\necho @(#x|y); grep -r x tests\n",
                "echo " + '"$(' * 2000 + "grep -r x tests" + ')"' * 2000,
                'die() { echo "$(date) $1"; exit 1; }; grep -rn hidden .',
                "[ -d src ] || { echo missing; exit 1 }; grep -rn hidden .", "cd src || { echo no; exit 1 }; grep -rn hidden ..",
                "f() { return 1 }; grep -rn hidden .", "return 0; grep -rn hidden .", "exit; grep -rn hidden .",
                'if [ ! -d src ]; then exit 1; else x=$(grep -rn hidden .); echo "$x"; fi',
                "if true; then cd src; else x=$(grep -rn hidden .); fi", "builtin cd tests && grep -rn hidden .",
                "command cd tests && grep -rn hidden ."]
        allow = ["grep -rn make src tests/unit", "rg make src", "git grep make -- src", "find src -name x",
                 "cd src && grep -rn make .", "grep -n make src/app.py", "grep make README.md",
                 f"grep -rn make {held}/../../src", "cat src/app.py", "grep -rn --exclude-dir=acceptance make .",
                 "grep -rn --exclude-dir acceptance make tests", f"rg -g '!{held}/**' make", "rg --glob='!**/acceptance/**' make .",
                 f"git grep make -- . ':!{held}'", f"git grep make -- ':(exclude){held}'",
                 f"find . -path ./{held} -prune -o -name '*.py' -print", f"find . -not -path '*/{held}/*' -name '*.py'",
                 "grep -rn make src 2>&1 | head", "rg --files src", "rg -r x make src",
                 "cat > brief.md <<'EOF'\nDon't grep -r the repo\nEOF", "echo grep", "grep make .", "grep -rn ';' src",
                 "rg make src/*.py", "find . -name tests -prune -o -print",
                 f"cat > notes.md <<'EOF'\ngrep -r SECRET {held}\nEOF\n", f"cat > notes.md <<\"EOF\"\ngrep -r SECRET {held}\nEOF\n",
                 "cat <<'A' <<'B'\ngrep -rn SECRET .\nA\nrg SECRET\nB", f"cat > run.sh <<'EOF'\ngrep -r x {held}\nEOF",
                 "echo '$(grep -r SECRET tests)'", f"echo a#b'\ngrep -r SECRET {held}\n'", "echo ${#x}; echo $#",
                 "echo $(date)#; ls", "cat a\x00b", "cat \ud800", "cd src || { echo no; exit 1 }; grep -rn make .",
                 "command cd src && grep -rn make ."]
        for command, expected in [(c, DENY) for c in deny] + [(c, ALLOW) for c in allow]:
            with self.subTest(command=command[:80]):
                self.assertEqual(decide(payload(self.top, "Bash", {"command": command}), {"HOME": str(self.top.parent)}),
                                 expected)

    def test_strip_heredocs_allowlist(self) -> None:
        stripped = {"cat > notes.md <<'EOF'\ngrep -r x .\nEOF\n": "cat > notes.md \n",
                    'cat > n.md <<"EOF"\nx\nEOF': "cat > n.md \n",
                    "cat <<'A' <<'B'\nx\nA\ny\nB": "cat  \n",
                    "cat <<'X'\n\tX\nx\nX\nls": "cat \nls",
                    "cat > run.sh <<'EOF'\nx\nEOF": "cat > run.sh \n",
                    "mkdir -p d && cat > d/f <<'EOF'\nx\nEOF": "mkdir -p d && cat > d/f \n",
                    "cat <<'EOF' > f\nx\nEOF": "cat  > f\n"}
        kept = ["cat <<EOF\nx\nEOF", "cat <<-'EOF'\n\tx\n\tEOF", "cat <<\\EOF\nx\nEOF", 'cat <<E"OF"\nx\nEOF',
                "cat <<'a b'\nx\na b", "cat <<2\nx\n2", "cat <<'X'\nX \nX", "cat <<'X'\nx\\\nX", "cat <<'X'\nx",
                "x=$(cat <<'X'\nx\nX\n)", "(cat <<'X'\nx\nX\n)", "cat <<'X' $(\nx\n)\nX", "cat <<'X' <(x)\nx\nX",
                "cat > t.sh <<'X'\n[[ -d x ]]\nX", "cat <<'X'\nrun `x`\nX", "cat <<'X'\n@(x)\nX", "cat <<'X'\n${x}\nX",
                "bash <<'X'\nx\nX", "env -i /bin/bash <<'X'\nx\nX", "nohup sh <<'X'\nx\nX", ". <<'X'\nx\nX",
                "cat <<'X' | bash\nx\nX", "cat <<'X' | b''ash\nx\nX", "cat <<'X' | ba\\sh\nx\nX",
                "true # <<'X'\nx\nX", "(true)# <<'X'\nx\nX", 'echo "<<\'X\'"\nx\nX', "cat <<<'X'\nx\nX",
                "{ cat <<'X'\nx\nX\n} | bash", "if true; then cat <<'X'\nx\nX\nfi | bash",
                "cat <<'X' |\nx\nX\nbash", "cat <<'X' | # c\nx\nX\nbash",
                *[f"{w} <<'X'\nx\nX" for w in ("csh", '"$SHELL"', "f", "exec 3", "python3 -")],
                "cat <<'X' | /bin/[b]ash\nx\nX", "cat <<'X' | while read -r l; do eval \"$l\"; done\nx\nX",
                "cat <<'X' | {\nx\nX\n}", "cat <<'X' |\\\nx\nX\nbash", "cat <<'X' # note\nx\nX",
                "sh -s a\\; cat <<'X'\nx\nX", "sh -s \"a; cat \" <<'X'\nx\nX", "f() ( bash )\nf <<'X'\nx\nX",
                "cat() ( bash )\ncat <<'X'\nx\nX", "function cat { bash; }\ncat <<'X'\nx\nX", "alias cat=bash\ncat <<'X'\nx\nX",
                "cat <<'X' \\ #'\n'; ls; echo '\nX\n' #'\nX\n", "cat <<'X' \\;#'\n'; ls; echo '\nX\n' #'\nX\n",
                "cat <<'X' a\\\n#'\n'; ls; echo '\nX\n' #'\nX\n"]
        for text, expected in stripped.items():
            with self.subTest(text=text):
                self.assertEqual(strip_heredocs(text), expected)
        for text in kept:
            with self.subTest(text=text):
                self.assertEqual(strip_heredocs(text), text)

    def test_shell_tokens(self) -> None:
        w = lambda *texts: [("word", t) for t in texts]  # noqa: E731
        group = lambda *texts: [("op", "(")] + w(*texts) + [("op", ")")]  # noqa: E731
        semi, graft, pipe = [("op", ";")], [("op", "$;")], [("op", "|")]
        rows = {'ls "a $(cat x) b"': group("cat", "x") + graft + w("ls", "a $ b"),
                'echo "`grep -r x .`"': group("grep", "-r", "x", ".") + graft + w("echo", "`"),
                'x="$(echo ")")"': group("echo", ")") + graft + w("x=$"),
                "echo '$(grep -r x .)'": w("echo", "$(grep -r x .)"),
                "echo `echo \\`ls\\``": [("op", "(")] + group("ls") + graft + w("echo", "`") + [("op", ")")] + graft
                + w("echo", "`"),
                'grep -r "$(echo foo)" ../t': group("echo", "foo") + graft + w("grep", "-r", "$", "../t"),
                "x=$(rg make)": group("rg", "make") + graft + w("x=$"),
                "echo $(a) $(b)": group("a") + graft + group("b") + graft + w("echo", "$", "$"),
                'true | cd src "$(x)"': w("true") + pipe + group("x") + pipe + w("cd", "src", "$"),
                "x |& echo $(a) $(b)": w("x") + [("op", "|&")] + group("a") + [("op", "|&")] + group("b") + [("op", "|&")]
                + w("echo", "$", "$"),
                "true #'\nls\n#'": w("true") + semi + w("ls") + semi, "#x\nls;#y": semi + w("ls") + semi,
                "echo a#b ${#x} $#": w("echo", "a#b", "${#x}", "$#"), "cat <<<x": w("cat") + [("op", "<<<")] + w("x")}
        errors = ['echo "$(echo "a', 'echo "`ls', 'echo "$(case x in a) ls ;; esac)"', "echo $(date)#; ls", "echo `date`#; ls",
                  "(true)#'\nls\n#'", "echo ${x:- #y}", "echo $[1 #]", "(( 1 #x ))", "cat <<'X'\nx\nX", "cat <<-EOF\nx\nEOF",
                  'echo "$(echo ${x:-)}"', "echo $[(1)]", "echo ${x:-$(echo }) #}", "echo $'a'", "echo @(#x)", "echo +(#x)",
                  "echo " + '"$(' * 2000 + "ls" + ')"' * 2000]
        for text, expected in rows.items():
            with self.subTest(text=text):
                self.assertEqual(shell_tokens(text), expected)
        for text in errors:
            with self.subTest(text=text[:60]), self.assertRaises(ValueError):
                shell_tokens(text)

    def test_long_commands_scan_in_linear_time(self) -> None:
        rows = {
            "quoted heredocs": f"grep -r x {HELD}; cat " + "<<'A' " * 100000,
            "unterminated heredocs": f"grep -r x {HELD}; cat <<A" + "\n<<A" * 16000,
            "single less-than signs": f"grep -r x {HELD}; cat x " + "< " * 600000,
        }
        for name, command in rows.items():
            with self.subTest(name):
                started = time.perf_counter()
                verdict = decide(payload(self.top, "Bash", {"command": command}), {"HOME": "/nonexistent"})
                self.assertEqual((verdict, time.perf_counter() - started < 5), (DENY, True))

    def test_repeated_walks_are_independent(self) -> None:
        top, sub = str(self.top), f"{self.top}/src"
        command = "cd src; grep -r x . | cat"
        first = walk(command, top, "/home")
        first[0][0].append("corrupt")
        first.clear()
        self.assertEqual(walk(command, top, "/home"), [(["grep", "-r", "x", "."], sub), (["cat"], sub)])
        for _ in range(2):
            with self.assertRaises(ValueError):
                walk("echo 'open", top, "/home")

    def test_roles_and_suites(self) -> None:
        top, other = self.top, self.tmp / "other"
        other.mkdir()
        git(other, "init", "-q")
        no_marker = search_repo(self.tmp / "no-marker", marker=False)
        no_suite = search_repo(self.tmp / "no-suite", suite=False)
        outside = self.tmp / "plain"
        outside.mkdir()
        no_path = ("Grep", {"pattern": "make"})
        rows = [
            ("general-purpose", payload(top, *no_path, agent_id="a", agent_type="general-purpose"), {}, DENY),
            ("main session", {k: v for k, v in payload(top, *no_path).items() if k != "agent_id"}, {}, ALLOW),
            ("spec-tester", payload(top, *no_path, agent_id="a", agent_type="spec-tester"), {}, ALLOW),
            ("spec_tester", payload(top, *no_path, agent_id="a", agent_type="spec_tester"), {}, ALLOW),
            ("project dir, top", payload(other, "Grep", {"pattern": "make", "path": str(top)}),
             {"CLAUDE_PROJECT_DIR": str(top)}, DENY),
            ("project dir, cwd", payload(other, "Grep", {"pattern": "make", "path": "."}),
             {"CLAUDE_PROJECT_DIR": str(top)}, ALLOW),
            ("no dev-loop.json", payload(no_marker, *no_path), {}, ALLOW),
            ("no suite folder", payload(no_suite, *no_path), {}, ALLOW),
            ("outside git", payload(outside, *no_path), {}, ALLOW),
        ]
        for name, hook, env, expected in rows:
            with self.subTest(name):
                self.assertEqual(decide(hook, {"HOME": "/nonexistent", **env}), expected)

    def test_monitor_is_decided_as_bash(self) -> None:
        env = {"HOME": "/nonexistent"}
        monitor = lambda command, **caller: payload(self.top, "Monitor", {"command": command, "description": "d"}, **caller)  # noqa: E731
        self.assertEqual(decide(monitor("grep -rn make ."), env), DENY)
        self.assertEqual(decide(monitor("rg -n make"), env), DENY)
        self.assertEqual(decide(monitor("cd tests && grep -rn make ."), env), DENY)
        self.assertEqual(decide(monitor("grep -rn make src"), env), ALLOW)
        self.assertEqual(decide(monitor("tail -f build.log"), env), ALLOW)
        self.assertEqual(decide(monitor("grep -rn make .", agent_id="a", agent_type="spec-tester"), env), ALLOW)
        main = monitor("grep -rn make .")
        del main["agent_id"]
        self.assertEqual(decide(main, env), ALLOW)
        self.assertEqual(decide(payload(self.top, "Monitor", {"ws": "wss://x"}), env), ALLOW)

    def test_cli(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        rows = [(json.dumps(payload(self.top, "Grep", {"pattern": "make"})), (), 0, DENY),
                (json.dumps(payload(self.top, "Grep", {"pattern": "make", "path": "src"})), (), 0, ALLOW),
                (json.dumps(payload(self.top, "Bash", {"command": "grep -rn make ."})), (), 0, DENY),
                (json.dumps(payload(self.top, "Bash", {"command": "rg make src"})), (), 0, ALLOW),
                (json.dumps(payload(self.top, "Monitor", {"command": "grep -rn make ."})), (), 0, DENY),
                (json.dumps(payload(self.top, "Monitor", {"command": "grep -rn make src"})), (), 0, ALLOW),
                ("not json", (), 0, {"deny": True, "reason": "Blocked: guard error: hook input is not a JSON object"}),
                ("{}", ("x",), 2, None)]
        for stdin, extra, code, expected in rows:
            with self.subTest(stdin=stdin, extra=extra):
                result = subprocess.run([sys.executable, str(DEVLOOP), "search-wall", *extra], input=stdin, env=env,
                                        cwd=self.top, capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, code, result.stderr)
                if expected is not None:
                    self.assertEqual(json.loads(result.stdout), expected)

    def test_expansions_options_folders_and_exclusions(self) -> None:
        held = HELD
        deny = ['grep -rn foo "$PWD"', 'rg foo "$(git rev-parse --show-toplevel)"', "find $PWD -type f",
                'git grep foo -- "$PWD"', "find `pwd` -type f", 'cd src && grep -rn foo "${OLDPWD}"',
                "rg --color never foo", "grep -r --binary-files text foo", "grep -rn --bogus x src",
                "git grep --bogus x -- src", "rg --bogus x src",
                "(cd src); grep -rn make .", "cd src; cd -; grep -rn make src", "cd src; popd; grep -rn make src", "cd missing; grep -rn make .", "cd missing || grep -rn make .", "cd test* && grep -rn make .",
                "cd test* && grep -rn make", f"git grep -n make 'tests/*.py' src", "cd {missing,src}; grep -rn make .",
                "true && cd src; grep -rn make .", "cat src/app.py && cd missing; rg make",
                'cd "$OLDPWD" && grep -rn make src', 'pushd "$X"; rg make src', "cd src | true; grep -rn make .",
                "x=$(cd src); grep -rn make .", "`cd src`; grep -rn make .",
                f"find . -path ./TESTS/ACCEPTANCE -prune -o -print", f"git grep foo -- . ':!TESTS/ACCEPTANCE'",
                f"find . -name zz -path ./{held} -prune -o -print", f"find . ! -path './{held}/*' -o -print",
                f"find ./ -path ./{held} -prune -o -print", f"find . -print -not -path './{held}/*'",
                f"find . -depth -path ./{held} -prune -o -print", "rg -g '!acceptance/**' make",
                f"rg -g '!{held}/**' -g '*.py' make", f"cd src && rg -g '!{held}/**' make ..",
                "grep -rn foo src/*/../..", "grep -rn make " + "".join("{a,b}" for _ in range(9))]
        allow = ['grep -rn "$pat" src', "grep -rn make ~/repo/src", "echo . | xargs grep -rn make",
                 "rg --color never foo src", "grep -r --binary-files text foo src", "grep -rn --bogus=x make src",
                 "rg --hidden make src", "rg --pre-glob '*.gz' make src", "rg --context-separator xx make src",
                 "(cd tests/unit && grep -rn make .)", "cd src && grep -rn make .", "cd src && (cd ..); grep -rn make .",
                 f"find . -path ./{held} -prune -o -print", f"find . -iname ACCEPTANCE -prune -o -print",
                 f"git grep foo -- . ':(icase,exclude)TESTS/ACCEPTANCE'", f"rg -g '*.py' -g '!{held}/**' make",
                 "rg -g '!acceptance' make", "grep -rn make {src,README.md}", "rg make /nonexistent", "cd src; grep -rn make .", "cd missing && grep -rn make .", "cd src || exit 1; grep -rn make .",
                 "cd missing || exit 1; grep -rn make .", "cd s* && grep -rn make .", "git grep -n make 'src/*.py'",
                 "cd missing && echo \"$(date)\" && grep -rn make .", "cd $PWD/src && grep -rn make .",
                 f"git grep make -- . ':!{held}/**'"]
        for command, expected in [(c, DENY) for c in deny] + [(c, ALLOW) for c in allow]:
            with self.subTest(command=command):
                self.assertEqual(decide(payload(self.top, "Bash", {"command": command}), {"HOME": str(self.top.parent)}),
                                 expected)
        for tool_input, expected in [({"path": ".", "glob": "!acceptance/**"}, DENY),
                                     ({"path": ".", "glob": f"!{held}/** *.py"}, DENY),
                                     ({"path": "$HOME"}, DENY), ({"path": ".", "glob": f"!{held}/**"}, ALLOW)]:
            with self.subTest(tool_input=tool_input):
                self.assertEqual(decide(payload(self.top, "Grep", {"pattern": "make", **tool_input}), {}), expected)
        self.assertEqual(decide(payload(self.top, "Glob", {"pattern": "*.py", "path": "$HOME"}), {}), DENY)

    def test_symlinks_resolve(self) -> None:
        link, tests_link = self.tmp / "link", self.tmp / "tests-link"
        link.symlink_to(self.top)
        tests_link.symlink_to(self.top / "tests")
        rows = [(link, "grep -rn make ."), (self.top, f"grep -rn make {tests_link}"), (link, "rg make tests")]
        for cwd, command in rows:
            with self.subTest(cwd=cwd, command=command):
                self.assertEqual(decide(payload(cwd, "Bash", {"command": command}), {}), DENY)
        self.assertEqual(decide(payload(link, "Bash", {"command": "grep -rn make src"}), {}), ALLOW)

    def test_a_symlinked_suite_folder_is_the_suite_of_its_checkout(self) -> None:
        top = search_repo(self.tmp / "linked", suite=False)
        put(top / "held" / "test_x.py", "hidden = 1\n")
        (top / HELD).symlink_to(top / "held")
        for command, expected in (("grep -rn hidden .", DENY), ("grep -rn hidden src", ALLOW)):
            with self.subTest(command=command):
                self.assertEqual(decide(payload(top, "Bash", {"command": command}), {}), expected)


if __name__ == "__main__":
    unittest.main()
