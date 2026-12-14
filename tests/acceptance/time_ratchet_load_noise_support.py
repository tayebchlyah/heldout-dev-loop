#!/usr/bin/env python3
"""Shared fixtures of the held-out time ratchet load noise tests (spec: Time Ratchet Load Noise).

Seams: the stdout JSON and exit code of `devloop.py gate --summary` and `merge-check` (the kit source,
`skill/scripts/devloop.py`), `dev-loop.json` `commands.gate_retime`, the gate record folder
`<git common dir>/dev-loop/test-times/gate/` (a record: `times`, an object id to seconds, and `skipped`, a list of
ids). Each repo is the `RatchetRepo` of `time_ratchet_support.py`.

Fixture choices the spec leaves open:
- The gate fixture script also prints the fixture `log.txt` (when set) on stdout: the gate log.
- The re-time fixture `retime.sh` appends `$DEVLOOP_TEST_IDS` as one line to `retime.log`, then writes
  `fixture.xml` into `$DEVLOOP_REPORT_DIR`: one `testcase` shaped as the gate fixture writes it (the name is the
  part of the id after its last `::`, no classname), at the time set for that name, and exits with the set code.
  It holds the folder `busy` for 0.3 s; a run that finds it held appends a line to `overlap.log`.
- `retime=True`: a second `main` commit, pushed, maps `commands.gate_retime` to `sh '<retime.sh>'`; the base run
  is a green `gate --summary` in the clean main checkout at that commit.
- A branch is the worktree `feat/x` with one commit (`src/feature.py`), so its tree is not the tree of `main`.
"""

from __future__ import annotations

import json
from pathlib import Path

from merge_check_binding_support import config_text
from time_ratchet_support import BASE, UNSET, RatchetRepo

RUNNER = """#!/bin/sh
F='@FIX@'
echo ran >> "$F/ran.log"
if [ -f "$F/log.txt" ]; then cat "$F/log.txt"; fi
mkdir -p "$DEVLOOP_REPORT_DIR"
if [ -f "$F/report.xml" ]; then cp "$F/report.xml" "$DEVLOOP_REPORT_DIR/fixture.xml"; fi
exit "$(cat "$F/exit")"
"""

RETIME = """#!/bin/sh
F='@FIX@'
ID="$DEVLOOP_TEST_IDS"
printf '%s\\n' "$ID" >> "$F/retime.log"
mkdir "$F/busy" 2>/dev/null || echo overlap >> "$F/overlap.log"
sleep 0.3
NAME="${ID##*::}"
T=1
if [ -f "$F/retime/$NAME" ]; then T="$(cat "$F/retime/$NAME")"; fi
mkdir -p "$DEVLOOP_REPORT_DIR"
printf '<?xml version="1.0" encoding="utf-8"?>\\n<testsuites><testsuite name="fixture" tests="1"><testcase name="%s" time="%s"></testcase></testsuite></testsuites>\\n' "$NAME" "$T" > "$DEVLOOP_REPORT_DIR/fixture.xml"
rmdir "$F/busy" 2>/dev/null
exit "$(cat "$F/retime-exit")"
"""


def junit_cases(cases: list[tuple[str, float, str | None]]) -> str:
    """One JUnit file: a `testcase` per `(name, seconds, classname)`, no `classname` attribute for None."""
    parts = []
    for name, seconds, classname in cases:
        attr = f' classname="{classname}"' if classname else ""
        parts.append(f'<testcase{attr} name="{name}" time="{seconds}"></testcase>')
    return (f'<?xml version="1.0" encoding="utf-8"?>\n<testsuites><testsuite name="fixture" tests="{len(parts)}">'
            + "".join(parts) + "</testsuite></testsuites>\n")


def is_id(value: object, name: str) -> bool:
    """`value` is a test id whose last part is `name`: equal to it, or ending with `::<name>`."""
    return isinstance(value, str) and (value == name or value.endswith("::" + name))


def ids_named(values: object, name: str) -> list[str]:
    if not isinstance(values, list):
        raise AssertionError(f"not a list: {values!r}")
    return [value for value in values if is_id(value, name)]


def record_time(record: dict, name: str) -> float | None:
    times = record.get("times") or {}
    found = [seconds for key, seconds in times.items() if is_id(key, name)]
    if len(found) > 1:
        raise AssertionError(f"two record ids for {name}: {times}")
    return found[0] if found else None


class NoiseRepo(RatchetRepo):
    """A `RatchetRepo` with a gate log and a re-time fixture command."""

    def __init__(self, root: Path, retime: bool = False, test_time: object = UNSET) -> None:
        super().__init__(root, test_time=test_time)
        (self.fix / "run.sh").write_text(RUNNER.replace("@FIX@", str(self.fix)))
        script = self.fix / "retime.sh"
        script.write_text(RETIME.replace("@FIX@", str(self.fix)))
        script.chmod(0o755)
        self.retime_command = f"sh '{script}'"
        self.set_retime({})
        if retime:
            self.extra["commands"] = {**self.extra["commands"], "gate_retime": self.retime_command}
            self.advance_main({"dev-loop.json": config_text(**self.extra)}, "Map the re-time command")

    def set_retime(self, times: dict[str, float], exit_code: int = 0) -> None:
        """The re-time times by name, the re-time exit code; the call and overlap logs emptied."""
        folder = self.fix / "retime"
        folder.mkdir(exist_ok=True)
        for path in folder.iterdir():
            path.unlink()
        for name, seconds in times.items():
            (folder / name).write_text(f"{seconds}\n")
        (self.fix / "retime-exit").write_text(f"{exit_code}\n")
        (self.fix / "retime.log").unlink(missing_ok=True)
        (self.fix / "overlap.log").unlink(missing_ok=True)

    def retime_calls(self) -> list[str]:
        log = self.fix / "retime.log"
        return log.read_text().splitlines() if log.exists() else []

    def overlaps(self) -> int:
        log = self.fix / "overlap.log"
        return len(log.read_text().splitlines()) if log.exists() else 0

    def set_log(self, text: str | None) -> None:
        log = self.fix / "log.txt"
        if text is None:
            log.unlink(missing_ok=True)
        else:
            log.write_text(text)

    def fixture_xml(self, xml: str, exit_code: int = 0) -> None:
        (self.fix / "report.xml").write_text(xml)
        (self.fix / "exit").write_text(f"{exit_code}\n")

    def record(self, cwd: Path) -> dict | None:
        path = self.records("gate") / f"{self.tree(cwd)}.json"
        return json.loads(path.read_text()) if path.is_file() else None

    def base_run(self, times: dict[str, float] | None = None) -> None:
        self.fixture(times or BASE)
        code, payload = self.gate(self.repo)
        if code != 0 or not self.record(self.repo):
            raise AssertionError(f"the base run is not green with a record: {payload}")

    def branch(self, name: str = "feat/x") -> Path:
        wt = self.worktree(name)
        self.commit(wt, {"src/feature.py": "def feature():\n    return 1\n"}, "Add the feature")
        return wt
