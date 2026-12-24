# How the shell reads the command line of git-guard.sh: the heredoc pass and the scanner of git-guard.py.
# Run as python3 -I shell_text.py, with the env CMD (the command line).
# --bodies: prints CMD without the heredoc bodies that are text.
# --flat: prints CMD, continuations joined, new lines as ;, then each command, substitution and shell string on its own line.
import os, re, shlex, sys

SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
# Commands that run a string or a heredoc body as shell commands.
STRINGS = SHELLS | {"eval", "ssh", "su"}
RUNNERS = STRINGS | {"source", "xargs"}
SPLIT = re.compile(r"[\s;&|()'\"`{}]+")
SHELL_NAME = re.compile(r"\$\{?(SHELL|BASH)\b.*", re.S)
PREFIXES = {"sudo", "doas", "command", "builtin", "exec", "env", "timeout", "nice", "nohup", "time", "stdbuf", "caffeinate", "setsid",
            "noglob", "nocorrect", "coproc", "repeat"}
# #100: a quoted word of these commands is text; for git, with one of MESSAGES.
TEXT = {"gh", "echo", "printf"}
MESSAGES = {"commit", "tag", "merge", "notes"}
OPENING = {"while", "until", "for", "select", "if", "case", "{"}
CLOSING = {"}", "done", "fi", "esac"}
SQ, DQ, BS, BT, DL = chr(39), chr(34), chr(92), chr(96), chr(36)
NAME = r"([A-Za-z_][\w.-]*)"
HEREDOC = re.compile("<<(-?)[ \t]*(?:" + SQ + NAME + SQ + "|" + DQ + NAME + DQ + "|" + NAME + r")(?=$|[\s;&|()<>])")
UNMODELLED = (BT, DL + "{", "((", DL + "((")
# #100: an expansion that closes on its line and holds no quote, backslash or heredoc.
SUM = r"[^()<'\"`\\$#]|<(?!<)|\$\w|\$\{\w+\}"
CLOSED = re.compile(r"\$\{(?![\s|])(?:[^{}'\"`\\$]|\$\w)+\}|`(?:[^'\"`\\<]|<(?!<))*`"
                    r"|\$?\(\((?:" + SUM + r"|\((?:" + SUM + r")*\))*\)\)")
REDIRECTION = re.compile(r"&>>?|>>?[&|]?|<[&>]?")
# #100: words that can stand before a command word.
LEADS = re.compile(r"[A-Za-z_]\w*\+?=.*|[{!]|if|then|do|else|elif|while|until", re.S)


class Command:
    # #100: words hold [text without quotes, a part was quoted]; target: the next word is a redirection target.
    def __init__(self, at=0, piped=False):
        self.at = at
        self.words, self.word, self.target, self.piped, self.end = [], None, False, piped, 0

    def put(self, text, quote=False):
        if self.word is None:
            self.word = ["", False]
            if not self.target:
                self.words.append(self.word)
            self.target = False
        self.word[0] += text
        self.word[1] |= quote

    def redirect(self):
        if self.word and self.word[0].isdigit() and self.words[-1:] == [self.word]:
            self.words.pop()
        self.word, self.target = None, True

    def leads(self):
        # #100: the words that can be the command word; after sudo or env, an option and its value count too.
        prefixed = option = False
        for text, _ in self.words:
            if LEADS.fullmatch(text):
                continue
            if os.path.basename(text) in PREFIXES:
                prefixed = True
                continue
            yield text
            if not prefixed or not (option or re.match(r"-|[\d.]+[smhd]?$", text)):
                return
            option = text.startswith("-")

    def variable(self):
        return any(DL in w or BT in w for w in self.leads())

    def shell(self):
        leads = list(self.leads())
        name = os.path.basename(leads[-1]) if leads else "echo"
        plain = name in TEXT or name == "git" and MESSAGES & {w for w, _ in self.words} and ["-c", False] not in self.words
        for text, quote in self.words:
            if quote and plain and not (leads and re.match(r"\w+=", text)) or LEADS.fullmatch(text) and (not leads or DL + "(" in text):
                continue
            if SHELL_NAME.fullmatch(text) or any(os.path.basename(w) in RUNNERS for w in SPLIT.split(text.partition("=")[2] if LEADS.fullmatch(text) else text)):
                return True
        return "." in leads

    def script(self):
        # #100: bash x.sh takes the words after x.sh as text.
        words = [w for w, _ in self.words]
        at = next((i for i, w in enumerate(words) if os.path.basename(w) in SHELLS), len(words))
        return bool(re.match(r"[\w./~]", "".join(words[at + 1:at + 2])))


