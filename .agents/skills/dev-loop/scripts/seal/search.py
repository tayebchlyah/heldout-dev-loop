"""The search rule of `devloop.py search-wall`: deny a search whose root reaches the held-out suite without excluding it (#91)."""

from __future__ import annotations

import os
import posixpath
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from functools import lru_cache

from seal import ACCEPTANCE_DIR, SEARCH_WORD
from seal.folders import UNKNOWN_DIR, WILD, absolute, ancestor, braces, expand, holds_nested, inside, moved, norm

SEARCH_BLOCK_MESSAGE = (f"Blocked: this search reaches the held-out suite {ACCEPTANCE_DIR}. Search the source folders by name "
             f"(grep -rn <name> src lib, Grep path src), or exclude the suite (grep --exclude-dir=acceptance, "
             f"rg -g '!{ACCEPTANCE_DIR}/**', git grep <name> -- . ':!{ACCEPTANCE_DIR}', "
             f"find . -path ./{ACCEPTANCE_DIR} -prune -o ..., Grep glob !{ACCEPTANCE_DIR}/**).")
SUITE_NAMES = ("acceptance", "tests", ACCEPTANCE_DIR)
OPS = ";&|()<>"
SEPARATORS = frozenset("();|")
BREAKS =frozenset(" \t\n" + OPS)
GRAFT = "$;"
FOLDER_CAP = 32
CLOSERS = {"}": ("{", "function"), "fi": ("if",), "done": ("while", "until", "for", "select"), "esac": ("case",)}
PAREN_STEP ={"(": 1, ")": -1}
KEEP_ALL = re.compile(r"<\(|>\(|\[\[|\(\(|[@*+?!]\(|`|\$'|\$\{|\$\[|\bcase\b")
WORD_START = " \t\n;&|("
COMPOUND = re.compile(r"(?:\{|if|while|until|for|select|function|alias)(?=[\s;&|()]|$)")
EMPTY_PARENS = re.compile(r"\([ \t]*\)")
QUOTED_NAME = re.compile(r"(['\"])([A-Za-z_]\w*)\1(?=[\s;&|()<>]|$)")
HEREDOC_REDIRECT = re.compile(r"<<[ \t]*(['\"])[A-Za-z_]\w*\1")
HEREDOC_OP = re.compile(r"(?<!<)<<(?!<)")
WRITE_HEAD = re.compile(r"\s*(?:cat|tee)(?:\s[\w\s./>@%+,:=~-]*)?")
WRITE_TAIL = re.compile(r"[\w\s./>@%+,:=~-]*")
KEYWORDS = ("!", "{", "}", "if", "then", "else", "elif", "do", "while", "until", "time")
ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
GREP_LONG = ("--regexp", "--file", "--max-count", "--after-context", "--before-context", "--context", "--directories",
             "--devices", "--include", "--exclude", "--exclude-dir", "--label", "--binary-files", "--group-separator",
             "--exclude-from", "--include-dir", "--include-from", "--include-fs", "--exclude-fs", "--encoding", "--filter",
             "--format", "--from", "--max-files", "--max-size", "--min-size", "--delay", "--replace", "--colors",
             "--colours", "--context-separator", "--file-type", "--file-extension", "--file-magic", "--jobs")
GREP_FLAGS = frozenset("""--recursive --dereference-recursive --extended-regexp --fixed-strings --basic-regexp --perl-regexp
    --ignore-case --no-ignore-case --word-regexp --line-regexp --invert-match --count --files-with-matches
    --files-without-match --only-matching --quiet --silent --byte-offset --with-filename --initial-tab --null
    --null-data --text --binary --unix-byte-offsets --version --help --color --colour --line-buffered --smart-case
    --column-number --hex --with-hex --ignore-binary --decompress --dereference-files --any-line --ascii --empty
    --files --fuzzy --passthru --split --tree --hidden --ignore-files --ungroup --mmap --pretty --tabs --width
    --sort --tag --hexdump --hyperlink --pager --line-number""".split())
RG_LONG = ("--regexp", "--file", "--glob", "--iglob", "--type", "--type-not", "--max-count", "--after-context",
           "--before-context", "--context", "--threads", "--max-columns", "--replace", "--max-depth", "--encoding", "--sort",
           "--sortr", "--type-add", "--type-clear", "--ignore-file", "--max-filesize", "--pre", "--color", "--colors",
           "--engine", "--context-separator", "--path-separator", "--pre-glob", "--dfa-size-limit", "--regex-size-limit",
           "--field-context-separator", "--field-match-separator", "--hostname-bin", "--hyperlink-format", "--generate")
