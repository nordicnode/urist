#!/usr/bin/env python3
"""Re-trial + feature probe for sweep residuals (exp3 re-measure).

For each residual shrub from sweep.json (plus the two exp3
coordinates still standing live on this save):
  1. dump distinguishing features (species, growths + timings,
     tile type/attrs, liquid, occupancy, traffic, designation,
     plant flags) — same dump for fertile controls of the same
     species, for comparison;
  2. unmark, re-mark, and watch for a GatherPlants job (tick
     budget 600 ticks, ~the exp3 30 s re-trial scaled to this
     VM's tick rate, plus wall cap) — the exp3 re-trial, repeated;
  3. if still sterile, advance ~1 in-game day and re-trial once
     more, to test transience on a day timescale.

Writes retrial.json next to this script. Run from the worktree
with the main checkout's venv. Game is left PAUSED at the end.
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
OUT = HERE / "retrial.json"
Z = 65
# Exp3 residual coords that are still live shrubs on this save
# (from the sweep census); the other two have no plant at all.
EXP3_ALIVE = [(171, 176, 65), (173, 179, 65)]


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
    code = (actions._LUA_DIR / "json.lua").read_text() + "\nPARAMS = {}\n" + chunk
    return _retry(lambda: client.run_lua_json(code, timeout=timeout))


def _helper(client, name, params, timeout=120.0):
    return _retry(lambda: actions._run_helper(client, name, params,
                                              timeout=timeout))


STATE_CHUNK = """
result = {
  tick = df.global.world.frame_counter,
  year = df.global.cur_year,
  year_tick = df.global.cur_year_tick,
  paused = df.global.pause_state,
}
dfh_print(result)
"""

# Dump every readable feature of the plant at (x, y, z) and its tile.
# pairs() on DF structs yields field names; values are stringified
# so unknown enum/table shapes still land in the record.
# Struct facts (live-grounded 2026-12-07, DFHack 0.47.05-r8): the
# plant instance has NO `growths` field — its growth state is
# `grow_counter` + flags; growth timings live on the RAW
# (raw.growths[i]: id, name, timing_1, timing_2 in year ticks,
# -1/-1 = always). Accessing plant.growths raises, so every direct
# field read here is pcall-guarded or goes through pairs().
DUMP_CHUNK = """
local x, y, z = PARAMS.x, PARAMS.y, PARAMS.z
local function strval(v)
  local t = type(v)
  if t == 'string' or t == 'number' or t == 'boolean' then return v end
  if t == 'table' then
    local parts = {}
    for k, vv in pairs(v) do
      parts[#parts+1] = tostring(k) .. '=' .. tostring(vv)
    end
    return '{' .. table.concat(parts, ',') .. '}'
  end
  return tostring(v)
end
local function dump_struct(obj)
  local out = {}
  local ok, err = pcall(function()
    for k, v in pairs(obj) do
      local ok2, sv = pcall(strval, v)
      out[tostring(k)] = ok2 and sv or '<unreadable>'
    end
  end)
  if not ok then out._error = tostring(err) end
  return out
end
local found = nil
for _, p in ipairs(df.global.world.plants.all) do
  if p.pos.x == x and p.pos.y == y and p.pos.z == z then found = p break end
end
if found == nil then
  result = {ok = false, error = 'no plant at ' .. x .. ',' .. y .. ',' .. z}
  dfh_print(result)
  return
end
local raw = nil
pcall(function() raw = df.global.world.raws.plants.all[found.material] end)
local yt = df.global.cur_year_tick
local growths = {}
if raw ~= nil and raw.growths ~= nil then
  for i, gr in ipairs(raw.growths) do
    local t1, t2 = gr.timing_1, gr.timing_2
    local in_season = (t1 == -1 and t2 == -1)
      or (yt >= t1 and yt <= t2)
    growths[#growths+1] = {id = gr.id, name = gr.name,
      timing_1 = t1, timing_2 = t2, in_season = in_season}
  end
end
local b = dfhack.maps.getTileBlock(x, y, z)
local tile = {}
if b ~= nil then
  local tt = b.tiletype[x % 16][y % 16]
  local attrs = df.tiletype.attrs[tt]
  tile.tiletype = tostring(df.tiletype[tt])
  tile.attrs = dump_struct(attrs)
  tile.designation = dump_struct(b.designation[x % 16][y % 16])
  tile.occupancy = dump_struct(b.occupancy[x % 16][y % 16])
  local ok_t, tr = pcall(function() return b.traffic[x % 16][y % 16] end)
  tile.traffic = ok_t and tr or '<no traffic field>'
  local ok_l, liq = pcall(function() return b.liquid[x % 16][y % 16] end)
  tile.liquid = ok_l and liq or '<no liquid field>'
else
  tile._error = 'no tile block'
end
local function safe_get(fn)
  local ok, v = pcall(fn)
  if not ok then return '<unreadable>' end
  return v
end
result = {
  ok = true,
  pos = {x, y, z},
  year_tick = yt,
  species = raw and raw.id or nil,
  brewable = raw ~= nil and raw.flags ~= nil and raw.flags.DRINK == true,
  flags = dump_struct(found.flags),
  grow_counter = safe_get(function() return found.grow_counter end),
  hitpoints = safe_get(function() return found.hitpoints end),
  damage_flags = dump_struct(found.damage_flags),
  site_id = safe_get(function() return found.site_id end),
  update_order = safe_get(function() return found.update_order end),
  growths = growths,
  growths_n = #growths,
  in_season_growths = (function()
    local n = 0
    for _, g in ipairs(growths) do if g.in_season then n = n + 1 end end
    return n
  end)(),
  tile = tile,
}
dfh_print(result)
"""

# Jobs at exactly one tile.
JOB_AT_CHUNK = """
local x, y, z = PARAMS.x, PARAMS.y, PARAMS.z
local found = dfh_arr()
local node = df.global.world.jobs.list
local guard = 0
while node ~= nil and guard < 100000 do
  guard = guard + 1
  local job = node.item
  if job ~= nil and tostring(df.job_type[job.job_type]) == 'GatherPlants'
    and job.pos.x == x and job.pos.y == y and job.pos.z == z then
    found[#found+1] = {id = job.id}
  end
  node = node.next
end
result = {jobs = found, count = #found}
dfh_print(result)
"""


def dump_plant(client, pos):
    code = (actions._LUA_DIR / "json.lua").read_text()
    code += "\nPARAMS = " + actions._lua_literal(
        {"x": pos[0], "y": pos[1], "z": pos[2]}) + "\n" + DUMP_CHUNK
    return _retry(lambda: client.run_lua_json(code, timeout=60.0))


def jobs_at(client, pos):
    code = (actions._LUA_DIR / "json.lua").read_text()
    code += "\nPARAMS = " + actions._lua_literal(
        {"x": pos[0], "y": pos[1], "z": pos[2]}) + "\n" + JOB_AT_CHUNK
    return _retry(lambda: client.run_lua_json(code, timeout=60.0))


def one_retrial(client, pos, tick_budget=600, wall_cap_s=240.0,
                burst_s=3.0):
    """Unmark, re-mark one shrub, watch for a GatherPlants job.

    Tick-based budget (the pause flag is flaky post-reload and wall
    time is a poor proxy for game progress): a job, or `tick_budget`
    ticks with no job, decides it. Wall cap is a safety net only.
    Returns a record with the outcome and the latency in ticks and
    wall seconds when a job appears.
    """
    rect = {"x0": pos[0], "y0": pos[1], "z0": pos[2],
            "x1": pos[0], "y1": pos[1], "z1": pos[2], "kind": "shrub"}
    rec = {"pos": list(pos)}
    un = _helper(client, "act_plants.lua", dict(rect, mark=False))
    rec["unmark"] = {"changed": len(un.get("changed") or []),
                     "already": len(un.get("already") or [])}
    before_jobs = jobs_at(client, pos)
    rec["jobs_before_remark"] = before_jobs["count"]
    before_ids = {j["id"] for j in before_jobs["jobs"]}
    st0 = _run_inline(client, STATE_CHUNK)
    re = _helper(client, "act_plants.lua", dict(rect, mark=True))
    rec["remark"] = {"changed": len(re.get("changed") or []),
                     "already": len(re.get("already") or [])}
    _retry(lambda: actions._flag_process_dig(client))
    t0 = time.monotonic()
    yt0 = st0["year_tick"]
    outcome = None
    bursts = 0
    while True:
        _retry(lambda: actions.set_paused(client, False))
        time.sleep(burst_s)
        _retry(lambda: actions.set_paused(client, True))
        bursts += 1
        st = _run_inline(client, STATE_CHUNK)
        now = jobs_at(client, pos)
        fresh = [j for j in now["jobs"] if j["id"] not in before_ids]
        elapsed = time.monotonic() - t0
        ticks = st["year_tick"] - yt0
        if fresh:
            outcome = {"result": "fertile", "job_id": fresh[0]["id"],
                       "latency_wall_s": round(elapsed, 1),
                       "latency_ticks": ticks, "bursts": bursts,
                       "tick": st["year_tick"]}
            break
        if ticks >= tick_budget or elapsed >= wall_cap_s:
            # Mark consumed with no job = the mark_consumed outcome;
            # still marked + no job after the tick budget = sterile.
            probe = _helper(client, "probe_plants.lua", rect)
            ps = probe.get("plants") or []
            still_marked = bool(ps and ps[0].get("marked"))
            outcome = {"result": "mark_consumed" if not still_marked
                       else "sterile",
                       "latency_wall_s": round(elapsed, 1),
                       "latency_ticks": ticks, "bursts": bursts,
                       "tick": st["year_tick"]}
            break
    rec["outcome"] = outcome
    print(f"  retrial {pos}: {json.dumps(outcome)}", flush=True)
    return rec


def main() -> int:
    client = DFHackClient(port=RPC_PORT, timeout=30.0)
    sweep = json.loads((HERE / "sweep.json").read_text())
    census = json.loads((HERE / "census_z65.json").read_text())
    log = {"save": sweep["save"], "targets": [], "controls": []}
    st0 = _run_inline(client, STATE_CHUNK)
    log["state_before"] = st0
    print("state:", json.dumps(st0), flush=True)

    residuals = [tuple(r["pos"]) for r in sweep["residuals"]]
    targets = sorted(set(residuals) | set(EXP3_ALIVE))
    log["residuals_from_sweep"] = [list(p) for p in residuals]
    log["targets"] = [list(p) for p in targets]
    print(f"targets: {targets} "
          f"({len(residuals)} sweep residuals + exp3 alive)", flush=True)

    seen = set()
    for k in sweep["seen_job_tiles"]:
        import ast
        seen.add(tuple(ast.literal_eval(k)))
    by_pos = {tuple(p["pos"]): p for p in census["plants"]}

    # Controls: fertile shrubs of the same species as each target,
    # nearest first.
    controls = {}
    for pos in targets:
        sp = (by_pos.get(pos) or {}).get("species")
        cands = [tuple(p["pos"]) for p in census["plants"]
                 if p["species"] == sp and not p["dead"]
                 and tuple(p["pos"]) in seen
                 and tuple(p["pos"]) != pos]
        cands.sort(key=lambda q: abs(q[0] - pos[0]) + abs(q[1] - pos[1]))
        controls[pos] = cands[:2]
    log["targets"] = [list(p) for p in targets]
    log["control_plan"] = {str(k): [list(c) for c in v]
                           for k, v in controls.items()}
    log["control_results"] = []

    target_records = []
    for pos in targets:
        print(f"target {pos} ({(by_pos.get(pos) or {}).get('species')})",
              flush=True)
        feat = dump_plant(client, pos)
        rec = {"pos": list(pos), "features": feat,
               "round1": one_retrial(client, pos)}
        # Re-dump features after the trial: growths may have changed.
        rec["features_after_r1"] = dump_plant(client, pos)
        target_records.append(rec)
    log["targets"] = target_records
    for pos in targets:
        for cpos in controls[pos]:
            print(f"control {cpos} "
                  f"({(by_pos.get(cpos) or {}).get('species')})",
                  flush=True)
            log["control_results"].append(
                {"pos": list(cpos), "for": list(pos),
                 "features": dump_plant(client, cpos),
                 "round1": one_retrial(client, cpos)})

    # Round 2 (transience on a day timescale): only targets still
    # sterile after round 1. Advance ~1200 ticks (~1 in-game day),
    # then re-trial.
    still = [tuple(t["pos"]) for t in log["targets"]
             if t["round1"]["outcome"]["result"] == "sterile"]
    log["round2_targets"] = [list(p) for p in still]
    if still:
        print(f"round 2: advancing ~1200 ticks for {still}", flush=True)
        st_a = _run_inline(client, STATE_CHUNK)
        _retry(lambda: actions.set_paused(client, False))
        # ~1200 ticks at ~7 ticks/s ≈ 170 s wall; poll the tick.
        while True:
            time.sleep(20.0)
            st = _run_inline(client, STATE_CHUNK)
            print(f"  advancing: tick={st['tick']} "
                  f"(+{st['tick'] - st_a['tick']})", flush=True)
            if st["tick"] - st_a["tick"] >= 1200:
                break
        _retry(lambda: actions.set_paused(client, True))
        st_b = _run_inline(client, STATE_CHUNK)
        log["round2_advance"] = {"ticks": st_b["tick"] - st_a["tick"],
                                 "year_tick_before": st_a["year_tick"],
                                 "year_tick_after": st_b["year_tick"]}
        for pos in still:
            print(f"round 2 target {pos}", flush=True)
            rec = {"pos": list(pos), "features": dump_plant(client, pos),
                   "round2": one_retrial(client, pos)}
            log.setdefault("round2", []).append(rec)
    _retry(lambda: actions.set_paused(client, True))
    OUT.write_text(json.dumps(log, indent=2))
    print("wrote", OUT, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