def operators(line, stack, frames, commands):
    marks, k, dollar, joined = [], 0, False, False

    def start(piped=False):
        frames[-1] = Command(len(commands), piped)
        commands.append(frames[-1])

    def space():
        words = frames[-1].words
        frames[-1].word = None
        if words and words[-1] == ["{", False]:
            start()

    while k < len(line):
        c, top, was_dollar, dollar, here = line[k], stack[-1] if stack else "", dollar, False, frames[-1]
        if top in (SQ, DL + SQ):
            if c == BS and top == DL + SQ:
                here.put(line[k:k + 2], True)
                k += 1
            elif c == SQ:
                stack.pop()
            else:
                here.put(c, True)
        elif c == BS:
            joined = k + 1 == len(line)
            here.put(line[k + 1:k + 2])
            k += 1
        elif CLOSED.match(line, k):
            text = CLOSED.match(line, k).group()
            here.put(text, top == DQ)
            if c == BT:
                commands.append(Command(len(commands)))
                if operators(text[1:-1], [], [commands[-1]], commands) is None:
                    return None
                here.end = len(commands)
            k = CLOSED.match(line, k).end() - 1
        elif line.startswith(UNMODELLED, k):
            return None
        elif line.startswith(DL + "(", k):
            here.put(DL + "(", top == DQ)
            stack.append("(")
            frames.append(None)
            start()
            k += 1
        elif top == DQ:
            if c == DQ:
                stack.pop()
            else:
                here.put(c, True)
        elif c == "#" and (k == 0 or line[k - 1] in " \t;&|()"):
            break
        elif c in (SQ, DQ):
            here.put("", True)
            stack.append(DL + SQ if c == SQ and was_dollar else c)
        elif c == "(":
            here.target = False
            here.word = None
            here.put("(")
            stack.append("(")
            frames.append(None)
            start()
        elif c == ")":
            if top != "(":
                return None
            stack.pop()
            frames.pop()
            frames[-1].end = len(commands)
            if frames[-1].word and frames[-1].word[0] == "(":
                frames[-1].word = None
            for mark in marks:
                mark[3] = mark[3] or mark[4] > len(stack)
        elif line.startswith("<<<", k):
            here.redirect()
            here.target = False
            k += 2
        elif line.startswith("<<", k):
            marks.append([k, bool(stack) and stack[-1] == "(", len(stack) > 1 and stack[-2] == DQ, False, len(stack), list(frames)])
            here.redirect()
            here.target = False
            m = HEREDOC.match(line, k)
            k = m.end() - 1 if m else k + 1
        elif REDIRECTION.match(line, k):
            here.redirect()
            k = REDIRECTION.match(line, k).end() - 1
        elif c in ";&|":
            operator = re.compile(r"&&|\|\||\|&|.").match(line, k).group()
            start(operator in ("|", "|&"))
            k += len(operator) - 1
        elif c in " \t":
            space()
        else:
            here.put(c)
            dollar = c == DL
        k += 1
    if stack and stack[-1] != "(":
        frames[-1].put("\n", True)
    elif not joined:
        frames[-1].word = None
        if frames[-1].words:
            start()
    return marks


