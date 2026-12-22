"""#463: a late board run: its home, git or kit folder is deleted while it runs, or another run holds the port."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import support  # noqa: E402, F401

import devloop  # noqa: E402
from board import server, state, store, writer  # noqa: E402
from board_fixtures import SCRIPTS, VERSION, Board, health, put  # noqa: E402


class DeletedFolderTests(Board):
    def test_a_folder_that_is_gone_is_not_made_again(self) -> None:
        gone = self.root / "gone"
        rows = {"machine": lambda: store.load_machine(gone),
                "log": lambda: server.open_log(gone / ".config" / "dev-loop" / "board.log"),
                "last run": lambda: state.save_last_run(gone / "dev-loop", "2026-12-23T00:00:00Z", [])}
        for name, call in rows.items():
            with self.subTest(name):
                try:
                    call()
                except FileNotFoundError:
                    pass
                self.assertFalse(gone.exists())

    def test_the_own_subfolders_are_made(self) -> None:
        shutil.rmtree(self.home / ".config")
        store.load_machine(self.home)
        self.assertTrue((self.home / ".config" / "dev-loop" / "machine.json").is_file())

    def test_a_git_folder_deleted_during_a_run_is_not_made_again(self) -> None:
        self.worktree("tiny", prefix="fix")
        real = writer.worktrees

        def deleted(*args) -> dict[Path, str | None]:
            found = real(*args)
            shutil.rmtree(self.repo)
            return found

        with mock.patch.object(writer, "worktrees", deleted), self.assertRaises(FileNotFoundError):
            writer.run(devloop, self.repo, self.notes, self.home, event=None, hook_cwd=None, hook_session=None, claim=None)
        self.assertFalse(self.repo.exists())

    def test_a_server_with_no_home_ends_and_writes_nothing(self) -> None:
        kit = self.root / "kit"
        shutil.copytree(SCRIPTS / "board", kit, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.rmtree(self.home)
        env = {k: v for k, v in self.env.items() if k != "PYTHONDONTWRITEBYTECODE"}
        child = subprocess.Popen([sys.executable, str(kit / "server.py"), "--port", str(self.port), "--version", VERSION,
                                  "--here", "x", "--me", "y", "--root", str(self.vault)], env=env, stderr=subprocess.DEVNULL)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        self.assertNotEqual(child.wait(timeout=60), 0)
        self.assertFalse(self.home.exists())
        self.assertFalse((kit / "__pycache__").exists())
        self.assertIsNone(health(self.port))


class LostPortTests(Board):
    def test_a_run_that_lost_the_port_waits_for_the_winner(self) -> None:
        put(self.home / ".config" / "dev-loop" / f"board-server.{self.port}.pid", f"{os.getpid()}\n")
        winner = server.make_server(self.port, VERSION, [self.vault], "x", "y")
        self.addCleanup(winner.server_close)
        serve = threading.Timer(0.5, winner.serve_forever)
        serve.start()
        self.addCleanup(serve.join)
        self.addCleanup(winner.shutdown)
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}), mock.patch.object(winner, "handle_error"), \
                mock.patch.multiple(server, ANSWER_WAIT=0.1, PORT_WAIT=60):
            out = server.start(self.port, VERSION, [self.vault], "x", "y", "started")
        self.assertEqual(out["state"], "running", out)
