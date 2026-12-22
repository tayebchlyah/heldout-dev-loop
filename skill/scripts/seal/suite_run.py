"""The held-out suite run match of `search-wall`: the mapped acceptance commands, `devloop.py acceptance`, `scripts/acceptance.sh`."""

from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
from pathlib import Path

from notes_path import main_ref
from seal import ACCEPTANCE_DIR, run_git
from seal.search import (ASSIGNMENT, SUITE_NAMES, UNKNOWN_DIR, absolute, ancestor, norm, shell_tokens, simple_commands,
                         strip_heredocs, walk, worst)

MAPPED_KEYS = ("acceptance", "acceptance_failed")
ENV_FLAGS = ("-i", "-0", "--ignore-environment", "--null")
ENV_VALUED = ("-u", "--unset", "-C", "--chdir")
ENV_SPLIT = ("-S", "--split-string")
SHELL_VALUED = ("-o", "-O", "+o", "+O", "--rcfile", "--init-file")
SHELLS = ("bash", "sh", "zsh")
READERS = ("cat", "head", "tail", "less", "more", "bat", "grep", "rg", "sed", "awk", "wc", "ls", "diff", "git", "chmod", "shellcheck")
CARRIERS = ("git", "gh", "echo", "printf")
LEVELS = 4
RUNNER_SHORT = {"pytest": "kmpcoWrn", "unittest": "kspt", "vitest": "tcr", "jest": "tcw"}
RUNNER_VERBS = ("run", "watch", "dev", "related", "bench", "list", "discover")
NOT_A_RUN = frozenset("install add i remove uninstall upgrade import from which type show info view why".split())
NO_TESTS = frozenset(("--version", "--help", "-h"))
EXCLUDES = ("--ignore", "--ignore-glob", "--exclude", "--testPathIgnorePatterns")
SWITCHES = frozenset("""--lf --last-failed --ff --failed-first --nf --new-first --sw --stepwise --pdb --co --collect-only
    --no-header --no-summary --no-cov --exitfirst --quiet --verbose --showlocals --strict-markers --strict-config
    --disable-warnings --cache-clear --setup-show --doctest-modules --cov-append --cov-branch --runxfail --failfast --catch
    --buffer --locals --run --watch --watchAll --coverage --ui --update --globals --passWithNoTests --silent --ci
    --runInBand --bail --updateSnapshot --findRelatedTests --onlyChanged --onlyFailures --detectOpenHandles --forceExit
    --runTestsByPath --typecheck""".split())
LAUNCHERS = re.compile(r"(?:[A-Za-z_]\w*=\S*\s+)*(?:(?:env|nohup|time|exec|command|timeout\s+\S+|uv\s+run|poetry\s+run|npx"
                       r"|pnpm(?:\s+exec)?|yarn|\S*python[\d.]*\s+-m)\s+)*")


def mapped_argvs(top: Path) -> list[list[str]]:
    """The last simple command of `commands.acceptance` and `commands.acceptance_failed` of `dev-loop.json` at the main ref."""
    ref = main_ref(top)
    if ref is None:
        return []
    blob = run_git(top, "cat-file", "blob", f"{ref}:dev-loop.json")
    if blob.returncode != 0:
        return []
    try:
        commands = json.loads(blob.stdout).get("commands")
    except (ValueError, AttributeError):
        return []
    if not isinstance(commands, dict):
        return []
    argvs: list[list[str]] = []
    for key in MAPPED_KEYS:
        value = commands.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        try:
            items = [item for item in simple_commands(shell_tokens(strip_heredocs(value))) if isinstance(item, tuple)]
        except ValueError:
            continue
        words = list(items[-1][0]) if items else []
        while words and ASSIGNMENT.match(words[0]):
            words = words[1:]
        if words:
            argvs.append(words)
    return argvs


def split_value(value: str) -> list[str]:
    try:
        return shlex.split(value)
    except ValueError:
        return value.split()