def group(commands, last):
    # #100: a loop or a group hands its heredoc or its pipe to each command in it.
    at = last.at
    names = [w for w, _ in last.words[:1]]
    depth = 0
    for i in range(at, len(commands)) if last.piped and {w for w, _ in last.words[:2]} & OPENING else ():
        words = [w for w, quote in commands[i].words if not quote]
        depth += sum(w in OPENING for w in words) - bool(CLOSING & set(words[:1]))
        if depth <= 0:
            return commands[at:i]
    if depth or last.end and not CLOSING & set(names):
        return commands[at:None if depth else last.end]
    for i in range(at, -1, -1) if CLOSING & set(names) else ():
        words = [w for w, quote in commands[i].words if not quote]
        depth += bool(CLOSING & set(words[:1])) - sum(w in OPENING for w in words)
        if depth <= 0:
            return commands[i:at]
    return commands[:at] if depth else []


def runs_piped(text):
    for part in re.split(r"\|&?", text)[1:]:
        words = re.sub(r"['\"\\(){}]", " ", re.split(r"[;&\n]", part.lstrip())[0]).split()
        if words[:1] and words[0][0] in DL + BT or any(os.path.basename(w) in RUNNERS for w in words):
            return True
    return False


def strip_heredocs(cmd):
    lines, out, i, stack, commands = cmd.split("\n"), [], 0, [], [Command()]
    frames, held = [commands[0]], []

    def result(rest=""):
        piped, past = [], 0
        for c in commands:
            if c.piped and c.at >= past:
                piped += [c, *group(commands, c)]
                past = piped[-1].at + 1
        if any(c.shell() or c.variable() for c in piped) or runs_piped(rest):
            return cmd
        # #100: a shell can run a body that a variable holds.
        uses = re.compile(r"\$\{?(" + "|".join(held or [r"\Z."]) + r")\b")
        if any((c.shell() and not c.script() or c.variable()) and any(uses.search(w) for w, _ in c.words) for c in commands) or uses.search(rest):
            return cmd
        return "\n".join(out + [rest] if rest else out)

    while i < len(lines):
        line, first = lines[i], len(commands)
        marks = operators(line, stack, frames, commands)
        if marks is None or marks and ((stack and stack[-1] != "(") or line.endswith(BS) or any(m[3] for m in marks)):
            return result("\n".join(lines[i:]))
        at, cuts = len(out), []
        out.append(line)
        i += 1
        for k, framed, in_dq, _, _, chain in marks:
            m = HEREDOC.match(line, k)
            if not m:
                return result("\n".join(lines[i:]))
            dash, end = m.group(1), m.group(2) or m.group(3) or m.group(4)
            j = i
            while j < len(lines) and (lines[j].lstrip("\t") if dash else lines[j]) != end:
                j += 1
            if j == len(lines):
                return result("\n".join(lines[i:]))
            if framed and (any(ln.lstrip("\t").startswith(end + ")") for ln in lines[i:j + 1])
                           or not in_dq and any(")" in ln for ln in lines[i:j])):
                return result("\n".join(lines[i:]))
            plain = [re.sub(r"\\.", "", ln) for ln in lines[i:j]]
            takers = chain + group(commands, chain[-1])
            feeds = any(c.shell() for c in takers + commands[first - 1:]) or any(c.variable() for c in takers + commands[chain[-1].at:])
            if feeds or m.group(4) and any(DL + "(" in ln or BT in ln for ln in plain):
                out += lines[i:j + 1]
            else:
                # #100: a removed body takes its marker with it, the right one of a line first.
                cuts.insert(0, (re.search(r"(?<![^\s;&|()])\d+$|$", line[:k]).start(), m.end()))
                held += [n[1] for c in chain for w, _ in c.words for n in [re.match(r"(\w+)\+?=.*\$\(", w, re.S)] if n]
                left = line
                for a, b in cuts:
                    left = left[:a] + left[b:]
                out[at] = left
            i = j + 1
    return result()


SHELL_WORDS = {"!", "{", "if", "then", "elif", "else", "do", "while", "until"}
# allow-comment: dependency, the characters a quoted string keeps literal that the shell reads as syntax elsewhere.
MASK = "$" + chr(96) + "{},*?[<>"

