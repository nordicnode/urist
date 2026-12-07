#!/usr/bin/env python3
"""Probe 2: save/reload — do designations survive, and are job ids
re-based?

Mechanism M3 from the brief: a save/reload re-basing the job-id
counter could make a fresh job's id collide with a pre-mark id in
`before_ids`, so `_job_or_gone` misses the job — and if that job
is then claimed and cancelled, the plant reads present-but-unmarked
with no job visible (the mark-consumed shape).

Predictions before running:
  P2a. A quicksave + load leaves the marks on watched dead shrubs
       exactly as they were (DF saves designations).
  P2b. GatherPlants job ids are stable across the reload (the id
       counter resumes from the saved max, not from 0) — so a
       fresh job after a reload cannot collide with `before_ids`.
  P2c. If either prediction fails, M3 is a live mechanism and the
       harness's `before_ids` handling (and its own reload flows)
       needs the fix, not the mark-consumed branch.

Method (two phases; the BEFORE record is written to reload.json
before any mutation, so a failure mid-reload still leaves it):
  Phase A. Census z=65; pick 5 dead shrubs currently marked and
  5 live shrubs with live GatherPlants jobs; record marks + job
  ids. Quicksave (one attempt, 300 s timeout — a save blocks the
  RPC server for tens of seconds while the client's default socket
  timeout is 5 s; a short timeout + retry just piles up timed-out
  connections).
  Reload. `load-save` refuses from inside a running fort
  ("Can't find title or load game screen" — observed), so the
  reload is a process restart: kill DF by PID (cwd-confirmed,
  reload_fort.kill_df), relaunch ./dfhack on the same display /
  RPC port WITHOUT restoring the save (the scratch tree's save
  dir already holds the quicksaved state), skip the intro, and
  `load-save` from the title screen — exactly the harness's own
  reload path.
  Phase B. Re-census; compare marks and job ids.

Writes reload.json next to this script. Game is left PAUSED at
the end. NOTE: the DF pid changes on the restart — re-record
stack.json afterwards.
"""

from __future__ import annotations

import json
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))
sys.path.insert(0, str(WORKTREE / "scripts"))

import reload_fort as rf  # noqa: E402
from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

RPC_PORT = 5019
DISPLAY = ":113"
Z = 65
RECT = {"x0": 0, "y0": 0, "z0": Z, "x1": 191, "y1": 191, "z1": Z,
        "kind": "shrub"}
SAVE = "gen2-region7-00332-0-00334-06-21"
OUT = HERE / "reload.json"
SCRATCH_ROOT = Path(
    "/home/hatch/workspace/df-agent-harness/scratch/"
    "mark-consumed-trigger-idea")
SCRATCH_DF = SCRATCH_ROOT / "df"
MAIN_CHECKOUT = Path("/home/hatch/workspace/df-agent-harness")

STATE_CHUNK = """
result = {
  tick = df.global.world.frame_counter,
  year = df.global.cur_year,
  year_tick = df.global.cur_year_tick,
  paused = df.global.pause_state,
}
dfh_print(result)
"""

JOBS_CHUNK = """
local jobs = dfh_arr()
local n = 0
local node = df.global.world.jobs.list
local guard = 0
while node ~= nil and guard < 100000 do
  guard = guard + 1
  local job = node.item
  if job ~= nil and tostring(df.job_type[job.job_type]) == 'GatherPlants' then
    n = n + 1
    jobs[#jobs+1] = {id = job.id,
      pos = dfh_arr({job.pos.x, job.pos.y, job.pos.z})}
  end
  node = node.next
end
result = {count = n, jobs = jobs}
dfh_print(result)
"""


def _retry(fn, attempts=4):
    last = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - retried, then raised
            last = exc
            print(f"  rpc retry {i + 1}/{attempts}: {exc!r:.120}",
                  flush=True)
            time.sleep(2.0)
    raise last


def _run_inline(client, chunk, timeout=60.0):
    code = (actions._LUA_DIR / "json.lua").read_text() \
        + "\nPARAMS = {}\n" + chunk
    return _retry(lambda: client.run_lua_json(code, timeout=timeout))


def _helper(client, name, params, timeout=120.0):
    return _retry(lambda: actions._run_helper(client, name, params,
                                              timeout=timeout))