RG_FLAGS = frozenset("""--auto-hybrid-regex --binary --block-buffered --byte-offset --case-sensitive --column --count
    --count-matches --crlf --debug --files --files-with-matches --files-without-match --fixed-strings --follow
    --glob-case-insensitive --heading --help --hidden --ignore --ignore-case --ignore-dot --ignore-exclude
    --ignore-file-case-insensitive --ignore-files --ignore-global --ignore-messages --ignore-parent --ignore-vcs
    --include-zero --invert-match --json --line-buffered --line-number --line-regexp --max-columns-preview --messages
    --mmap --multiline --multiline-dotall --null --null-data --one-file-system --only-matching --passthru --pcre2
    --pcre2-unicode --pcre2-version --pretty --quiet --require-git --search-zip --smart-case --sort-files --stats
    --stop-on-nonmatch --text --trace --trim --type-list --unicode --unrestricted --version --vimgrep
    --with-filename --word-regexp""".split())
GIT_GREP_LONG = ("--max-depth", "--threads", "--max-count", "--context", "--after-context", "--before-context")
GIT_GREP_FLAGS = frozenset("""--all-match --basic-regexp --break --cached --color --column --count --exclude-standard
    --ext-grep --extended-regexp --files-with-matches --files-without-match --fixed-strings --full-name
    --function-context --heading --ignore-case --invert-match --line-number --name-only --null --only-matching
    --open-files-in-pager --perl-regexp --quiet --recurse-submodules --recursive --show-function --text --textconv
    --untracked --word-regexp --index --and --or --not""".split())
FIND_ACTIONS = {"-print", "-print0", "-ls", "-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0",
                "-fls", "-printf"}
GIT_VALUE_OPTIONS = ("-c", "--git-dir", "--work-tree", "--namespace", "--config-env")
PATTERN_GIVEN = {"-e", "-f", "--regexp", "--file"}


def seg_match(rest: list[str], segs: list[str], tail: str) -> bool:
    if not segs:
        return {"any": True, "some": bool(rest), "none": all(part == "**" for part in rest)}[tail]
    if not rest:
        return False
    if rest[0] == "**":
        return seg_match(rest[1:], segs, tail) or seg_match(rest, segs[1:], tail)
    return fnmatchcase(segs[0], rest[0]) and seg_match(rest[1:], segs[1:], tail)


def reach(text: str, folder: str, home: str, suite: str, tail: str = "any") -> str:
    full = absolute(text, folder, home)
    if re.search(r"[$`]", full):
        return "inside"
    parts = full.split("/")
    cut = next((i for i, part in enumerate(parts) if WILD.search(part)), len(parts))
    base, rest = norm("/".join(parts[:cut]) or "/"), [part.lower() for part in parts[cut:] if part not in ("", ".")]
    if ".." in rest:
        return "inside"
    if inside(base, suite):
        return "inside"
    if not ancestor(base, suite):
        return "none"
    segs = suite[len(base.rstrip("/")) + 1:].split("/")
    if not rest:
        return "none" if holds_nested("/".join(parts[:cut]) or "/", suite) else "ancestor"
    if seg_match(rest, segs, tail):
        return "inside"
    return "ancestor" if any(seg_match(rest, segs[:k], "none") for k in range(1, len(segs))) else "none"


def worst(texts: list[str], folder: str, home: str, suite: str, tail: str = "any") -> str:
    alts = [braces(text) for text in texts]
    if None in alts:
        return "inside"
    kinds = {reach(alt, folder, home, suite, tail) for group in alts for alt in group}
    return next((kind for kind in ("inside", "ancestor") if kind in kinds), "none")


def glob_excludes(value: str, root: str, folder: str, home: str, suite: str, fold: bool) -> bool:
    value = value.lower() if fold else value
    if "/" not in value.rstrip("/"):
        return value.rstrip("/") in ("acceptance", "tests")
    value = re.sub(r"(/\*\*/\*|/\*\*|/)$", "", value, count=1)
    if value.startswith("**/"):
        return value[3:] in ("acceptance", "tests", ACCEPTANCE_DIR)
    base = norm(folder)
    if ".." in root.split("/") or not inside(norm(absolute(root, folder, home)), base):
        return False
    if not suite.startswith(base.rstrip("/") + "/"):
        return False
    segs = suite[len(base.rstrip("/")) + 1:].split("/")
    return value.removeprefix("/") in ["/".join(segs[:k]) for k in range(1, len(segs) + 1)]


