"""The main-session read rule of `search-wall` (D3): a path field or a read command operand that reaches the held-out suite."""

from __future__ import annotations

import glob
import os
import posixpath
import re

from seal.search import (GREP_FLAGS, GREP_LONG, PATTERN_GIVEN, RG_FLAGS, RG_LONG, WILD, absolute, braces, inside, norm,
                         parse_options, walk)

READ_COMMANDS = ("cat", "head", "tail", "less", "more", "sed", "awk", "grep", "rg", "find", "bat", "cp", "python", "python3")
NO_OPTIONS = frozenset()


def hit(word: str, folder: str, home: str, tops: list[tuple[str, str]]) -> bool:
    if re.search(r"[$`]", word):
        return False
    alts = braces(absolute(word, folder, home))
    for alt in alts or []:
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
        return [] if {option for option, _ in options} & {"-c", "-m"} else found[:1]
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


def read_denied(tool: str, tool_input: dict, folder: str, home: str, tops: list[tuple[str, str]]) -> bool:
    """True when the call reads a file or folder of a held-out suite: a path field or a read command operand."""
    if tool in ("Bash", "Monitor"):
        command = tool_input.get("command")
        if not isinstance(command, str):
            return False
        try:
            commands = walk(command, folder, home)
        except ValueError:
            return False
        return any(hit(word, where, home, tops) for words, where in commands
                   if posixpath.basename(words[0]) in READ_COMMANDS
                   for word in operands(posixpath.basename(words[0]), words[1:]))
    return any(hit(word, folder, home, tops) for word in tool_words(tool, tool_input, folder))
