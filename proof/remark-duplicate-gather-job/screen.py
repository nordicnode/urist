#!/usr/bin/env python
"""Reachability screen: is the vanish at (44,94,179) about THAT shrub,
or do GatherPlants jobs vanish generally on this fort?

Picks the live shrub nearest the citizen centroid, marks it once via
the real action path, and watches in ~50-tick bursts until the plant
is gathered (REACHABLE) or the job vanishes with the plant standing
(VANISHED, like runs 1-2). Logs the worker's position each poll so a
mid-walk vanish is visible.

Usage: .venv/bin/python proof/remark-duplicate-gather-job/screen.py
Writes screen-results.jsonl + screen-summary.json in this directory.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/remark-duplicate-gather-job")
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.actions import _LUA_DIR, _run_helper  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

DF_PORT = 5013
HERE = Path(__file__).resolve().parent
RESULTS = HERE / "screen-results.jsonl"
SUMMARY = HERE / "screen-summary.json"

PRELUDE = (_LUA_DIR / "json.lua").read_text()

PICK_LUA = r"""
-- Citizens' centroid, then the live shrub nearest it on the richest
-- shrub level (the surface field).
local cits = dfh_arr()
local sx, sy, sz, n = 0, 0, 0, 0
for _, u in ipairs(df.global.world.units.active) do
  local ok, is_cit = pcall(function()
    return dfhack.units.isCitizen(u) end)
  if ok and is_cit then
    sx = sx + u.pos.x sy = sy + u.pos.y sz = sz + u.pos.z n = n + 1
    cits[#cits + 1] = {id = u.id,
                       pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z})}
  end
end
local cx, cy, cz = sx / n, sy / n, sz / n
local counts = {}
local best = nil
local bestd = nil
for _, p in ipairs(df.global.world.plants.all) do
  if p.flags.is_shrub then
    local b = dfhack.maps.getTileBlock(p.pos.x, p.pos.y, p.pos.z)
    local dead = false
    if b then
      local tt = b.tiletype[p.pos.x % 16][p.pos.y % 16]
      dead = df.tiletype.attrs[tt].special == df.tiletype_special.DEAD
    end
    if not dead then
      counts[p.pos.z] = (counts[p.pos.z] or 0) + 1
    end
  end
end
local topz, topn = nil, 0
for z, c in pairs(counts) do
  if c > topn then topz, topn = z, c end
end
local excluded = {}
for _, e in ipairs((PARAMS and PARAMS.exclude) or {}) do
  excluded[e[1] .. ',' .. e[2] .. ',' .. e[3]] = true
end
for _, p in ipairs(df.global.world.plants.all) do
  if p.flags.is_shrub and p.pos.z == topz
    and not excluded[p.pos.x .. ',' .. p.pos.y .. ',' .. p.pos.z] then
    local b = dfhack.maps.getTileBlock(p.pos.x, p.pos.y, p.pos.z)
    local dead = false
    if b then
      local tt = b.tiletype[p.pos.x % 16][p.pos.y % 16]
      dead = df.tiletype.attrs[tt].special == df.tiletype_special.DEAD
    end
    if not dead then
      local d = math.abs(p.pos.x - cx) + math.abs(p.pos.y - cy)
      if bestd == nil or d < bestd then
        local raw = dfh_try(function()
          return df.global.world.raws.plants.all[p.material] end, nil)
        best = {x = p.pos.x, y = p.pos.y, z = p.pos.z,
                species = raw and raw.id or nil}
        bestd = d
      end
    end
  end
end
result = {ok = true, citizens = n,
          centroid = dfh_arr({cx, cy, cz}),
          citizen_list = cits,
          level = topz, level_shrubs = topn,
          shrub = best, shrub_dist = bestd}
dfh_print(result)
"""

UNIT_WATCH_LUA = r"""
local u = nil
for _, cand in ipairs(df.global.world.units.active) do
  if cand.id == PARAMS.unit_id then u = cand break end
end
if u == nil then
  result = {ok = false, error = 'no such unit'}
else
  local job = dfh_try(function() return u.job.current_job end, nil)
  result = {ok = true, unit_id = u.id,
            pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z}),
            job_id = job and job.id or nil,
            job_type = job and tostring(df.job_type[job.job_type]) or nil}
