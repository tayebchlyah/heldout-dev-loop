"""`devloop.py board`: write the status notes of this machine from local state (spec D6 to D14, D18)."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Callable

import autonomy  # the scripts folder, on sys.path wherever the board package loads
import release_rulings
from notes_path import main_ref
from status import cherry, detect_feature, has_glossary, rebasing

from . import sources, state, store

TIME = "%Y-%m-%dT%H:%M:%SZ"
STOP_WAITING = {2: "approve the spec", 3: "reply in the session", 4: "reply in the session",
                5: "reply in the session", 6: "reply in the session", 7: "review the PR"}
SHIPPED_KEPT = 5
QUEUE, CLAIMS, FEATURES = "board-events.jsonl", "board-claims.json", "board-features.json"
TEMPLATE = Path(__file__).with_name("board-note.md")


@dataclass(frozen=True)
class Context:
    """The values every note of one run shares."""
    dl: ModuleType
    repo: Path
    notes: Path
    folder: Path
    state: Path
    state_fd: int  # #239: the state folder, opened once; every state file goes through it.
    machine: dict
    project: str
    data: dict  # D1: the board state, loaded under the lock, saved once before it is released.
    claude: Path  # D10: the Claude config folder that holds the native task lists.
    shipped_kept: int
    github: str  # D3 of #319: `https://github.com/<o>/<r>` from the origin remote, else "".


def skip(reason: str, feature: str | None = None) -> dict:
    return {"feature": feature, "reason": reason}


def inside(path: Path, root: Path) -> bool:
    a, b = str(path), str(root)
    if sys.platform == "darwin":
        a, b = a.casefold(), b.casefold()
    return a == b or a.startswith(b.rstrip("/") + "/")


def worktrees(dl: ModuleType, repo: Path) -> dict[Path, str | None]:
    """Each worktree path, resolved, to the slug of its branch `<prefix>/<slug>` (or of its rebase), else None."""
    found: dict[Path, str | None] = {}
    path: Path | None = None
    for line in (dl.git(repo, "worktree", "list", "--porcelain") or "").splitlines():
        if line.startswith("worktree "):
            path = Path(line[len("worktree "):]).resolve()
            found[path] = None
        elif path is None:
            continue
        elif line.startswith("branch refs/heads/") and "/" in line[len("branch refs/heads/"):]:
            found[path] = line.rsplit("/", 1)[1].lower()
        elif line == "detached" and "/" in (rebasing(path) or ""):
            found[path] = (rebasing(path) or "").rsplit("/", 1)[1].lower()
    return found


def read_slugs(dir_fd: int, name: str) -> list[str]:
    try:
        claims = json.loads(store.read_regular(dir_fd, name) or "")
    except ValueError:
        return []
    return [c for c in claims if isinstance(c, str)] if isinstance(claims, list) else []


def section(text: str, heading: str) -> str:
    found = re.search(rf"^## {heading}[ \t]*$(.*?)(?=^#{{1,2}} |\Z)", text, re.MULTILINE | re.DOTALL)
    return found.group(1).strip() if found else ""


def iso(stamp: float) -> str:
    return time.strftime(TIME, time.gmtime(stamp))


def tasks(plan: str | None, ledger: Path | None, saved: dict, now: str, stage: int, doing: set[int],
          briefs: set[int], done_time: Callable[[int, str], str | None]) -> list[dict]:
    """D7, D9, D14: plan headings, done from the ledger `complete` lines, doing from the native list (`doing`) plus
    each briefed task before one of them (in review), else the first task with a brief (SDD may write every brief
    up front), else at Stage 5 the first task not done. `saved`: the task times of the state entry, by `str(n)`;
    `done_time(n, line)`: the file time of a done task, else None. A saved start is never changed. Else a task in the
    native list's doing set starts `now` (hooks run on each TaskUpdate), else the brief birth time, raised to the
    previous task's done time when the brief is older (briefs written up front), else `now` for an active task, else
    the previous done time."""
    if plan is None:
        return []
    titles: dict[int, str] = {}
    for n, title in re.findall(r"^#{2,3} Task (\d+)\b[:.]?\s*(.*)$", plan, re.MULTILINE):
        titles.setdefault(int(n), title.strip())
    complete: dict[int, str] = {}
    if ledger is not None and ledger.is_file():
        for line in re.findall(r"^Task \d+: complete.*$", ledger.read_text(), re.MULTILINE):
            complete.setdefault(int(line.split(":", 1)[0][len("Task "):]), line)
    active = {n for n in titles if n not in complete and n in doing}
    if active:  # A briefed task before a doing one is still open (in review): doing too.
        active |= {n for n in titles if n not in complete and n in briefs and n < max(active)}
    else:
        pool = {n for n in titles if n not in complete and n in briefs}
        if not pool and stage == 5:
            pool = {n for n in titles if n not in complete}
        active = {min(pool)} if pool else set()
    out: list[dict] = []
    previous_done = None
    for n in sorted(titles):
        seen = saved.get(str(n))
        seen = seen if isinstance(seen, dict) else {}
        task: dict = {"n": n, "title": titles[n], "state": "todo"}
        if n in complete or n in active:
            brief = sources.birth(ledger.parent / f"task-{n}-brief.md") if ledger is not None else None
            briefed = iso(brief) if brief is not None else None
            started = seen.get("started")
            if not started:
                if n in doing and n not in complete:
                    started = now
                elif briefed:
                    started = max(briefed, previous_done) if previous_done else briefed
                else:
                    started = now if n in active else previous_done
            if started:
                task["started"] = started
            if n in complete:
                task.update(state="done", done=seen.get("done") or done_time(n, complete[n]) or now)
            else:
                task["state"] = "doing"
        previous_done = task.get("done")
        out.append(task)
    return out


def log_decisions(text: str) -> list[str]:
    """Each `decision` row of the decision log as `<Decision>: <Why>`, `Risk: ` on a risk row."""
    return [("Risk: " if r["risk"] == "risk" else "") + f"{r['decision']}: {r['why']}"
            for r in autonomy.log_rows(text) if r["kind"] == "decision"]


def merge(ctx: Context, entry: dict, slug: str, found: dict, spec: Path | None, now: str, waiting: str) -> dict:
    """The new status note of one feature from its detect result, its spec, plan and ledger, and its state entry
    (Board Robustness D1: never from the old note). `updated` is the caller's."""
    stage: int = found["stage"]
    times = dict(entry["stage_times"]) if isinstance(entry.get("stage_times"), dict) else {}
    seen_late = any(k.isdigit() and int(k) >= 3 for k in times)  # D18: a run already saw Stage 3 or later
    text = (ctx.dl.read_note(ctx.notes, spec) or b"").decode() if spec else ""
    front = ctx.dl.parse_frontmatter(text)
    title = re.search(r"^# (.+)$", text, re.MULTILINE)
    goal = re.split(r"\n\s*\n", section(text, "Goal"))[0]
    assumptions = [a.strip() for a in re.findall(r"^[-*] (.+)$", section(text, "Assumptions"), re.MULTILINE)]
    baseline = entry["assumptions_baseline"] if isinstance(entry.get("assumptions_baseline"), list) else []
    if stage >= 3 and not seen_late:
        baseline = assumptions
    plan = ctx.dl.find_plan(ctx.notes, spec) if spec else None
    worktree = found["worktree"]
    plan_text = (ctx.dl.read_note(ctx.notes, plan) or b"").decode() if plan else None  # #239: read once, no link followed.
    ledger = ctx.dl.ledger(Path(worktree), plan) if plan and worktree else None
    saved = entry["tasks"] if isinstance(entry.get("tasks"), dict) else {}

    def done_time(n: int, line: str) -> str | None:
        """D7: the tests log time, else the commit time of the `complete` line."""
        at = sources.mtime(ledger.parent / f"task-{n}-tests.log") if ledger is not None else None
        if at is None and worktree:
            at = sources.commit_time(ctx.dl, Path(worktree), line)
        return iso(at) if at is not None else None

    doing = sources.native_doing(ctx.claude, state.session_of(ctx.data, slug))
    task_list = tasks(plan_text, ledger, saved, now, stage, doing, sources.briefs(ledger.parent) if ledger else set(),
                      done_time)
    # D6: each stage time is set once. Stage 5: the ledger birth time, none while the ledger is missing (a Track S
    # feature has no ledger: its first run time). Stage 6: the latest task done time once all tasks are done.
    if stage >= 5 and "5" not in times:
        born = sources.birth(ledger) if ledger else None
        if born is not None:
            times["5"] = iso(born)
        elif stage == 6 or (plan is None and stage == 5):
            times["5"] = now
    if stage >= 6 and "6" not in times and task_list and all(t["state"] == "done" for t in task_list):
        times["6"] = max(t["done"] for t in task_list)
    if stage != 5:
        times.setdefault(str(stage), now)
    # A1: a Track S branch with commits ahead records its last commit, so a ship is seen once the branch is gone.
    head = ctx.dl.git(Path(worktree), "rev-parse", "HEAD") if spec is None and worktree and stage in (6, 7) else None
    log = text
    if spec is None and worktree:  # Track S: the log lives in the worktree git dir.
        git_dir = ctx.dl.git(Path(worktree), "rev-parse", "--absolute-git-dir")
        data = ctx.dl.read_below(Path(git_dir), "dev-loop", "decisions.md") if git_dir else None  # #239: no link followed.
        log = (data or b"").decode()
    return {
        "type": "dev-loop-status",
        "schema": 1,
        "project": ctx.project,
        "feature": slug,
        "title": title.group(1).strip() if title else slug,
        "description": " ".join(line.strip() for line in goal.splitlines()),
        "machine_id": ctx.machine["id"],
        "owner": ctx.machine["owner"],
        "machine": ctx.machine["machine"],
        "track": found["track"] or "",
        "acceptance": front.get("acceptance", "").lower() if spec else "",
        "issue": sources.issue(front.get("issue") if spec else None, slug),
        "pr": sources.pull_request(ctx.dl, Path(worktree)) if worktree else None,
        "repo": ctx.github,
        "stage": stage,
        "stage_times": times,
        "tasks": task_list,
        "waiting": waiting,
        "decisions": ([a for a in assumptions if a not in baseline] if stage >= 3 or seen_late else []) + log_decisions(log),
        "assumptions_baseline": baseline,
        **({"head": head} if head else {}),
        "shipped_at": "",
        "shipped_kept": ctx.shipped_kept,
        "backfilled": bool(entry.get("backfilled")),
        "updated": "",
    }


