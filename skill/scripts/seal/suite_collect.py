"""The held-out suite collect match of `search-wall`: a test runner that collects the suite."""

from __future__ import annotations

import os
import posixpath
import re
from fnmatch import fnmatchcase

from seal.search import ASSIGNMENT, SUITE_NAMES, UNKNOWN_DIR, absolute, ancestor, inside, norm, walk, worst
from seal.suite_run import LEVELS, READERS, carrier, command_strings, peeled

RUNNER_SHORT = {"pytest": "kmpcoWrn", "unittest": "kspt", "vitest": "tcr", "jest": "tcw"}
RUNNER_VERBS = ("run", "watch", "dev", "related", "bench", "list", "discover")
NOT_A_RUN = frozenset("install add i remove uninstall upgrade import from which type show info view why ls pkill pgrep killall".split())
NO_TESTS = frozenset(("--version", "--help", "-h"))
VALUE_IS_RUNNER = (["--with"], ["--from"], ["--testRunner"])
JS_ENTRIES = {"/jest.js": "jest", "/vitest.mjs": "vitest"}
EXCLUDES = {"pytest": ("--ignore", "--ignore-glob"), "vitest": ("--exclude",), "jest": ("--testPathIgnorePatterns",)}
ROOTS = {"vitest": ("--root", "-r", "--dir"), "jest": ("--rootDir",)}
RELATED = frozenset(("--findRelatedTests", "--related"))
SWITCHES = frozenset("""--lf --last-failed --ff --failed-first --nf --new-first --sw --stepwise --pdb --co --collect-only
    --no-header --no-summary --no-cov --exitfirst --quiet --verbose --showlocals --strict-markers --strict-config
    --disable-warnings --cache-clear --setup-show --doctest-modules --cov-append --cov-branch --runxfail --failfast --catch
    --buffer --locals --run --watch --watchAll --coverage --ui --update --globals --passWithNoTests --silent --ci
    --runInBand --updateSnapshot --findRelatedTests --onlyChanged --onlyFailures --detectOpenHandles --forceExit
    --runTestsByPath --typecheck --full-trace --trace-config --stepwise-skip --noconftest --yes""".split())
GO_VALUED = frozenset("""run coverpkg coverprofile count timeout tags bench benchtime o parallel cpu exec ldflags gcflags p mod
    shuffle skip covermode cpuprofile memprofile""".split())
SHELL_WORDS = frozenset("if while until then else do ! time exec command nohup".split())
LAUNCHERS = frozenset("env uv uvx poetry npx pnpm yarn bunx bun npm node coverage timeout sudo bash sh zsh".split())
HEREDOC_MESSAGE = re.compile(r"\$\([ \t]*cat[ \t]+<<[ \t]*(['\"])([A-Za-z_]\w*)\1[ \t]*\n(?:.*?\n)??\2\n\s*\)", re.S)
SUITE_FILTERED = re.compile(r"\|[ \t]*grep(?:[ \t]+-[A-Za-z]+)*?[ \t]+-[A-Za-z]*v[A-Za-z]*[ \t]+(?:-e[ \t]+)?['\"]?[^\s|;&)'\"]*/acceptance")


def runner_name(words: list[str], i: int) -> str | None:
    word = words[i]
    joined = re.match(r"-[A-Za-z]*?m(?=(?:pytest|py\.test|unittest)$)", word)
    word = word[joined.end():] if joined else word
    entry = next((name for end, name in JS_ENTRIES.items() if word.endswith(end)), None)
    if entry:
        return entry
    name = posixpath.basename(word) if "bin/" in word else word
    name = name.split("@")[0]
    if name == "go":
        return name if words[i + 1:i + 2] == ["test"] else None
    if name == "unittest":
        return name if joined or (i and re.fullmatch(r"-[A-Za-z]*m", words[i - 1])) else None
    name = "pytest" if name == "py.test" else name
    return name if name in RUNNER_SHORT else None


def runner_at(words: list[str]) -> int | None:
    found = [k for k in range(len(words)) if runner_name(words, k) and words[k - 1:k] not in VALUE_IS_RUNNER]
    if not found:
        return None
    i = found[1] if len(found) > 1 and words[found[0] - 1:found[0]] in (["-p"], ["--package"]) else found[0]
    if NOT_A_RUN & set(words[:i]) or words[max(i - 2, 0):i] == ["command", "-v"]:
        return None
    return i


