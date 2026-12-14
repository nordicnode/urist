#!/usr/bin/env python3
"""R2-21 yield-stack measurement + UNVERIFIED audit (scratch
:187 / RPC 5087, no daemon).

Base: gen2-region6-01050-0-01051-02-19 fresh reload
(1051-03-01 spring, 17 citizens, surface plot #5 3x3 RYE
planted skill 0-1, RYE seeds 29, wood 5, no potash).

Yield design: two new adjacent 3x3 surface plots, same crop
(RYE, growdur 300, all seasons), same season. Arm A gets
set_fertilize + real potash (wood furnace -> ash -> ashery
-> potash, all harness queue_job); arm B is the unfertilized
control. Fertilize haul, planting, growth and harvest are
real mechanics; nothing is staged. Harvest stack sizes are
read per tile from the PLANT items the game creates in each
plot rect (stack_size), with planting_skill per tile from
probe_farm_plants before ripening.

Legs: setup | boundary | plant | harvest | audit
State/results JSON in the scratch dir.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees/r2-21-yield")
SCRATCH = Path("/home/hatch/workspace/df-agent-harness"
               "/scratch/r2-21-yield")
DF_PORT = 5087
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import actions, observe  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

STATE_F = SCRATCH / "probe-state.json"
STATE = (json.loads(STATE_F.read_text())
         if STATE_F.exists() else {})


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def save():
    STATE_F.write_text(json.dumps(STATE, indent=1, default=str))


def record(key, value):
    STATE[key] = value
    save()
    log(f"{key}: {json.dumps(value, default=str)[:500]}")


def client():
    return DFHackClient("127.0.0.1", DF_PORT, timeout=60)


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


def free_site(c, w, h, centers, farm=False):
    for cx, cy, cz in centers:
        for r in range(0, 16):
            for dy in range(-r, r + 1):
                for dx in range(-r, r + 1):
                    if max(abs(dx), abs(dy)) != r:
                        continue
                    x, y = cx + dx, cy + dy
                    params = {"x": x, "y": y, "z": cz,
                              "width": w, "height": h}
                    if farm:
                        params["farm"] = True
                    site = actions._run_helper(
                        c, "probe_site.lua", params, timeout=60)
                    if not (site.get("ok") and site.get("free")):
                        continue
                    if farm:
                        f = site.get("farm") or {}
                        if f.get("light") != "all":
                            continue
                        # Grass tiles (other) convert to soil
                        # under a built plot; stone never does.
                        if f.get("stone_tiles"):
                            continue
                    return (x, y, cz), site
    raise SystemExit(f"no free {w}x{h} site near {centers}")


def wait_ticks(c, label, pred, timeout_s=5400, poll_s=20):
    """Unpause and poll pred() -> truthy value; pause at end."""
    actions.set_paused(c, False)
    deadline = time.monotonic() + timeout_s
    t0 = time.monotonic()
    tick0 = status(c).get("year_tick")
    last = None
    try:
        while time.monotonic() < deadline:
            last = pred()
            if last:
                st = status(c)
                record(label, {
                    "value": last, "date": st.get("date"),
                    "year_tick": st.get("year_tick"),
                    "ticks_waited": (st.get("year_tick") or 0)
                    - (tick0 or 0),
                    "wall_s": round(time.monotonic() - t0)})
                return last
            time.sleep(poll_s)
        raise SystemExit(f"timeout {label}; last={last}")
    finally:
        actions.set_paused(c, True)


def act(c, name, **kw):
    res = actions.act(c, name, **kw)
    log(f"{name} {kw}: ok={res.ok} {res.reason}")
    if not res.ok:
        raise SystemExit(f"{name} failed: {res.reason}")
    return res


def setup(c):
    actions.set_paused(c, True)
    record("base_status", status(c))
    # Two adjacent 3x3 surface plots west/south of plot #5.
    if "plot_a" not in STATE:
        site, info = free_site(
            c, 3, 3, [(92, 102, 55), (92, 106, 55),
                      (100, 102, 55)], farm=True)
        res = act(c, "build_farm_plot", x=site[0], y=site[1],
                  z=site[2], width=3, height=3)
        STATE["plot_a"] = res.detail["building_id"]
        STATE["plot_a_pos"] = list(site)
        record("plot_a_site", info.get("farm"))
    if "plot_b" not in STATE:
        ax, ay, az = STATE["plot_a_pos"]
        site, info = free_site(
            c, 3, 3, [(ax, ay + 4, az), (ax - 4, ay, az),
                      (92, 110, 55)], farm=True)
        res = act(c, "build_farm_plot", x=site[0], y=site[1],
                  z=site[2], width=3, height=3)
        STATE["plot_b"] = res.detail["building_id"]
        STATE["plot_b_pos"] = list(site)
        record("plot_b_site", info.get("farm"))
    save()
    # Potash chain: wood furnace + ashery, ash x3, potash x3.
    bl = buildings(c).get("list") or []
    furnace = next((b for b in bl
                    if b.get("subtype") == "WoodFurnace"
                    and b.get("construction_stage") == 3), None)
    if not furnace:
        site, _ = free_site(c, 3, 3, [(100, 106, 55),
                                      (110, 102, 55)])
        res = act(c, "build_workshop", kind="woodfurnace",
                  pos=list(site))
        furnace = {"id": res.detail["building_id"]}
    ashery = next((b for b in buildings(c).get("list") or []
                   if b.get("subtype") == "Ashery"
                   and b.get("construction_stage") == 3), None)
    if not ashery:
        site, _ = free_site(c, 3, 3, [(110, 106, 55),
                                      (100, 110, 55)])
        res = act(c, "build_workshop", kind="ashery",
                  pos=list(site))
        ashery = {"id": res.detail["building_id"]}
    record("chain_buildings", {"furnace": furnace["id"],
                               "ashery": ashery["id"]})
    st = stocks(c)
    if (st.get("potash_units") or 0) < 3:
        if (st.get("ash_units") or 0) < 3:
            act(c, "queue_job", building_id=furnace["id"],
                job="make_ash", count=3)
            wait_ticks(
                c, "ash_ready",
                lambda: (stocks(c).get("ash_units") or 0) >= 3
                or None, timeout_s=1800)
        act(c, "queue_job", building_id=ashery["id"],
            job="make_potash_from_ash", count=3)
        wait_ticks(
            c, "potash_ready",
            lambda: (stocks(c).get("potash_units") or 0) >= 3
            or None, timeout_s=1800)
    record("potash_stock", stocks(c).get("potash_units"))
    # Fertilize arm A only; watch for a mid-season spawn.
    res = act(c, "set_fertilize",
              building_id=STATE["plot_a"], enable=True)
    record("set_fertilize_a", res.detail)
    t0 = status(c).get("year_tick") or 0

    def spawned():
        p = plot(c, STATE["plot_a"])
        if p and (p.get("current_fertilization") or 0) > 0:
            return p
        if (status(c).get("year_tick") or 0) - t0 > 5000:
            return {"mid_season_spawn": False,
                    "plot": p, "ticks_watched": 5000}
        return None
    wait_ticks(c, "mid_season_watch", spawned, timeout_s=1800)
    record("plot_a_after_watch", plot(c, STATE["plot_a"]))
    record("plot_b_after_watch", plot(c, STATE["plot_b"]))


def farm_summary(c, pos):
    site = actions._run_helper(
        c, "probe_site.lua",
        {"x": pos[0], "y": pos[1], "z": pos[2], "width": 3,
         "height": 3, "farm": True}, timeout=60)
    return site.get("farm") or {}


def setup2(c):
    """Continuation after setup leg hit no-stone: rebuild
    plot B until 9/9 soil, dig stone, potash chain,
    set_fertilize A + mid-season spawn watch."""
    actions.set_paused(c, True)
    record("plot_a_farm", farm_summary(c, STATE["plot_a_pos"]))
    tries = 0
    tried = STATE.setdefault("plot_b_tried", [])
    while farm_summary(c, STATE["plot_b_pos"]).get(
            "soil_tiles") != 9 and tries < 6:
        tries += 1
        tried.append(STATE["plot_b_pos"])
        save()
        act(c, "deconstruct_building",
            building_id=STATE["plot_b"])
        wait_ticks(c, f"plot_b_gone_{tries}",
                   lambda: plot(c, STATE["plot_b"]) is None
                   or None, timeout_s=600)
        site = None
        # (88,92): tile-material scan (SOIL/GRASS only, no
        # STONE) — the only such free rect near the fort;
        # grass converts to soil under a built plot.
        for center in [(88, 92, 55), (88, 102, 55),
                       (88, 110, 55)]:
            cand, _ = free_site(c, 3, 3, [center], farm=True)
            if list(cand) not in tried:
                site = cand
                break
        if site is None:
            raise SystemExit("no untried plot B site")
        res = act(c, "build_farm_plot", x=site[0], y=site[1],
                  z=site[2], width=3, height=3)
        STATE["plot_b"] = res.detail["building_id"]
        STATE["plot_b_pos"] = list(site)
        save()
        record(f"plot_b_farm_try{tries}",
               farm_summary(c, STATE["plot_b_pos"]))
    # Stone: stairs + strip at z53 (irrigation precedent).
    if (stocks(c).get("stone_units") or 0) < 1:
        for label, box, mode in (
                ("dig_down55", (85, 95, 55, 85, 95, 55),
                 "down-stair"),
                ("dig_up54", (85, 95, 54, 85, 95, 54),
                 "up-stair"),
                ("dig_down54", (85, 95, 54, 85, 95, 54),
                 "down-stair"),
                ("dig_up53", (85, 95, 53, 85, 95, 53),
                 "up-stair"),
                ("dig_strip", (86, 93, 53, 95, 93, 53), "dig"),
                ("dig_strip2", (86, 94, 53, 95, 94, 53),
                 "dig")):
            r = actions.dig_to_completion(
                c, box, mode=mode, surface_z=55,
                entrance=(85, 95, 55), allow_new_entrance=True,
                complete_timeout=900, job_timeout=600,
                claim_timeout=600)
            record(label, {"ok": r.ok, "reason": r.reason})
            if (stocks(c).get("stone_units") or 0) >= 1:
                break
    record("stone_stock", stocks(c).get("stone_units"))
    bl = buildings(c).get("list") or []
    furnace = next((b for b in bl
                    if b.get("subtype") == "WoodFurnace"
                    and b.get("construction_stage") == 3), None)
    if not furnace:
        site, _ = free_site(c, 3, 3, [(105, 107, 55),
                                      (110, 102, 55)])
        res = act(c, "build_workshop", kind="woodfurnace",
                  pos=list(site))
        furnace = {"id": res.detail["building_id"]}
    ashery = next((b for b in buildings(c).get("list") or []
                   if b.get("subtype") == "Ashery"
                   and b.get("construction_stage") == 3), None)
    if not ashery:
        # Ashery needs blocks; wooden blocks at carpenter #3.
        act(c, "queue_job", building_id=3,
            job="construct_blocks_wood", count=1)
        wait_ticks(c, "blocks_ready",
                   lambda: (stocks(c).get("blocks_units") or 0)
                   >= 1 or None, timeout_s=900)
        site, _ = free_site(c, 3, 3, [(110, 106, 55),
                                      (105, 111, 55)])
        res = act(c, "build_workshop", kind="ashery",
                  pos=list(site))
        ashery = {"id": res.detail["building_id"]}
    record("chain_buildings", {"furnace": furnace["id"],
                               "ashery": ashery["id"]})
    st = stocks(c)
    if (st.get("potash_units") or 0) < 3:
        if (st.get("ash_units") or 0) < 3:
            act(c, "queue_job", building_id=furnace["id"],
                job="make_ash", count=3)
            wait_ticks(
                c, "ash_ready",
                lambda: (stocks(c).get("ash_units") or 0) >= 3
                or None, timeout_s=1800)
        act(c, "queue_job", building_id=ashery["id"],
            job="make_potash_from_ash", count=3)
        wait_ticks(
            c, "potash_ready",
            lambda: (stocks(c).get("potash_units") or 0) >= 3
            or None, timeout_s=1800)
    record("potash_stock", stocks(c).get("potash_units"))
    res = act(c, "set_fertilize",
              building_id=STATE["plot_a"], enable=True)
    record("set_fertilize_a", res.detail)
    t0 = status(c).get("year_tick") or 0

    def spawned():
        p = plot(c, STATE["plot_a"])
        if p and (p.get("current_fertilization") or 0) > 0:
            return p
        if (status(c).get("year_tick") or 0) - t0 > 5000:
            return {"mid_season_spawn": False, "plot": p,
                    "ticks_watched": 5000}
        return None
    wait_ticks(c, "mid_season_watch", spawned, timeout_s=1800)
    record("plot_a_after_watch", plot(c, STATE["plot_a"]))
    record("plot_b_after_watch", plot(c, STATE["plot_b"]))


def boundary(c):
    """Wait for season turn + full fertilization of arm A."""
    a = STATE["plot_a"]

    def done():
        p = plot(c, a)
        if p and (p.get("current_fertilization") or 0) >= (
                p.get("max_fertilization") or 3):
            return p
        return None
    wait_ticks(c, "fertilized_full", done, timeout_s=7200,
               poll_s=30)
    record("potash_after_fertilize",
           stocks(c).get("potash_units"))
    record("plot_b_at_boundary", plot(c, STATE["plot_b"]))


def plant(c):
    actions.set_paused(c, True)
    for key in ("plot_a", "plot_b"):
        res = act(c, "set_farm_crop",
                  building_id=STATE[key], plant="RYE")
        record(f"crop_{key}", res.detail)

    def planted():
        out = {}
        for key in ("plot_a", "plot_b"):
            x, y, z = STATE[f"{key}_pos"]
            r = actions._run_helper(
                c, "probe_farm_plants.lua",
                {"x": x, "y": y, "z": z, "width": 3,
                 "height": 3}, timeout=60)
            out[key] = r.get("planted") or []
        if all(len(v) >= 9 for v in out.values()):
            return out
        return None
    wait_ticks(c, "planted_both", planted, timeout_s=3600)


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
      stacks[#stacks+1] = {pos={it.pos.x,it.pos.y,it.pos.z},
        stack_size=it.stack_size, token=tok,
        in_building=it.flags.in_building}
    end
  end
  out[#out+1] = stacks
end
print(require('json').encode({rects=out}))
"""


