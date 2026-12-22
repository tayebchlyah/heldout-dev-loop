# How the shell reads the command line of git-guard.sh: the heredoc pass and the scanner of git-guard.py.
# Run as python3 -I shell_text.py, with the env CMD (the command line).
# --bodies: prints CMD without the heredoc bodies that are text.
# --flat: prints CMD, continuations joined, new lines as ;, then each quoted substitution.
import os, re, sys

SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
RUNNERS = SHELLS | {"eval", "ssh", "su", "source", "xargs"}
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

# #100: the substitutions scan() took out of quotes: (source, text).
NESTED = 0x100000
BODIES = []
MARK = re.compile(r"\$([\U00100000-\U0010ffff])")
OPENERS = SHELL_WORDS | {"time"}
SUBST = re.compile(r"\$(?:\\\n)*\(")
WORD = re.compile(r"(\w+|[!{])(?=[\s;&|()]|$)")
COMMENT = re.compile(r"#[^\n]*")
PIECE = re.compile(r"\\.?|\$\$|<<<|<<(-?)[ \t]*((?:\\.|'[^']*'|\"[^\"]*\"|[^\s;&|()<>\\'\"])+)|<<|.", re.S)
SINGLE = re.compile(r"'[^']*(?:'|$)")
ANSI = re.compile(r"'(?:[^'\\]|\\.)*(?:'|\\?\Z)", re.S)
TICKED = re.compile(r"((?:[^\\" + BT + r"]|\\.)*)(?:" + BT + r"|\\?\Z)", re.S)


def ticks(cmd, i, more=""):
    m = TICKED.match(cmd, i + 1)
    return scan(re.sub(r"\\([\\$" + more + BT + "])", r"\1", m.group(1)))[0], m.end()


def quoted(cmd, i, end, dq=True):
    # #100: the inside of "..." or ${...}; each substitution becomes a mark.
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
            BODIES.append((cmd[i:j], text))
            out.append("$" + chr(NESTED + len(BODIES) - 1))
            i = j
        elif c == "{" and out[-1:] == ["$"] or c == '"' != end:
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
    out, docs, cases, start, fresh, last = [], [], 0, True, True, ""
    while i < len(cmd):
        c, subst = cmd[i], SUBST.match(cmd, i)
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
            text, i = quoted(cmd, i + 1, "}" if c == "{" else c, c == '"')
            out.append(c + text)
            fresh = False
        elif subst or c == "(":
            text, i = scan(cmd, subst.end() if subst else i + 1, True)
            out.append(("$(" if subst else "(") + text + ")")
            start, fresh = start or not subst, not subst
        elif c == BT:
            text, i = ticks(cmd, i)
            out.append(BT + text + BT)
            fresh = False
        elif c == ")":
            if closing and not cases:
                return "".join(out), i + 1
            out.append(c)
            i, start, fresh = i + 1, True, True
        elif c == "\n":
            out.append(";")
            i += 1
            for dash, word in docs:
                end = re.compile("^" + ("\t*" if dash else "") + re.escape(word) + "$", re.M).search(cmd, i)
                if end:
                    out.append(scan(cmd[i:end.start()])[0] + ";")
                    i = end.end() + 1
            docs, start, fresh = [], True, True
        else:
            m = ((ANSI if out[-1:] == ["$"] else SINGLE) if c == "'" else piece).match(cmd, i)
            part = m.group()
            if c == "<" and m.group(2):
                docs.append((m.group(1), re.sub(r"\\(.)|['\"]", r"\1", m.group(2))))
            out.append(re.sub(r"['\"\\]", "", part) if piece is COMMENT else part)
            i, start = m.end(), start or part in (";", "&", "|")
            fresh = part in (" ", "\t", ";", "&", "|", "<<", "<<<")
    return "".join(out), i


def nested(text):
    return [BODIES[ord(c) - NESTED] for c in text if ord(c) >= NESTED]


def flat(text):
    return "\n".join([unmask(text), *(flat(inner) for _, inner in nested(text))])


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


def unmask(word):
    word = "".join(MASK[ord(c) - 0xE000] if 0xE000 <= ord(c) < 0xE000 + len(MASK) else c for c in word)
    return MARK.sub(lambda m: BODIES[ord(m.group(1)) - NESTED][0], word)


if __name__ == "__main__":
    if sys.argv[1:] == ["--bodies"]:
        print(strip_heredocs(os.environ["CMD"]), end="")
    else:
        print(flat(scan(re.sub(r"[\U00100000-\U0010ffff]", "?", os.environ["CMD"]))[0]))
