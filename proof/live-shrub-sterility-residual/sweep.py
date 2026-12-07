#!/usr/bin/env python3
"""Whole-field gather sweep on z=65 + residual census (exp3 re-measure).

Marks every shrub on the surface level (z=65, 192x192), lets the
game run in short unpaused bursts, and records which live shrubs
never get a GatherPlants job. A shrub counts fertile if a job is
ever observed at its tile OR it vanishes (gathered); a residual is
a live shrub still standing, still marked, never jobbed.

Adaptive stop: ends when no new job tiles appear for 3 straight
polls AND >= 2000 ticks have advanced since marking (job creation
latency is tick-driven; the VM runs ~7 ticks/s, so wall time is
not the budget).

Writes sweep.json next to this script. Run from the worktree with
the main checkout's venv. Game is left PAUSED at the end.
"""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

RPC_PORT = 5018
Z = 65
OUT = HERE / "sweep.json"
RECT = {"x0": 0, "y0": 0, "z0": Z, "x1": 191, "y1": 191, "z1": Z,
        "kind": "shrub"}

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


def _run_inline(client, chunk, timeout=60.0):
    code = (actions._LUA_DIR / "json.lua").read_text() + "\nPARAMS = {}\n" + chunk
    return _retry(lambda: client.run_lua_json(code, timeout=timeout))


def _retry(fn, attempts=4):
    """Retry a transient RPC failure (daemon collect can collide with
    the handshake); a persistent failure still raises."""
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


def _helper(client, name, params, timeout=120.0):
    return _retry(lambda: actions._run_helper(client, name, params,
                                              timeout=timeout))


