# Suite lock of scripts/gate.sh and scripts/acceptance.sh, sourced (#165). suite_lock: one suite run at a time
# across the worktrees of a clone. It takes an exclusive lock on <git common dir>/dev-loop/suite.lock on fd 9,
# held until the script exits, and writes the worktree top and the shell PID into it. A busy lock prints one line
# on stderr, naming the worktree that holds it and its queue place, then waits. It first writes a ticket
# <git common dir>/dev-loop/suite-queue/<20 digit ns>-<shell pid> (content: the worktree top) and takes the lock when
# its ticket is the first live ticket in name order (live: the PID exists). A free lock with a live ticket still
# queues. A waiter that finds a dead ticket removes it, and removes its own once it holds the lock or when it stops.
# A read-only common dir writes no ticket and waits on the plain flock. Run each suite with 9>&-: a child left running would
# keep the lock. A nested run takes no lock: one under the holder PID (a test may clear the env), one with
# DEVLOOP_SUITE_LOCK_HELD set. A folder outside git takes no lock either. A read-only common dir (the Codex hook
# sandbox) opens the existing lock file read-only: flock needs no write access, so the run still serializes with the
# others, and the holder note is skipped. A missing lock file that cannot be created takes no lock.
# allow-comment: dependency, macOS has no flock(1): python3 takes flock(2) on the fd it inherits from the shell.
suite_lock() {
  [ -n "${DEVLOOP_SUITE_LOCK_HELD:-}" ] && return 0
  local dir
  dir=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || return 0
  local lock="$dir/dev-loop/suite.lock" readonly=
  if { mkdir -p "$dir/dev-loop" && exec 9<>"$lock"; } 2>/dev/null; then :
  elif { exec 9<"$lock"; } 2>/dev/null; then readonly=1
  else return 0
  fi
  python3 - "$(git rev-parse --show-toplevel)" "$readonly" "$dir" <<'EOF'
import fcntl, os, re, signal, subprocess, sys, time
from pathlib import Path


def ancestors() -> set[int]:
    pid, seen = os.getppid(), set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        pid = int(out) if out.isdigit() else 0
    return seen


def live(queue: Path) -> list[str]:
    names = []
    for name in sorted(p.name for p in queue.iterdir()):
        if not re.fullmatch(r"\d{20}-\d+", name):
            continue
        try:
            os.kill(int(name.split("-")[1]), 0)
        except ProcessLookupError:
            (queue / name).unlink(missing_ok=True)
            continue
        except PermissionError:
            pass
        names.append(name)
    return names


def stop(*_) -> None:
    sys.exit(143)


queue = None if sys.argv[2] else Path(sys.argv[3]) / "dev-loop" / "suite-queue"
try:
    if queue:
        queue.mkdir(parents=True, exist_ok=True)
except OSError:
    queue = None
try:
    fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if queue and live(queue):
        fcntl.flock(9, fcntl.LOCK_UN)
        raise BlockingIOError
except BlockingIOError:
    lines = os.pread(9, 4096, 0).decode(errors="replace").splitlines()
    if len(lines) > 1 and lines[1].isdigit() and int(lines[1]) in ancestors():
        sys.exit(3)
    holder = lines[0] if lines and lines[0] else "an unknown worktree"
    ticket = None
    if queue:
        ticket = queue / f"{time.time_ns():020d}-{os.getppid()}"
        try:
            ticket.write_text(sys.argv[1] + "\n")
        except OSError:
            ticket = None
    message = f"suite lock: waiting for the suite run in {holder}"
    if ticket is None:
        print(message, file=sys.stderr, flush=True)
        fcntl.flock(9, fcntl.LOCK_EX)
    else:
        signal.signal(signal.SIGTERM, stop)
        try:
            print(f"{message} (queue place {1 + live(queue).index(ticket.name)})", file=sys.stderr, flush=True)
            while live(queue)[:1] != [ticket.name]:
                time.sleep(0.2)
            fcntl.flock(9, fcntl.LOCK_EX)
        finally:
            ticket.unlink(missing_ok=True)
if not sys.argv[2]:
    os.ftruncate(9, 0)
    os.pwrite(9, f"{sys.argv[1]}\n{os.getppid()}\n".encode(), 0)
EOF
  case $? in
    0) export DEVLOOP_SUITE_LOCK_HELD=1 ;;
    3) exec 9>&- ;;
    *) return 1 ;;
  esac
}