# #465: the substitutions scan() took out of the line: (source, text).
NESTED = 0x100000
BODIES = []
# #465: the marks that stand for a heredoc body, and the program name found inside a mark.
HEREDOCS, NAMES = set(), {}
MARK = re.compile(r"\$([\U00100000-\U0010ffff])")
OPENERS = SHELL_WORDS | {"time"}
WRAPPERS = {"sudo", "doas", "command", "builtin", "exec", "env", "timeout", "nice", "nohup", "time", "stdbuf", "caffeinate", "setsid",
            "noglob", "nocorrect", "coproc", "xargs"}
WRAPPER_VALUE = {"sudo": {"-u", "--user", "-g", "--group", "-C", "--close-from"},
                 "env": {"-u", "--unset", "-C", "--chdir", "-P", "-S", "--split-string"},
                 "nice": {"-n", "--adjustment"}, "timeout": {"-s", "--signal", "-k", "--kill-after"},
                 "doas": {"-u", "-C"}, "stdbuf": {"-i", "-o", "-e"}, "caffeinate": {"-t", "-w"},
                 "xargs": {"-I", "-n", "-P", "-L", "-s", "-E", "-d", "-J", "-R", "-S", "-a"}}
SUBST = re.compile(r"\$(?:\\\n)*\(")
PROCESS = re.compile(r"[<>]\(")
WORD = re.compile(r"(\w+|[!{])(?=[\s;&|()]|$)")
COMMENT = re.compile(r"#[^\n]*")
PIECE = re.compile(r"\\.?|\$\$|<<<|<<(-?)[ \t]*((?:\\.|'[^']*'|\"[^\"]*\"|[^\s;&|()<>\\'\"])+)|<<|.", re.S)
SINGLE = re.compile(r"'[^']*(?:'|$)")
ANSI = re.compile(r"'((?:[^'\\]|\\.)*)('|\\?\Z)", re.S)
TICKED = re.compile(r"((?:[^\\" + BT + r"]|\\.)*)(?:" + BT + r"|\\?\Z)", re.S)
ESCAPE = re.compile(r"\\(?:x([0-9a-fA-F]{1,2})|([0-7]{1,3})|u([0-9a-fA-F]{1,4})|U([0-9a-fA-F]{1,8})|([ntabefrv\\'\"]))")
ESCAPES = dict(zip("ntabefrv\\'\"", "\n\t\a\b\x1b\f\r\v\\'\""))


def put_mark(source, text, heredoc=False):
    n = len(BODIES)
    BODIES.append((source, text))
    NAMES.pop(n, None)
    (HEREDOCS.add if heredoc else HEREDOCS.discard)(n)
    return "$" + chr(NESTED + n)


def heredoc_body(word):
    m = MARK.fullmatch(word)
    return bool(m) and ord(m[1]) - NESTED in HEREDOCS


def ansi(m):
    # #465: $'...' as a single-quoted word; a decoded surrogate or a character the parser uses as a mark becomes ?.
    def decode(e):
        if e[5]:
            return ESCAPES[e[5]]
        n = int(e[1] or e[2] or e[3] or e[4], 8 if e[2] else 16)
        return "?" if 0xD800 <= n <= 0xF8FF or n >= 0x100000 else chr(n)

    return SQ + ESCAPE.sub(decode, m[1]).replace(SQ, "'\"'\"'") + (SQ if m[2] == SQ else "")


def ticks(cmd, i, more=""):
    m = TICKED.match(cmd, i + 1)
    return scan(re.sub(r"\\([\\$" + more + BT + "])", r"\1", m.group(1)))[0], m.end()