def globs_exclude(globs: list[tuple[str, bool]], root: str, folder: str, home: str, suite: str) -> bool:
    last = max((k for k, (value, fold) in enumerate(globs)
                if value.startswith("!") and glob_excludes(value[1:], root, folder, home, suite, fold)), default=-1)
    return last >= 0 and all(value.startswith("!") for value, _ in globs[last + 1:])


def grep_tool(tool_input: dict, folder: str, home: str, suite: str) -> bool:
    path = tool_input.get("path")
    root = path if isinstance(path, str) and path else "."
    glob = tool_input.get("glob")
    globs = [(part, False) for part in re.split(r"[\s,]+", glob) if part] if isinstance(glob, str) else []
    kind = reach(root, folder, home, suite)
    return kind == "inside" or (kind == "ancestor" and not globs_exclude(globs, root, folder, home, suite))


def glob_tool(tool_input: dict, folder: str, home: str, suite: str) -> bool:
    path, pattern = tool_input.get("path"), tool_input.get("pattern")
    if not isinstance(pattern, str):
        return False
    root = absolute(path if isinstance(path, str) and path else ".", folder, home)
    full = pattern if pattern.startswith("/") else f"{root}/{pattern}"
    return worst([full], folder, home, suite, "some") == "inside"


def _body_end(text: str, start: int, pending: list[str]) -> int | None:
    for delimiter in pending:
        while True:
            if start >= len(text):
                return None
            end = text.find("\n", start)
            end = len(text) if end < 0 else end
            line = text[start:end]
            start = end + 1
            if line == delimiter:
                break
            if line.startswith(delimiter) or line.endswith("\\"):
                return None
    return min(start, len(text))


def _writer(line: str) -> bool:
    head, op, tail = line.partition("<<")
    return (bool(op) and "\\" not in line and WRITE_HEAD.fullmatch(re.split(r"[;&|]", head)[-1]) is not None
            and WRITE_TAIL.fullmatch(HEREDOC_REDIRECT.sub("", op + tail)) is not None)


def strip_heredocs(text: str) -> str:
    """Drop each heredoc redirect and body only for a top-level quoted plain-name delimiter on a plain `cat` or `tee` write line; else keep all text."""
    if KEEP_ALL.search(text):
        return text
    out: list[str] = []
    stack: list[str] = []
    pending: list[str] = []
    i = line_start = 0
    compound = False
    prev = "\n"
    size = len(text)
    while i < size:
        c, step, drop = text[i], 1, False
        before = prev
        if c == "\\":
            step = 2
        elif stack and stack[-1] == '"':
            if c == '"':
                stack.pop()
            elif text.startswith("$(", i):
                stack.append(")")
                step = 2
            elif c == "\n" and pending:
                return text
        elif c == "'":
            end = text.find("'", i + 1)
            if end < 0 or pending and "\n" in text[i:end]:
                return text
            step = end + 1 - i
        elif c == "#" and before in WORD_START:
            end = text.find("\n", i)
            end = len(text) if end < 0 else end
            out.append(text[i:end])
            i, prev = end, "x"
            continue
        elif c == "#" and before == ")":
            return text
        elif c == '"' or c == "(" or text.startswith("$(", i):
            compound = compound or (c == "(" and EMPTY_PARENS.match(text, i) is not None)
            stack.append('"' if c == '"' else ")")
            step = 2 if c == "$" else 1
        elif c == ")":
            if stack:
                stack.pop()
        elif c == "<":
            run = i
            while run < size and text[run] == "<":
                run += 1
            step = run - i
            if step == 2:
                start = run
                while start < size and text[start] in " \t":
                    start += 1
                name = QUOTED_NAME.match(text, start)
                if stack or compound or not name:
                    return text
                pending.append(name.group(2))
                step, drop = name.end() - i, True
        elif c == "\n" and pending:
            end = None if stack or not _writer(text[line_start:i]) else _body_end(text, i + 1, pending)
            if end is None:
                return text
            out.append(c)
            pending = []
            i = line_start = end
            prev = "\n"
            continue
        elif c == "\n" and not stack:
            line_start = i + 1
        elif before in WORD_START and COMPOUND.match(text, i):
            compound = True
        if not drop:
            out.append(text[i:i + step])
        prev = (prev if text[i + 1:i + 2] == "\n" else "x") if c == "\\" else text[i + step - 1]
        i += step
    return text if pending else "".join(out)


