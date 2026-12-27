"""Tests for build_run/route.py: the gate route server of a Codex build child."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import select
import signal
import socket
import sys
import threading
import time
from unittest import mock

import support  # noqa: F401
from build_run import route
from test_devloop import Sandbox, git, put

LAUNCHER = """import json, os, signal, subprocess, sys, tempfile
fd, path = tempfile.mkstemp(suffix=".json", dir=os.environ["FAKE_LAUNCH"])
with os.fdopen(fd, "w") as handle:
    json.dump({"script": __file__, "argv": sys.argv[1:],"env": dict(os.environ), "stdin": sys.stdin.read(), "pid": os.getpid()}, handle)
if os.environ.get("FAKE_DEAF"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
child = subprocess.Popen(sys.argv[4:], start_new_session=True)
if not os.environ.get("FAKE_DEAF"):
    signal.signal(signal.SIGTERM, lambda *_: os.killpg(child.pid, signal.SIGTERM))
sys.exit(child.wait())
"""


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class RouteTests(Sandbox):
    def setUp(self) -> None:
        super().setUp()
        self.tree = self.root / "tree"
        git(self.repo, "worktree", "add", "-q", "-b", "fix/one", str(self.tree))
        put(self.repo / route.LAUNCHER, LAUNCHER)
        self.launches = self.root / "launches"
        self.launches.mkdir()

    def open(self, **env: str) -> tuple[route.Route, dict]:
        opened = route.Route(self.repo, self.tree, {**self.env, "FAKE_LAUNCH": str(self.launches), **env})
        self.addCleanup(opened.join)
        self.addCleanup(opened.stop)
        return opened, json.loads(opened.value)

    def connect(self, value: dict) -> socket.socket:
        conn = socket.create_connection(("127.0.0.1", value["port"]), timeout=10)
        self.addCleanup(conn.close)
        return conn

    def ask(self, value: dict, line: bytes) -> list[dict]:
        conn = self.connect(value)
        conn.sendall(line)
        with conn.makefile("rb") as replies:
            return [json.loads(reply) for reply in replies]

    def request(self, value: dict, *command: str, **env: str) -> bytes:
        return json.dumps({"token": value["token"], "command": command, "env": env}).encode() + b"\n"

    def until(self, check, seconds: float = 5) -> None:
        limit = time.monotonic() + seconds
        while not check():
            self.assertLess(time.monotonic(), limit)
            time.sleep(0.02)

    def text(self, replies: list[dict]) -> bytes:
        return b"".join(base64.b64decode(r["out"]) for r in replies if "out" in r)

    def test_a_request_runs_the_command_in_the_launcher(self) -> None:
        _, value = self.open(GATE_SCOPE="changed", DEVLOOP_GATE_ROUTE="old")
        command = ("sh", "-c", "echo hi; echo err >&2; exit 3")
        replies = self.ask(value, self.request(value, *command, DEVLOOP_TEST_IDS="a b::c [x]"))
        self.assertEqual((self.text(replies), replies[-1]), (b"hi\nerr\n", {"exit": 3}))
        [path] = self.launches.iterdir()
        seen = json.loads(path.read_text())
        self.assertEqual(seen["argv"], [str(self.repo.resolve()), str(self.tree.resolve()), "--", *command])
        self.assertEqual((seen["env"].get("GATE_SCOPE"), seen["env"].get("DEVLOOP_GATE_ROUTE"),
                          seen["env"]["DEVLOOP_TEST_IDS"], seen["stdin"]), (None, None, "a b::c [x]", ""))

    def test_the_hooks_file_picks_the_launcher(self) -> None:
        codex_home = self.root / "codex"
        _, value = self.open(CODEX_HOME=str(codex_home))
        here, gone = "a" * 64, "b" * 64
        copy = codex_home / "dev-loop" / "kit" / here / route.LAUNCHER
        put(copy, LAUNCHER)
        main = self.repo / route.LAUNCHER
        hooks = self.repo / ".codex" / "hooks.json"
        hooks.parent.mkdir(exist_ok=True)
        named = "f=$CODEX_HOME/dev-loop/kit/{}/x.sh\n"
        rows = [("copy", named.format(here) * 2, copy), ("two hashes", named.format(here) + named.format(gone), None), ("unreadable", None, None),
                ("no kit copy", "{}", main)]
        for name, text, ran in rows:
            with self.subTest(name):
                if text is None:
                    hooks.unlink()
                    hooks.mkdir()
                else:
                    put(hooks, text)
                replies = self.ask(value, self.request(value, "true"))
                launched = [json.loads(path.read_text()) for path in self.launches.iterdir()]
                for path in self.launches.iterdir():
                    path.unlink()
                if ran is None:
                    self.assertEqual(([list(reply) for reply in replies], launched), ([["error"]], []))
                else:
                    self.assertEqual((replies, [seen["script"] for seen in launched]), ([{"exit": 0}], [str(ran)]))
                    self.assertEqual(launched[0]["argv"], [str(self.repo), str(self.tree), "--", "true"])
                if text is None:
                    hooks.rmdir()

    def test_a_missing_copy_runs_only_a_main_kit_that_matches(self) -> None:
        _, value = self.open(CODEX_HOME=str(self.root / "codex"))
        launcher = self.repo / route.LAUNCHER
        folder, manifest = launcher.parent, self.repo / ".dev-loop" / "MANIFEST.json"
        kit = {launcher: "import os, sys\nsys.path.insert(0, os.path.dirname(__file__))\nimport helper\n" + LAUNCHER,
               folder / "helper.py": ""}
        for path, text in kit.items():
            put(path, text)
        put(manifest, json.dumps({"files": {
            str(path.relative_to(self.repo)): "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
            for path in kit}}))
        listed = hashlib.sha256(manifest.read_bytes()).hexdigest()
        rows = [("copy missing", listed, None, None),
                ("changed launcher", listed, launcher, launcher),
                ("unlisted file", listed, folder / "json.py", folder / "json.py"),
                ("other manifest", "b" * 64, None, manifest)]
        for name, named, written, refused in rows:
            with self.subTest(name):
                put(self.repo / ".codex" / "hooks.json", f"f=$CODEX_HOME/dev-loop/kit/{named}/x.sh\n")
                before = written.read_text() if written and written.exists() else None
                if written:
                    put(written, (before or "") + "\n")
                replies = [self.ask(value, self.request(value, "true")) for _ in range(2)]
                launched = [json.loads(path.read_text())["script"] for path in self.launches.iterdir()]
                for path in self.launches.iterdir():
                    path.unlink()
                if refused is None:
                    self.assertEqual((replies, launched), ([[{"exit": 0}]] * 2, [str(launcher)] * 2))
                else:
                    error = (f"the kit of the main checkout does not match .codex/hooks.json: "
                             f"{refused.relative_to(self.repo)}: restore it, or start codex once in the main checkout")
                    self.assertEqual((replies, launched), ([[{"error": error}]] * 2, []))
                if before is not None:
                    put(written, before)
                elif written:
                    written.unlink()

    def test_a_connection_above_the_limit_gets_an_error(self) -> None:
        with mock.patch.object(route, "MAX_CONNECTIONS", 2):
            _, value = self.open()
            conns = [self.connect(value) for _ in range(3)]
            [refused], _, _ = select.select(conns, [], [], 5)
            with refused.makefile("rb") as replies:
                self.assertEqual(json.loads(replies.readline()), {"error": "too many open connections"})

    def test_a_bad_request_starts_nothing(self) -> None:
        _, value = self.open()
        good = {"token": value["token"], "command": ["true"], "env": {}}
        rows = [{**good, "token": "x"}, {**good, "token": "\u00e9"}, {**good, "worktree": "/"},
                {"token": value["token"], "command": ["true"]}, {**good, "env": {"PATH": "/"}},
                {**good, "env": {"GATE_SCOPE": 1}}, {**good, "command": []}, {**good, "command": "ls"},
                {**good, "command": ["a\0"]}, b" " * (route.REQUEST_BYTES + 1), b"[" * 900000, b"no json"]
        for row in rows:
            with self.subTest(str(row)[:80]):
                line = row if isinstance(row, bytes) else json.dumps(row).encode()
                self.assertEqual([list(reply) for reply in self.ask(value, line + b"\n")], [["error"]])
                self.assertEqual(list(self.launches.iterdir()), [])
        self.assertEqual(self.ask(value, json.dumps(good).encode() + b"\n"), [{"exit": 0}])

    def test_a_silent_client_gets_an_error(self) -> None:
        with mock.patch.object(route, "REQUEST_SECONDS", 0.2):
            _, value = self.open()
            self.assertEqual([list(reply) for reply in self.ask(value, b"")], [["error"]])

    def test_two_requests_run_one_after_the_other(self) -> None:
        _, value = self.open()
        out, replies = self.root / "order", []
        line = self.request(value, "sh", "-c", f"echo start >>{out}; sleep 0.3; echo end >>{out}")
        threads = [threading.Thread(target=lambda: replies.append(self.ask(value, line))) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(out.read_text().split(), ["start", "end", "start", "end"])
        self.assertEqual(replies, [[{"exit": 0}], [{"exit": 0}]])

    def test_a_closed_connection_ends_the_run(self) -> None:
        _, value = self.open()
        conn = self.connect(value)
        conn.sendall(self.request(value, "sh", "-c", "echo $$; exec sleep 60"))
        with conn.makefile("rb") as replies:
            pid = int(self.text([json.loads(replies.readline())]))
        conn.close()
        self.until(lambda: not alive(pid))
        self.assertEqual(self.ask(value, self.request(value, "true")), [{"exit": 0}])

    def test_a_process_that_keeps_the_output_open_does_not_hold_the_reply(self) -> None:
        _, value = self.open()
        code = ("import os, time\npid = os.fork()\nif pid:\n    print(pid, flush=True)\n    os._exit(1)\n"
                "os.setsid()\ntime.sleep(5)\n")
        start = time.monotonic()
        replies = self.ask(value, self.request(value, sys.executable, "-c", code))
        self.addCleanup(os.kill, int(self.text(replies)), signal.SIGKILL)
        self.assertEqual(replies[-1], {"exit": 1})
        self.assertLess(time.monotonic() - start, 2)

    def test_a_launcher_that_ignores_sigterm_is_killed(self) -> None:
        with mock.patch.object(route, "KILL_SECONDS", 0.3):
            opened, value = self.open(FAKE_DEAF="1")
            conn = self.connect(value)
            conn.sendall(self.request(value, "sh", "-c", "echo $$; exec sleep 60"))
            with conn.makefile("rb") as replies:
                gate = int(self.text([json.loads(replies.readline())]))
            self.addCleanup(os.kill, gate, signal.SIGKILL)
            [path] = self.launches.iterdir()
            launcher = json.loads(path.read_text())["pid"]
            start = time.monotonic()
            opened.stop()
            opened.join()
            opened.stop()
            self.assertLess(time.monotonic() - start, 2)
        self.assertFalse(alive(launcher))
        with self.assertRaises(ConnectionRefusedError):
            socket.create_connection(("127.0.0.1", value["port"]), timeout=5)
