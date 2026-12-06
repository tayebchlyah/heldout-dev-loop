#!/usr/bin/env python3
"""Tests for `devloop.py garden-plan sync`, run as a process against a stub `gh`."""

from __future__ import annotations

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

import release_rulings  # noqa: E402

DEVLOOP = ROOT / "skill" / "scripts" / "devloop.py"
TODAY = date.today().isoformat()
PR = "https://github.com/o/r/pull/7"
PR2 = "https://github.com/o/r/pull/8"
NOTE = "# Project Note\n\n## Deferred\n\n## Gardener\n\n- Encode me\n- Fix me\n\n## After\n\nTail.\n"
STUB_GH = """#!{python}
import json, os, sys
d = os.environ["STUB_DIR"]
with open(os.path.join(d, "calls.jsonl"), "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
answer = json.load(open(os.path.join(d, "script.json")))[sys.argv[3]]
sys.stdout.write(json.dumps(answer["stdout"]))
sys.exit(answer["exit"])
"""


def view(state: str, body: str = "", files: tuple[str, ...] = ()) -> dict:
    return {"exit": 0, "stdout": {"state": state, "body": body, "files": [{"path": p} for p in files]}}


class GardenSyncTests(unittest.TestCase):
    stub: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.stub = Path(tempfile.mkdtemp()).resolve()
        cls.addClassCleanup(shutil.rmtree, cls.stub, ignore_errors=True)
        (cls.stub / "bin").mkdir()
        gh = cls.stub / "bin" / "gh"
        gh.write_text(STUB_GH.format(python=sys.executable))
        gh.chmod(0o755)

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.repo, check=True, capture_output=True)
        self.notes = self.tmp / "notes"
        self.notes.mkdir()
        self.note = self.notes / "Project Note.md"
        self.note.write_text(NOTE)
        self.log = self.notes / "Gardener Log.md"
        self.state = self.notes / "Gardener Plan.json"
        self.plan_md = self.notes / "Gardener Plan.md"
        (self.stub / "calls.jsonl").write_text("")

    def cli(self, *args: str, script: dict | None = None) -> tuple[int, dict]:
        (self.stub / "script.json").write_text(json.dumps(script or {}))
        env = {**os.environ, "DEV_LOOP_NOTES": str(self.notes), "STUB_DIR": str(self.stub),
               "PATH": f"{self.stub / 'bin'}{os.pathsep}{os.environ['PATH']}"}
        done = subprocess.run([sys.executable, str(DEVLOOP), "garden-plan", *args, "--repo", str(self.repo)],
                              capture_output=True, text=True, env=env)
        return done.returncode, json.loads(done.stdout) if done.stdout.strip() else {}

    def ids(self) -> dict[str, str]:
        return {item["text"]: item["id"] for item in self.cli("items")[1]["items"]}

    def write(self, slices: list[list[str]], deps: dict[int, list[str]] | None = None) -> dict[str, str]:
        ids = self.ids()
        entry = lambda verdict: {"verdict": verdict, "tier": "P1", "reason": "r"}  # noqa: E731
        named = {i: entry("keep") for i in ids.values()}
        for group in slices:
            named.update({ids[t]: entry("encode" if t == "Encode me" else "fix") for t in group})
        listed = [
            {"key": f"new-{n}", "title": f"s{n}", "items": [ids[t] for t in group], "files": [f"f{n}.py"],
             "depends_on": (deps or {}).get(n, []), "track": "S"}
            for n, group in enumerate(slices, 1)
        ]
        path = self.tmp / "judgment.json"
        path.write_text(json.dumps({"items": named, "slices": listed}))
        code, out = self.cli("write", "--in", str(path))
        self.assertEqual(code, 0, out)
        return ids

    def claim(self, sid: str, url: str = PR) -> None:
        self.assertEqual(self.cli("slice", sid, "--status", f"in progress {url}")[0], 0)

    def sync(self, script: dict) -> tuple[int, dict]:
        return self.cli("sync", script=script)

    def gardener(self) -> str:
        return self.note.read_text().split("## Gardener")[1]

    def slice_ids(self) -> list[str]:
        return [s["id"] for s in json.loads(self.state.read_text())["slices"]]

    def test_merged_slice_writes_rows(self) -> None:
        ids = self.write([["Encode me", "Fix me"]])
        enc, fix = ids["Encode me"], ids["Fix me"]
        self.claim("G1")
        body = f"Garden-Item: {enc} Check: test_x Proof: red at abc123\nGarden-Item: {fix}"
        code, out = self.sync({PR: view("MERGED", body)})
        self.assertEqual((code, out["merged"], out["log_rows"]), (0, ["G1"], 2))
        self.assertNotIn("Encode me", self.gardener())
        self.assertNotIn("Fix me", self.gardener())
        rows = self.log.read_text()
        self.assertIn(f"| {TODAY} | {enc}: Encode me | encode | test_x | red at abc123 |", rows)
        self.assertIn(f"| {TODAY} | {fix}: Fix me | fix | | {PR} |", rows)
        self.assertNotIn("G1", self.plan_md.read_text())

    def test_missing_line_returns_item(self) -> None:
        ids = self.write([["Encode me"]])
        self.claim("G1")
        code, out = self.sync({PR: view("MERGED", "no line here")})
        self.assertEqual((code, out["returned"], out["log_rows"]), (0, [ids["Encode me"]], 0))
        self.assertIn("Encode me", self.gardener())
        known = {i["text"]: i["known"] for i in self.cli("items")[1]["items"]}
        self.assertEqual(known["Encode me"]["verdict"], "keep")

    def test_deferred_item_closed(self) -> None:
        item = "2026-11-01 (security, confirmed, Foo): leak"
        self.note.write_text(f"## Deferred\n\n- {item}\n\n## Gardener\n\n- Fix me\n")
        ids = self.write([["Fix me", item]])
        self.claim("G1")
        body = f"Garden-Item: {ids[item]}\nGarden-Item: {ids['Fix me']}"
        self.assertEqual(self.sync({PR: view("MERGED", body)})[0], 0)
        text = self.note.read_text()
        self.assertIn(f"- {item}\n  - Ruling {TODAY}: close fixed by {PR}", text)
        found, _ = release_rulings.deferred_items(text)
        self.assertTrue(found[0]["closed"])

    def test_closed_pr_reopens_and_open_changes_nothing(self) -> None:
        self.write([["Encode me"], ["Fix me"]])
        self.claim("G1")
        self.claim("G2", PR2)
        before = self.state.read_bytes()
        code, out = self.sync({PR: view("OPEN"), PR2: view("OPEN")})
        self.assertEqual((code, out["reopened"], out["merged"]), (0, [], []))
        self.assertEqual(self.state.read_bytes(), before)
        code, out = self.sync({PR: view("CLOSED"), PR2: view("OPEN")})
        self.assertEqual(out["reopened"], ["G1"])
        slices = {s["id"]: s for s in json.loads(self.state.read_text())["slices"]}
        self.assertEqual((slices["G1"]["status"], len(slices["G1"]["items"])), ("todo", 1))

    def test_dependent_becomes_startable(self) -> None:
        ids = self.write([["Encode me"], ["Fix me"]], deps={2: ["new-1"]})
        self.claim("G1")
        self.sync({PR: view("MERGED", f"Garden-Item: {ids['Encode me']} Check: t Proof: p")})
        plan = {v["id"]: v for v in self.cli("items")[1]["plan"]}
        self.assertEqual((list(plan), plan["G2"]["wave"], plan["G2"]["depends_on"]), (["G2"], 1, []))

    def test_old_prefix_open_then_merged(self) -> None:
        self.note.write_text(f"## Gardener\n\n- fix (2026-11-15, {PR}): alpha\n- fix (2026-11-15, {PR}): beta\n")
        ids = self.write([])
        code, out = self.sync({PR: view("OPEN", files=("a.py", "b/c.py"))})
        self.assertEqual((code, len(out["adopted"])), (0, 1))
        sl = json.loads(self.state.read_text())["slices"][0]
        self.assertEqual((sl["status"], sl["files"], sl["items"], sl["track"]), (f"in progress {PR}", ["a.py", "b/c.py"], list(ids.values()), "S"))
        code, out = self.sync({PR: view("MERGED")})
        self.assertEqual((code, out["log_rows"]), (0, 2))
        self.assertNotIn("alpha", self.note.read_text())
        self.assertIn(f"| fix | | {PR} |", self.log.read_text())

    def test_gh_failure_writes_nothing(self) -> None:
        self.write([["Encode me"]])
        self.claim("G1")
        files = (self.note, self.state, self.plan_md, self.log)
        before = [f.read_bytes() for f in files]
        code, out = self.sync({PR: {"exit": 1, "stdout": {}}})
        self.assertEqual((code, out), (1, {"error": "gh-failed", "url": PR}))
        code, out = self.sync({PR: {"exit": 0, "stdout": ["x"]}})
        self.assertEqual(out, {"error": "gh-failed", "url": PR})
        self.assertEqual([f.read_bytes() for f in files], before)

    def test_crlf_body_lines_count(self) -> None:
        ids = self.write([["Encode me", "Fix me"]])
        self.claim("G1")
        body = f"Garden-Item: {ids['Encode me']} Check: t Proof: p  \r\nGarden-Item: {ids['Fix me']}   \r\n"
        code, out = self.sync({PR: view("MERGED", body)})
        self.assertEqual((code, out["log_rows"], out["returned"]), (0, 2, []))

    def test_first_run_and_removed_item(self) -> None:
        code, out = self.sync({})
        self.assertEqual((code, out), (0, {"merged": [], "reopened": [], "returned": [], "adopted": [], "claimed": [], "log_rows": 0}))
        self.assertFalse(self.state.exists())
        ids = self.write([["Encode me", "Fix me"]])
        self.claim("G1")
        self.note.write_text(NOTE.replace("- Fix me\n", ""))
        same = {"key": "G1", "title": "s1", "items": list(ids.values()), "files": ["f1.py"], "depends_on": [], "track": "S"}
        path = self.tmp / "again.json"
        path.write_text(json.dumps({"items": {}, "slices": [same]}))
        self.assertEqual(self.cli("write", "--in", str(path))[0], 0)
        self.assertEqual(self.cli("items")[0], 0)
        body = f"Garden-Item: {ids['Encode me']} Check: t Proof: p"
        code, out = self.sync({PR: view("MERGED", body)})
        self.assertEqual((code, out["merged"], out["log_rows"]), (0, ["G1"], 1))
        self.assertEqual(self.slice_ids(), [])
        self.assertNotIn(ids["Fix me"], self.log.read_text())

    def test_claimed(self) -> None:
        self.write([["Encode me"]])
        self.assertEqual(self.cli("slice", "G1", "--status", "in progress")[0], 0)
        code, out = self.sync({})
        self.assertEqual((code, out["claimed"]), (0, ["G1"]))
        self.assertEqual((self.stub / "calls.jsonl").read_text(), "")


if __name__ == "__main__":
    unittest.main()