def _ticked(text: str, i: int, quoted: bool) -> tuple[list[tuple[str, str]], int]:
    end = i + 1
    while end < len(text) and text[end] != "`":
        end += 2 if text[end] == "\\" else 1
    if end >= len(text) and quoted:
        raise ValueError("unclosed quote")
    inner = re.sub(r'\\([$`\\"])' if quoted else r"\\([$`\\])", r"\1", text[i + 1:end])
    return shell_tokens(inner), min(end, len(text)) + 1


def _separator(op: str) -> bool:
    return not SEPARATORS.isdisjoint(op) or op in ("&", "&&")


def _graft(out: list[tuple[str, str]], start: int, held: list[list[tuple[str, str]]]) -> None:
    at = next((k for k in range(start, len(out)) if out[k][0] != "word" or out[k][1] not in KEYWORDS), len(out))
    while at > start and out[at - 1][1] in ("!", "time"):
        at -= 1
    pipe = out[at - 1] if at and out[at - 1] in (("op", "|"), ("op", "|&")) else ("op", GRAFT)
    out[at:at] = [token for group in held for token in (("op", "("), *group, ("op", ")"), pipe)]


def _substitute(text: str, i: int, quoted: bool) -> tuple[list[tuple[str, str]], int, str]:
    if text[i] == "`":
        return (*_ticked(text, i, quoted), "`")
    tokens, end = _scan(text, i + 2, True)
    if quoted and ("word", "case") in tokens:
        raise ValueError("case in a quoted substitution")
    return tokens, end, "$"


def _scan(text: str, i: int, inner: bool) -> tuple[list[tuple[str, str]], int]:
    out: list[tuple[str, str]] = []
    held: list[list[tuple[str, str]]] = []
    word: str | None = None
    quote, depth, start, closed = "", 0, 0, -1
    levels = {"{": 0, "[": 0, "(": 0}
    size = len(text)
    while i < size:
        c = text[i]
        before = text[i - 1] if i else "\n"
        if quote == "'":
            if c == quote:
                quote = ""
            else:
                word = (word or "") + c
        elif quote:
            if c == quote:
                quote = ""
            elif c == "\\" and text[i + 1:i + 2] in ('"', "\\", "$", "`"):
                i += 1
                word = (word or "") + text[i]
            elif c == "`" or text.startswith("$(", i):
                tokens, i, mark = _substitute(text, i, True)
                held.append(tokens)
                word, closed = (word or "") + mark, i
                continue
            else:
                word = (word or "") + c
        elif c in BREAKS:
            if c in "()" and (levels["{"] or levels["["]):
                raise ValueError("parenthesis in an open expansion")
            if c == "(" and (levels["("] or text.startswith("((", i) and (word is None or word.endswith("$"))):
                levels["("] += 1
            elif c == ")" and levels["("]:
                levels["("] -= 1
            if word is not None:
                out.append(("word", word))
                word = None
            if c == ")" and inner and depth == 0:
                _graft(out, start, held)
                return out, i + 1
            depth += PAREN_STEP.get(c, 0)
            end = i + 1
            while c in OPS and c not in "()" and end < size and text[end] in OPS and text[end] not in "()":
                end += 1
            if c == "\n" or c in OPS:
                op = ";" if c == "\n" else text[i:end]
                if "<<" in op and HEREDOC_OP.search(op):
                    raise ValueError("heredoc")
                if _separator(op):
                    _graft(out, start, held)
                    held = []
                    out.append(("op", op))
                    start = len(out)
                else:
                    out.append(("op", op))
            i = end
            continue
        elif c == "\\":
            if text[i + 1:i + 2] != "\n":
                word = (word or "") + text[i + 1:i + 2]
            i += 1
        elif c == "`" or text.startswith("$(", i) and not text.startswith("$((", i):
            tokens, i, mark = _substitute(text, i, False)
            held.append(tokens)
            word, closed = (word or "") + mark, i
            continue
        elif c == "'" and before == "$":
            raise ValueError("ANSI-C quote")
        elif c in "'\"":
            quote, word = c, word or ""
        elif c == "#" and (i == closed or word is None and (before in WORD_START or before == ")")):
            if (i == closed or before == ")" or any(levels.values()) and before != "("
                    or before == "(" and i > 1 and text[i - 2] in "@*+?!"):
                raise ValueError("unreadable #")
            if any(levels.values()):
                word = c
            else:
                end = text.find("\n", i)
                i = len(text) if end < 0 else end
                continue
        else:
            if c in "{[" and before == "$":
                levels[c] += 1
            elif c in "}]" and levels["{["["}]".index(c)]]:
                levels["{["["}]".index(c)]] -= 1
            word = (word or "") + c
        i += 1
    if quote or inner:
        raise ValueError("unclosed quote")
    if word is not None:
        out.append(("word", word))
    _graft(out, start, held)
    return out, i


