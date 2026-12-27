"""Stub gate route server of the gate route tests.

Public API: `StubRoute`.
"""

from __future__ import annotations

import base64
import json
import socket
import subprocess
import threading
import unittest
from pathlib import Path

TOKEN = "t" * 64


class StubRoute:
    def __init__(self, case: unittest.TestCase, worktree: Path, env: dict[str, str], replies: list[bytes] | None = None) -> None:
        self.worktree, self.env, self.replies = worktree, env, replies
        self.requests: list[dict] = []
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.value = json.dumps({"port": self.listener.getsockname()[1], "token": TOKEN, "worktree": str(worktree)})
        thread = threading.Thread(target=self.serve, daemon=True)
        thread.start()
        case.addCleanup(thread.join, 5)
        case.addCleanup(self.listener.close)
        case.addCleanup(self.stop)

    def stop(self) -> None:
        with socket.create_connection(self.listener.getsockname()):
            pass

    def serve(self) -> None:
        while True:
            conn, _ = self.listener.accept()
            with conn, conn.makefile("rb") as lines:
                line = lines.readline()
                if not line:
                    return
                request = json.loads(line)
                self.requests.append(request)
                conn.sendall(b"".join(self.answer(request) if self.replies is None else self.replies))

    def answer(self, request: dict) -> list[bytes]:
        done = subprocess.run(request["command"], cwd=self.worktree, env={**self.env, **request["env"]},
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        parts = [{"out": base64.b64encode(done.stdout).decode()}, {"exit": done.returncode}]
        return [json.dumps(part).encode() + b"\n" for part in parts]