def remembered_tasks(entry: dict, task_list: list[dict]) -> dict:
    """D7: the saved task times with this run's times merged in, so a heading removed then restored keeps its times."""
    saved = entry.get("tasks")
    merged = {n: dict(t) for n, t in saved.items() if isinstance(t, dict)} if isinstance(saved, dict) else {}
    for t in task_list:
        times = {k: t[k] for k in ("started", "done") if k in t}
        if times:
            merged[str(t["n"])] = {**merged.get(str(t["n"]), {}), **times}
    return merged


def remember(entry: dict, fields: dict) -> None:
    """D1: keep in the state entry the values a later run must not read back from the note."""
    entry.update(stage_times=fields["stage_times"], assumptions_baseline=fields["assumptions_baseline"],
                 waiting=fields["waiting"], backfilled=fields["backfilled"],
                 tasks=remembered_tasks(entry, fields["tasks"]))
    if "head" in fields:
        entry["head"] = fields["head"]
    entry["fields_digest"] = state.digest(fields)


def evicted(dl: ModuleType, notes: Path) -> bool:
    if any((notes / dl.FEATURES).glob("*/.Spec.md.icloud")):
        return True
    return "specs" in dl.old_layout(notes) and any((notes / "specs").glob(".*.icloud"))


def run(dl: ModuleType, repo: Path, notes: Path, home: Path, *, event: str | None, hook_cwd: Path | None,
        hook_session: str | None, claim: str | None, hook_agent: str | None = None,
        hook_transcript: str | None = None, notes_refused: bool = False) -> tuple[int, dict]:
    payload: dict = {"notes": [], "removed": [], "board_note": None, "skipped": []}
    top = dl.git(repo, "rev-parse", "--show-toplevel")
    if top is None or not (Path(top) / "dev-loop.json").is_file():
        payload["skipped"].append(skip("no-dev-loop"))
        return 0, payload
    # Stage 0 (the conditions of `detect`, without its scan of every spec): no HEAD, or no glossary.
    glossary = has_glossary(Path(top))
    if dl.git(repo, "rev-parse", "HEAD") is None or not glossary:
        payload["skipped"].append(skip("stage-0"))
        return 0, payload
    common = Path(dl.git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    state_dir = common / "dev-loop"
    now = time.strftime(TIME, time.gmtime())
    if reason := state.unsafe(state_dir):  # #239: a run writes no state file through a link.
        payload["skipped"].append(skip(reason))
        return 0, payload
    if evicted(dl, notes):
        payload["skipped"].append(skip("placeholder"))
        state.save_last_run(state_dir, now, payload["skipped"])
        return 0, payload
    specs = dict(dl.specs(notes))
    claim = claim.lower() if claim else None
    if claim and claim not in specs:
        folder = notes / dl.FEATURES
        skipped = folder.is_symlink() or any(p.is_symlink() for p in [*folder.glob("*"), *folder.glob("*/Spec.md")])
        return 1, {"error": f"no spec for {claim} in {folder}" + (" (a linked spec or folder is skipped)" if skipped else "")}

    trees = worktrees(dl, repo)
    notes_real = notes.resolve()
    if notes_refused or any(inside(notes_real, root) for root in [*trees, common]):
        payload["skipped"].append(skip("notes-in-repo"))
        state.save_last_run(state_dir, now, payload["skipped"])
        return 0, payload
    state_dir.mkdir(parents=True, exist_ok=True)
    state_fd, reason = state.open_dir(state_dir)  # #239: opened once; a folder swapped for a link later is not followed.
    if state_fd is None:
        payload["skipped"].append(skip(reason))
        return 0, payload
    lock_fd = store.open_regular(state_fd, "board.lock", os.O_RDWR | os.O_APPEND | os.O_CREAT)
    if lock_fd is None:  # #239: a link or a FIFO at the lock.
        os.close(state_fd)
        payload["skipped"].append(skip("state-link"))
        return 0, payload
    fds = contextlib.ExitStack()
    fds.callback(os.close, state_fd)
    with fds, os.fdopen(lock_fd, "a+") as lock:
        # DEVLOOP_TEST_CLAIM_WAIT: tests only, a shorter D7 claim wait than the spec's 10 s.
        if not take(lock, float(os.environ.get("DEVLOOP_TEST_CLAIM_WAIT") or 10) if claim else 0):
            if claim:  # D7: a claim is never dropped silently.
                return 1, {"error": "board lock busy, claim not saved"}
            # D2, D13: the lock holder applies it; a run without an event queues `null`, a refresh.
            line = json.dumps({"event": event, "cwd": str(hook_cwd or repo), "session_id": hook_session,
                               "agent_id": hook_agent, "transcript_path": hook_transcript, "at": time.strftime(TIME, time.gmtime())})
            fd = store.open_regular(state_fd, QUEUE, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
            if fd is not None:  # #239: a link or a FIFO at the queue: nothing is written.
                with os.fdopen(fd, "a") as handle:
                    handle.write(line + "\n")
            payload["skipped"].append(skip("busy"))
            return 0, payload
        found: dict[str, dict] = {}

        def detect(slug: str) -> dict:
            if slug not in found:
                found[slug] = detect_feature(repo, slug, notes)
            return found[slug]

        def refresh(first: bool) -> tuple[dict, dict, list[str]]:
            """D13: each pass reads git, the specs and the worktrees again. D10: claims. A claim goes when its
            feature has a worktree here, ships, or has no spec."""
            dl.cache_git()
            found.clear()
            pass_specs = dict(dl.specs(notes)) if not first else specs
            pass_trees = worktrees(dl, repo) if not first else trees
            tree_slugs = [s for s in dict.fromkeys(pass_trees.values()) if s]
            old_claims = read_slugs(state_fd, CLAIMS)
            pass_claims = [c for c in dict.fromkeys([*old_claims, claim] if first and claim else old_claims)
                           if c not in tree_slugs and c in pass_specs and detect(c)["stage"] != "shipped"]
            if pass_claims != old_claims:
                store.write_in(state_fd, CLAIMS, json.dumps(pass_claims) + "\n")
            return pass_specs, pass_trees, pass_claims

        specs, trees, claims = refresh(True)
        folder = notes_real / dl.BOARD
        if folder.is_symlink():
            payload["skipped"].append(skip("link"))
            state.save_last_run(state_dir, now, payload["skipped"])
            return 0, payload
        folder.mkdir(exist_ok=True)
        if (folder / dl.BOARD_FEATURES).is_symlink():
            payload["skipped"].append(skip("link"))
            state.save_last_run(state_dir, now, payload["skipped"])
            return 0, payload
        (folder / dl.BOARD_FEATURES).mkdir(exist_ok=True)
        events = [*drain(state_fd, QUEUE),
                  *([(event, hook_cwd.resolve(), hook_session, hook_agent, hook_transcript)] if event and hook_cwd else [])]
        claude = dl.claude_home(os.environ, home)
        ctx = Context(dl, repo, notes, folder, state_dir, state_fd, store.load_machine(home), store.project_name(repo),
                      state.load(state_dir, state_fd), claude, shipped_kept(dl, repo),
                      sources.github_repo(dl.git(repo, "remote", "get-url", "origin")))
        while True:
            write(ctx, specs, trees, claims, detect, payload, events)
            if evicted(dl, notes):
                # D5: a spec evicted during this write would drop claims and notes in a catch-up pass. The queue
                # waits for a run that sees every spec.
                payload["skipped"].append(skip("placeholder"))
                break
            events = drain(state_fd, QUEUE)  # D2: events queued during this write.
            if not events:
                break
            specs, trees, claims = refresh(False)
        # A catch-up pass sees the per-feature skips of the passes before it: each one once, in order.
        payload["skipped"] = [dict(k) for k in dict.fromkeys(tuple(s.items()) for s in payload["skipped"])]
        ctx.data["last_run"] = {"at": now, "skipped": payload["skipped"]}
        state.save(state_dir, ctx.data, state_fd)
        payload["notes"] = list(dict.fromkeys(payload["notes"]))
        board_note(template_kit(Path(top)), folder, payload)
    return 0, payload


def merged_head(ctx: Context, fields: dict, found: dict) -> bool:
    """A1: a Track S note whose branch is gone (Stage 1) and whose `head` has no + line in `git cherry origin/main`."""
    head = fields.get("head")
    if found["stage"] != 1 or not isinstance(head, str) or not re.fullmatch(r"[0-9a-f]{40,64}", head):
        return False
    lines = cherry(ctx.repo, head)
    return lines is not None and not any(line.startswith("+") for line in lines)


def take(lock, wait: float) -> bool:
    """Flock `lock`, retrying for up to `wait` seconds."""
    end = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= end:
                return False
            time.sleep(0.1)


def drain(dir_fd: int, name: str) -> list[tuple[str | None, Path, str | None, str | None, str | None]]:
    """The queued events in order, as (event, resolved cwd, session_id, agent_id, transcript_path); the queue file
    `name` of the folder `dir_fd` is deleted. Bad lines are dropped."""
    taken = f".{name}.{os.getpid()}.drain"
    try:
        os.replace(name, taken, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)  # An append after the rename lands in a new queue file.
    except FileNotFoundError:
        return []
    fd = store.open_regular(dir_fd, taken, os.O_RDONLY)  # #239: a queue swapped for a link or a FIFO is dropped unread.
    if fd is None:
        text = ""
    else:
        with os.fdopen(fd) as handle:
            text = handle.read()
    os.unlink(taken, dir_fd=dir_fd)
    events = []
    for line in text.splitlines():
        try:
            item = json.loads(line)
            session, agent, log = item.get("session_id"), item.get("agent_id"), item.get("transcript_path")
            events.append((None if item["event"] is None else str(item["event"]), Path(str(item["cwd"])).resolve(),
                           session if isinstance(session, str) and session else None,
                           agent if isinstance(agent, str) and agent else None,
                           log if isinstance(log, str) and log else None))
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    return events


def shipped_kept(dl: ModuleType, repo: Path) -> int:
    """#230: `board.shipped_kept` of `dev-loop.json` on the main ref when it is a whole number of 0 or more, else 5."""
    ref = main_ref(repo)
    if not ref:
        return SHIPPED_KEPT
    try:
        value = json.loads(dl.git(repo, "show", f"{ref}:dev-loop.json") or "")["board"]["shipped_kept"]
    except (ValueError, KeyError, TypeError):
        return SHIPPED_KEPT
    return value if type(value) is int and value >= 0 else SHIPPED_KEPT


def kit_version(top: Path) -> str:
    """The `version` of `.dev-loop/MANIFEST.json` when it is a version (#119), else "0.0.0"."""
    try:
        version = str(json.loads((top / ".dev-loop" / "MANIFEST.json").read_text())["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return "0.0.0"
    return version if re.fullmatch(release_rulings.VERSION, version) else "0.0.0"


def template_kit(top: Path) -> Path:
    """#372: the checkout of the installed kit copy that holds the template, else `top` (a run from the source tree)."""
    return TEMPLATE.parents[5] if TEMPLATE.parents[4].name == ".agents" else top


def board_text(kit: str) -> str:
    """`Dev Loop Board.md` as the kit template renders it for version `kit`."""
    text = TEMPLATE.read_text().replace("/*VERSION*/", kit, 1)
    return text.replace("/*RENDER_JS*/", TEMPLATE.with_name("render.js").read_text().rstrip("\n"), 1)


def board_note(top: Path, folder: Path, payload: dict) -> None:
    """D24: write `Dev Loop Board.md` when it is missing or its frontmatter version is older than the kit version."""
    kit = kit_version(top)
    path = folder / store.BOARD_NOTE
    if path.is_file() and not path.is_symlink():
        have = (store.read_note(path) or {}).get("version")
        if have is not None and store.version_key(have) >= store.version_key(kit):
            payload["board_note"] = str(path)
            return
    try:
        store.write_file(folder, store.BOARD_NOTE, board_text(kit))
    except store.LinkError:
        payload["skipped"].append(skip("link"))
        return
    payload["board_note"] = str(path)


def write(ctx: Context, specs: dict[str, Path], trees: dict[Path, str | None], claims: list[str], detect,
          payload: dict, events: list[tuple[str | None, Path, str | None, str | None]]) -> None:
    stamp = time.time()
    now = time.strftime(TIME, time.gmtime(stamp))
    board, machine, project = ctx.folder, ctx.machine, ctx.project
    folder = board / ctx.dl.BOARD_FEATURES
    tree_slugs = [s for s in dict.fromkeys(trees.values()) if s]

    def scope(cwd: Path) -> tuple[str | None, list[str]]:
        """PB-D16: the feature of the deepest worktree holding the cwd, and the features an event there scopes: that
        feature, else the claims for the main worktree."""
        holders = [root for root in trees if inside(cwd, root)]
        if not holders:
            return None, []
        root = max(holders, key=lambda r: len(str(r)))
        slug = trees[root]
        return slug, [slug] if slug else claims if root == next(iter(trees)) else []

    scoped: list[tuple[str, list[str]]] = []
    for event, cwd, session, agent, log in events:
        if event is None:  # D13: a refresh, no scope and no session mapping.
            continue
        # A Stop while a subagent of the session runs (SubagentStart seen, no SubagentStop): the session waits for
        # it, not for the user. A subagent runs while its transcript moved in the last AGENT_IDLE_MINUTES.
        if event == "subagent-start":
            state.agent_started(ctx.data, session, agent, now, stamp, log)
        elif event == "subagent-stop":
            state.agent_stopped(ctx.data, session, agent)
        elif event == "stop" and state.running_agents(ctx.data, session, stamp):
            event = "stop-busy"
        # D12: an event in a feature worktree maps its session to that feature (the latest such event wins, so
        # PB-O22 holds for one session in two worktrees); a mapped event elsewhere scopes the mapped feature.
        tree, features = scope(cwd)
        if mapped := tree or state.feature_of(ctx.data, session):
            state.map_session(ctx.data, session, mapped, now)
        scoped.append((event, [mapped] if mapped else features))

    # D9: the write set. `kept` holds every feature whose own note must stay: written or skipped.
    kept: set[str] = set()
    for slug in dict.fromkeys([*tree_slugs, *claims]):
        result = detect(slug)
        stage = result["stage"]
        if stage == "rebase":
            payload["skipped"].append(skip("rebase", slug))
            kept.add(slug)
            continue
        if stage == "shipped" or stage == 0:
            continue
        name = store.note_name(machine["id"], project, slug)
        path = folder / name
        kept.add(slug)
        if path.is_symlink():
            payload["skipped"].append(skip("link", slug))
            continue
        if not path.exists() and (folder / f".{name}.icloud").exists():
            payload["skipped"].append(skip("placeholder", slug))
            continue
        # D3: an own name that parses with another machine_id stays unchanged; one that does not parse is written
        # again from the state.
        owner = store.ownership(path, machine["id"]) if path.exists() else None
        if owner == "foreign":
            payload["skipped"].append(skip("foreign", slug))
            continue
        old = store.read_note(path) if owner == "own" else None
        new_entry = slug not in ctx.data["features"]
        entry = state.entry(ctx.data, slug)
        seeded = new_entry and old is not None
        if new_entry and old is not None:
            state.seed(entry, old)  # D2: the first run of the new kit copies the old note's values.
        elif new_entry:
            entry["backfilled"] = stage >= 5  # D8
        if entry.get("shipped_at") or (old and old.get("shipped_at")):
            continue  # D12: a shipped note is never rewritten.
        waiting = str(entry.get("waiting") or "")
        if slug in claims and stage == 3 and result["worktree"] is None:
            waiting = "start Delivery"
        else:
            if waiting == "start Delivery":  # D6: its condition no longer holds.
                waiting = ""
            for event, features in scoped:
                if slug in features and event == "stop":
                    waiting = STOP_WAITING.get(stage, waiting)
                elif slug in features and event in ("prompt", "session-start", "post-tool", "stop-busy"):
                    waiting = ""
        fields = merge(ctx, entry, slug, result, specs.get(slug), now, waiting)
        before = {k: v for k, v in entry.items() if k != "updated"}
        remember(entry, fields)
        # D1: `updated` moves only when a board value changes (the entry, with the digest of the other note fields),
        # never on a repair of the file (O33, a hand edit).
        changed = (new_entry and not seeded) or before != {k: v for k, v in entry.items() if k != "updated"}
        if changed or not entry.get("updated"):
            entry["updated"] = now
        fields["updated"] = entry["updated"]
        # A2: write when the file does not parse or differs from the computed fields other than `updated`.
        if old is not None and {k: v for k, v in fields.items() if k != "updated"} == {
                k: v for k, v in old.items() if k != "updated"}:
            payload["notes"].append(str(path))
            continue
        try:
            store.write_file(folder, name, store.note_text(fields))
        except store.LinkError:
            payload["skipped"].append(skip("link", slug))
            continue
        payload["notes"].append(str(path))

    # D11: the features file scopes deletion to this repo, so a run never deletes the note of another clone.
    old_features = read_slugs(ctx.state_fd, FEATURES)
    features = [f for f in old_features if f not in kept] + sorted(kept)
    own_names: set[str] = set()
    own_features: set[str] = set()
    shipped: list[tuple[str, Path, dict]] = []
    ships: set[Path] = set()
    for path in sorted(folder.glob("*.md")):
        if path.name.startswith(".") or path.name == store.BOARD_NOTE or path.is_symlink():
            continue
        fields = store.read_note(path)
        feature = fields.get("feature") if fields else None
        if not fields or fields.get("machine_id") != machine["id"] or fields.get("project") != project:
            continue
        if not isinstance(feature, str) or path.name != store.note_name(machine["id"], project, feature):
            continue  # A sync conflict copy is left alone.
        own_names.add(path.name)
        entry = ctx.data["features"].get(feature)
        saved = entry if isinstance(entry, dict) and entry.get("head") else fields  # D1: `head` from the state.
        if not fields.get("shipped_at") and feature not in kept and (
                detect(feature)["stage"] == "shipped"
                or feature in old_features and merged_head(ctx, saved, detect(feature))):
            # D12: the first run that sees the ship sets shipped_at, once.
            fields.update(shipped_at=now, updated=now)
            ships.add(path)
        if fields.get("shipped_at"):
            shipped.append((str(fields["shipped_at"]), path, fields))
            continue
        if feature in kept or feature not in old_features:
            own_features.add(feature)
            continue
        path.unlink()
        payload["removed"].append(str(path))
    shipped.sort(key=lambda row: row[0], reverse=True)
    for _, path, _ in shipped[ctx.shipped_kept:]:
        path.unlink()
        payload["removed"].append(str(path))
    for _, path, fields in shipped[:ctx.shipped_kept]:
        if path not in ships:
            continue
        fields["shipped_kept"] = ctx.shipped_kept
        try:
            store.write_file(path.parent, path.name, store.note_text(fields))
        except store.LinkError:
            payload["skipped"].append(skip("link", str(fields["feature"])))
            continue
        payload["notes"].append(str(path))
        entry = ctx.data["features"].get(fields["feature"])
        if isinstance(entry, dict):
            entry.update(shipped_at=fields["shipped_at"], updated=fields["updated"])
    # Issue #114: a slug whose own note this run did not see stays only while that note exists in a board folder.
    old_folder = board.parent / "dev-loop-board" / "features"
    features = [f for f in features if f in kept or f in own_features
                or store.note_name(machine["id"], project, f) not in own_names
                and any((d / store.note_name(machine["id"], project, f)).exists() for d in (folder, old_folder))]
    if features != old_features:
        store.write_in(ctx.state_fd, FEATURES, json.dumps(features) + "\n")
    # D1: an entry goes once its feature is out of the write set and has no own-name note in either folder.
    for slug in list(ctx.data["features"]):
        name = store.note_name(machine["id"], project, slug)
        if slug not in kept and not (folder / name).exists():
            del ctx.data["features"][slug]

    names = own_names | {p.name for p in map(Path, payload["notes"])}
    store.clean_temps(folder, names, stamp)
    store.clean_temps(board, names, stamp)
