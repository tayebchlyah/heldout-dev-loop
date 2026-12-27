"""Gate route server of a Codex build child: a loopback listener that runs each request in the confined launcher of the
Stop hook, one run at a time, and streams the output back.

Public API: `TEST_SWITCH`, `LAUNCHER`, `REQUEST_BYTES`, `REQUEST_SECONDS`, `KILL_SECONDS`, `DRAIN_SECONDS`, `TICK_SECONDS`,
`MAX_CONNECTIONS`, `wanted`, `Route` (listens at once, `OSError` when it cannot; `stop` closes the port and ends the runs
without a wait, `join` waits for them, at most `KILL_SECONDS` + 5).
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import select
import signal
import socket
import socketserver
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Mapping

import devloop
from gate_route import ENV_NAMES, KEY

TEST_SWITCH = "DEVLOOP_TEST_GATE_ROUTE"
LAUNCHER = ".dev-loop/hooks/codex/sandbox.py"
REQUEST_BYTES = 1024 * 1024
REQUEST_SECONDS = 10
KILL_SECONDS = 30
DRAIN_SECONDS = 2
TICK_SECONDS = 0.1
MAX_CONNECTIONS = 16
MANIFEST = ".dev-loop/MANIFEST.json"
LAUNCHER_FOLDER = os.path.dirname(LAUNCHER) + "/"
KIT_HASH = re.compile(r"/dev-loop/kit/([0-9a-f]{64})/")


class _BadRequest(Exception):
    pass


def wanted(env: Mapping[str, str]) -> bool:
    return sys.platform == "darwin" or env.get(TEST_SWITCH) == "1"


def _read_line(conn: socket.socket) -> bytes:
    limit, data, too_long = time.monotonic() + REQUEST_SECONDS, bytearray(), False
    while True:
        try:
            conn.settimeout(max(limit - time.monotonic(), 0.001))
            chunk = conn.recv(65536)
        except OSError:
            chunk = b""
        head, newline, _ = chunk.partition(b"\n")
        too_long = too_long or len(data) + len(head) > REQUEST_BYTES
        if not too_long:
            data += head
        if newline or not chunk or time.monotonic() > limit:
            break
    if too_long:
        raise _BadRequest(f"the request line is longer than {REQUEST_BYTES} bytes")
    if not newline:
        raise _BadRequest("no complete request line")
    return bytes(data)


def _parse(line: bytes, token: str) -> tuple[list[str], dict[str, str]]:
    try:
        data = json.loads(line)
    except (ValueError, RecursionError):
        raise _BadRequest("the request is not JSON") from None
    if not isinstance(data, dict) or set(data) != {"token", "command", "env"}:
        raise _BadRequest("the request keys are not token, command and env")
    sent, command, env = data["token"], data["command"], data["env"]
    if not isinstance(sent, str) or not hmac.compare_digest(sent.encode(errors="surrogatepass"), token.encode()):
        raise _BadRequest("wrong token")
    if not isinstance(command, list) or not command or not all(isinstance(word, str) for word in command):
        raise _BadRequest("command is not a list of strings with at least one item")
    if not isinstance(env, dict) or not set(env) <= set(ENV_NAMES) or not all(isinstance(v, str) for v in env.values()):
        raise _BadRequest(f"env holds more than string values of {', '.join(ENV_NAMES)}")
    return command, env


def _send(conn: socket.socket, reply: dict) -> bool:
    try:
        conn.sendall(json.dumps(reply).encode() + b"\n")
    except OSError:
        return False
    return True


def _signal(process: subprocess.Popen, signum: int) -> float:
    if process.poll() is None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signum)
    return time.monotonic()


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True


class Route:
    def __init__(self, main: Path, worktree: Path, env: Mapping[str, str]) -> None:
        self.main, self.worktree = main.resolve(), worktree.resolve()
        self.env = {k: v for k, v in env.items() if k != KEY and k not in ENV_NAMES}
        self.token = secrets.token_hex(32)
        self.guard, self.turn = threading.Lock(), threading.Lock()
        self.live: dict[threading.Thread, socket.socket] = {}
        self.closing = False
        route = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                route._handle(self.request)

        self.server = _Server(("127.0.0.1", 0), Handler)
        self.value = json.dumps({"port": self.server.server_address[1], "token": self.token,
                                 "worktree": str(self.worktree)})
        threading.Thread(target=self.server.serve_forever, args=(TICK_SECONDS,), daemon=True).start()

    def stop(self) -> None:
        with self.guard:
            if self.closing:
                return
            self.closing = True
        self.server.shutdown()
        self.server.server_close()
        with self.guard:
            for conn in self.live.values():
                with contextlib.suppress(OSError):
                    conn.shutdown(socket.SHUT_RDWR)

    def join(self) -> None:
        limit = time.monotonic() + KILL_SECONDS + 5
        with self.guard:
            threads = list(self.live)
        for thread in threads:
            thread.join(max(limit - time.monotonic(), 0))

    def _handle(self, conn: socket.socket) -> None:
        thread = threading.current_thread()
        with self.guard:
            if self.closing:
                return
            full = len(self.live) >= MAX_CONNECTIONS
            if not full:
                self.live[thread] = conn
        if full:
            _send(conn, {"error": "too many open connections"})
            return
        try:
            command, env = _parse(_read_line(conn), self.token)
            conn.settimeout(None)
            while not self.turn.acquire(timeout=TICK_SECONDS):
                if self._gone(conn):
                    return
            try:
                self._launch(conn, command, env)
            finally:
                self.turn.release()
        except _BadRequest as exc:
            _send(conn, {"error": str(exc)})
        finally:
            with self.guard:
                del self.live[thread]

    def _launcher(self) -> tuple[Path, list[str]]:
        try:
            text = (self.main / ".codex" / "hooks.json").read_text(errors="replace")
        except FileNotFoundError:
            text = ""
        except OSError as exc:
            raise _BadRequest(f"cannot read .codex/hooks.json in the main checkout: {exc}") from None
        hashes = set(KIT_HASH.findall(text))
        if len(hashes) > 1:
            raise _BadRequest(".codex/hooks.json in the main checkout names more than one kit copy")
        if not hashes:
            launcher = self.main / LAUNCHER
            if not launcher.is_file():
                raise _BadRequest(f"no launcher {LAUNCHER} in the main checkout")
            return launcher, ["-I"]
        [name] = hashes
        home = Path(self.env["HOME"]) if self.env.get("HOME") else Path.home()
        launcher = devloop.codex_home(self.env, home) / "dev-loop" / "kit" / name / LAUNCHER
        if launcher.is_file():
            return launcher, ["-I"]
        self._check_main_kit(name)
        return self.main / LAUNCHER, ["-I", "-B"]

    def _check_main_kit(self, name: str) -> None:
        rel = MANIFEST
        try:
            data = (self.main / rel).read_bytes()
            if hashlib.sha256(data).hexdigest() != name:
                raise ValueError
            listed = {k: v for k, v in json.loads(data)["files"].items() if k.startswith(LAUNCHER_FOLDER)}
            rel = LAUNCHER_FOLDER
            found = {LAUNCHER_FOLDER + entry for entry in os.listdir(self.main / rel)}
            for rel in sorted(found | set(listed) | {LAUNCHER}):
                path = self.main / rel
                if (rel not in found or not stat.S_ISREG(path.lstat().st_mode)
                        or listed.get(rel) != "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()):
                    raise ValueError
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise _BadRequest(f"the kit of the main checkout does not match .codex/hooks.json: {rel}: "
                              "restore it, or start codex once in the main checkout") from None

    def _launch(self, conn: socket.socket, command: list[str], env: dict[str, str]) -> None:
        if self._gone(conn):
            return
        launcher, flags = self._launcher()
        try:
            process = subprocess.Popen(
                [sys.executable, *flags, str(launcher), str(self.main), str(self.worktree), "--", *command],
                cwd=self.worktree, env={**self.env, **env}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, start_new_session=True)
        except (OSError, ValueError) as exc:
            raise _BadRequest(f"the launcher did not start: {exc}") from None
        try:
            code = self._relay(conn, process)
        finally:
            _signal(process, signal.SIGKILL)
            process.wait()
            process.stdout.close()
        if code is not None:
            _send(conn, {"exit": code})

    def _relay(self, conn: socket.socket, process: subprocess.Popen) -> int | None:
        pipe, reading, stopped, ended = process.stdout.fileno(), True, None, None
        while True:
            if ended is None and process.poll() is not None:
                ended = time.monotonic()
            ready = select.select([pipe] if reading else [], [], [], TICK_SECONDS if ended is None else 0)[0]
            if ready:
                chunk = os.read(pipe, 65536)
                reading = bool(chunk)
                if chunk and stopped is None and not _send(conn, {"out": base64.b64encode(chunk).decode()}):
                    stopped = _signal(process, signal.SIGTERM)
            if ended is not None and (not ready or not reading or time.monotonic() - ended > DRAIN_SECONDS):
                return process.returncode if stopped is None else None
            if ended is None and stopped is None and self._gone(conn):
                stopped = _signal(process, signal.SIGTERM)
            if ended is None and stopped is not None and time.monotonic() - stopped > KILL_SECONDS:
                _signal(process, signal.SIGKILL)

    def _gone(self, conn: socket.socket) -> bool:
        if self.closing:
            return True
        try:
            return bool(select.select([conn], [], [], 0)[0]) and not conn.recv(4096)
        except (OSError, ValueError):
            return True
