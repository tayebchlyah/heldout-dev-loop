#!/usr/bin/env python3
"""Tests for `devloop.py garden-plan items`, `write` and `slice`, run as a process."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from support import ROOT  # noqa: E402

import retro  # noqa: E402
from garden_plan import cli as garden_cli, model, store  # noqa: E402

DEVLOOP = ROOT / "skill" / "scripts" / "devloop.py"
TODAY = date.today().isoformat()
PR = "https://github.com/o/r/pull/7"
NOTE = (
    "# Project Note\n\nIntro line.\n\n## Deferred\n\n- Deferred open item\n- Deferred closed item\n"
    "  - Ruling 2026-12-01: accept done\n\n## Gardener\n\n- Encode me\n- Fix me\n- Drop me\n\n## After\n\nTail text.\n"
)


class GardenPlanCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.repo, check=True, capture_output=True)
        self.notes = self.tmp / "notes"
        self.notes.mkdir()
        self.note = self.notes / "Project Note.md"
        self.note.write_bytes(NOTE.encode())
        self.log = self.notes / "Gardener Log.md"
        self.state = self.notes / "Gardener Plan.json"
        self.plan = self.notes / "Gardener Plan.md"

    def env(self, notes: Path | None) -> dict:
        env = {k: v for k, v in os.environ.items() if k != "DEV_LOOP_NOTES"}
        if notes is not None:
            env["DEV_LOOP_NOTES"] = str(notes)
        return env

    def start(self, *args: str, notes: Path | None = ..., repo: Path | None = None) -> subprocess.Popen:
        notes = self.notes if notes is ... else notes
        return subprocess.Popen(
            [sys.executable, str(DEVLOOP), "garden-plan", *args, "--repo", str(repo or self.repo)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.env(notes))

    def cli(self, *args: str, notes: Path | None = ..., repo: Path | None = None) -> tuple[int, dict]:
        proc = self.start(*args, notes=notes, repo=repo)
        out, _ = proc.communicate()
        return proc.returncode, json.loads(out) if out.strip() else {}

    def items(self) -> list[dict]:
        return self.cli("items")[1]["items"]

    def ids(self) -> dict[str, str]:
        return {item["text"]: item["id"] for item in self.items()}

    def judgment(self, two: bool = False) -> Path:
        i = self.ids()
        enc, fix = i["Encode me"], i["Fix me"]
        entry = lambda verdict, tier: {"verdict": verdict, "tier": tier, "reason": "r"}  # noqa: E731
        named = {
            i["Deferred open item"]: entry("keep", "P2"),
            enc: entry("encode", "P3"),
            fix: entry("fix", "P1"),
            i["Drop me"]: {"verdict": "drop", "tier": "P4", "reason": "stale"},
        }
        mk = lambda key, ids, files: {"key": key, "title": key, "items": ids, "files": files, "depends_on": [], "track": "S"}  # noqa: E731
        slices = [mk("new-1", [enc], ["a.py"]), mk("new-2", [fix], ["b.py"])] if two else [mk("new-1", [enc, fix], ["a.py"])]
        return self.input({"items": named, "slices": slices})

    def input(self, data: object) -> Path:
        path = self.tmp / "judgment.json"
        path.write_text(json.dumps(data))
        return path

    def write(self, two: bool = False) -> tuple[int, dict]:
        return self.cli("write", "--in", str(self.judgment(two)))

    def test_items_first_run(self) -> None:
        code, out = self.cli("items")
        self.assertEqual(code, 0)
        self.assertEqual(len(out["items"]), 4)
        self.assertEqual(out["new"], 4)
        self.assertTrue(all(item["known"] is None for item in out["items"]))
        self.assertEqual(out["plan"], [])

    def test_valid_write(self) -> None:
        code, out = self.write()
        self.assertEqual(code, 0)
        self.assertEqual((len(out["slices"]), out["waves"], out["startable"]), (1, 1, ["G1"]))
        self.assertEqual(out["recommend"]["mode"], "same-session")
        self.assertIn("| Slice | Tier | Track | Items | Files | Wave | Depends on | Status |", self.plan.read_text())
        self.assertTrue(self.state.exists())
        want = f"| {TODAY} | 4 items: 1 encode, 1 fix, 1 keep, 1 drop; plan: 1 slices, 1 waves, 1 startable | run | | |"
        self.assertEqual(self.log.read_text().splitlines()[-1], want)
        self.assertIsNone(retro.review_due(self.repo, self.notes, date.today()))

    def test_write_recommends_build_for_two_startable_slices(self) -> None:
        code, out = self.write(two=True)
        self.assertEqual(code, 0)
        self.assertEqual(out["recommend"]["build"], "python3 .agents/skills/dev-loop/scripts/devloop.py build start G2 G1")
        self.assertEqual((out["recommend"]["mode"], out["recommend"]["lines"]), ("new-sessions", ["/garden G2", "/garden G1"]))
        self.assertEqual(self.cli("items")[1]["recommend"], out["recommend"])

    def test_write_gives_no_build_for_one_startable_slice(self) -> None:
        self.assertIsNone(self.write()[1]["recommend"]["build"])

    def test_drop_leaves_note(self) -> None:
        self.write()
        self.assertEqual(self.note.read_text(), NOTE.replace("- Drop me\n", ""))
        rows = self.log.read_text().splitlines()
        drop = next(n for n, row in enumerate(rows) if "| drop |" in row)
        self.assertIn("Drop me; reason: stale", rows[drop])
        self.assertIn("| run |", rows[drop + 1])

    def test_known_after_write(self) -> None:
        self.write()
        code, out = self.cli("items")
        self.assertEqual((code, out["new"], len(out["items"])), (0, 0, 3))
        known = {item["text"]: item["known"] for item in out["items"]}
        self.assertEqual(known["Encode me"], {"verdict": "encode", "tier": "P3", "slice": "G1"})
        self.assertEqual(known["Fix me"], {"verdict": "fix", "tier": "P1", "slice": "G1"})
        self.assertEqual(known["Deferred open item"], {"verdict": "keep", "tier": "P2", "slice": None})
        self.assertEqual([view["id"] for view in out["plan"]], ["G1"])

    def test_slice_status(self) -> None:
        self.write(two=True)
        rows = lambda: {line.split(" ", 2)[1]: line for line in self.plan.read_text().splitlines() if line.startswith("| G")}  # noqa: E731
        before = rows()
        code, out = self.cli("slice", "G1", "--status", f"in progress {PR}")
        self.assertEqual((code, out["slice"]["status"]), (0, f"in progress {PR}"))
        after = rows()
        self.assertEqual(after["G2"], before["G2"])
        self.assertTrue(after["G1"].endswith(f"| in progress {PR} |"))
        self.assertEqual(self.cli("slice", "G2", "--status", "in progress")[0], 0)
        code, out = self.cli("slice", "G2", "--status", "todo")
        self.assertEqual((code, out["slice"]["status"]), (0, "todo"))
        code, out = self.cli("slice", "G1", "--status", "todo")
        self.assertEqual((code, out["error"]), (1, "bad-status"))
        code, out = self.cli("slice", "G1")
        self.assertEqual((code, out["slice"]["id"], len(out["slice"]["items"])), (0, "G1", 1))

    def test_errors(self) -> None:
        code, out = self.cli("items", notes=None)
        self.assertEqual((code, out["error"]), (1, "notes path unresolved"))
        empty = self.tmp / "empty"
        empty.mkdir()
        code, out = self.cli("items", notes=empty)
        self.assertEqual((code, out["error"]), (1, "no-project-note"))
        (empty / ".Project Note.md.icloud").write_text("")
        code, out = self.cli("items", notes=empty)
        self.assertEqual((code, out["error"], out["file"]), (1, "placeholder", str(empty / ".Project Note.md.icloud")))
        (self.notes / ".Gardener Plan.json.icloud").write_text("")
        code, out = self.cli("items")
        self.assertEqual((code, out["error"]), (1, "placeholder"))
        (self.notes / ".Gardener Plan.json.icloud").unlink()
        self.state.write_text("not json")
        self.assertEqual(self.cli("items")[1]["error"], "bad-state")
        self.state.unlink()
        self.assertEqual(self.cli("slice", "G9")[1]["error"], "unknown-slice")
        bad = self.tmp / "bad.json"
        bad.write_text("not json")
        code, out = self.cli("write", "--in", str(bad))
        self.assertEqual(code, 2)
        self.assertTrue(out["error"].startswith("bad input: "))
        self.assertEqual(self.cli("write", "--in", str(self.input([])))[0], 2)

    def test_misshapen_input_exits_2(self) -> None:
        good = {"key": "new-a", "title": "t", "items": [], "files": ["a"], "depends_on": [], "track": "S"}
        entry = {"verdict": "keep", "tier": "P1", "reason": "r"}
        bad = [
            {"items": {}, "slices": [{**good, "key": 1}]},
            {"items": {}, "slices": [{**good, "items": [{}]}]},
            {"items": {}, "slices": [{**good, "title": None}]},
            {"items": {}, "slices": [{**good, "track": 3}]},
            {"items": {}, "slices": [{**good, "files": [1]}]},
            {"items": {"a": {**entry, "verdict": 5}}, "slices": []},
            {"items": {"a": {**entry, "tier": ["P1"]}}, "slices": []},
            {"items": {"a": {**entry, "reason": None}}, "slices": []},
        ]
        for data in bad:
            with self.subTest(data=data):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = garden_cli.cmd_write(argparse.Namespace(repo=str(self.repo), input=str(self.input(data))))
                self.assertEqual(code, 2)
                self.assertTrue(json.loads(out.getvalue())["error"].startswith("bad input: "))

    def test_misshapen_state_is_bad_state(self) -> None:
        shaped = model.empty()
        slice_ = {"id": "G1", "title": "t", "items": [], "files": [], "depends_on": [], "track": "S", "status": "todo"}
        bad = [
            b"{}", b"\xff", b"[]",
            json.dumps({**shaped, "slices": {}}).encode(),
            json.dumps({**shaped, "slices": [{}]}).encode(),
            json.dumps({**shaped, "slices": [{**slice_, "items": "x"}]}).encode(),
            json.dumps({**shaped, "items": {"a": {}}}).encode(),
            json.dumps({**shaped, "next": "1"}).encode(),
        ]
        for raw in bad:
            with self.subTest(raw=raw):
                self.state.write_bytes(raw)
                with self.assertRaises(store.Fail) as caught:
                    store.load_state(self.notes)
                self.assertEqual(caught.exception.payload, {"error": "bad-state"})
        self.state.write_text(json.dumps({**shaped, "slices": [slice_]}))
        self.assertEqual(store.load_state(self.notes)["slices"], [slice_])

    def test_log_row_cells_stay_on_one_line(self) -> None:
        row = store.log_row("2026-12-06", "g-1: a\nb | c\r\n  d", "drop", "x\ty", "")
        self.assertEqual(row, "| 2026-12-06 | g-1: a b \\| c d | drop | x y | |")

    def test_log_row_with_pipe_keeps_review_due_null(self) -> None:
        self.note.write_text("## Gardener\n\n- a | b\n")
        i = self.ids()
        named = {i["a | b"]: {"verdict": "drop", "tier": "P4", "reason": "x | y"}}
        code, _ = self.cli("write", "--in", str(self.input({"items": named, "slices": []})))
        self.assertEqual(code, 0)
        text = self.log.read_text()
        self.assertIn("a \\| b; reason: x \\| y", text)
        self.assertIn(date.today(), retro.run_dates(text))

    def test_parallel_claims_both_persist(self) -> None:
        self.write(two=True)
        procs = [self.start("slice", sid, "--status", "in progress") for sid in ("G1", "G2")]
        for proc in procs:
            proc.communicate()
            self.assertEqual(proc.returncode, 0)
        statuses = {s["id"]: s["status"] for s in json.loads(self.state.read_text())["slices"]}
        self.assertEqual(statuses, {"G1": "in progress", "G2": "in progress"})


if __name__ == "__main__":
    unittest.main()