def shell_tokens(text: str) -> list[tuple[str, str]]:
    try:
        return _scan(text, 0, False)[0]
    except RecursionError as error:
        raise ValueError("nesting too deep") from error


@lru_cache(maxsize=2)
def _parsed(command: str) -> tuple[tuple[str, str], ...]:
    return tuple(shell_tokens(strip_heredocs(command)))


def simple_commands(tokens: Iterable[tuple[str, str]]) -> list:
    items: list = []
    words: list[str] = []
    piped = skip = False

    def flush(op: str) -> None:
        nonlocal words, piped
        if words:
            items.append((words, piped or op in ("|", "|&", "&")))
        words, piped = [], op in ("|", "|&")

    for kind, text in tokens:
        if kind == "op" and _separator(text):
            flush(text)
            items.append(text)
            skip = False
        elif kind == "op":
            if words and words[-1].isdigit():
                words.pop()
            skip = True
        elif skip:
            skip = False
        else:
            words.append(text)
    flush(";")
    return items


def parse_options(args: list[str], short: str, long: tuple[str, ...], flags: frozenset[str]) -> tuple[list[tuple[str, str | None]], list[str], int | None]:
    options: list[tuple[str, str | None]] = []
    operands: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if arg == "--":
            return options, operands + args[i:], len(operands)
        if arg.startswith("--"):
            name, eq, value = arg.partition("=")
            if not eq and name in long and i < len(args):
                value, i = args[i], i + 1
            options.append((name, value if eq or name in long else None))
            if not (eq or name in long or name in flags or name.startswith("--no-")) and i < len(args) and not args[i].startswith("-"):
                options.append(("?", name))
        elif arg.startswith("-") and len(arg) > 1:
            for k, letter in enumerate(arg[1:], 2):
                if letter in short:
                    value = arg[k:]
                    if not value and i < len(args):
                        value, i = args[i], i + 1
                    options.append(("-" + letter, value))
                    break
                options.append(("-" + letter, None))
        else:
            operands.append(arg)
    return options, operands, None


def roots_denied(roots: list[str], folder: str, home: str, tops: list[tuple[str, str]], excluded) -> bool:
    for _, suite in tops:
        for root in roots:
            kind = worst([expand(root, folder, home)], folder, home, suite)
            if kind == "inside" or (kind == "ancestor" and not excluded(root, suite)):
                return True
    return False


def grep_denied(name: str, args: list[str], folder: str, home: str, tops: list[tuple[str, str]]) -> bool:
    options, operands, _ = parse_options(args, "efmABCdD", GREP_LONG, GREP_FLAGS)
    names = {option for option, _ in options}
    recursive = (name == "rgrep" or bool(names & {"-r", "-R", "--recursive", "--dereference-recursive"})
                 or ("-d", "recurse") in options or ("--directories", "recurse") in options)
    if not recursive:
        return False
    if "?" in names:
        return True
    roots = operands if names & PATTERN_GIVEN else operands[1:]
    skipped = any(option == "--exclude-dir" and value is not None
                  and (fnmatchcase("acceptance", value) or fnmatchcase("tests", value)) for option, value in options)
    return roots_denied(roots or ["."], folder, home, tops, lambda root, suite: skipped)


def rg_denied(args: list[str], folder: str, home: str, tops: list[tuple[str, str]]) -> bool:
    options, operands, _ = parse_options(args, "efgtTmABCjMrdE", RG_LONG, RG_FLAGS)
    names = {option for option, _ in options}
    if "?" in names:
        return True
    roots = operands if names & PATTERN_GIVEN or "--files" in names else operands[1:]
    globs = [(value or "", option == "--iglob") for option, value in options if option in ("-g", "--glob", "--iglob")]
    return roots_denied(roots or ["."], folder, home, tops,
                        lambda root, suite: globs_exclude(globs, root, folder, home, suite))


def pathspec(spec: str) -> tuple[set[str], str]:
    if spec.startswith(":("):
        magic, _, path = spec[2:].partition(")")
        return set(magic.split(",")), path
    found = re.match(r":([/!^]*):?(.*)", spec, re.S)
    if not found:
        return set(), spec
    flags = set(found.group(1))
    return ({"top"} if "/" in flags else set()) | ({"exclude"} if flags & {"!", "^"} else set()), found.group(2)


