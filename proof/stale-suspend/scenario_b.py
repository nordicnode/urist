#!/usr/bin/env python3
"""Scenario B (daemon-level, HAL decision): the stale suspend
through the live loop.

Observed baseline behaviour (2026-12-06, scratch): a HAL
suspend posted for a live gather is validated against a
tick-start collect and then fails at act() with the exact
live text — the post->execute gap (~50 s on this fast fort)
is longer than a gather's life, so the job is gone by
execution time. That IS the daemon-level race (phase A).
A follow-up suspend on the same goal_key inside 180 s then
lands in backoff (phase B, the 3175 shape).

Flow (daemon HTTP API + read-only journal only):
  A. Designate a gather box if none queued; wait for
     Mestthos to take a GatherPlants job; post HAL decision
     [suspend_job, goal_key needs:eat-suspend]; resume loop;
     poll the journal for the HAL suspend row.
     BASELINE: ok=0 "stale suspend (VG-26 race)".
     FIXED: ok=1 "already gone" (job was in the tick-start
     collect — the evidence the fix keys on — but gone at act).
     If the row lands ok=1 with a plain suspend reason (no
     race this attempt), retry with a fresh gather (max 3).
  B. Within 180 s of a phase-A ok=0 row: pick a queued
     (unclaimed) GatherPlants job from GET /v1/jobs, post HAL
     decision [suspend_job that job, NO unit, goal_key
     needs:eat-suspend] and watch the next tick.
     BASELINE: status backoff. FIXED: executes ok=1.

Usage: .venv/bin/python proof/stale-suspend/scenario_b.py
       --daemon-url http://127.0.0.1:8799
       --state-dir ~/.config/df-agent-harness-stale-suspend-base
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
        return {}  # daemon busy with a tick; poll again
    lst = (out.get("units") if isinstance(out, dict) else out) or []
    for c in lst:
        if c.get("id") == UNIT:
            return c.get("job") or {}
    return {}


def _jobs_list() -> list:
    try:
        jobs = _req("GET", "/v1/jobs")
    except Exception:
        return []  # daemon busy with a tick; poll again
    return (jobs.get("list") if isinstance(jobs, dict) else None) or []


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
          f"{str(r)[:200]}", flush=True)


def _post_hal(actions: list[dict], note: str) -> dict:
    snap = _req("GET", "/v1/snapshot")
    body = {
        "base_snapshot_tick": snap.get("tick"),
        "base_loop_tick": snap.get("loop_tick"),
        "actions": actions,
        "reasoning": f"stale-suspend scenario B: {note}",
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


def _job_suspended(jid: int) -> bool:
    """Suspend flag for a job id, from the jobs list (the
    unit's job dict does not reliably carry it)."""
    for j in _jobs_list():
        if isinstance(j, dict) and j.get("id") == jid:
            return bool(j.get("suspend"))
    return False


def _wait_fresh_gather(exclude_id: int | None,
                       timeout: float = 300.0) -> dict:
    """Wait (loop running) until the unit is on a GatherPlants
    job that is not ``exclude_id`` and not already suspended."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = _unit_job()
        if (job.get("type") == "GatherPlants" and job.get("id")
                and job.get("id") != exclude_id
                and not _job_suspended(job["id"])):
            return job
        time.sleep(5)
    return {}


# ---- Phase A: race (up to 5 attempts) ----
race_row = None
last_jid: int | None = None
for attempt in (1, 2, 3, 4, 5):
    _ensure_gather_jobs()
    job = _unit_job()
    if (job.get("type") != "GatherPlants" or not job.get("id")
            or _job_suspended(job["id"])
            or job.get("id") == last_jid):
        print(f"[{_now()}] attempt {attempt}: waiting for a "
              f"fresh gather ...", flush=True)
        _loop(False)
        job = _wait_fresh_gather(last_jid)
        if not job:
            print(f"[{_now()}] attempt {attempt}: TIMEOUT "
                  f"waiting for a gather", flush=True)
            continue
        _loop(True)
    else:
        # Detected within one 5 s poll of him taking it; wait
        # 8 s so the tick's collect->act window lands near the
        # end of the gather's life (observed life ~40-55 s).
        print(f"[{_now()}] attempt {attempt}: job #{job['id']} "
              f"detected; waiting 8 s before posting ...",
              flush=True)
        time.sleep(8)
    jid = job["id"]
    print(f"[{_now()}] attempt {attempt}: staging on "
          f"GatherPlants #{jid}", flush=True)
    max_id = _journal(
        "SELECT COALESCE(MAX(id), 0) FROM decisions")[0][0]
    _post_hal([{"action": "suspend_job",
                "kwargs": {"job_id": f"job_{jid}",
                           "unit": f"unit_{UNIT}"},
                "goal_key": "needs:eat-suspend",
                "reason": (f"Mestthos is hungry mid-gather; "
                           f"suspend job_{jid} so he can eat")}],
              f"phase A attempt {attempt}")
    _loop(False)
    row = _wait_hal_suspend(jid, max_id, 600)
    if row is None:
        print(f"[{_now()}] attempt {attempt}: TIMEOUT waiting "
              f"for the suspend row", flush=True)
        continue
    print(f"[{_now()}] PHASE A row: id={row[0]} tick={row[1]} "
          f"ok={row[5]} status={row[7]} result={row[6]!r}", flush=True)
    if row[5] == 0 and "stale suspend" in (row[6] or ""):
        race_row = row
        break
    if row[5] == 1 and "already gone" in (row[6] or ""):
        race_row = row
        break
    print(f"[{_now()}] attempt {attempt}: no race (plain "
          f"ok={row[5]}); retrying with a fresh gather", flush=True)
    last_jid = jid
    _loop(False)  # let the game run: the suspended job vanishes
    # and he takes the next gather; the next attempt waits for it.
    time.sleep(30)
if race_row is None:
    print("SCENARIO B: no race row in 5 attempts", flush=True)
    raise SystemExit(3)

# ---- Phase B: backoff probe (only meaningful <180 s after
# a phase-A ok=0 failure) ----
if race_row[5] == 0:
    # The row's kwargs hold the staged job id; exclude it.
    try:
        staged = json.loads(race_row[4] or "{}").get("job_id")
    except Exception:
        staged = None
    q = _queued_gather(exclude={staged} if staged else None)
    print(f"[{_now()}] backoff probe queued gather: #{q}", flush=True)
    if q is not None:
        max_id = race_row[0]
        _post_hal([{"action": "suspend_job",
                    "kwargs": {"job_id": f"job_{q}"},
                    "goal_key": "needs:eat-suspend",
                    "reason": "follow-up suspend (backoff probe)"}],
                  "phase B backoff probe")
        deadline = time.time() + 420
        probe = None
        while time.time() < deadline:
            time.sleep(10)
            rows = _journal(
                "SELECT id, tick, ok, result, status, kwargs "
                "FROM decisions WHERE action = 'suspend_job' "
                "AND decider = 'hal' AND id > ? ORDER BY id",
                (max_id,))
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
        print(f"[{_now()}] PHASE B row: {probe}", flush=True)
print("SCENARIO B DONE", flush=True)