def _restart_df() -> DFHackClient:
    """Kill the scratch DF by PID (cwd-confirmed) and relaunch it
    on the same display / RPC port, WITHOUT restoring the save,
    then load-save from the title screen. Returns a fresh client
    on the reloaded game (paused)."""
    print("RESTART killing scratch DF ...", flush=True)
    killed = rf.kill_df(SCRATCH_DF)
    print(f"RESTART killed DF pids {killed}", flush=True)
    time.sleep(2)
    env = rf.launch_env()
    env["DISPLAY"] = DISPLAY
    if not env.get("LD_LIBRARY_PATH"):
        from dfagent_harness import deblibs as _dl
        ld = _dl.deblibs_ld_library_path(MAIN_CHECKOUT)
        if ld:
            env["LD_LIBRARY_PATH"] = ld
    log = open(SCRATCH_ROOT / "dfhack-reload.log", "ab")

    def _detach() -> None:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

    subprocess.Popen(["./dfhack"], cwd=SCRATCH_DF, env=env,
                     stdin=subprocess.DEVNULL, stdout=log,
                     stderr=subprocess.STDOUT, start_new_session=True,
                     preexec_fn=_detach)
    client = DFHackClient(port=RPC_PORT)
    for _ in range(60):
        try:
            client.run_lua("dfh_print('hi')")
            break
        except Exception:
            time.sleep(2)
    else:
        raise RuntimeError("scratch RPC never came up after restart")
    print("RESTART RPC up; skipping intro ...", flush=True)
    time.sleep(5)
    rf.send_space(client)
    time.sleep(2)
    print(f"RESTART load-save {SAVE} ...", flush=True)
    client.run_command("load-save", SAVE, timeout=300.0)
    state = rf.wait_fort(client)
    st = state.get("status") or {}
    if not st.get("paused"):
        print("RESTART came up UNPAUSED; pausing at once", flush=True)
        actions.set_paused(client, True)
    paused_now = actions.get_paused(client)
    print(f"RESTART loaded: focus={st.get('focus')} "
          f"date={st.get('date')} paused={paused_now}", flush=True)
    if not paused_now:
        raise RuntimeError("reloaded game is not paused")
    return client


def main() -> int:
    client = DFHackClient(port=RPC_PORT)
    if not actions.get_paused(client):
        actions.set_paused(client, True, send_space=False)
    st0 = _run_inline(client, STATE_CHUNK)
    print(f"BEFORE state={st0}", flush=True)

    census = _helper(client, "probe_plants.lua", RECT)
    marked_dead = [tuple(p["pos"]) for p in census["plants"]
                   if p.get("dead") is True and p.get("marked") is True]
    jobs0 = _run_inline(client, JOBS_CHUNK)
    live_jobs = [(j["id"], tuple(j["pos"]))
                 for j in jobs0.get("jobs") or []]
    print(f"BEFORE marked_dead={len(marked_dead)} "
          f"gather_jobs={len(live_jobs)}", flush=True)
    sample_dead = marked_dead[:5]
    sample_jobs = live_jobs[:5]
    print(f"BEFORE sample_dead_marked={sample_dead}", flush=True)
    print(f"BEFORE sample_jobs={sample_jobs}", flush=True)

    result = {
        "save": SAVE,
        "before_year_tick": st0["year_tick"],
        "before_paused": st0["paused"],
        "marked_dead_before": len(marked_dead),
        "gather_jobs_before": len(live_jobs),
        "sample_dead": [list(p) for p in sample_dead],
        "sample_jobs": [[jid, list(pos)]
                        for jid, pos in sample_jobs],
    }
    OUT.write_text(json.dumps(result, indent=2) + "\n")
    print(f"WROTE BEFORE record to {OUT}", flush=True)

    print("QUICKSAVE ...", flush=True)
    _retry(lambda: client.run_command("quicksave", timeout=300.0),
           attempts=1)
    print("quicksave returned; verifying RPC responsive ...", flush=True)
    _retry(lambda: actions.get_paused(client))
    time.sleep(2)

    client = _restart_df()

    st1 = _run_inline(client, STATE_CHUNK)
    print(f"AFTER state={st1}", flush=True)
    census2 = _helper(client, "probe_plants.lua", RECT)
    by_pos2 = {tuple(p["pos"]): p for p in census2["plants"]}
    marks_after = {pos: bool(by_pos2.get(pos, {}).get("marked"))
                   for pos in sample_dead}
    jobs1 = _run_inline(client, JOBS_CHUNK)
    ids_after = {j["id"] for j in jobs1.get("jobs") or []}
    jobs_after = {tuple(j["pos"]): j["id"]
                  for j in jobs1.get("jobs") or []}
    print(f"AFTER sample_dead_marked={marks_after}", flush=True)
    print(f"AFTER gather_jobs={len(ids_after)}", flush=True)
    job_survival = {}
    for jid, pos in sample_jobs:
        job_survival[str(jid)] = {
            "id_still_listed": jid in ids_after,
            "same_pos_id_now": jobs_after.get(pos),
        }
    print(f"AFTER job_survival={job_survival}", flush=True)

    result.update({
        "after_year_tick": st1["year_tick"],
        "after_paused": st1["paused"],
        "gather_jobs_after": len(ids_after),
        "sample_dead_marks_after": {str(k): v
                                    for k, v in marks_after.items()},
        "sample_job_survival": job_survival,
        "marks_survived": all(marks_after.values()),
        "job_ids_stable": all(
            v["id_still_listed"] and v["same_pos_id_now"] == int(k)
            for k, v in job_survival.items()),
    })
    OUT.write_text(json.dumps(result, indent=2) + "\n")
    print(f"WROTE {OUT}: marks_survived={result['marks_survived']} "
          f"job_ids_stable={result['job_ids_stable']}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