def harvest(c):
    def ripe():
        out = {}
        for key in ("plot_a", "plot_b"):
            x, y, z = STATE[f"{key}_pos"]
            r = actions._run_helper(
                c, "probe_farm_plants.lua",
                {"x": x, "y": y, "z": z, "width": 3,
                 "height": 3}, timeout=60)
            out[key] = r.get("planted") or []
        # Ripe when seeds leave the plot (harvested into
        # PLANT stacks) — capture stacks as soon as any
        # appear, before hauling empties the rect.
        ax, ay, az = STATE["plot_a_pos"]
        bx, by, bz = STATE["plot_b_pos"]
        stacks = c.run_lua_json(
            HARVEST_LUA % (ax, ay, az, bx, by, bz), timeout=60)
        n = sum(len(s) for s in stacks.get("rects") or [])
        if n >= 18:
            return {"planted_left": out, "stacks": stacks}
        if n > 0:
            log(f"harvest stacks appearing: {n}/18 "
                f"planted_left="
                f"{ {k: len(v) for k, v in out.items()} }")
            STATE.setdefault("stack_snapshots", []).append(
                {"n": n, "stacks": stacks,
                 "planted_left": out})
            save()
        return None
    wait_ticks(c, "harvest_stacks", ripe, timeout_s=7200,
               poll_s=15)
    # Final read after a short settle (haulers may move
    # stacks; the snapshot above is the per-tile record).
    ax, ay, az = STATE["plot_a_pos"]
    bx, by, bz = STATE["plot_b_pos"]
    record("stacks_final", c.run_lua_json(
        HARVEST_LUA % (ax, ay, az, bx, by, bz), timeout=60))