end
dfh_print(result)
"""


def log(event: str, **fields: object) -> None:
    row = {"t_wall": time.strftime("%H:%M:%S"), "event": event, **fields}
    with open(RESULTS, "a") as fh:
        fh.write(json.dumps(row) + "\n")
    print(json.dumps(row), flush=True)


def tick(client: DFHackClient) -> int:
    out = client.run_lua("print(df.global.cur_year_tick)").strip()
    return int(out.split()[-1])


def probe_jobs(client: DFHackClient, tile: list[int]) -> dict:
    return _run_helper(client, "probe_jobs_at.lua",
                       {"tiles": [tile], "types": ["GatherPlants"]},
                       timeout=30.0)


def probe_plants(client: DFHackClient, box: list[int]) -> dict:
    return _run_helper(client, "probe_plants.lua",
                       {"x0": box[0], "y0": box[1], "z0": box[2],
                        "x1": box[3], "y1": box[4], "z1": box[5],
                        "kind": "shrub"}, timeout=30.0)


def watch_unit(client: DFHackClient, unit_id: int) -> dict:
    code = (PRELUDE + "\nPARAMS = {unit_id = %d}\n" % unit_id
            + UNIT_WATCH_LUA)
    return client.run_lua_json(code, timeout=30.0)


def plant_state(client: DFHackClient, box: list[int]) -> dict:
    pl = probe_plants(client, box)
    plants = pl.get("plants") or []
    if not plants:
        return {"present": False, "marked": None, "species": None}
    return {"present": True, "marked": plants[0].get("marked"),
            "species": plants[0].get("species")}


def run_ticks(client: DFHackClient, n_ticks: int, label: str) -> int:
    t0 = tick(client)
    actions.set_paused(client, False)
    try:
        deadline = time.monotonic() + 120.0
        while time.monotonic() < deadline:
            time.sleep(0.2)
            if tick(client) - t0 >= n_ticks:
                break
    finally:
        actions.set_paused(client, True)
    t1 = tick(client)
    log("ran_ticks", label=label, from_tick=t0, to_tick=t1,
        advanced=t1 - t0)
    return t1


def main() -> int:
    if RESULTS.exists():
        RESULTS.unlink()
    client = DFHackClient("127.0.0.1", DF_PORT, timeout=30.0)
    assert actions.get_paused(client) is True, "game must start paused"
    t0 = tick(client)
    log("start", tick=t0)

    pick = client.run_lua_json(PRELUDE + "\n" + PICK_LUA, timeout=30.0)
    assert isinstance(pick, dict) and pick.get("ok"), f"pick: {pick!r:.300}"
    shrub = pick["shrub"]
    pos = [shrub["x"], shrub["y"], shrub["z"]]
    log("target", pos=pos, species=shrub.get("species"),
        citizens=pick["citizens"], centroid=pick["centroid"],
        level=pick["level"], level_shrubs=pick["level_shrubs"],
        shrub_dist=pick["shrub_dist"],
        citizen_list=pick["citizen_list"])
    box = pos + pos

    plants0 = probe_plants(client, box)
    jobs0 = probe_jobs(client, pos)
    assert plants0.get("total") == 1 and jobs0.get("count") == 0, \
        (plants0, jobs0)
    log("baseline", tick=tick(client))

    res = actions.act(client, "designate_gather", box=tuple(box))
    log("mark", tick=tick(client), ok=res.ok, reason=res.reason,
        detail=res.detail)
    assert res.ok, res.reason
    jobs = probe_jobs(client, pos).get("jobs") or []
    assert len(jobs) == 1, jobs
    job = jobs[0]["id"]
    log("job_spawned", tick=tick(client), job=job,
        worker=jobs[0].get("worker"))

    outcome = "unresolved"
    gathered_tick = None
    for i in range(40):  # ~2000 ticks at 50/burst
        run_ticks(client, 50, f"watch_{i}")
        pl = plant_state(client, box)
        jb = probe_jobs(client, pos).get("jobs") or []
        worker = jb[0].get("worker") if jb else None
        uwatch = watch_unit(client, worker) if worker else None
        log("watch", i=i, tick=tick(client), plant=pl, jobs=jb,
            worker_pos=(uwatch or {}).get("pos"),
            worker_job=(uwatch or {}).get("job_id"))
        if not pl["present"]:
            gathered_tick = tick(client)
            outcome = "REACHABLE — plant gathered"
            break
        if not jb:
            outcome = ("VANISHED — job gone, plant still standing "
                       f"(species {pl['species']})")
            break
    else:
        outcome = "budget spent, job still listed, plant standing"

    actions.set_paused(client, True)
    summary = {"tick_at_start": t0, "shrub": {"pos": pos,
                                              "species": shrub.get("species")},
               "job": job, "outcome": outcome,
               "gathered_tick": gathered_tick,
               "final_tick": tick(client),
               "final_plant": plant_state(client, box),
               "final_jobs": probe_jobs(client, pos).get("jobs")}
    with open(SUMMARY, "w") as fh:
        json.dump(summary, fh, indent=2)
    log("summary", **summary)
    print("SCREEN-DONE " + json.dumps(summary), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
