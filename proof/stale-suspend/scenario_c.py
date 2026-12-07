#!/usr/bin/env python3
"""Scenario C (daemon-level, deterministic race): the stale
suspend with tick-start evidence present.

Scenario B's natural race usually has the job complete BEFORE
the tick's collect, so the tick-start evidence is absent and
the fix correctly fails closed (row 14 on the fixed daemon:
ok=0, evidence-absent shape). This script creates the
evidence-PRESENT window deterministically:

  1. Stage: post HAL [suspend_job] for a fresh gather; the
     tick lands it ok=1.
  2. Freeze: the moment the ok=1 row lands, pause the loop
     (the game pauses, so the suspended gather stays listed —
     it only vanishes once the dwarf abandons it, which needs
     running game time).
  3. Race: post HAL [dig_to_completion P1 (no box/mode — the
     harness re-sites it to the derived site), suspend_job P2,
     goal_key needs:eat-suspend] + resume loop. The race tick's
     collect lists the job (frozen) so validation passes AND
     the tick-start evidence contains it; the dig's
     _wait_for_paused bursts then run the game mid-tick, the
     suspended gather vanishes during them, and the suspend
     executes after.
     BASELINE: ok=0 "stale suspend (VG-26 race)" + a follow-up
     suspend on needs:eat-suspend lands in backoff.
     FIXED: ok=1 "already gone", no backoff, no eat-map entry.
  4. Backoff probe: a queued (unclaimed) GatherPlants job,
     suspend with NO unit, goal_key needs:eat-suspend.
     BASELINE: status backoff. FIXED: executes ok=1.

All through the daemon HTTP API + read-only journal only.
Usage: .venv/bin/python proof/stale-suspend/scenario_c.py
       --daemon-url http://127.0.0.1:8799
       --state-dir ~/.config/df-agent-harness-stale-suspend
       --unit 5412
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
import urllib.request
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--daemon-url", default="http://127.0.0.1:8799")
ap.add_argument("--state-dir", required=True)
ap.add_argument("--unit", type=int, default=5412)
args = ap.parse_args()

base = args.daemon_url.rstrip("/")
token = (Path(args.state_dir) / "token").read_text().strip()
UNIT = args.unit
DB = Path(args.state_dir) / "journal.db"


def _req(method: str, path: str,
         body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        base + path, data=data, method=method,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read().decode())


def _journal(sql: str, params: tuple = ()) -> list:
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def _now() -> str:
    return time.strftime("%H:%M:%S")


def _unit_job() -> dict:
    try:
        out = _req("GET", "/v1/units?kind=citizens&fresh=1")
    except Exception:
        return {}
    lst = (out.get("units") if isinstance(out, dict) else out) or []
    for c in lst:
        if c.get("id") == UNIT:
            return c.get("job") or {}
    return {}


def _jobs_list() -> list:
    try:
        jobs = _req("GET", "/v1/jobs")
    except Exception:
        return []
    return (jobs.get("list") if isinstance(jobs, dict) else None) or []


def _job_suspended(jid: int) -> bool:
    for j in _jobs_list():
        if isinstance(j, dict) and j.get("id") == jid:
            return bool(j.get("suspend"))
    return False


def _queued_gather(exclude: set[int] | None = None) -> int | None:
    for j in _jobs_list():
        if (isinstance(j, dict)
                and j.get("type") == "GatherPlants"
                and not j.get("worker")
                and not j.get("suspend")
                and (exclude is None or j.get("id") not in exclude)):
            return j.get("id")
    return None


def _gather_box() -> list[int]:
    snap = _req("GET", "/v1/snapshot")
    m = re.search(r"gather plants at \[([0-9, ]+)\]",
                  snap.get("text") or "")
    if m:
        return [int(x) for x in m.group(1).split(",")]
    return [137, 83, 175, 147, 93, 175]


def _ensure_gather_jobs() -> None:
    if any(isinstance(j, dict) and j.get("type") == "GatherPlants"
           for j in _jobs_list()):
        return
    box = _gather_box()
    r = _req("POST", "/v1/actions/designate_gather", {"box": box})
    print(f"[{_now()}] designated gather box {box}: "
          f"{str(r)[:150]}", flush=True)


def _post_hal(actions: list[dict], note: str) -> dict:
    snap = _req("GET", "/v1/snapshot")
    body = {
        "base_snapshot_tick": snap.get("tick"),
        "base_loop_tick": snap.get("loop_tick"),
        "actions": actions,
        "reasoning": f"stale-suspend scenario C: {note}",
    }
    r = _req("POST", "/v1/decider/decision", body)
    print(f"[{_now()}] posted HAL decision ({note}): {r}", flush=True)
    return r


def _loop(paused: bool) -> None:
    r = _req("POST",
             f"/v1/control/daemon/{'pause' if paused else 'resume'}")
    print(f"[{_now()}] loop {'paused' if paused else 'resumed'}: {r}",
          flush=True)


def _wait_hal_suspend(job_id: int, after_id: int,
                      timeout: float) -> tuple | None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(3)
        rows = _journal(
            "SELECT id, tick, decider, goal_key, kwargs, ok, "
            "result, status FROM decisions WHERE action = "
            "'suspend_job' AND decider = 'hal' AND id > ? "
            "ORDER BY id",
            (after_id,))
        for r in rows:
            try:
                kw = json.loads(r[4] or "{}")
            except Exception:
                continue
            if kw.get("job_id") == job_id:
                return r
    return None


def _wait_fresh_gather(exclude_id: int | None,
                       timeout: float = 300.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = _unit_job()
        if (job.get("type") == "GatherPlants" and job.get("id")
                and job.get("id") != exclude_id
                and not _job_suspended(job["id"])):
            return job
        time.sleep(5)
    return {}


# ---- Phase 1: stage the suspend (ok=1), up to 3 attempts ----
stage_row = None
jid = None
last_jid: int | None = None
for attempt in (1, 2, 3):
    _ensure_gather_jobs()
    job = _unit_job()
    if (job.get("type") != "GatherPlants" or not job.get("id")
            or _job_suspended(job["id"])
            or job.get("id") == last_jid):
        print(f"[{_now()}] stage attempt {attempt}: waiting for "
              f"a fresh gather ...", flush=True)
        _loop(False)
        job = _wait_fresh_gather(last_jid)
        if not job:
            print(f"[{_now()}] stage attempt {attempt}: TIMEOUT",
                  flush=True)
            continue
        _loop(True)
    jid = job["id"]
    print(f"[{_now()}] stage attempt {attempt}: suspending "
          f"GatherPlants #{jid}", flush=True)
    max_id = _journal(
        "SELECT COALESCE(MAX(id), 0) FROM decisions")[0][0]
    _post_hal([{"action": "suspend_job",
                "kwargs": {"job_id": f"job_{jid}",
                           "unit": f"unit_{UNIT}"},
                "goal_key": "needs:eat-suspend",
                "reason": (f"Mestthos is hungry mid-gather; "
                           f"suspend job_{jid} so he can eat")}],
              f"stage suspend attempt {attempt}")
    _loop(False)
    row = _wait_hal_suspend(jid, max_id, 600)
    if row is None:
        print(f"[{_now()}] stage attempt {attempt}: TIMEOUT",
              flush=True)
        continue
    print(f"[{_now()}] STAGE row: id={row[0]} tick={row[1]} "
          f"ok={row[5]} status={row[7]} result={row[6]!r}", flush=True)
    if row[5] == 1 and "already gone" not in (row[6] or ""):
        stage_row = row
        break
    print(f"[{_now()}] stage attempt {attempt}: no clean stage "
          f"(ok={row[5]}); retrying", flush=True)
    last_jid = jid
    _loop(False)
    time.sleep(30)
if stage_row is None:
    print("SCENARIO C: no clean staging suspend", flush=True)
    raise SystemExit(3)

# ---- Phase 2: freeze the vanish clock at once ----
_loop(True)
print(f"[{_now()}] frozen: job #{jid} suspended, game paused",
      flush=True)

# ---- Phase 3: race tick — dig bursts, then the re-post ----
max_id = stage_row[0]
_post_hal([
    {"action": "dig_to_completion",
     "kwargs": {},
     "priority": 1,
     "reason": "dig the derived down-stair site (burst window)"},
    {"action": "suspend_job",
     "kwargs": {"job_id": f"job_{jid}", "unit": f"unit_{UNIT}"},
     "goal_key": "needs:eat-suspend",
     "priority": 2,
     "reason": (f"Mestthos is hungry mid-gather; suspend "
                f"job_{jid} so he can eat (re-post)")},
], "race tick: dig + re-post suspend")
_loop(False)
race = _wait_hal_suspend(jid, max_id, 1200)
if race is None:
    print("TIMEOUT waiting for the race suspend row", flush=True)
    raise SystemExit(4)
print(f"[{_now()}] RACE row: id={race[0]} tick={race[1]} "
      f"ok={race[5]} status={race[7]} result={race[6]!r}", flush=True)
dig = _journal(
    "SELECT id, tick, ok, result, status FROM decisions "
    "WHERE action = 'dig_to_completion' AND id > ? "
    "ORDER BY id DESC LIMIT 1", (max_id,))
print(f"dig row: {dig}", flush=True)

# ---- Phase 4: backoff probe ----
q = _queued_gather(exclude={jid})
print(f"[{_now()}] backoff probe queued gather: #{q}", flush=True)
if q is not None:
    max_id = race[0]
    _post_hal([{"action": "suspend_job",
                "kwargs": {"job_id": f"job_{q}"},
                "goal_key": "needs:eat-suspend",
                "reason": "follow-up suspend (backoff probe)"}],
              "backoff probe")
    deadline = time.time() + 420
    probe = None
    while time.time() < deadline:
        time.sleep(10)
        rows = _journal(
            "SELECT id, tick, ok, result, status, kwargs FROM "
            "decisions WHERE action = 'suspend_job' AND decider "
            "= 'hal' AND id > ? ORDER BY id", (max_id,))
        for r in rows:
            try:
                kw = json.loads(r[5] or "{}")
            except Exception:
                continue
            if kw.get("job_id") == q:
                probe = r
                break
        if probe:
            break
    print(f"[{_now()}] PROBE row: {probe}", flush=True)
print("SCENARIO C DONE", flush=True)