def quoted(cmd, i, end, dq=True):
    # #100: the inside of "...", ${...} or an unquoted heredoc (end is empty); each substitution becomes a mark.
    out = []
    while i < len(cmd):
        c, subst = cmd[i], SUBST.match(cmd, i)
        if c == "\\":
            n = cmd[i + 1:i + 2]
            if n != "\n":
                out.append(chr(0xE000 + MASK.index(n)) if n and n in "$" + BT else c + n)
            i += 2
        elif subst or c == BT:
            text, j = scan(cmd, subst.end(), True) if subst else ticks(cmd, i, '"' if dq else "")
            out.append(put_mark(cmd[i:j], text))
            i = j
        elif c == "{" and out[-1:] == ["$"] or c == '"' and end not in ('"', ""):
            text, i = quoted(cmd, i + 1, "}" if c == "{" else c, dq or c == '"')
            out.append(c + text)
        elif c == "'" and not dq:
            m = (ANSI if out[-1:] == ["$"] else SINGLE).match(cmd, i)
            out.append(m.group())
            i = m.end()
        else:
            out.append(c)
            i += 1
            if c == end:
                break
    return "".join(out), i


def scan(cmd, i=0, closing=False):
    # #100: (text, index past the closing ")"); cases: open case statements; start, fresh: a command, a word may begin.
    out, docs, cases, start, fresh, last, begin = [], [], 0, True, True, "", i
    while i < len(cmd):
        c, subst = cmd[i], SUBST.match(cmd, i) or PROCESS.match(cmd, i)
        if cmd.startswith("\\\n", i):
            i += 2
            continue
        piece = COMMENT if fresh and c == "#" else PIECE
        if fresh:
            w = WORD.match(cmd[i:i + 40].replace("\\\n", ""))
            if w:
                w = w[1]
                if w == "case" and start:
                    cases += 1
                elif w == "esac" and (start or last == "in") and cases:
                    cases -= 1
                start, last = w in OPENERS, w
            elif c not in " \t\n;&|()":
                start, last = False, ""
        if c == "{" and out[-1:] == ["$"] or c == '"':
            if c == '"' and out[-1:] == ["$"]:
                out.pop()
            text, i = quoted(cmd, i + 1, "}" if c == "{" else c, c == '"')
            out.append(c + text)
            fresh = False
        elif subst or c == BT:
            text, j = scan(cmd, subst.end(), True) if subst else ticks(cmd, i)
            out.append(put_mark(cmd[i:j], text))
            i, fresh = j, False
        elif c == "(":
            text, i = scan(cmd, i + 1, True)
            out.append("(" + text + ")")
            start, fresh = True, True
        elif c == ")":
            if closing and not cases:
                return "".join(out), i + 1
            out.append(c)
            i, start, fresh = i + 1, True, True
        elif c == "\n":
            out.append(";")
            line = cmd[begin:i]
            shell = docs and (re.search(r"\$\{?(SHELL|BASH)\b", line) or STRINGS & {os.path.basename(w) for w in SPLIT.split(line)})
            i += 1
            for dash, word, live in docs:
                # allow-comment: dependency, bash ends a heredoc in $( ) at EOF), on one line with the parenthesis.
                end = re.compile("^" + ("\t*" if dash else "") + re.escape(word) + (r"(?=\)|$)" if closing else "$"), re.M).search(cmd, i)
                if end or live and not closing:
                    body = cmd[i:end.start() if end else len(cmd)]
                    text = quoted(body, 0, "")[0] if live else body
                    if live and shell:
                        # #465: the shell the body feeds reads \$( and an escaped backtick as substitutions.
                        for c in "$" + BT:
                            text = text.replace(chr(0xE000 + MASK.index(c)), c)
                    out.append(put_mark(body, scan(text)[0], True) + ";")
                    i = end.end() + (cmd[end.end():end.end() + 1] != ")") if end else len(cmd)
            docs, start, fresh, begin = [], True, True, i
        else:
            dollar = c == "'" and out[-1:] == ["$"]
            m = ((ANSI if dollar else SINGLE) if c == "'" else piece).match(cmd, i)
            part = m.group()
            if c == "<" and m.group(2):
                docs.append((m.group(1), re.sub(r"\\(.)|['\"]", r"\1", m.group(2)), not re.search(r"['\"\\]", m.group(2))))
            if dollar:
                out.pop()
                out.append(ansi(m))
            elif piece is COMMENT:
                # #465: zsh runs a substitution in a comment of $(( )).
                out.append(quoted(re.sub(r"['\"\\]", "", part), 0, "")[0])
            else:
                out.append(part)
            i, start = m.end(), start or part in (";", "&", "|")
            fresh = part in (" ", "\t", ";", "&", "|", "<<", "<<<")
    return "".join(out), i


