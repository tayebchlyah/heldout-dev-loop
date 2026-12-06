"""Start of a detached build supervisor and promotion of queued runs of `devloop build`.

Public API: `supervisor_argv`, `spawn`, `promote`.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Mapping

from build_run import child, runs

SCRIPTS = Path(__file__).resolve().parent.parent


def supervisor_argv(main: Path, run: str) -> list[str]:
    return [sys.executable, str(SCRIPTS / "devloop.py"), "build", "_supervise", run, "--repo", str(main)]


def spawn(main: Path, folder: Path, run: str, env: Mapping[str, str]) -> int:
    log = os.open(folder / "stderr.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        proc = subprocess.Popen(supervisor_argv(main, run), cwd=main, env=dict(env), stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
    finally:
        os.close(log)
    return proc.pid


def promote(main: Path, common: Path, env: Mapping[str, str]) -> list[str]:
    started: list[str] = []
    with runs.locked(common):
        changed = True
        while changed:
            changed = False
            found = runs.all_runs(common)
            shown = {data["run"]: runs.effective(data) for _, data in found}
            live = sum(1 for data in shown.values() if data.get("state") == "running")
            for folder, data in found:
                if data.get("state") != "queued":
                    continue
                deps = [shown.get(dep, {"run": dep, "state": "ended", "result": "missing"})
                        for dep in data.get("depends_on", [])]
                bad = next((d for d in deps if d.get("state") == "ended" and d.get("result") != "merged"), None)
                if bad is not None:
                    why = "missing" if bad["result"] == "missing" else f"ended {bad['result']}"
                    runs.update(folder, state="ended", ended=runs.now_iso(), result="cancelled",
                                report=f"dependency {bad['run']} {why}")
                    changed = True
                    break
                if all(d.get("state") == "ended" for d in deps) and live < data["jobs"]:
                    try:
                        pid = spawn(main, folder, data["run"], child.child_env(env, folder, data["jobs"]))
                    except OSError as exc:
                        runs.update(folder, state="ended", ended=runs.now_iso(), result="failed",
                                    report=f"supervisor start failed: {exc}")
                    else:
                        runs.update(folder, state="running", supervisor_pid=pid)
                        started.append(data["run"])
                    changed = True
                    break
    return started