AUDIT_LUA = r"""
local json = require('json')
local out = {}
-- Seed caps + pet population cap from live init settings.
local ok, d = pcall(function() return df.global.d_init end)
out.d_init_ok = ok
if ok and d then
  local keys = {}
  for k, v in pairs(d) do
    local n = tostring(k)
    if n:find('SEED') or n:find('PET') or n:find('POP') then
      keys[n] = tostring(v)
    end
  end
  out.d_init_caps = keys
end
-- Farm plot building fields (red-crop flag hunt).
for _, b in ipairs(df.global.world.buildings.all) do
  if b:getType() == df.building_type.FarmPlot then
    local fields = {}
    for k, v in pairs(b) do fields[#fields+1] = tostring(k) end
    table.sort(fields)
    out.farmplot_fields = fields
    local ff = {}
    for k, v in pairs(b.farm_flags) do ff[tostring(k)] = tostring(v) end
    out.farm_flags = ff
    break
  end
end
-- Animals: pregnancy / grazer / caretaker fields.
local animals = {}
for _, u in ipairs(df.global.world.units.active) do
  if u.race ~= df.global.ui.race_id then
    local caste = df.creature_raw.find(u.race).caste[u.caste]
    local row = {id=u.id, race=df.creature_raw.find(u.race).creature_id,
      sex=u.sex}
    row.pregnancy_timer = nil
    local okp, pv = pcall(function() return u.pregnancy_timer end)
    if okp then row.pregnancy_timer = pv end
    local okg, gv = pcall(function() return caste.misc.grazer end)
    if okg then row.grazer = gv end
    animals[#animals+1] = row
    if #animals >= 20 then break end
  end
end
out.animals = animals
-- Labor enum: animal caretaker present?
local labors = {}
for i = 0, 200 do
  local n = df.unit_labor[i]
  if n and (tostring(n):find('ANIMAL') or tostring(n):find('CARE')) then
    labors[#labors+1] = tostring(n)
  end
end
out.animal_labors = labors
print(json.encode(out))
"""


def audit(c):
    actions.set_paused(c, True)
    record("audit_lua", c.run_lua_json(AUDIT_LUA, timeout=60))
    record("audit_status", status(c))


if __name__ == "__main__":
    leg = sys.argv[1]
    c = client()
    {"setup": setup, "setup2": setup2,
     "boundary": boundary, "plant": plant,
     "harvest": harvest, "audit": audit}[leg](c)
    save()
    log(f"leg {leg} done")
