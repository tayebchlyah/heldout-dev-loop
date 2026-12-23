"""The read rule of `search-wall` (D3): a path field or a read command operand that reaches the held-out suite."""

from __future__ import annotations

import glob
import os
import posixpath
import re

from seal.folders import UNKNOWN_DIR, WILD, absolute, ancestor, braces, expand, inside, norm, places
from seal.search import GREP_FLAGS, GREP_LONG, PATTERN_GIVEN, RG_FLAGS, RG_LONG, parse_options, seg_match, walk
from seal.suite_collect import suite_files
from seal.suite_run import LEVELS, carrier, command_strings, peeled

NO_OPTIONS = frozenset()


def deep_match(pattern: str, suite: str) -> bool:
    parts = pattern.split("/")
    cut = next(k for k, part in enumerate(parts) if WILD.search(part))
    base, rest = norm("/".join(parts[:cut]) or "/"), [part.lower() for part in parts[cut:] if part not in ("", ".")]
    if not (ancestor(base, suite) or inside(base, suite)):
        return False
    paths = [suite, *suite_files(suite)] if ".." not in rest else [suite]
    return ".." in rest or any(seg_match(rest, path[len(base.rstrip("/")) + 1:].split("/"), "none")
                               for path in paths if inside(path, base.rstrip("/")))


def hit(word: str, folder: str, home: str, tops: list[tuple[str, str]], shell: bool = True) -> bool:
    for where in places(folder, tops):
        text = expand(word, where, home)
        if re.search(r"[$`]", text):
            return False
        alts = braces(absolute(text, where, home))
        if alts is None:
            return True
        for alt in alts:
            if shell and "**" in alt and any(deep_match(alt, suite) for _, suite in tops):
                return True
            if WILD.search(alt):
                found = glob.glob(alt)
            else:
                found = [alt] if os.path.lexists(alt) else []
            if any(inside(norm(path), suite) for path in found for _, suite in tops):
                return True
    return False


def tool_words(tool: str, tool_input: dict, folder: str) -> list[str]:
    path, glob_value, pattern = tool_input.get("path"), tool_input.get("glob"), tool_input.get("pattern")
    base = path if isinstance(path, str) and path else folder
    if tool == "Read":
        file_path = tool_input.get("file_path")
        return [file_path] if isinstance(file_path, str) else []
    if tool == "Grep":
        words = [path] if isinstance(path, str) and path else []
        parts = re.split(r"[\s,]+", glob_value) if isinstance(glob_value, str) else []
        return words + [f"{base}/{part}" for part in parts if part and not part.startswith("!")]
    if tool == "Glob" and isinstance(pattern, str):
        return [pattern if pattern.startswith("/") else f"{base}/{pattern}"]
    return []


def operands(name: str, args: list[str]) -> list[str]:
    if name in ("grep", "rg"):
        flags, long = (GREP_FLAGS, GREP_LONG) if name == "grep" else (RG_FLAGS, RG_LONG)
        options, found, _ = parse_options(args, "efmABCdD" if name == "grep" else "efgtTmABCjMrdE", long, flags)
        names = {option for option, _ in options}
        return found if names & PATTERN_GIVEN or "--files" in names else found[1:]
    if name == "sed":
        options, found, _ = parse_options(args, "ef", ("--expression", "--file"), NO_OPTIONS)
        return found if {option for option, _ in options} & {"-e", "-f", "--expression", "--file"} else found[1:]
    if name == "awk":
        options, found, _ = parse_options(args, "fvF", (), NO_OPTIONS)
        return found if any(option == "-f" for option, _ in options) else found[1:]
    if name in ("python", "python3"):
        options, found, _ = parse_options(args, "cmWX", (), NO_OPTIONS)
        return [value for option, value in options if option == "-m" and value] + found
    if name == "find":
        roots = []
        for arg in args:
            if arg in ("-H", "-L", "-P"):
                continue
            if arg.startswith(("-", "!", "(")):
                break
            roots.append(arg)
        return roots
    if "--" in args:
        k = args.index("--")
        return [arg for arg in args[:k] if not arg.startswith("-")] + args[k + 1:]
    return [arg for arg in args if not arg.startswith("-")]