def drop_env(words: list[str]) -> list[str]:
    rest = words[1:]
    while rest:
        word = rest[0]
        if word in ENV_FLAGS:
            rest = rest[1:]
        elif word in ENV_VALUED:
            rest = rest[2:]
        elif word.startswith(("--unset=", "--chdir=")) or (re.match(r"-[uC].", word)):
            rest = rest[1:]
        elif word in ENV_SPLIT:
            rest = split_value(rest[1] if len(rest) > 1 else "") + rest[2:]
        elif word.startswith("--split-string=") or re.match(r"-S.", word):
            rest = split_value(word.split("=", 1)[1] if word.startswith("--") else word[2:]) + rest[1:]
        elif ASSIGNMENT.match(word):
            rest = rest[1:]
        else:
            break
    return rest


def shell_operand(words: list[str]) -> tuple[str | None, list[str]]:
    rest = words[1:]
    while rest and rest[0].startswith(("-", "+")) and rest[0] != "--":
        if rest[0] in SHELL_VALUED:
            rest = rest[2:]
        elif re.match(r"-[A-Za-z]*c", rest[0]):
            return (rest[1] if len(rest) > 1 else ""), []
        else:
            rest = rest[1:]
    if rest and rest[0] == "--":
        rest = rest[1:]
    return None, rest


def drop_make_dirs(words: list[str]) -> list[str]:
    kept = [words[0]]
    i = 1
    while i < len(words):
        if words[i] == "-C":
            i += 2
        else:
            kept.append(words[i])
            i += 1
    return kept


def logged_argv(words: list[str]) -> list[str] | None:
    for i, word in enumerate(words[:3]):
        if posixpath.basename(word) == "devloop.py" and words[i + 1:i + 2] == ["logged"]:
            rest = words[i + 2:]
            return rest[rest.index("--") + 1:] if "--" in rest else []
    return None


def peel(words: list[str]) -> tuple[list[str], str | None]:
    while words:
        inner = logged_argv(words)
        name = posixpath.basename(words[0])
        if inner is not None:
            words = inner
        elif name == "env":
            words = drop_env(words)
        elif name in ("bash", "sh"):
            script, rest = shell_operand(words)
            if script is not None:
                return words, script
            words = rest
        elif name == "make":
            return drop_make_dirs(words), None
        else:
            break
    return words, None


def in_order(argv: list[str], words: list[str]) -> bool:
    it = iter(words)
    return all(item in it for item in argv)


def acceptance_script(word: str, folder: str, home: str, top: str) -> bool:
    for name, value in (("PWD", folder), ("HOME", home)):
        word = word.replace("${" + name + "}", value).replace("$" + name, value)
    if re.search(r"[$`]", word):
        return False
    return norm(absolute(word, folder, home)) == norm(f"{top}/scripts/acceptance.sh")


def devloop_acceptance(words: list[str]) -> bool:
    for i, word in enumerate(words):
        if posixpath.basename(word) == "devloop.py":
            if next((w for w in words[i + 1:] if not w.startswith("-")), None) == "acceptance":
                return True
    return False


def command_strings(words: list[str]) -> list[str]:
    """Each word of a simple command, the value of a `--name=value` or `NAME=value` word, and each suffix of a `-abc` word after leading option letters, that holds a blank, a tab, a newline or `;|&()`."""
    found: list[str] = []
    for word in words:
        if (word.startswith("--") or ASSIGNMENT.match(word)) and "=" in word:
            word = word.split("=", 1)[1]
        letters = re.match(r"-[A-Za-z]+", word)
        found.append(word)
        if letters:
            found.extend(word[k:] for k in range(2, letters.end() + 1))
    return [value for value in found if re.search(r"[ \t\n;|&()]", value)]


def anchored_logged(words: list[str]) -> list[str] | None:
    i = 0
    if posixpath.basename(words[0]) in ("python", "python3"):
        i = next((k for k, word in enumerate(words) if k and not word.startswith("-")), len(words))
    if i < len(words) and posixpath.basename(words[i]) == "devloop.py" and words[i + 1:i + 2] == ["logged"]:
        rest = words[i + 2:]
        return rest[rest.index("--") + 1:] if "--" in rest else []
    return None