def nested(text, first=0):
    # #465: the bodies from the scan that began at mark number first; an older mark is checked where it was found.
    return [BODIES[ord(c) - NESTED] for c in text if ord(c) >= NESTED + first]


def mask_quoted(cmd):
    out, state, i = [], None, 0
    while i < len(cmd):
        c = cmd[i]
        if c == "\\" and state != "'":
            pair = cmd[i:i + 2]
            out.append(c + chr(0xE000 + MASK.index(pair[1])) if pair[1:] and pair[1] in "<>*?[" else pair)
            i += 2
            continue
        if c == "'" and state != '"':
            state = None if state else "'"
        elif c == '"' and state != "'":
            state = None if state else '"'
        elif state and c in MASK and not (state == '"' and c in "$" + chr(96)):
            c = chr(0xE000 + MASK.index(c))
        out.append(c)
        i += 1
    return "".join(out)


def literal(word):
    return "".join(MASK[ord(c) - 0xE000] if 0xE000 <= ord(c) < 0xE000 + len(MASK) else c for c in word)


def unmask(word):
    word = literal(word)
    while MARK.search(word):
        word = MARK.sub(lambda m: BODIES[ord(m.group(1)) - NESTED][0], word)
    return word


PUNCT = ";&|()"
SPECIAL = re.compile(r"[\s;()'\"\\" + BT + r"]|(?<![<>])[|&](?![<>])")
# allow-comment: dependency, the shell reads 2>&1, >&2, &>x and >|x as one redirect, not as separators.
REDIRECTS = {"&>>": chr(0xE101), "&>": chr(0xE102), ">&": chr(0xE100), ">|": chr(0xE103)}
REDIRECT = re.compile(r"(?<![\\&])(&>>|&>|>&|>\|)")


def keep_redirects(text):
    return REDIRECT.sub(lambda m: REDIRECTS[m.group(1)], text)


def restore_redirects(word):
    for op, c in REDIRECTS.items():
        word = word.replace(c, op)
    return word


def segments(cmd):
    # Yields each command with the operator that follows it. An operator with no
    # command before it, such as an opening (, comes with an empty one. No comment
    # syntax: a # must not hide the rest of the line from the guard.
    lex = shlex.shlex(keep_redirects(cmd), posix=True, punctuation_chars=PUNCT)
    lex.whitespace_split = True
    lex.commenters = ""
    seg = []
    for tok in lex:
        if tok and all(c in PUNCT for c in tok):
            yield seg, tok
            seg = []
        else:
            seg.append(restore_redirects(tok))
    if seg:
        yield seg, ""


def from_body(n):
    # #465: the program a substitution prints, read from the arguments of its commands: $(which git).
    if n not in NAMES:
        try:
            words = [w for seg, _ in segments(mask_quoted(BODIES[n][1])) for w in seg[1:]]
        except ValueError:
            words = []
        NAMES[n] = next((name for name in map(program, words) if name in STRINGS | {"git", "gh"}), "")
    return NAMES[n]


def program(word):
    # #465: the program a word names: its text without the marks, else what the substitutions print. $SHELL is sh.
    text = literal(word)
    if SHELL_NAME.fullmatch(text) and len(text.split()) == 1:
        return "sh"
    bare = os.path.basename(MARK.sub("", text))
    if bare:
        return bare
    return next(filter(None, (from_body(ord(c) - NESTED) for c in MARK.findall(text.rpartition("/")[2]))), "")


