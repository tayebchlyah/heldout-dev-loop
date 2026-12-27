"""Re-time of the red ids of the gate time ratchet: `commands.gate_retime` at the main ref, one id at a time."""

from __future__ import annotations

import shutil
from pathlib import Path

import gate_route
import ratchet
from merge_check import read_config

CAP = 10


def gate_ratchet(top: Path, reports: Path, main_ref: str | None, log: Path,
                 env: dict[str, str]) -> tuple[dict, dict[str, float | None]]:
    """The gate `ratchet` payload after the re-time of its red ids, and the re-timed times for `write_record`."""
    payload = ratchet.check("gate", top, reports, main_ref, log)
    command = ((read_config(top, main_ref) or {}).get("commands") or {}).get("gate_retime") if main_ref else None
    if payload["state"] != "checked" or not payload["red"]:
        state = "none"
    elif not isinstance(command, str) or not command:
        state = "unmapped"
    elif len(payload["red"]) > CAP:
        state = "over-cap"
    else:
        state = "done"
    if state != "done":
        payload["retime"] = {"state": state, "items": []}
        return payload, {}
    loaded = {item["id"]: item["seconds"] for item in payload["red"]}
    retimed: dict[str, float | None] = {}
    for n, cid in enumerate(sorted(loaded), 1):
        folder = log.parent / f"{log.stem}-retime-{n}"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir()
        run = gate_route.run(["sh", "-c", command], log.parent / f"{log.stem}-retime-{n}.log", top,
                             {**env, "DEVLOOP_TEST_IDS": cid, "DEVLOOP_REPORT_DIR": str(folder)})
        if run["route"] == "supervisor" and run["exit"] == gate_route.FAILED_EXIT:
            with log.open("ab") as out:
                out.write(Path(run["log"]).read_bytes())
            payload["retime"] = {"state": "route-failed", "items": []}
            return payload, {}
        retimed[cid] = ratchet.read_times(top, folder)[0].get(cid) if run["exit"] == 0 else None
    payload = ratchet.check("gate", top, reports, main_ref, log, retimed)
    payload["retime"] = {"state": "done", "items": [
        {"id": cid, "loaded": loaded[cid], "seconds": None if t is None else round(t, 1)}
        for cid, t in sorted(retimed.items())]}
    return payload, retimed