def peeled(words: list[str]) -> list[str]:
    """The words after each leading `NAME=value`, `env` with its options and anchored `devloop.py logged ... --`, removed repeatedly."""
    while words:
        inner = anchored_logged(words)
        if ASSIGNMENT.match(words[0]):
            words = words[1:]
        elif inner is not None:
            words = inner
        elif posixpath.basename(words[0]) == "env":
            words = drop_env(words)
        else:
            break
    return words


def carrier(words: list[str]) -> bool:
    """True when a simple command carries text: `git`, `gh`, `echo`, `printf`, or a `devloop.py` `decide` or `pause` call."""
    words = peeled(words)
    if not words:
        return False
    name = posixpath.basename(words[0])
    if name in CARRIERS:
        return True
    rest = words[1:]
    if name in ("python", "python3"):
        rest = [word for word in rest if not word.startswith("-")]
        if not rest:
            return False
        name, rest = posixpath.basename(rest[0]), rest[1:]
    subcommand = next((word for word in rest if not word.startswith("-")), None)
    return name == "devloop.py" and subcommand in ("decide", "pause")


def nested_run(words: list[str], folder: str, home: str, top: str | None, argvs: list[list[str]], level: int) -> bool:
    for i, word in enumerate(words):
        name = posixpath.basename(word)
        if name in SHELLS:
            script = shell_operand(words[i:])[0]
            if script is not None and run_at(script, folder, home, top, argvs, level):
                return True
        elif name == "eval" and run_at(" ".join(words[i + 1:]), folder, home, top, argvs, level):
            return True
        elif name == "env" and is_run(drop_env(words[i:]), folder, home, top, argvs, level):
            return True
    return False


def is_run(words: list[str], folder: str, home: str, top: str | None, argvs: list[list[str]], level: int) -> bool:
    if not words:
        return False
    if devloop_acceptance(words):
        return True
    if posixpath.basename(words[0]) in READERS:
        return False
    if nested_run(words, folder, home, top, argvs, level):
        return True
    if any(argv and in_order(argv, words) for argv in (peel(mapped)[0] for mapped in argvs)):
        return True
    if top is not None and any(acceptance_script(word, folder, home, top) for word in words):
        return True
    inner = peeled(words)
    if carrier(words) or (inner and posixpath.basename(inner[0]) in READERS):
        return False
    return any(run_at(text, folder, home, top, argvs, level + 1) for text in command_strings(words))


def run_at(command: str, folder: str, home: str, top: str | None, argvs: list[list[str]], level: int) -> bool:
    if level > LEVELS:
        return text_run(command, argvs)
    assigned: list[tuple[str, str]] = []
    try:
        commands = walk(command, folder, home, assigned)
    except ValueError:
        return text_run(command, argvs)
    return (any(is_run(words, where, home, top, argvs, level) for words, where in commands)
            or any(run_at(value, where, home, top, argvs, level + 1) for value, where in assigned if command_strings([value])))


def suite_run(command: str, folder: str, home: str, top: str | None, argvs: list[list[str]]) -> bool:
    """True when a simple command of `command`, or of a command string in it, runs the held-out suite; an unreadable command is a run when its text holds a run."""
    return run_at(command, folder, home, top, argvs, 0)


def text_run(command: str, argvs: list[list[str]]) -> bool:
    def holds(words: list[str]) -> bool:
        return bool(re.search(".*?".join(rf"(?<![\w-]){re.escape(word)}(?![\w-])" for word in words), command, re.S))

    return holds(["acceptance.sh"]) or holds(["devloop.py", "acceptance"]) or any(argv and holds(peel(argv)[0]) for argv in argvs)


def runner_name(words: list[str], i: int) -> str | None:
    word = words[i].removeprefix("-m")
    name = posixpath.basename(word) if "bin/" in word else word
    if name == "go":
        return name if words[i + 1:i + 2] == ["test"] else None
    if name == "unittest":
        return name if words[i] != word or words[i - 1:i] == ["-m"] else None
    name = "pytest" if name == "py.test" else name
    return name if name in RUNNER_SHORT else None


