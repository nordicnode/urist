#!/usr/bin/env python3
"""Probe 3 — what is the sole CLOTHESMAKER doing while the
clothier's ConstructBuilding job sits unclaimed?

Reloads the pristine state, places a clothier at (100,96,65),
then burst-observes until the job is claimed (or 600 s wall),
logging per sample:

- Bembul's FULL units record (goal, needs, emotions, counters,
  social, stress, job, pos) — is he on break / at a party /
  doing anything invisible to the idle flag?
- Whether Bembul takes ANY other job during the window.
- The jobs-list composition (counts_by_type) — what else is
  pending that 20+ idle dwarves are not taking.
- Tick + the clothier job's worker.

If Bembul takes other jobs or shows a break/party state, the
~9.5k-tick claim latency is about HIS availability, not the
assignment sweep. If he takes nothing and shows nothing, the
sweep itself is the pace.

Scratch only. Ends with the game paused. Logs JSONL to
probe3.jsonl; summary to probe3-summary.json. Tolerates one
RPC transport failure per sample (reconnect + retry once).
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

RPC_PORT = 5002
BURST_S = 2.0
MAX_WALL_S = 600.0
LOG_PATH = HERE / "probe3.jsonl"
SUMMARY_PATH = HERE / "probe3-summary.json"


def log(rec: dict) -> None:
    rec["t_wall"] = round(time.time(), 1)
    with open(LOG_PATH, "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")
    print(json.dumps(rec, default=str), flush=True)


def read(client, section: str) -> dict:
    return actions._read_section(client, section, timeout=30.0)


def robust_sample(client, bid, center, tag):
    """One paused sample; on a transport failure reconnect once."""
    for attempt in range(2):
        try:
            if not actions.get_paused(client):
                actions.set_paused(client, True, send_space=False)
            buildings = read(client, "buildings")
            jobs = read(client, "jobs")
            units = read(client, "units")
            status = read(client, "status")
            break
        except Exception as exc:  # noqa: BLE001
            log({"phase": tag, "transport_error": repr(exc),
                 "attempt": attempt})
            if attempt == 1:
                raise
            client = DFHackClient(port=RPC_PORT)
            time.sleep(2)
    cits = list(units.get("citizens") or [])
    b = next((c for c in cits if c.get("id") == 13525), None)
    job = next((j for j in jobs.get("list") or []
                if j.get("type") == "ConstructBuilding"
                and j.get("pos") == center), None)
    rec = {
        "phase": tag,
        "tick": status.get("year_tick"),
        "n_idle": len([c for c in cits if c.get("idle")]),
        "bembul": b,
        "bembul_other_jobs": [
            {"id": j.get("id"), "type": j.get("type"),
             "pos": j.get("pos")}
            for j in jobs.get("list") or []
            if j.get("worker") == 13525
            and j.get("type") != "ConstructBuilding"],
        "job_counts": jobs.get("counts_by_type"),
        "clothier_job": None if job is None else {
            "id": job.get("id"), "worker": job.get("worker"),
            "suspend": job.get("suspend")},
        "stage": next(
            (x.get("construction_stage") for x in
             buildings.get("list") or [] if x.get("id") == bid),
            None),
    }
    log(rec)
    return rec, client


def burst(client):
    actions.unpause_with_guard(client)
    time.sleep(BURST_S)
    actions.set_paused(client, True, send_space=False)


def main() -> int:
    r = subprocess.run(
        ["/home/mikey/urist/.venv/bin/python",
         str(HERE / "start_scratch.py")],
        capture_output=True, text=True, timeout=300)
    print(r.stdout, flush=True)
    print(r.stderr, file=sys.stderr, flush=True)
    if r.returncode != 0:
        return 3
    client = DFHackClient(port=RPC_PORT)
    if not actions.get_paused(client):
        actions.set_paused(client, True, send_space=False)
    t_place = time.time()
    try:
        res = actions.build_workshop(
            client, "clothier", (100, 96, 65), build_timeout=15.0)
    except Exception as exc:  # noqa: BLE001
        log({"phase": "place", "raised": repr(exc)})
        return 2
    bid = (res.detail or {}).get("building_id")
    log({"phase": "place", "ok": res.ok, "reason": res.reason,
         "building_id": bid})
    b = next((x for x in
              read(client, "buildings").get("list") or []
              if x.get("id") == bid), None)
    center = b.get("center") if b else [101, 97, 65]
    t0 = time.time()
    claimed = None
    last = None
    while time.time() - t0 < MAX_WALL_S:
        burst(client)
        try:
            last, client = robust_sample(client, bid, center,
                                         "watch")
        except Exception as exc:  # noqa: BLE001
            log({"phase": "watch", "fatal": repr(exc)})
            break
        cj = last.get("clothier_job") or {}
        if cj.get("worker") is not None:
            claimed = {
                "worker": cj["worker"],
                "tick": last["tick"],
                "t_wall_since_place": round(
                    time.time() - t_place, 1)}
            break
    summary = {"building_id": bid, "center": center,
               "claimed": claimed, "last": last}
    try:
        actions.set_paused(client, True, send_space=False)
    except Exception as exc:  # noqa: BLE001
        summary["final_pause_error"] = repr(exc)
    with open(SUMMARY_PATH, "w") as f:
        json.dump(summary, f, indent=2, default=str)
    print("SUMMARY " + json.dumps(summary, default=str), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
