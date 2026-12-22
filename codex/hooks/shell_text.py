# How the shell reads the command line of git-guard.sh: the heredoc pass and the scanner of git-guard.py.
# Run as python3 -I shell_text.py, with the env CMD (the command line).
# --bodies: prints CMD without the heredoc bodies that are text.
# --flat: prints CMD, continuations joined, new lines as ;, then each quoted substitution.
import os, re, sys

RUNNERS = {"sh", "bash", "zsh", "dash", "ksh", "eval", "ssh", "su", "source", ".", "xargs", "$SHELL"}
SQ, DQ, BS, BT, DL = chr(39), chr(34), chr(92), chr(96), chr(36)
NAME = r"([A-Za-z_][\w.-]*)"
HEREDOC = re.compile("<<(-?)[ \t]*(?:" + SQ + NAME + SQ + "|" + DQ + NAME + DQ + "|" + NAME + r")(?=$|[\s;&|()<>])")
UNMODELLED = (BT, DL + "{", "((", DL + "((")
PLAIN = re.compile(r"\$\{\w+\}")
# #100: words and redirections that can stand before a command word.
LEADS = re.compile(r"[A-Za-z_]\w*=.*|[{!]|if|then|do|else|elif|while|until|time|command|builtin|\d*[<>].*")


def operators(line, stack):
    marks, k, dollar = [], 0, False
    while k < len(line):
        c, top, was_dollar, dollar = line[k], stack[-1] if stack else "", dollar, False
        if top in (SQ, DL + SQ):
            if c == BS and top == DL + SQ:
                k += 1
            elif c == SQ:
                stack.pop()
        elif c == BS:
            k += 1
        elif PLAIN.match(line, k):
            k = PLAIN.match(line, k).end() - 1
        elif line.startswith(UNMODELLED, k):
            return None
        elif top == DQ:
            if c == DQ:
                stack.pop()
            elif line.startswith(DL + "(", k):
                stack.append("(")
                k += 1
        elif c == "#" and (k == 0 or line[k - 1] in " \t;&|()"):
            break
        elif c in (SQ, DQ):
            stack.append(DL + SQ if c == SQ and was_dollar else c)
        elif c == "(":
            stack.append("(")
        elif c == ")":
            if top != "(":
                return None
            stack.pop()
            for mark in marks:
                mark[3] = mark[3] or mark[4] > len(stack)
        elif line.startswith("<<<", k):
            k += 2
        elif line.startswith("<<", k):
            marks.append([k, bool(stack) and stack[-1] == "(", len(stack) > 1 and stack[-2] == DQ, False, len(stack)])
            k += 1
        else:
            dollar = c == DL
        k += 1
    return marks


def runs(word):
    return os.path.basename(word.replace(SQ, "").replace(DQ, "")) in RUNNERS


def feeds_shell(line):
    # #100: the . builtin counts only as a command word, in git add . it is a path.
    for segment in re.split(r"[;&|()]+", line):
        lead = True
        for word in segment.split():
            if runs(word) and (lead or word.strip(SQ + DQ) != "."):
                return True
            lead = lead and bool(LEADS.fullmatch(word))
    return False


def strip_heredocs(cmd):
    lines, out, i, stack = cmd.split("\n"), [], 0, []
    while i < len(lines):
        line = lines[i]
        marks = operators(line, stack)
        if marks is None or marks and ((stack and stack[-1] != "(") or line.endswith(BS) or any(m[3] for m in marks)):
            return "\n".join(out + lines[i:])
        at, cuts = len(out), []
        out.append(line)
        i += 1
        feeds = feeds_shell(line)
        for k, framed, in_dq, _, _ in marks:
            m = HEREDOC.match(line, k)
            if not m:
                return "\n".join(out + lines[i:])
            dash, end = m.group(1), m.group(2) or m.group(3) or m.group(4)
            j = i
            while j < len(lines) and (lines[j].lstrip("\t") if dash else lines[j]) != end:
                j += 1
            if j == len(lines):
                return "\n".join(out + lines[i:])
            if framed and (any(ln.lstrip("\t").startswith(end + ")") for ln in lines[i:j + 1])
                           or not in_dq and any(")" in ln for ln in lines[i:j])):
                return "\n".join(out + lines[i:])
            plain = [re.sub(r"\\.", "", ln) for ln in lines[i:j]]
            if feeds or m.group(4) and any(DL + "(" in ln or BT in ln for ln in plain):
                out += lines[i:j + 1]
            else:
                # #100: a removed body takes its marker with it, the right one of a line first.
                cuts.insert(0, m.span())
                left = line
                for a, b in cuts:
                    left = left[:a] + left[b:]
                out[at] = left
            i = j + 1
    text = "\n".join(out)
    sinks = re.split(r"(?<!\|)\|(?!\|)", text)[1:]
    return cmd if any(runs(w) for sink in sinks for w in sink.replace("(", " ").replace("{", " ").split()[:1]) else text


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