def git_call(args: list[str], folder: str, home: str) -> tuple[str, list[str]]:
    """The folder a `git` call runs in (`-C`, then `--work-tree`, else the folder of `--git-dir <folder>/.git`) and its words from the subcommand on."""
    i = 0
    targets: list[str] = []
    given: dict[str, str] = {}
    while i < len(args) and args[i].startswith("-"):
        option, eq, value = args[i].partition("=")
        if not eq and option in ("-C", *GIT_VALUE_OPTIONS):
            i += 1
            value = args[i] if i < len(args) else ""
        if option == "-C":
            targets.append(value)
        given[option] = value
        i += 1
    git_dir = given.get("--git-dir", "").rstrip("/")
    if given.get("--work-tree"):
        targets.append(given["--work-tree"])
    elif posixpath.basename(git_dir) == ".git":
        targets.append(posixpath.dirname(git_dir))
    for target in targets:
        reached, _ = moved(folder, target, home)
        folder = reached[0] if len(reached) == 1 else UNKNOWN_DIR
    return folder, args[i:]


def is_pathspec(operand: str, folder: str, home: str) -> bool:
    """True for a git operand before `--` that git takes for a path: magic, a wildcard, or a path that exists; no revision form (`^{`, `@{`, `:/`)."""
    if operand.startswith(":/") or "^{" in operand or "@{" in operand:
        return False
    return (re.match(r":[!^(]", operand) is not None or re.search(r"[*?\[]", operand) is not None
            or os.path.lexists(absolute(operand, folder, home)))


def pathspec_scope(specs: list[str], folder: str, home: str,
                   tops: list[tuple[str, str]]) -> tuple[list[str], Callable[[str, str], bool]]:
    """The roots of the positive pathspecs, and the test `(root, suite)` that an exclusion leaves the suite out."""
    top = max((top for top, _ in tops if inside(norm(folder), top)), key=len, default=folder)
    top_of = {suite: found for found, suite in tops}
    positive, exclude = [], []
    for spec in specs:
        magic, path = pathspec(spec)
        path = absolute(expand(path, folder, home), top if "top" in magic else folder, home)
        if "exclude" in magic:
            path = re.sub(r"/\*\*(/\*)?$" if "glob" in magic else r"(/\*+)+$", "", path)
            exclude.append((norm(path), norm(path, fold=False), "icase" in magic))
        else:
            literal = re.split(r"[*?\[]", path, maxsplit=1)
            positive.append(literal[0] if len(literal) == 1 else posixpath.dirname(literal[0]) or "/")

    def excluded(root: str, suite: str) -> bool:
        for folded, exact, icase in exclude:
            tail = exact[len(top_of[suite]):] if folded.startswith(top_of[suite]) else ""
            if (folded == suite or ancestor(folded, suite)) and (icase or tail == tail.lower()):
                return True
        return False

    return positive, excluded


def git_grep_denied(args: list[str], folder: str, home: str, tops: list[tuple[str, str]]) -> bool:
    folder, args = git_call(args, folder, home)
    if args[:1] != ["grep"]:
        return False
    options, operands, split = parse_options(args[1:], "efmABC", GIT_GREP_LONG, GIT_GREP_FLAGS)
    if "?" in {option for option, _ in options}:
        return True
    if not {option for option, _ in options} & {"-e", "-f"}:
        operands, split = operands[1:], None if split is None else max(split - 1, 0)
    specs = operands[split:] if split is not None else [
        operand for operand in operands if operand.startswith(":") or is_pathspec(operand, folder, home)]
    positive, excluded = pathspec_scope(specs, folder, home, tops)
    return roots_denied(positive or [folder], folder, home, tops, excluded)


def find_excluded(printed: str, expr: list[str]) -> bool:
    if (len(expr) >= 4 and expr[0] in ("-path", "-ipath", "-wholename", "-name", "-iname")
            and expr[2] == "-prune" and expr[3] in ("-o", "-or")):
        fold = expr[0] in ("-ipath", "-iname")
        value = expr[1].lower() if fold else expr[1]
        if expr[0] in ("-name", "-iname"):
            return any(fnmatchcase(name, value) for name in ("acceptance", "tests"))
        return fnmatchcase(printed.lower() if fold else printed, value)
    if {"-o", "-or", ","} & set(expr):
        return False
    for k, word in enumerate(expr[:-2]):
        if (word in ("-not", "!") and expr[k + 1] == "-path" and not FIND_ACTIONS & set(expr[:k])
                and all(fnmatchcase(printed + tail, expr[k + 2]) for tail in ("/\x01", "/\x01/\x01"))):
            return True
    return False