def runner_at(words: list[str]) -> int | None:
    i = next((k for k in reversed(range(len(words))) if runner_name(words, k)), None)
    return None if i is None or NOT_A_RUN & set(words[:i]) or words[i - 1:i] in (["--with"], ["--from"], ["-v"]) else i


def runner_operands(name: str, args: list[str]) -> tuple[list[str], list[str]]:
    paths: list[str] = []
    skips: list[str] = []
    i = 0
    while i < len(args):
        word = args[i]
        i += 1
        if word == "--":
            return paths + args[i:], skips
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
        if option in EXCLUDES:
            skips.append(value)
        elif name == "unittest" and option in ("-s", "--start-directory"):
            paths.append(value)
    return paths, skips


def runner_root(word: str, folder: str, home: str, modules: bool) -> str:
    word = re.sub(r"\$PWD(?!\w)|\$\{PWD\}", lambda _: folder, word.split("::")[0])
    word = re.sub(r"\$HOME(?!\w)|\$\{HOME\}", lambda _: home, word)
    if re.search(r"[$`]", word):
        return re.split(r"[$`]", word)[0].rpartition("/")[0] or "."
    if "/" in word or os.path.lexists(absolute(word, folder, home)):
        return word
    return word.replace(".", "/") if modules else "."


def skips_suite(name: str, value: str, folder: str, home: str, suite: str) -> bool:
    if name == "jest":
        return ACCEPTANCE_DIR in value
    path = re.sub(r"(/\*\*/\*|/\*\*|/)$", "", value)
    if name == "vitest" and not value.endswith(("/**", "/**/*")):
        return False
    if path.startswith("**/"):
        return path[3:] in SUITE_NAMES
    where = norm(absolute(path, folder, home))
    return where == suite or ancestor(where, suite)


def runner_collects(words: list[str], i: int, folder: str, home: str, tops: list[tuple[str, str]]) -> bool:
    name, args = runner_name(words, i) or "", words[i + 1:]
    if NO_TESTS & set(args):
        return False
    for top, suite in tops:
        where = top if folder == UNKNOWN_DIR else folder
        if name == "go":
            for word in args[1:]:
                kind = "none" if re.search(r"[$`]", word) else worst([word.removesuffix("...") or "."], where, home, suite)
                if kind == "inside" or (kind == "ancestor" and word.endswith("...")):
                    return True
            continue
        paths, skips = runner_operands(name, args)
        modules = name == "unittest" and "discover" not in paths
        paths = paths[1:] if paths and paths[0] in RUNNER_VERBS else paths
        kind = worst([runner_root(word, where, home, modules) for word in paths or ["."]], where, home, suite)
        if kind == "inside" or (kind == "ancestor" and not any(skips_suite(name, value, where, home, suite) for value in skips)):
            return True
    return False


def text_collects(command: str, folder: str, home: str, tops: list[tuple[str, str]]) -> bool:
    for part in re.split(r"[\n;|&()]+", re.sub(r"\d*[<>]+&?[ \t]*\S*", " ", command)):
        words = [word.strip("'\"") if k else word for k, word in enumerate(part.split())]
        i = runner_at(words)
        if i is not None and i == len(LAUNCHERS.match(part.strip()).group().split()) and runner_collects(words, i, folder, home, tops):
            return True
    return False


def collects_suite(command: str, folder: str, home: str, tops: list[tuple[str, str]], level: int = 0) -> bool:
    """True when a test runner in `command`, or in a command string of it, collects the held-out suite: its root is in or above the suite, with no exclusion."""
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
        if i is not None and runner_collects(words, i, where, home, tops):
            return True
        if any(collects_suite(text, where, home, tops, level + 1) for text in command_strings(words)):
            return True
    return any(collects_suite(value, where, home, tops, level + 1) for value, where in assigned if command_strings([value]))
