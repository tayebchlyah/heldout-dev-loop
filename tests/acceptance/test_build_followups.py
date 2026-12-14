#!/usr/bin/env python3
"""Held-out acceptance tests of the build follow-ups (spec: 20261214 Build Followups, issue #413): flows F1 and F2.

One test per `## Acceptance flows` item; each docstring names the `## Acceptance oracle` lines (O<n>) it checks.
F3: `test_build_followups_merge.py`; F4: `test_build_followups_lock.py`.

Seam 1 of the spec: `devloop.py build start|resume` with the Build Driver setup (`build_driver_support.py`). F1 also
checks the Build Driver oracle 5 as this spec replaces it (the new child temp folder with the earlier child
environment rules). Seam 4: the kit text of `skill/references/build.md` and `reference/release.md`, read as text;
checks hold booleans only.

Fixture choices the spec leaves open:
- The fakes are the Build Driver fakes with one probe more: each start logs to `probes.jsonl` its `TMPDIR`, whether
  that folder exists, its mode, its listing and the exit code of `git rev-parse --is-inside-work-tree` run in it, and
  a step with `mark` writes that file name into its `TMPDIR`.
- "After the child ends" is the run status `ended` with the result; the folder check then waits up to 10 s.
- The Child section is the `build.md` heading that holds `Child`, up to the next heading of its level or higher.
- The `rc: now` rule of `reference/release.md` is one paragraph that names `devloop build`, `rc: now` and the tag.
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import time
import unittest

from build_driver_support import FAKE, STRIP, BuildCase, jsonl, put, same_path
from release_security_audit_support import REPO_ROOT

PROMPT_LINE = ("Build child: never end a turn while a subagent or background run is live "
               "(references/build.md section Child).")
BUILD_MD = REPO_ROOT / "skill" / "references" / "build.md"
RELEASE_MD = REPO_ROOT / "reference" / "release.md"
ANCHOR = 'if step.get("wait"):'
PROBE = r'''
tmp = os.environ.get("TMPDIR", "")
probe = {"target": target, "n": n, "tmpdir": tmp, "exists": bool(tmp) and os.path.isdir(tmp)}
if probe["exists"]:
    probe["mode"] = os.stat(tmp).st_mode & 0o777
    probe["listing"] = sorted(os.listdir(tmp))
    probe["inside_exit"] = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=tmp,
                                          capture_output=True).returncode
    if step.get("mark"):
        with open(os.path.join(tmp, step["mark"]), "w") as handle:
            handle.write("left by this child\n")
log("probes.jsonl", probe)
'''


def section(text: str, word: str) -> str:
    lines = text.splitlines()
    heads = [n for n, line in enumerate(lines) if re.match(rf"#+ .*\b{word}\b", line)]
    if not heads:
        return ""
    level = len(lines[heads[0]]) - len(lines[heads[0]].lstrip("#"))
    out = []
    for line in lines[heads[0] + 1:]:
        found = re.match(r"(#+) ", line)
        if found and len(found.group(1)) <= level:
            break
        out.append(line)
    return "\n".join(out)


class FollowupCase(BuildCase):

    def probed_project(self):
        p = self.project()
        self.assertIn(ANCHOR, FAKE, msg="the Build Driver fake changed: no wait step")
        text = FAKE.replace(ANCHOR, PROBE + ANCHOR, 1)
        for name in ("claude", "codex"):
            put(p.fakes / name, f"#!{sys.executable}\n{text}")
            (p.fakes / name).chmod(0o755)
        return p

    def probes(self, p, target: str, count: int, timeout: float = 60) -> list[dict]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            found = [r for r in jsonl(p.fakes / "probes.jsonl") if r.get("target") == target]
            if len(found) >= count:
                return found
            time.sleep(0.2)
        raise AssertionError(f"fake for {target}: fewer than {count} probes")

    def gone(self, folder, timeout: float = 10) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not os.path.lexists(folder):
                return True
            time.sleep(0.2)
        return not os.path.lexists(folder)


class ChildTempFolderTest(FollowupCase):

    def test_slow_flow1_child_temp_folder(self) -> None:
        """F1: `build start`, the child sees its temp folder, ends, the folder is gone; `build resume` gets a fresh
        one; a queued run gets its own. O1, O2, O3, O4, O5; Build Driver O5 as replaced."""
        p = self.probed_project()
        ids = p.plan([("Alpha", "src/alpha.py", [], "S"), ("Beta", "src/beta.py", [], "S")])
        a, b = ids["Alpha"], ids["Beta"]
        p.scenario(a, {"tools": 1, "wait": "alpha", "mark": "first-child.txt", "message": "Alpha paused.",
                       "exit": 0},
                   {"tools": 1, "message": "Gate still red.", "exit": 3},
                   {"tools": 1, "pr": "OPEN", "message": "Alpha waits for review."})
        p.scenario(b, {"tools": 1, "message": "Beta stopped.", "exit": 0})

        code, out, _ = p.start(a, b, "--jobs", "1")
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        runs = out.get("runs") or []
        self.assertEqual([r.get("target") for r in runs], [a, b], msg=f"runs: {json.dumps(out)[:600]}")
        run_a = str(runs[0].get("run"))
        folder_a = p.tmp / f"devloop-build-{run_a}"
        with self.subTest(oracle=4, case="after build start"):
            self.assertTrue(p.run_dir(run_a).is_dir(), msg="no run folder")
            self.assertNotIn("tmp", os.listdir(p.run_dir(run_a)), msg="run folder has a tmp entry")

        first = p.wait_calls(a, 1)[0]
        probe = self.probes(p, a, 1)[0]
        with self.subTest(oracle=1, case="recorded TMPDIR"):
            self.assertTrue(same_path(first["env"].get("TMPDIR"), folder_a),
                            msg="TMPDIR not <caller TMPDIR>/devloop-build-<run>")
            self.assertTrue(same_path(probe.get("tmpdir"), folder_a), msg="probe TMPDIR")
        with self.subTest(oracle=1, case="folder while the child runs"):
            self.assertTrue(probe.get("exists"), msg="the child's TMPDIR does not exist")
            self.assertEqual(probe.get("mode"), 0o700, msg="child TMPDIR mode")
            self.assertNotEqual(probe.get("inside_exit"), 0, msg="git rev-parse --is-inside-work-tree exits 0")
            self.assertTrue(folder_a.is_dir(), msg="no temp folder seen from the caller")
            self.assertEqual(stat.S_IMODE(folder_a.stat().st_mode), 0o700, msg="temp folder mode")
            inside = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=folder_a, env=p.base_env,
                                    capture_output=True, text=True)
            self.assertNotEqual(inside.returncode, 0, msg="the temp folder is inside a git work tree or git dir")
        with self.subTest(oracle=4, case="while the child runs"):
            self.assertNotIn("tmp", os.listdir(p.run_dir(run_a)), msg="run folder has a tmp entry")
        env = first["env"]
        with self.subTest(oracle="build-driver-5"):
            self.assertEqual(env.get("CLAUDE_CONFIG_DIR"), p.env["CLAUDE_CONFIG_DIR"], msg="CLAUDE_CONFIG_DIR")
            self.assertEqual(env.get("CODEX_HOME"), p.env["CODEX_HOME"], msg="CODEX_HOME")
            self.assertTrue(same_path(env.get("TMPDIR"), folder_a), msg="TMPDIR")
            jobs = str(env.get("DEVLOOP_TEST_JOBS", ""))
            self.assertTrue(jobs.isdigit() and int(jobs) >= 2, msg="DEVLOOP_TEST_JOBS below 2")
            leaked = sorted(k for k in env if k in STRIP or k == "CODEX_THREAD_ID"
                            or k.startswith(("CLAUDE_CODE_MESSAGING_", "CODEX_COMPANION_")))
            self.assertEqual(leaked, [], msg=f"caller variables reach the child: {leaked}")

        p.release("alpha")
        stopped = p.wait_result(run_a, "stopped")
        self.assertEqual(stopped.get("result"), "stopped", msg=f"first child: {json.dumps(stopped)[:600]}")
        with self.subTest(oracle=2, result="stopped"):
            self.assertTrue(self.gone(folder_a), msg="temp folder kept after a stopped child")

        beta_call = p.wait_calls(b, 1)[0]
        beta = p.wait_target(b, ("ended",))
        run_b = str(beta.get("run"))
        with self.subTest(oracle=5):
            self.assertTrue(run_b and run_b != "None", msg=f"queued run: {json.dumps(beta)[:600]}")
            self.assertTrue(same_path(beta_call["env"].get("TMPDIR"), p.tmp / f"devloop-build-{run_b}"),
                            msg="queued child TMPDIR not <caller TMPDIR>/devloop-build-<B run>")

        self.ok(p.build("resume", run_a), "resume")
        second = p.wait_calls(a, 2)[1]
        again = self.probes(p, a, 2)[1]
        with self.subTest(oracle=3):
            self.assertTrue(same_path(second["env"].get("TMPDIR"), folder_a), msg="resume TMPDIR path")
            self.assertTrue(again.get("exists"), msg="the resumed child's TMPDIR does not exist")
            self.assertNotIn("first-child.txt", again.get("listing") or [], msg="first child's file kept")
        failed = p.wait_result(run_a, "failed")
        self.assertEqual(failed.get("result"), "failed", msg=f"resumed child: {json.dumps(failed)[:600]}")
        with self.subTest(oracle=2, result="failed"):
            self.assertTrue(self.gone(folder_a), msg="temp folder kept after a failed child")

        self.ok(p.build("resume", run_a), "second resume")
        p.wait_calls(a, 3)
        waiting = p.wait_result(run_a, "pr-waiting")
        self.assertEqual(waiting.get("result"), "pr-waiting", msg=f"third child: {json.dumps(waiting)[:600]}")
        with self.subTest(oracle=2, result="pr-waiting"):
            self.assertTrue(self.gone(folder_a), msg="temp folder kept after a pr-waiting child")


class ChildTextTest(FollowupCase):

    def test_flow2_child_text(self) -> None:
        """F2: the prompt line of a Claude slice child and a Codex slug child, the Child section, the release
        rule. O6, O7, O8."""
        p = self.probed_project()
        a = p.plan([("Alpha", "src/alpha.py", [], "S")])["Alpha"]
        p.spec("blue-widget", issue="77")
        code, out, _ = p.start(a, "blue-widget:codex")
        self.assertEqual(code, 0, msg=f"build start: exit {code}: {json.dumps(out)[:600]}")
        slice_call = p.wait_calls(a, 1)[0]
        slug_call = p.wait_calls("blue-widget", 1)[0]
        for call, name in ((slice_call, "claude"), (slug_call, "codex")):
            argv = call["argv"]
            prompt = (argv[argv.index("-p") + 1] if "-p" in argv[:-1] else "") if name == "claude" else argv[-1]
            with self.subTest(oracle=6, harness=name):
                self.assertEqual(call["name"], name, msg=f"not the {name} fake")
                self.assertIn(PROMPT_LINE, [line.strip() for line in prompt.splitlines()],
                              msg=f"{name} child prompt has no Build child line")

        child = section(BUILD_MD.read_text() if BUILD_MD.is_file() else "", "Child")
        with self.subTest(oracle=7):
            self.assertTrue(child, msg="no Child section in build.md")
            flat = re.sub(r"\s+", " ", child)
            self.assertRegex(flat, r"(?i)never ends? (a|its) turn while a subagent or (a )?background run",
                             msg="no rule: never end a turn while a subagent or background run is live")
            self.assertTrue("run_in_background: false" in flat and "Agent" in flat,
                            msg="no Claude Agent run_in_background: false rule")
            self.assertTrue("Monitor" in flat and re.search(r"(?i)until-loop", flat),
                            msg="no Monitor until-loop rule")
            self.assertRegex(flat, r"(?i)\bkit\b[^.]*\bmain\b", msg="no rule that the kit comes from main")
        release = RELEASE_MD.read_text() if RELEASE_MD.is_file() else ""
        with self.subTest(oracle=8):
            found = [part for part in re.split(r"\n\s*\n", release)
                     if "devloop build" in part and "rc: now" in part and re.search(r"(?i)\btag\b", part)]
            self.assertTrue(found, msg="release.md: no rule that a build needing kit source after the tag is rc: now")


if __name__ == "__main__":
    unittest.main()
