"""Gate route client: in a Codex child of `devloop build` on macOS, a gate command runs in the confined launcher of the
build supervisor, reached through the loopback port that `DEVLOOP_GATE_ROUTE` names.

Public API: `KEY`, `ENV_NAMES`, `applies`, `report_base`, `run`.
"""

from __future__ import annotations

import base64
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import IO, Mapping

from gate import run_logged

KEY = "DEVLOOP_GATE_ROUTE"
ENV_NAMES = ("GATE_SCOPE", "DEVLOOP_REPORT_DIR", "DEVLOOP_TEST_IDS")
CONNECT_SECONDS = 5
FAILED_EXIT = 125


class _RouteError(Exception):
    pass


def _parse(value: str) -> dict:
    data = json.loads(value)
    if not (isinstance(data, dict) and type(data.get("port")) is int and isinstance(data.get("token"), str)
            and isinstance(data.get("worktree"), str)):
        raise ValueError(f"bad {KEY}")
    return data


def applies(top: Path, env: Mapping[str, str]) -> bool:
    if not env.get(KEY):
        return False
    try:
        return Path(_parse(env[KEY])["worktree"]).resolve() == top.resolve()
    except (ValueError, OSError, RecursionError):
        return True


def report_base() -> Path:
    fallback = Path("/tmp").resolve()
    roots = [fallback]
    if sys.platform == "darwin":
        done = subprocess.run(["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True)
        if done.stdout.strip():
            roots.append(Path(done.stdout.strip()).resolve())
    temp = Path(tempfile.gettempdir()).resolve()
    return temp if any(temp.is_relative_to(root) for root in roots) else fallback


def _ask(route: dict, request: dict, out: IO[bytes]) -> int:
    try:
        connection = socket.create_connection(("127.0.0.1", route["port"]), timeout=CONNECT_SECONDS)
    except PermissionError as exc:
        raise _RouteError(f"{exc}: the sandbox of the child refuses the loopback connection, "
                          "`permissions.dev-workspace.network.allow_local_binding` in `.codex/config.toml` "
                          "must be true") from exc
    with connection as conn:
        conn.settimeout(None)
        conn.sendall(json.dumps(request).encode() + b"\n")
        with conn.makefile("rb") as lines:
            for line in lines:
                reply = json.loads(line)
                if "error" in reply:
                    raise _RouteError(reply["error"])
                if "exit" in reply:
                    return int(reply["exit"])
                out.write(base64.b64decode(reply["out"]))
                out.flush()
    raise _RouteError("the connection closed before the exit code")


def _routed(cmd: list[str], out: IO[bytes], env: Mapping[str, str]) -> int:
    folder = None
    try:
        route = _parse(env[KEY])
        folder = Path(tempfile.mkdtemp(prefix="devloop-route-", dir=report_base()))
        sent = {name: env[name] for name in ENV_NAMES if name in env}
        request = {"token": route["token"], "command": cmd, "env": {**sent, "DEVLOOP_REPORT_DIR": str(folder)}}
        code = _ask(route, request, out)
        for path in folder.glob("*.xml"):
            shutil.move(path, Path(env["DEVLOOP_REPORT_DIR"]) / path.name)
        return code
    except (_RouteError, OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        out.write(f"\ngate route failed: {exc}\n".encode())
        return FAILED_EXIT
    finally:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)


def run(cmd: list[str], log: Path, top: Path, env: Mapping[str, str]) -> dict:
    """Runs `cmd` in `top` with its output in `log`: the keys of `gate.run_logged` plus `route`. A route that fails gives
    `exit` 125 and never runs the command here."""
    if not applies(top, env):
        return {**run_logged(cmd, log, top, dict(env)), "route": "direct"}
    start = time.monotonic()
    with log.open("wb") as out:
        code = _routed(cmd, out, env)
    return {"exit": code, "log": str(log), "seconds": round(time.monotonic() - start, 1), "route": "supervisor"}