def command_index(seg):
    wrapper, duration, i = None, False, 0
    while i < len(seg):
        w = seg[i]
        if re.match(r"[A-Za-z_][A-Za-z0-9_]*=", w) or w in SHELL_WORDS:
            pass
        elif os.path.basename(w) in WRAPPERS:
            wrapper = os.path.basename(w)
            duration = wrapper == "timeout"
            if wrapper == "command" and seg[i + 1:i + 2] in (["-v"], ["-V"]):
                return None
        elif wrapper and w.startswith("-"):
            if w in WRAPPER_VALUE.get(wrapper, ()):
                i += 1
        elif duration:
            duration = False
        else:
            return i
        i += 1
    return None


def starts(words):
    # #465: the positions where a command of the segment begins.
    at = {command_index(words)} | {k + 1 for k, w in enumerate(words) if w in ("-exec", "-execdir", "-ok", "-okdir")}
    return {k for k in at if k is not None and k < len(words)}


def split_strings(seg):
    # allow-comment: dependency, env -S (--split-string) runs its value plus the words after it as one command.
    for e, w in enumerate(seg):
        if os.path.basename(w) == "env":
            c = command_index(seg[e:])
            for k in range(e + 1, len(seg) if c is None else e + c):
                m = re.fullmatch(r"(?:-[A-Za-z0-9]*?S|--s[a-z-]*)=?(.*)", seg[k], re.S)
                if m:
                    rest = seg[k + 1:]
                    value = m.group(1) or (rest.pop(0) if rest else "")
                    yield any(t.startswith(("-C", "--chdir")) for t in seg[e + 1:k]), value.replace("\\_", " ") + " " + shlex.join(rest)
                    return


def strings(seg):
    # #465: what a shell at a command position runs, as the shell reads it, with the marks of the substitutions it holds.
    words = [literal(w) for w in seg]
    for k in sorted(starts(words)):
        name, rest = program(seg[k]), words[k + 1:]
        if name in ("eval", "ssh") and rest:
            yield " ".join(rest)
        elif name in SHELLS | {"su"}:
            flag = False
            for w in rest:
                if re.fullmatch(r"[-+][A-Za-z]*c[A-Za-z]*", w):
                    flag = True
                elif flag and not w.startswith(("-", "+")):
                    yield w
                    break


def stand_in(m, runs):
    # #465: what the text rules of git-guard.sh read in place of a substitution.
    source = BODIES[ord(m.group(1)) - NESTED][0]
    if source[0] in "<>":
        return "/dev/fd/63"
    return "devloop.py" if runs and "devloop" in source else "$_"


def flat_word(word):
    if word and not SPECIAL.search(word):
        return word
    return SQ + re.sub(r"\s", " ", word.replace(SQ, "\u2019")) + SQ


def flat(text, first=0):
    try:
        segs = [seg for seg, _ in segments(mask_quoted(text))]
    except ValueError:
        segs = []
    lines = [MARK.sub("$_", literal(text))]
    for seg in segs:
        seg = [w for w in seg if not heredoc_body(w)]
        if not seg:
            continue
        words = [literal(w) for w in seg]
        at = starts(words)
        runs = any(n.startswith("python") or n in SHELLS | {"uv", "env"} for n in map(os.path.basename, words))
        shown = []
        for k, word in enumerate(words):
            name = program(word) if k in at and MARK.search(word) else ""
            if name not in STRINGS | {"git", "gh"}:
                name = MARK.sub(lambda m: stand_in(m, runs or k in at), word)
            shown.append(flat_word(name))
        lines.append(" ".join(shown))
        for line in [*strings(seg), *(line for _, line in split_strings(words))]:
            mark_count = len(BODIES)
            lines.append(flat(scan(line)[0], mark_count))
    return "\n".join(lines + [flat(inner, first) for _, inner in nested(text, first)])


if __name__ == "__main__":
    if sys.argv[1:] == ["--bodies"]:
        print(strip_heredocs(os.environ["CMD"]), end="")
    else:
        print(flat(scan(re.sub(r"[\U00100000-\U0010ffff]", "?", os.environ["CMD"]))[0]))
