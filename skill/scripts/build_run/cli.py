"""`devloop build`: the parser of the build subcommands (reference/cli/build.md).

Each subcommand names its module lazily, so `devloop.py` imports no run code until one runs.
"""

from __future__ import annotations

import argparse

import devloop
from build_run.runs import RUN_RE

HARNESSES = ["claude", "codex"]


def run_id(value: str) -> str:
    if not RUN_RE.fullmatch(value):
        raise argparse.ArgumentTypeError(f"not a run id: {value}")
    return value


def _sub(subs: argparse._SubParsersAction, name: str, module: str, func: str) -> argparse.ArgumentParser:
    sub = subs.add_parser(name)
    sub.add_argument("--repo", default=".")
    sub.set_defaults(run=(module, func))
    return sub


def add_parser(commands: argparse._SubParsersAction) -> None:
    build = commands.add_parser("build")
    subs = build.add_subparsers(dest="build_command", required=True)

    start = _sub(subs, "start", "build_run.start", "cmd_start")
    start.add_argument("targets", nargs="+")
    start.add_argument("--jobs", type=devloop.positive_int, default=3)
    start.add_argument("--model")
    start.add_argument("--effort", default="medium")
    start.add_argument("--timeout", type=devloop.finite_minutes)
    start.add_argument("--stall", type=devloop.finite_minutes, default=20)
    start.add_argument("--issue", action="append", default=[])
    start.add_argument("--no-issue", action="store_true")
    start.add_argument("--harness", choices=HARNESSES)

    status = _sub(subs, "status", "build_run.view", "cmd_status")
    which = status.add_mutually_exclusive_group()
    which.add_argument("--run", dest="run_id", type=run_id)
    which.add_argument("--all", action="store_true")

    watch = _sub(subs, "watch", "build_run.view", "cmd_watch")
    watch.add_argument("--run", dest="run_id", action="extend", nargs="+", type=run_id)

    log = _sub(subs, "log", "build_run.view", "cmd_log")
    log.add_argument("run_id", metavar="run", type=run_id)
    log.add_argument("--lines", type=devloop.positive_int, default=20)

    nudge = _sub(subs, "nudge", "build_run.control", "cmd_nudge")
    nudge.add_argument("run_id", metavar="run", type=run_id)
    nudge.add_argument("message")

    resume = _sub(subs, "resume", "build_run.control", "cmd_resume")
    resume.add_argument("run_id", metavar="run", type=run_id)
    resume.add_argument("message", nargs="?")
    resume.add_argument("--harness", choices=HARNESSES)

    stop = _sub(subs, "stop", "build_run.control", "cmd_stop")
    target = stop.add_mutually_exclusive_group(required=True)
    target.add_argument("run_id", metavar="run", nargs="?", type=run_id)
    target.add_argument("--all", action="store_true")

    supervise = _sub(subs, "_supervise", "build_run.supervise", "cmd_supervise")
    supervise.add_argument("run_id", metavar="run", type=run_id)