def find_denied(args: list[str], folder: str, home: str, tops: list[tuple[str, str]]) -> bool:
    i = 0
    while i < len(args) and (args[i] in ("-H", "-L", "-P", "-D") or args[i].startswith("-O")):
        i += 2 if args[i] == "-D" else 1
    roots = []
    while i < len(args) and not args[i].startswith(("-", "!", "(")):
        roots.append(args[i])
        i += 1
    for _, suite in tops:
        for root in roots or ["."]:
            alts = braces(expand(root, folder, home))
            if alts is None:
                return True
            for alt in alts:
                kind = reach(alt, folder, home, suite)
                base = norm(absolute(alt, folder, home))
                printed = f"{alt.rstrip('/')}/{suite[len(base.rstrip('/')) + 1:]}"
                slashed = alt.endswith("/") and alt != "/"
                if kind == "inside" or (kind == "ancestor" and (WILD.search(alt) or slashed or not find_excluded(printed, args[i:]))):
                    return True
    return False


def union(*groups: list[str]) -> list[str]:
    found = list(dict.fromkeys(folder for group in groups for folder in group))
    return found if len(found) <= FOLDER_CAP else [UNKNOWN_DIR]


@dataclass
class Frame:
    kind: str
    before: tuple[list[str], list[str], str]
    start: list[str]
    entry: list[str]
    detached: bool
    extra: list[str] = field(default_factory=list)
    rest: list[str] = field(default_factory=list)


class Folders:
    def __init__(self, folder: str) -> None:
        self.ok = self.bad = self.start = [folder]
        self.join = ";"
        self.before = (self.ok, self.bad, self.join)
        self.frames: list[Frame] = []
        self.waiting = self.defines = False
        self.last = ""

    def enter(self) -> list[str]:
        return self.ok if self.join == "&&" else self.bad if self.join == "||" else union(self.ok, self.bad) or self.start

    def leave(self, ok: list[str], bad: list[str]) -> None:
        self.before = (self.ok, self.bad, self.join)
        self.ok, self.bad = (union(self.ok, ok) if self.join == "||" else ok,
                             union(self.bad, bad) if self.join == "&&" else bad)
        self.waiting = False

    def begin(self, folders: list[str]) -> None:
        self.ok = self.bad = self.start = folders
        self.join, self.waiting = ";", False

    def push(self, kind: str, detached: bool = False) -> None:
        entry = self.enter()
        self.frames.append(Frame(kind, (self.ok, self.bad, self.join), self.start, entry, detached))
        self.begin(entry)
        self.defines = False

    def pop(self, ok: list[str], bad: list[str]) -> None:
        frame = self.frames.pop()
        self.start = frame.start
        self.ok, self.bad, self.join = frame.before
        self.leave(ok, bad)

    def operator(self, op: str) -> None:
        kinds = [frame.kind for frame in self.frames]
        if op == "(":
            self.push("(")
        elif op == ")":
            if "(" in kinds and kinds[-1] != "case":
                del self.frames[len(kinds) - kinds[::-1].index("("):]
                self.pop(self.frames[-1].entry, self.frames[-1].entry)
                self.defines = self.last == "("
        elif op in ("&&", "||"):
            self.join, self.waiting = op, True
        elif op in ("|", "|&", GRAFT):
            self.ok, self.bad, self.join = self.before
            self.waiting = True
        elif op.startswith(";;") or op == ";&":
            if kinds[-1:] == ["case"]:
                self.frames[-1].extra = union(self.frames[-1].extra, self.ok, self.bad)
                self.begin(self.frames[-1].entry)
        elif op == "&":
            self.begin(union(self.ok, self.bad, self.start))
        elif not self.waiting:
            self.join, self.start = ";", union(self.ok, self.bad) or self.start

    def branch(self, word: str) -> None:
        if not self.frames:
            return
        frame = self.frames[-1]
        if word == "then":
            frame.rest = self.bad
            self.begin(self.ok)
        elif word in ("elif", "else"):
            frame.extra = union(frame.extra, self.ok, self.bad)
            self.begin(frame.rest)
            frame.rest = []
        else:
            body, left = (self.bad, self.ok) if frame.kind == "until" else (self.ok, self.bad)
            frame.extra = union(frame.extra, left)
            self.begin(body)

    def close(self, word: str, detached: bool) -> None:
        if not self.frames or self.frames[-1].kind not in CLOSERS[word]:
            return
        frame = self.frames[-1]
        ok, bad = self.ok, self.bad
        if frame.kind != "{":
            ok = bad = union(frame.extra, frame.rest, ok, bad, frame.entry if frame.kind in ("case", "function") else [])
        if detached or frame.detached:
            ok = bad = union(ok, bad, frame.entry)
        self.pop(ok, bad)