def main() -> int:
    # 30 s socket timeout: the 5 s default trips on the handshake
    # whenever the game is busy creating jobs (first run died on it).
    client = DFHackClient(port=RPC_PORT, timeout=30.0)
    log = {"save": "gen2-region7-00332-0-00334-07-15", "z": Z,
           "rounds": []}
    st0 = _run_inline(client, STATE_CHUNK)
    log["state_before"] = st0
    print("state before:", json.dumps(st0), flush=True)

    # Pre-existing GatherPlants jobs (positions already jobbed).
    pre = _run_inline(client, JOBS_CHUNK)
    pre_tiles = {tuple(j["pos"]) for j in pre["jobs"]}
    log["pre_jobs"] = {"count": pre["count"],
                       "tiles": sorted(pre_tiles)}
    print(f"pre-existing GatherPlants jobs: {pre['count']}",
          flush=True)

    # Census: every shrub on z=65.
    before = _helper(client, "probe_plants.lua", RECT, timeout=120.0)
    assert before.get("ok"), before
    plants = before["plants"]
    log["census"] = {"total": before["total"],
                     "marked": before["marked"],
                     "live": sum(1 for p in plants if not p["dead"]),
                     "dead": sum(1 for p in plants if p["dead"])}
    print("census z65:", json.dumps(log["census"]), flush=True)
    by_pos = {tuple(p["pos"]): p for p in plants}
    # The 4 exp3 residual coordinates.
    for coord in [(39, 48, 65), (106, 68, 65), (171, 176, 65),
                  (173, 179, 65)]:
        p = by_pos.get(coord)
        print(f"exp3 residual {coord}: {json.dumps(p)}", flush=True)
        log.setdefault("exp3_coords", {})[str(coord)] = p
    (HERE / "census_z65.json").write_text(
        json.dumps({"state": st0, "plants": plants}, indent=2))

    # Mark the whole field.
    marked = _helper(client, "act_plants.lua",
                     dict(RECT, mark=True), timeout=120.0)
    assert marked.get("ok"), marked
    log["mark"] = {"found": marked["found"],
                   "changed": len(marked.get("changed") or []),
                   "already": len(marked.get("already") or [])}
    print("mark:", json.dumps(log["mark"]), flush=True)
    _retry(lambda: actions._flag_process_dig(client))

    # Burst loop.
    seen_tiles: dict[str, dict] = {}
    for j in pre["jobs"]:
        seen_tiles[str(tuple(j["pos"]))] = {"pre_existing": True,
                                            "job_id": j["id"]}
    tick_mark = st0["tick"]
    quiet_rounds = 0
    round_no = 0
    t_start = time.monotonic()
    while True:
        round_no += 1
        _retry(lambda: actions.set_paused(client, False))
        time.sleep(3.0)
        _retry(lambda: actions.set_paused(client, True))
        st = _run_inline(client, STATE_CHUNK)
        jobs = _run_inline(client, JOBS_CHUNK)
        new = 0
        for j in jobs["jobs"]:
            key = str(tuple(j["pos"]))
            if key not in seen_tiles:
                seen_tiles[key] = {"job_id": j["id"],
                                   "round": round_no,
                                   "tick": st["tick"]}
                new += 1
        rec = {"round": round_no, "tick": st["tick"],
               "ticks_since_mark": st["tick"] - tick_mark,
               "wall_s": round(time.monotonic() - t_start, 1),
               "jobs_now": jobs["count"], "new_tiles": new,
               "seen_total": len(seen_tiles)}
        log["rounds"].append(rec)
        print(f"round {round_no}: tick={st['tick']} "
              f"(+{st['tick'] - tick_mark}) jobs_now={jobs['count']} "
              f"new={new} seen={len(seen_tiles)}", flush=True)
        if new == 0:
            quiet_rounds += 1
        else:
            quiet_rounds = 0
        # Periodic plant re-probe (every 6th round) to track
        # vanished / dead transitions mid-sweep.
        if round_no % 6 == 0:
            now = _helper(client, "probe_plants.lua",
                          RECT, timeout=120.0)
            now_pos = {tuple(p["pos"]) for p in now["plants"]}
            vanished = [p for p in plants
                        if tuple(p["pos"]) not in now_pos]
            dead_now = sum(1 for p in now["plants"] if p["dead"])
            rec["reprobe"] = {"total_now": now["total"],
                              "dead_now": dead_now,
                              "vanished": len(vanished)}
            print(f"  reprobe: total={now['total']} dead={dead_now} "
                  f"vanished={len(vanished)}", flush=True)
        if quiet_rounds >= 3 and st["tick"] - tick_mark >= 2000:
            print("plateau: 3 quiet rounds and >=2000 ticks", flush=True)
            break
        if round_no >= 120:
            print("round cap 120 reached", flush=True)
            break

    # Final probe.
    after = _helper(client, "probe_plants.lua", RECT, timeout=120.0)
    assert after.get("ok"), after
    after_pos = {tuple(p["pos"]): p for p in after["plants"]}
    st_end = _run_inline(client, STATE_CHUNK)
    log["state_after"] = st_end
    log["seen_job_tiles"] = sorted(seen_tiles.keys())
    residuals = []
    vanished_live = []
    mark_consumed = []
    for p in plants:
        pos = tuple(p["pos"])
        key = str(pos)
        now = after_pos.get(pos)
        if now is None:
            if not p["dead"]:
                vanished_live.append(
                    {"pos": list(pos), "species": p["species"],
                     "jobbed": key in seen_tiles})
            continue
        if p["dead"]:
            continue
        if key in seen_tiles:
            continue
        if now["marked"]:
            residuals.append(
                {"pos": list(pos), "species": p["species"],
                 "brewable": p["brewable"], "dead_now": now["dead"]})
        else:
            mark_consumed.append(
                {"pos": list(pos), "species": p["species"]})
    log["residuals"] = residuals
    log["vanished_live"] = vanished_live
    log["mark_consumed"] = mark_consumed
    log["final"] = {"total_now": after["total"],
                    "marked_now": after["marked"],
                    "live_now": sum(1 for p in after["plants"]
                                    if not p["dead"]),
                    "dead_now": sum(1 for p in after["plants"]
                                    if p["dead"]),
                    "residual_n": len(residuals),
                    "vanished_live_n": len(vanished_live),
                    "mark_consumed_n": len(mark_consumed)}
    print("FINAL:", json.dumps(log["final"]), flush=True)
    print("residuals:", json.dumps(residuals), flush=True)
    OUT.write_text(json.dumps(log, indent=2))
    # Leave the game paused.
    _retry(lambda: actions.set_paused(client, True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
