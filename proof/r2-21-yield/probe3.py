#!/usr/bin/env python3
"""R2-21 yield-stack measurement, run 2 (restart after runtime
killed run 1's scratch DF unsaved; run 1 state preserved in
scratch probe-state-run1.json: plots A(92,99,55)/B(88,92,55)
9/9 soil, potash 3, set_fertilize mid-season spawn = false over
5000 ticks, audit partial).

Scratch :187 / RPC 5087, no daemon. Base
gen2-region6-01050-0-01051-02-19 fresh reload 1051-03-01.
Two 3x3 surface plots, RYE both arms; arm A fertilized with
real potash (wood furnace ash -> ashery potash, harness
queue_job), arm B control. Plant only after A reads full
fertilization across the season boundary. Harvest stack_size
per tile from PLANT items (union by item id across snapshots,
haulers move them), planting_skill per tile pre-ripening.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees/r2-21-yield")
SCRATCH = Path("/home/hatch/workspace/df-agent-harness"
               "/scratch/r2-21-yield")
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import actions, observe  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

STATE_F = SCRATCH / "probe-state3.json"
STATE = (json.loads(STATE_F.read_text())
         if STATE_F.exists() else {})


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def save():
    STATE_F.write_text(json.dumps(STATE, indent=1, default=str))


def record(key, value):
    STATE[key] = value
    save()
    log(f"{key}: {json.dumps(value, default=str)[:600]}")


def status(c):
    st = observe.collect(c, sections=("status",), timeout=120)
    return st.get("status") or {}


def buildings(c):
    out = actions._read_section(c, "buildings", timeout=120)
    return out.get("buildings", out)


def stocks(c):
    out = actions._read_section(c, "stocks", timeout=120)
    return out.get("stocks", out)


def plot(c, bid):
    return next((b for b in buildings(c).get("list") or []
                 if b.get("id") == bid), None)


def wait_for(c, label, pred, timeout_s=7200, poll_s=20):
    actions.set_paused(c, False)
    deadline = time.monotonic() + timeout_s
    t0 = time.monotonic()
    tick0 = status(c).get("year_tick") or 0
    n = 0
    try:
        while time.monotonic() < deadline:
            last = pred()
            if last:
                st = status(c)
                record(label, {
                    "value": last, "date": st.get("date"),
                    "year_tick": st.get("year_tick"),
                    "ticks_waited": (st.get("year_tick") or 0)
                    - tick0,
                    "wall_s": round(time.monotonic() - t0)})
                return last
            n += 1
            if n % 15 == 0:
                st = status(c)
                log(f"{label} waiting date={st.get('date')} "
                    f"tick={st.get('year_tick')}")
            time.sleep(poll_s)
        raise SystemExit(f"timeout {label}")
    finally:
        actions.set_paused(c, True)


def act(c, name, **kw):
    res = actions.act(c, name, **kw)
    log(f"{name} {kw}: ok={res.ok} {res.reason}")
    if not res.ok:
        raise SystemExit(f"{name} failed: {res.reason}")
    return res


HARVEST_LUA = """
local rects = {{x=%d,y=%d,z=%d},{x=%d,y=%d,z=%d}}
local out = {}
for i, r in ipairs(rects) do
  local stacks = {}
  for _, it in ipairs(df.global.world.items.other.PLANT) do
    if it.pos.z == r.z and it.pos.x >= r.x and it.pos.x <= r.x+2
       and it.pos.y >= r.y and it.pos.y <= r.y+2 then
      local tok = nil
      local ok, t = pcall(function()
        return dfhack.matinfo.getToken(dfhack.matinfo.decode(
          it:getMaterial(), it:getMaterialIndex())) end)
      if ok then tok = t end
      stacks[#stacks+1] = {id=it.id,
        pos={it.pos.x,it.pos.y,it.pos.z},
        stack_size=it.stack_size, token=tok,
        in_building=it.flags.in_building}
    end
  end
  out[#out+1] = stacks
end
print(require('json').encode({rects=out}))
"""

AUDIT_LUA = r"""
local json = require('json')
local out = {}
local d = df.global.d_init
local caps = {}
for k, v in pairs(d) do
  local n = tostring(k):lower()
  if n:find('seed') or n:find('pet') or n:find('pop') then
    caps[tostring(k)] = tostring(v)
  end
end
out.d_init_caps = caps
out.specific_seed_cap = d.specific_seed_cap
out.fortress_seed_cap = d.fortress_seed_cap
for _, raw in ipairs(df.global.world.raws.creatures.all) do
  if raw.creature_id == 'SHEEP' or raw.creature_id == 'GOAT' then
    local g = {}
    for i, caste in ipairs(raw.caste) do
      g[#g+1] = {caste=i-1, grazer=caste.misc.grazer}
    end
    out[raw.creature_id] = g
  end
end
for _, b in ipairs(df.global.world.buildings.all) do
  if b:getType() == df.building_type.FarmPlot then
    local fields = {}
    for k, v in pairs(b) do fields[#fields+1] = tostring(k) end
    table.sort(fields)
    out.farmplot_fields = fields
    break
  end
end
local animals = {}
for _, u in ipairs(df.global.world.units.active) do
  if u.race ~= df.global.ui.race_id then
    local caste = df.creature_raw.find(u.race).caste[u.caste]
    animals[#animals+1] = {id=u.id,
      race=df.creature_raw.find(u.race).creature_id,
      sex=u.sex, pregnancy_timer=u.pregnancy_timer,
      grazer=caste.misc.grazer}
    if #animals >= 20 then break end
  end
end
out.animals = animals
local labors = {}
for i = 0, 200 do
  local n = df.unit_labor[i]
  if n and (tostring(n):find('ANIMAL')
            or tostring(n):find('CARE')) then
    labors[#labors+1] = tostring(n)
  end
end
out.animal_labors = labors
print(json.encode(out))
"""


def planted(c, key):
    x, y, z = STATE[f"{key}_pos"]
    r = actions._run_helper(
        c, "probe_farm_plants.lua",
        {"x": x, "y": y, "z": z, "width": 3, "height": 3},
        timeout=60)
    return r.get("planted") or []


def main():
    c = DFHackClient("127.0.0.1", 5087, timeout=60)
    actions.set_paused(c, True)
    record("base_status", status(c))
    record("base_stocks", {k: v for k, v in stocks(c).items()
                           if isinstance(v, (int, float))})
    if "plot_a" not in STATE:
        for key, pos in (("plot_a", (92, 99, 55)),
                         ("plot_b", (88, 92, 55))):
            res = act(c, "build_farm_plot", x=pos[0], y=pos[1],
                      z=pos[2], width=3, height=3)
            STATE[key] = res.detail["building_id"]
            STATE[f"{key}_pos"] = list(pos)
            save()
        record("plots", {"a": STATE["plot_a"],
                         "b": STATE["plot_b"]})
    # Crop set for SUMMER (season 1) while still spring, plus
    # fertilize flag before the boundary: run 2 showed no haul
    # spawns with no incoming crop set (May14->Jun22, 0/3), and
    # none after setting crop post-boundary either. Remainder
    # track's haul spawned across boundary with crop set for
    # the incoming season.
    for key in ("plot_a", "plot_b"):
        if f"crop_{key}" not in STATE:
            res = act(c, "set_farm_crop",
                      building_id=STATE[key], plant="RYE",
                      season=1)
            record(f"crop_{key}", res.detail)
    if "fallow_old" not in STATE:
        olds = [b for b in buildings(c).get("list") or []
                if b.get("type") == "FarmPlot"
                and b.get("id") not in (STATE["plot_a"],
                                        STATE["plot_b"])]
        for b in olds:
            for season in range(4):
                actions._run_helper(
                    c, "act_farm_crop.lua",
                    {"building_id": b["id"], "season": season,
                     "plant_index": -1}, timeout=60)
        record("fallow_old", [b["id"] for b in olds])
    if "furnace" not in STATE:
        for attempt in range(3):
            if (stocks(c).get("stone_units") or 0) >= 1:
                break
            for label, box, mode in (
                    ("dig_down55", (85, 95, 55, 85, 95, 55),
                     "down-stair"),
                    ("dig_up54", (85, 95, 54, 85, 95, 54),
                     "up-stair"),
                    ("dig_down54", (85, 95, 54, 85, 95, 54),
                     "down-stair"),
                    ("dig_up53", (85, 95, 53, 85, 95, 53),
                     "up-stair"),
                    ("dig_strip", (86, 95, 53, 95, 95, 53),
                     "dig"),
                    ("dig_strip2", (86, 94, 53, 95, 94, 53),
                     "dig")):
                try:
                    r = actions.dig_to_completion(
                        c, box, mode=mode, surface_z=55,
                        entrance=(85, 95, 55),
                        allow_new_entrance=True,
                        complete_timeout=900, job_timeout=600,
                        claim_timeout=600)
                    record(f"{label}_{attempt}",
                           {"ok": r.ok, "reason": r.reason})
                except Exception as e:  # noqa: BLE001
                    record(f"{label}_{attempt}",
                           {"ok": False, "reason": str(e)})
                if (stocks(c).get("stone_units") or 0) >= 1:
                    break
        record("stone_stock", stocks(c).get("stone_units"))
        res = act(c, "build_workshop", kind="woodfurnace",
                  pos=[105, 107, 55])
        STATE["furnace"] = res.detail["building_id"]
        save()
    if "ashery" not in STATE:
        act(c, "queue_job", building_id=3,
            job="construct_blocks_wood", count=1)
        wait_for(c, "blocks_ready",
                 lambda: (stocks(c).get("blocks_units") or 0)
                 >= 1 or None, timeout_s=900)
        res = act(c, "build_workshop", kind="ashery",
                  pos=[105, 111, 55])
        STATE["ashery"] = res.detail["building_id"]
        save()
    record("chain", {"furnace": STATE["furnace"],
                     "ashery": STATE["ashery"]})
    if (stocks(c).get("potash_units") or 0) < 3:
        if (stocks(c).get("ash_units") or 0) < 3:
            act(c, "queue_job", building_id=STATE["furnace"],
                job="make_ash", count=3)
            wait_for(c, "ash_ready",
                     lambda: (stocks(c).get("ash_units") or 0)
                     >= 3 or None, timeout_s=3600)
        act(c, "queue_job", building_id=STATE["ashery"],
            job="make_potash_from_ash", count=3)
        wait_for(c, "potash_ready",
                 lambda: (stocks(c).get("potash_units") or 0)
                 >= 3 or None, timeout_s=3600)
    record("potash_stock", stocks(c).get("potash_units"))
    if "set_fertilize_a" not in STATE:
        res = act(c, "set_fertilize",
                  building_id=STATE["plot_a"], enable=True)
        record("set_fertilize_a", res.detail)
        record("set_fertilize_date", status(c).get("date"))
    record("audit_lua", c.run_lua_json(AUDIT_LUA, timeout=60))

    def full():
        p = plot(c, STATE["plot_a"])
        if p and (p.get("current_fertilization") or 0) >= (
                p.get("max_fertilization") or 3):
            return p
        return None
    if "fertilized_full" not in STATE:
        wait_for(c, "fertilized_full", full, timeout_s=7200,
                 poll_s=30)
    record("potash_after_fertilize",
           stocks(c).get("potash_units"))
    record("plot_b_at_boundary", plot(c, STATE["plot_b"]))
    if "planted_both" not in STATE:
        def both():
            out = {k: planted(c, k)
                   for k in ("plot_a", "plot_b")}
            if all(len(v) >= 9 for v in out.values()):
                return out
            return None
        wait_for(c, "planted_both", both, timeout_s=3600)

    seen = {}
    STATE.setdefault("stack_union", {})

    def ripe():
        out = {k: planted(c, k) for k in ("plot_a", "plot_b")}
        if out["plot_a"] or out["plot_b"]:
            STATE["planted_last"] = out
            save()
        ax, ay, az = STATE["plot_a_pos"]
        bx, by, bz = STATE["plot_b_pos"]
        stacks = c.run_lua_json(
            HARVEST_LUA % (ax, ay, az, bx, by, bz), timeout=60)
        for arm, rect in zip(("a", "b"),
                             stacks.get("rects") or []):
            for s in rect:
                if s.get("token") and "RYE" in str(s["token"]):
                    seen[str(s["id"])] = {"arm": arm, **s}
        STATE["stack_union"] = seen
        save()
        log(f"harvest union={len(seen)} planted_left="
            f"{ {k: len(v) for k, v in out.items()} }")
        if not out["plot_a"] and not out["plot_b"] and seen:
            return {"union": seen}
        return None
    wait_for(c, "harvest_done", ripe, timeout_s=7200, poll_s=15)
    record("final_status", status(c))
    log("ALL DONE")


if __name__ == "__main__":
    main()