def walk(command: str, folder: str, home: str, assigned: list[tuple[str, str]] | None = None) -> list[tuple[list[str], str]]:
    """Each simple command with a folder it can run in: one entry per folder, two after a `cd` that can fail or be skipped."""
    shell = Folders(folder)
    found: list[tuple[list[str], str]] = []
    made: set[str] = set()
    for item in simple_commands(_parsed(command)):
        if isinstance(item, str):
            shell.operator(item)
            shell.last = item
            continue
        shell.last = ""
        words, detached = item
        negated = assigns = False
        while words:
            word = words[0]
            if word == "function" and len(words) > 1:
                shell.defines, words = True, words[1:]
            elif word in ("{", "if", "while", "until"):
                shell.push("function" if word == "{" and shell.defines else word, detached)
            elif word in ("then", "elif", "else", "do"):
                shell.branch(word)
            elif word in CLOSERS:
                shell.close(word, detached)
            elif ASSIGNMENT.match(word):
                assigns = True
                if assigned is not None:
                    assigned += [(word.split("=", 1)[1], where) for where in shell.enter()]
            elif word == "!":
                negated = not negated
            elif word != "time":
                break
            words = words[1:]
        if not words:
            if assigns:
                shell.leave(shell.enter(), shell.enter())
            continue
        closing = 0
        while (len(words) > 1 and words[-1] == "}" and len(shell.frames) > closing
               and shell.frames[-1 - closing].kind in CLOSERS["}"]):
            words, closing = words[:-1], closing + 1
        bare = next((k for k, word in enumerate(words) if word not in ("builtin", "command", "-p", "--")), 0)
        if words[bare] in ("cd", "pushd", "popd"):
            words = words[bare:]
        name, args = posixpath.basename(words[0]), words[1:]
        if name in ("for", "select", "case"):
            shell.push(name, detached)
        shell.defines = False
        entry = shell.enter()
        ok, bad = entry, entry
        if name not in ("cd", "pushd", "popd"):
            found += [(words, where) for where in entry]
            if name == "mkdir":
                made |= {norm(path) for arg in args if not arg.startswith("-") for where in entry for path in moved(where, arg, home)[0]}
            if name == "exit" and not detached and shell.join in ("&&", "||") and all(frame.kind == "(" for frame in shell.frames):
                ok, bad = [], []
        elif not detached:
            targets = [arg for arg in args if not arg.startswith("-")] or (["~"] if name == "cd" else [])
            if name == "popd" or "-" in args or not targets or re.match(r"\+\d", targets[0]):
                ok = [UNKNOWN_DIR]
            else:
                moves = [(where, *moved(where, targets[0], home)) for where in entry]
                ok = union(*[reached for _, reached, _ in moves])
                bad = [where for where, reached, fails in moves
                       if len(targets) > 1 or fails and not (len(reached) == 1 and reached[0] != UNKNOWN_DIR and norm(reached[0]) in made)]
        shell.leave(*((bad, ok) if negated else (ok, bad)))
        for _ in range(closing):
            shell.close("}", detached)
    return found


def bash_denied(command: str, folder: str, tops: list[tuple[str, str]], home: str) -> bool:
    try:
        commands = walk(command, folder, home)
    except ValueError:
        return bool(SEARCH_WORD.search(command))
    for words, where in commands:
        name, args = posixpath.basename(words[0]), words[1:]
        if ((name in ("grep", "egrep", "fgrep", "rgrep") and grep_denied(name, args, where, home, tops))
              or (name == "rg" and rg_denied(args, where, home, tops))
              or (name == "git" and git_grep_denied(args, where, home, tops))
              or (name == "find" and find_denied(args, where, home, tops))):
            return True
    return False


def search_denied(tool: str, tool_input: dict, folder: str, home: str, tops: list[tuple[str, str]]) -> bool:
    if tool in ("Bash", "Monitor"):
        command = tool_input.get("command")
        return isinstance(command, str) and bash_denied(command, folder, tops, home)
    check = grep_tool if tool == "Grep" else glob_tool
    return any(check(tool_input, folder, home, suite) for _, suite in tops)