def runner_operands(name: str, args: list[str]) -> tuple[list[str], list[tuple[str, str]]]:
    paths: list[str] = []
    options: list[tuple[str, str]] = []
    i = 0
    while i < len(args):
        word = args[i]
        i += 1
        if word == "--":
            return paths + args[i:], options
        if not word.startswith("-"):
            paths.append(word)
            continue
        option, eq, value = word.partition("=")
        takes = option not in SWITCHES and not option.startswith("--no-")
        if not word.startswith("--"):
            k = next((k for k, letter in enumerate(word) if letter in RUNNER_SHORT[name]), 0)
            option, eq, value, takes = "-" + word[k], word[k + 1:], word[k + 1:], bool(k)
        if takes and not eq and i < len(args) and not args[i].startswith("-"):
            value, i = args[i], i + 1
        options.append((option, value))
        if name == "unittest" and option in ("-s", "--start-directory"):
            paths.append(value)
    return paths, options


def expanded(word: str, folder: str, home: str) -> str:
    word = re.sub(r"\$PWD(?!\w)|\$\{PWD\}", lambda _: folder, word)
    return re.sub(r"\$HOME(?!\w)|\$\{HOME\}", lambda _: home, word)


def reaches(word: str, folder: str, home: str, suite: str) -> bool:
    text = expanded(word, folder, home)
    if re.search(r"[$`]", text):
        return True
    where = norm(absolute(text, folder, home))
    return inside(where, suite) or ancestor(where, suite)


def on_disk(path: str) -> str:
    made = "/"
    for part in path.split("/")[1:]:
        if not os.path.exists(os.path.join(made, part)):
            try:
                part = next((name for name in os.listdir(made) if name.lower() == part), part)
            except OSError:
                pass
        made = os.path.join(made, part)
    return made


def suite_files(suite: str) -> list[str]:
    root = on_disk(suite)
    return [f"{suite}/{os.path.relpath(os.path.join(folder, name), root)}".lower()
            for folder, _, names in os.walk(root) for name in names]


def project_root(folder: str, tops: list[tuple[str, str]]) -> str:
    where = norm(folder, fold=False)
    stops = {top for top, _ in tops}
    while where != "/":
        if os.path.isfile(f"{where}/package.json") or where.lower() in stops:
            return where
        where = posixpath.dirname(where)
    return folder


def operand_matches(name: str, operand: str, folder: str, home: str, suite: str, files: list[str]) -> bool:
    if reaches(operand, folder, home, suite):
        return True
    text = re.sub(r"^(\./)+|:\d+$", "", expanded(operand, folder, home))
    if any(text.lower() in path for path in files):
        return True
    if name != "jest":
        return False
    try:
        pattern = re.compile(text, re.I)
    except re.error:
        return False
    return any(pattern.search(path) for path in files)


def skips_suite(name: str, option: str, value: str, folder: str, home: str, suite: str) -> bool:
    if option not in EXCLUDES.get(name, ()):
        return False
    if name == "jest":
        return value.replace("<rootDir>", "").strip("/").lower() in (*SUITE_NAMES, suite.strip("/"))
    value = expanded(value, folder, home)
    if option == "--ignore-glob":
        pattern = norm(absolute(value, folder, home))
        files = suite_files(suite)
        return fnmatchcase(suite, pattern) or bool(files) and all(fnmatchcase(path, pattern) for path in files)
    if name == "vitest":
        if not value.endswith(("/**", "/**/*")):
            return False
        value = re.sub(r"(/\*\*/\*|/\*\*)$", "", value)
        if value.startswith("**/"):
            return value[3:] in SUITE_NAMES
    where = norm(absolute(value, folder, home))
    return where == suite or ancestor(where, suite)


def js_collects(name: str, args: list[str], folder: str, home: str, tops: list[tuple[str, str]], suite: str) -> bool:
    paths, options = runner_operands(name, args)
    if any(skips_suite(name, option, value, folder, home, suite) for option, value in options):
        return False
    roots = [value for option, value in options if option in ROOTS[name]] or [project_root(folder, tops)]
    if not any(reaches(root, folder, home, suite) for root in roots):
        return False
    verb = paths[0] if paths and paths[0] in RUNNER_VERBS else None
    paths = paths[1:] if verb else paths
    if not paths or verb == "related" or RELATED & set(args):
        return True
    files = suite_files(suite)
    return any(operand_matches(name, path, folder, home, suite, files) for path in paths)