def script_values(name: str, args: list[str]) -> list[str]:
    if name in ("grep", "rg"):
        flags, long = (GREP_FLAGS, GREP_LONG) if name == "grep" else (RG_FLAGS, RG_LONG)
        options, found, _ = parse_options(args, "efmABCdD" if name == "grep" else "efgtTmABCjMrdE", long, flags)
        names = {option for option, _ in options}
        given = [value for option, value in options if option in ("-e", "--regexp") and value]
        return given if names & PATTERN_GIVEN or "--files" in names else given + found[:1]
    if name == "sed":
        options, found, _ = parse_options(args, "ef", ("--expression", "--file"), NO_OPTIONS)
        given = [value for option, value in options if option in ("-e", "--expression") and value]
        return given if {option for option, _ in options} & {"-e", "-f", "--expression", "--file"} else found[:1]
    if name == "awk":
        options, found, _ = parse_options(args, "fvF", (), NO_OPTIONS)
        return [] if any(option == "-f" for option, _ in options) else found[:1]
    if name in ("python", "python3"):
        options, _, _ = parse_options(args, "cmWX", (), NO_OPTIONS)
        return [value for option, value in options if option == "-c" and value]
    return []


def strings_to_read(words: list[str]) -> list[str]:
    texts = command_strings(words)
    inner = peeled(words)
    if inner:
        name = posixpath.basename(inner[0])
        for value in script_values({"egrep": "grep", "fgrep": "grep"}.get(name, name), inner[1:]):
            if value in texts:
                texts.remove(value)
            attached = [text for text in texts if text.startswith("-") and text.endswith(value)]
            dropped = {word[k:] for word in attached for k in range(2, len(word))} | set(attached)
            texts = [text for text in texts if text not in dropped]
    return texts


def text_hit(command: str, tops: list[tuple[str, str]]) -> bool:
    lowered = command.lower()
    return any(suite.lower() in lowered or posixpath.relpath(suite, top).lower() in lowered for top, suite in tops)


def read_at(command: str, folder: str, home: str, tops: list[tuple[str, str]], level: int, text: bool) -> bool:
    if level > LEVELS:
        return text and text_hit(command, tops)
    assigned: list[tuple[str, str]] = []
    try:
        commands = walk(command, folder, home, assigned)
    except ValueError:
        return text and text_hit(command, tops)
    return (any(read_command(words, where, home, tops)
                or (not carrier(words) and any(read_at(inner, where, home, tops, level + 1, text) for inner in strings_to_read(words)))
                for words, where in commands)
            or any(read_at(value, where, home, tops, level + 1, text) for value, where in assigned if command_strings([value])))


def dotted(word: str) -> list[str]:
    parts = word.split(".")
    return [path for k in range(1, len(parts) + 1) for path in ("/".join(parts[:k]), "/".join(parts[:k]) + ".py")]


def read_command(words: list[str], folder: str, home: str, tops: list[tuple[str, str]]) -> bool:
    if folder != UNKNOWN_DIR and any(inside(norm(folder), suite) for _, suite in tops):
        return True
    name = posixpath.basename(words[0])
    if name in ("echo", "printf"):
        return False
    found = [words[0]] + operands(name, words[1:])
    if name in ("python", "python3") and "-m" in words[1:]:
        found += [path for word in found for path in dotted(word)]
    if [posixpath.basename(word) for word in peeled(words)[:1]] == ["git"]:
        found = [word for word in found if not re.search(r"[*?\[]", word)]
    return any(hit(word, folder, home, tops) for word in found)


def read_denied(tool: str, tool_input: dict, folder: str, home: str, tops: list[tuple[str, str]], text: bool = True) -> bool:
    """True when the call reads a file or folder of a held-out suite: a path field, a read command operand, or one in a command string.

    `text` False: a command the scan cannot read is no hit, because the caller's hook already tests its text for the suite name."""
    if tool in ("Bash", "Monitor"):
        command = tool_input.get("command")
        if not isinstance(command, str):
            return False
        return read_at(command, folder, home, tops, 0, text)
    return any(hit(word, folder, home, tops, shell=False) for word in tool_words(tool, tool_input, folder))