def go_collects(args: list[str], command: str, folder: str, home: str, suite: str) -> bool:
    operands: list[str] = []
    words = iter(args[1:])
    for word in words:
        if not word.startswith("-"):
            operands.append(word)
        elif word.lstrip("-") in GO_VALUED:
            next(words, None)
    for word in operands or ["."]:
        if word in ("all", "..."):
            return True
        text = expanded(word, folder, home)
        if re.search(r"[$`]", text):
            literal = re.split(r"[$`]", text)[0].rpartition("/")[0]
            if literal and not reaches(literal, folder, home, suite):
                continue
            if not SUITE_FILTERED.search(command):
                return True
            continue
        head, dots, _ = text.partition("...")
        where = norm(absolute(head or ".", folder, home))
        if inside(where, suite):
            return True
        if dots and f"{suite}/".startswith(where + "/" if not head or head.endswith("/") else where):
            return True
    return False


def runner_root(word: str, folder: str, home: str, modules: bool) -> str:
    word = expanded(word.split("::")[0], folder, home)
    if re.search(r"[$`]", word):
        return re.split(r"[$`]", word)[0].rpartition("/")[0] or "."
    if "/" in word or os.path.lexists(absolute(word, folder, home)):
        return word
    return word.replace(".", "/") if modules else "."


def python_collects(name: str, args: list[str], folder: str, home: str, suite: str) -> bool:
    paths, options = runner_operands(name, args)
    modules = name == "unittest" and "discover" not in paths
    paths = paths[1:] if paths and paths[0] in RUNNER_VERBS else paths
    kind = worst([runner_root(word, folder, home, modules) for word in paths or ["."]], folder, home, suite)
    return kind == "inside" or (kind == "ancestor"
                                and not any(skips_suite(name, option, value, folder, home, suite) for option, value in options))


def runner_collects(words: list[str], i: int, command: str, folder: str, home: str, tops: list[tuple[str, str]]) -> bool:
    name, args = runner_name(words, i) or "", words[i + 1:]
    if NO_TESTS & set(args):
        return False
    for top, suite in tops:
        where = top if folder == UNKNOWN_DIR else folder
        if name == "go":
            found = go_collects(args, command, where, home, suite)
        elif name in ROOTS:
            found = js_collects(name, args, where, home, tops, suite)
        else:
            found = python_collects(name, args, where, home, suite)
        if found:
            return True
    return False


def text_collects(command: str, folder: str, home: str, tops: list[tuple[str, str]]) -> bool:
    text = HEREDOC_MESSAGE.sub("$", command)
    for part in re.split(r"[\n;|&()]+", re.sub(r"\d*[<>]+&?[ \t]*\S*", " ", text)):
        words = part.split()
        k = next((k for k, word in enumerate(words) if not (ASSIGNMENT.match(word) or word in SHELL_WORDS)), None)
        if k is None:
            continue
        first = posixpath.basename(words[k])
        if not (first in LAUNCHERS or first.startswith("python") or runner_name(words, k)):
            continue
        words = words[:k + 1] + [word.strip("'\"") for word in words[k + 1:]]
        i = runner_at(words)
        if i is not None and runner_collects(words, i, command, folder, home, tops):
            return True
    return False


def collects_suite(command: str, folder: str, home: str, tops: list[tuple[str, str]], level: int = 0) -> bool:
    """True when a test runner in `command`, or in a command string of it, collects the held-out suite."""
    assigned: list[tuple[str, str]] = []
    try:
        commands = walk(command, folder, home, assigned) if level <= LEVELS else None
    except ValueError:
        commands = None
    if commands is None:
        return text_collects(command, folder, home, tops)
    for words, where in commands:
        inner = peeled(words)
        if carrier(words) or (inner and posixpath.basename(inner[0]) in READERS):
            continue
        i = runner_at(words)
        if i is not None and runner_collects(words, i, command, where, home, tops):
            return True
        if any(collects_suite(text, where, home, tops, level + 1) for text in command_strings(words)):
            return True
    return any(collects_suite(value, where, home, tops, level + 1) for value, where in assigned if command_strings([value]))
