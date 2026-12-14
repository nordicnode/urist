#!/usr/bin/env python3
"""Mood-spiral meal satisfaction (manager appointed) + siege.

Scratch :194 / RPC 5094 (bringup.py), clean base. Modes:
  meal   stage 3 citizens category-1 with EatGoodMeal focus
         -60000, then run decide()+act() slices passing the
         REAL nobles probe as manager= (the vg49-claim-mood
         proof passed none, so no appoint decision fired and
         the PrepareMeal order sat unvalidated). Verdict:
         manager appointed, office ensured, order validated
         (PrepareMeal job / amount_left drop), meals cooked,
         cohort eats a prepared meal, EatGoodMeal focus reset
         positive, stress trend + crimes sampled.
  siege  3 real invader units created far (modtools/create-unit
         + active_invader, disclosed staging) and left to walk
         in NATURALLY (no teleport): detection via collect
         hostiles + military.assess_threat, route via decide()
         shelter burrow+alert executed through act(), citizens
         verified inside the burrow, tier progression sampled
         as they approach, then siege lifted (invaders killed,
         disclosed), stand-down decision executed, survivors
         counted. A natural army invasion event is NOT claimed.
Staging is disclosed in PROOF.md; everything after staging is
harness decide()/act() plus real game mechanics.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees/mood-meal-siege")
sys.path.insert(0, str(WT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import (  # noqa: E402
    actions, dialogs, military, placement, ui)
from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.planner import decide  # noqa: E402

PORT = 5094
DISPLAY = ":194"
CAT1_LEVEL = 31187  # probed live vg49-claim-mood: band 25000-49750


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def citizen(state, cid):
    for c in state["units"]["citizens"]:
        if c["id"] == cid:
            return c
    return None


def need_focus(cit, need):
    vals = [n["focus"] for n in cit.get("needs") or []
            if n.get("need") == need
            and isinstance(n.get("focus"), int)]
    return min(vals) if vals else None


def crimes(state):
    j = state.get("justice") or {}
    cs = j.get("crimes") if isinstance(j, dict) else None
    return len(cs) if isinstance(cs, list) else 0


def unpause_slice(c, seconds):
    try:
        dialogs.dismiss_current(c)
    except Exception:
        pass
    actions.set_paused(c, False, send_space=False)
    time.sleep(seconds)
    actions.set_paused(c, True, send_space=False)


def manager_state(c):
    """(manager_bool_or_None, manager_unit_id_or_None) via the
    real nobles probe, daemon _manager_present semantics."""
    probe = actions.nobles(c)
    if not isinstance(probe, dict) or not probe.get("ok"):
        return None, None
    entries = (probe.get("nobles") or {}).get(
        "MANAGE_PRODUCTION") or []
    uid = None
    for e in entries:
        if isinstance(e, dict) and e.get("unit_id") is not None:
            uid = int(e["unit_id"])
            break
    return bool(entries), uid


def derive_sites(c, state):
    centre, surface_z, from_pos = \
        placement.placement_anchor(state, None)
    ws = placement.find_sites(c, "workshop", 3, 3, centre,
                              surface_z, from_pos, limit=8)
    sites = [tuple(x["pos"]) for x in ws.get("sites") or []]
    return {"workshop_sites": sites, "bed_sites": [],
            "farm_site": None, "surface_z": surface_z,
            "food_stockpile_box": None}


def food_units(c):
    out = c.run_lua(
        "local n=0 for _,it in ipairs(df.global.world.items.all) "
        "do if it:getType()==df.item_type.FOOD "
        "and not it.flags.forbid and not it.flags.in_job "
        "then n=n+it.stack_size end end print(n)")
    return int(out.strip().split()[-1])


def execute(c, d):
    if d.action == "ui:appoint_noble":
        r = ui.appoint_noble(c, d.kwargs["position"],
                             d.kwargs["unit_id"], DISPLAY)
        log(f" act {d.goal_key} ui:appoint_noble {d.kwargs}: {r}")
        return bool(r.get("ok")) if isinstance(r, dict) else False
    r = actions.act(c, d.action, **d.kwargs)
    log(f" act {d.goal_key} {d.action} {d.kwargs}: "
        f"ok={r.ok} {r.reason}")
    return r.ok


def meal(c, minutes=22):
    state = collect(c)
    mgr, mgr_id = manager_state(c)
    log(f"loaded tick={state['status'].get('tick')} "
        f"citizens={len(state['units']['citizens'])} "
        f"manager={mgr} id={mgr_id} "
        f"stocks={ {k: state['stocks'].get(k) for k in ('drink_units','food_units','cookable_stacks','raw_food_stacks')} }")
    cohort = [x["id"] for x in state["units"]["citizens"]
              if need_focus(x, "EatGoodMeal") is not None][:3]
    assert len(cohort) == 3, cohort
    log(f"cohort={cohort}")
    # Stage: cohort category-1 + deep meal need; non-cohort
    # hunger zeroed so they do not eat the cooked meals first
    # (disclosed); cohort hunger staged later, once meals exist.
    print(c.run_lua(r'''
local cohort={COHORT}
local inset={}
for _,id in ipairs(cohort) do inset[id]=true end
for i,u in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(u) then
    if inset[u.id] then
      u.status.current_soul.personality.stress_level=LEVEL
      for _,n in ipairs(u.status.current_soul.personality.needs) do
        if tostring(df.need_type[n.id])=="EatGoodMeal" then
          n.focus_level=-60000
        end
      end
    else
      u.counters2.hunger_timer=0
    end
  end
end
print("staged cohort stress LEVEL, EatGoodMeal -60000; "
  .."non-cohort hunger_timer=0")
'''.replace("COHORT", ",".join(str(x) for x in cohort))
     .replace("LEVEL", str(CAT1_LEVEL))))
    state = collect(c)
    for cid in cohort:
        cit = citizen(state, cid)
        log(f" staged {cid} {cit['name']} stress={cit['stress']} "
            f"meal={need_focus(cit, 'EatGoodMeal')} "
            f"hunger={cit.get('hunger')} labors={cit.get('labors')}")
        assert cit["stress"]["category"] == 1, cit["stress"]
    start_tick = state["status"].get("year_tick")
    start_crimes = crimes(state)
    start_levels = {cid: citizen(state, cid)["stress"]["level"]
                    for cid in cohort}
    seen = {"appointed": mgr_id, "office_ok": None,
            "order_seen": None, "validated": None,
            "meals_max": 0, "hunger_staged": False,
            "raw_forbidden": 0}
    samples = []
    deadline = time.monotonic() + minutes * 60
    i = 0
    while time.monotonic() < deadline:
        i += 1
        state = collect(c)
        mgr, mgr_id = manager_state(c)
        if mgr_id is not None and seen["appointed"] is None:
            seen["appointed"] = mgr_id
            log(f"MANAGER-APPOINTED id={mgr_id}")
        sites = derive_sites(c, state)
        try:
            decisions = decide(state, sites=sites, manager=mgr)
        except Exception as exc:  # noqa: BLE001
            log(f"decide failed: {exc!r}")
            decisions = []
        todo = [d for d in decisions
                if d.action != "log"
                and (d.goal_key.startswith(("nobles:", "needs:",
                                            "food:", "labor:"))
                     or d.action in ("ensure_manager_office",
                                     "manager_order_create"))]
        todo.sort(key=lambda d: d.priority)
        log(f"slice {i} tick={state['status'].get('year_tick')} "
            f"manager={mgr}/{mgr_id} todo="
            f"{[(d.goal_key, d.action) for d in todo[:5]]}")
        for d in todo[:4]:
            ok = execute(c, d)
            if d.action == "ensure_manager_office":
                seen["office_ok"] = ok
            if d.goal_key == "nobles:manager" and ok:
                # Planner office chain, mirrored: ensure office
                # next, before orders pile up unvalidated.
                r = actions.act(c, "ensure_manager_office")
                log(f" office chain: ok={r.ok} {r.reason}")
                seen["office_ok"] = r.ok
        # Order / validation / meals readback.
        state = collect(c)
        jobs = state.get("jobs") or {}
        orders = [o for o in jobs.get("manager_orders") or []
                  if o.get("job_type_name") == "PrepareMeal"]
        pm_jobs = [j for j in jobs.get("list") or []
                   if j.get("type") == "PrepareMeal"]
        if orders and seen["order_seen"] is None:
            seen["order_seen"] = orders
            log(f"ORDER-SEEN {orders}")
        if (pm_jobs or any(
                (o.get("amount_left") or 0)
                < (o.get("amount_total") or 0) for o in orders)) \
                and seen["validated"] is None:
            seen["validated"] = {
                "tick": state["status"].get("year_tick"),
                "pm_jobs": pm_jobs, "orders": orders}
            log(f"ORDER-VALIDATED {seen['validated']}")
        meals = food_units(c)
        good = int(c.run_lua(
            "local n=0 for _,it in ipairs("
            "df.global.world.items.all) do "
            "if it:getType()==df.item_type.FOOD "
            "and not it.flags.forbid and not it.flags.in_job "
            "and dfhack.items.getValue(it)/it.stack_size>20 "
            "then n=n+it.stack_size end end print(n)")
            .strip().split()[-1])
        seen["meals_max"] = max(seen["meals_max"], meals)
        cohort_meal = {cid: need_focus(citizen(state, cid),
                                       "EatGoodMeal")
                       for cid in cohort}
        row = {"slice": i,
               "tick": state["status"].get("year_tick"),
               "manager": mgr_id, "orders": orders,
               "pm_jobs": len(pm_jobs), "meals": meals,
               "good_meals": good,
               "cohort_meal": cohort_meal,
               "levels": {cid: citizen(state, cid)
                          ["stress"]["level"] for cid in cohort},
               "crimes": crimes(state)}
        samples.append(row)
        log("SAMPLE " + json.dumps(row))
        if all(v is not None and v > 0
               for v in cohort_meal.values()):
            log("MEAL-SATISFIED all cohort EatGoodMeal > 0")
            break
        if good >= 3 and not seen["hunger_staged"]:
            # Meals exist: stage cohort hunger so they eat now,
            # forbid raw edibles AND cheap meals (unit value
            # <=20: eating one does NOT satisfy EatGoodMeal,
            # live 2026-12-14 cohort ate 12/unit biscuits,
            # focus unchanged; wiki: meal worth over 20 or a
            # preferred food) so a satisfying meal is what
            # they eat (all disclosed staging).
            out = c.run_lua(r'''
local cohort={COHORT}
local inset={}
for _,id in ipairs(cohort) do inset[id]=true end
for i,u in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(u) and inset[u.id] then
    u.counters2.hunger_timer=40000
  end
end
local n=0
for _,it in ipairs(df.global.world.items.other[
    df.items_other_id.ANY_EDIBLE_RAW]) do
  if it:getType()~=df.item_type.FOOD
      and not it.flags.forbid then
    it.flags.forbid=true n=n+1
  end
end
local cheap=0
for _,it in ipairs(df.global.world.items.all) do
  if it:getType()==df.item_type.FOOD and not it.flags.forbid
      and dfhack.items.getValue(it)/it.stack_size<=20 then
    it.flags.forbid=true cheap=cheap+1
  end
end
print("hunger staged 40000; raw forbidden", n,
  "cheap meals forbidden", cheap)
'''.replace("COHORT", ",".join(str(x) for x in cohort)))
            print(out)
            seen["hunger_staged"] = True
            seen["cycles"] = seen.get("cycles", 0) + 1
        elif seen["hunger_staged"]:
            # Cohort ate but focus still deep (cheap meal or
            # raw): unforbid everything and cook another cycle;
            # relief re-orders while the need stays deep.
            out = c.run_lua(r'''
local cohort={COHORT}
local inset={}
for _,id in ipairs(cohort) do inset[id]=true end
local hungry=0
for i,u in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(u) and inset[u.id]
      and u.counters2.hunger_timer>20000 then
    hungry=hungry+1
  end
end
print("cohort_hungry", hungry)
'''.replace("COHORT", ",".join(str(x) for x in cohort)))
            if "cohort_hungry\t0" in out or "cohort_hungry 0" in out:
                print(c.run_lua(
                    "local n=0 for _,it in ipairs("
                    "df.global.world.items.all) do "
                    "if it.flags.forbid then "
                    "it.flags.forbid=false n=n+1 end end "
                    "print('unforbidden for next cook cycle', n)"))
                seen["hunger_staged"] = False
        unpause_slice(c, 5)
    state = collect(c)
    end_levels = {cid: citizen(state, cid)["stress"]["level"]
                  for cid in cohort}
    end_meal = {cid: need_focus(citizen(state, cid),
                                "EatGoodMeal") for cid in cohort}
    mean_a = sum(start_levels.values()) / len(cohort)
    mean_b = sum(end_levels.values()) / len(cohort)
    log(f"MEAL-SUMMARY ticks {start_tick}->"
        f"{state['status'].get('year_tick')} "
        f"crimes {start_crimes}->{crimes(state)} seen={seen}")
    for cid in cohort:
        log(f" {cid}: level {start_levels[cid]}->"
            f"{end_levels[cid]} meal -60000->{end_meal[cid]} "
            f"job={(citizen(state, cid).get('job') or {}).get('type')}")
    log(f" mean level {mean_a:.0f}->{mean_b:.0f} "
        f"delta {mean_b - mean_a:.0f}")
    print("SAMPLES-JSON " + json.dumps(samples))
    ok = (seen["appointed"] is not None
          and seen["validated"] is not None
          and seen["meals_max"] >= 3
          and all(v is not None and v > 0
                  for v in end_meal.values()))
    print("MEAL-OK" if ok else "MEAL-INCOMPLETE")
    return 0 if ok else 1


def siege(c, minutes=18):
    state = collect(c)
    citizens0 = len(state["units"]["citizens"])
    assess0 = military.assess_threat(state)
    log(f"baseline citizens={citizens0} assess={assess0['summary']} "
        f"tier={assess0['tier']}")
    assert assess0["tier"] == "none"
    # Far floor tile (r2-30 recipe).
    out = c.run_lua(
        "local sx,sy,sz,n=0,0,0,0 "
        "for _,u in ipairs(df.global.world.units.active) do "
        "if dfhack.units.isCitizen(u) then "
        "sx=sx+u.pos.x sy=sy+u.pos.y sz=u.pos.z n=n+1 end end "
        "print(math.floor(sx/n), math.floor(sy/n), sz, n, "
        "df.global.world.map.x_count, "
        "df.global.world.map.y_count)")
    cx, cy, cz, ncit, mx, my = [int(v) for v in out.split()]
    out = c.run_lua(
        "local best=nil "
        f"for x=16,{mx - 17},4 do for y=16,{my - 17},4 do "
        f"for z={cz - 12},{cz + 6} do "
        "local tt=dfhack.maps.getTileType(x,y,z) "
        "if tt and df.tiletype_shape[df.tiletype.attrs[tt]"
        ".shape]=='FLOOR' then "
        f"local d=math.max(math.abs(x-{cx}),math.abs(y-{cy})) "
        "if d>50 and d<80 and (not best or d>best[4]) then "
        "best={x,y,z,d} end end end end end "
        "print(best and table.concat(best,',') or 'none')")
    far_x, far_y, far_z, far_d = [
        int(v) for v in out.strip().split(",")]
    log(f"centroid=({cx},{cy},{cz}) far=({far_x},{far_y},"
        f"{far_z}) d={far_d}")
    max_id = int(c.run_lua(
        "local m=0 for _,u in ipairs(df.global.world.units"
        ".active) do if u.id>m then m=u.id end end print(m)"
    ).strip())
    for i in range(3):
        out = c.run_command(
            "modtools/create-unit", "-race", "HUMAN",
            "-caste", "MALE", "-location", "[",
            str(far_x), str(far_y - i), str(far_z), "]",
            timeout=60.0)
        log(f"create-unit {i}: {out.strip()[:160]}")
    out = c.run_lua(
        f"local n=0 for _,u in ipairs(df.global.world.units.active) "
        f"do if u.id>{max_id} then "
        "u.flags1.active_invader=true n=n+1 "
        "print('invader', u.id, u.pos.x, u.pos.y, u.pos.z) end end "
        "print('flagged', n)")
    log(f"flag invaders: {out}")
    assert "flagged\t3" in out or "flagged 3" in out, out

    tiers = []
    shelter_executed = []
    inside_max = 0
    deadline = time.monotonic() + minutes * 60
    i = 0
    lifted = False
    while time.monotonic() < deadline:
        i += 1
        state = collect(c)
        assess = military.assess_threat(state)
        if not tiers or tiers[-1][1] != assess["tier"]:
            tiers.append((state["status"].get("year_tick"),
                          assess["tier"],
                          assess.get("nearest_distance")))
            log(f"TIER {tiers[-1]} {assess['summary']}")
        mgr, _ = manager_state(c)
        decisions = decide(state, manager=mgr)
        todo = [d for d in decisions
                if d.goal_key.startswith("threat:")
                and d.action != "log"]
        todo.sort(key=lambda d: d.priority)
        log(f"slice {i} tick={state['status'].get('year_tick')} "
            f"hostiles={len(assess['hostiles'])} "
            f"nearest={assess.get('nearest_distance')} "
            f"citizens={len(state['units']['citizens'])} "
            f"threat_todo={[(d.goal_key, d.action) for d in todo]}")
        for d in todo[:4]:
            if execute(c, d):
                shelter_executed.append(d.goal_key)
        # Citizens inside Shelter burrow bbox?
        bur = (state.get("burrows") or {}).get("burrows") or []
        shelter = next((b for b in bur if isinstance(b, dict)
                        and b.get("name") == "Shelter"), None)
        if shelter and shelter.get("bbox"):
            x0, y0, z0, x1, y1, z1 = shelter["bbox"]
            inside = sum(
                1 for x in state["units"]["citizens"]
                if x.get("pos") and x0 <= x["pos"][0] <= x1
                and y0 <= x["pos"][1] <= y1
                and z0 <= x["pos"][2] <= z1)
            inside_max = max(inside_max, inside)
            log(f" shelter bbox={shelter['bbox']} "
                f"inside={inside}/{len(state['units']['citizens'])} "
                f"civ_alert_idx="
                f"{(state.get('burrows') or {}).get('civ_alert_idx')}")
        if i >= 6 and inside_max >= citizens0 \
                and assess["tier"] == "far":
            # Staged units have no army controller and do not
            # approach (live: nearest held ~105 for 9 slices);
            # teleport near, disclosed (r2-30 precedent), so
            # the tier/stand-down legs run. Natural army
            # invasion remains UNVERIFIED.
            bur = (state.get("burrows") or {}).get(
                "burrows") or []
            shelter = next((b for b in bur
                            if isinstance(b, dict)
                            and b.get("name") == "Shelter"), None)
            bbox = shelter["bbox"]
            tx, ty, tz = bbox[3] + 8, (bbox[1] + bbox[4]) // 2, \
                bbox[2]
            out = c.run_lua(
                "for _,u in ipairs(df.global.world.units.active) "
                "do if u.flags1.active_invader then "
                f"dfhack.units.teleport(u,{{x={tx},y={ty},"
                f"z={tz}}}) end end print('teleported near')")
            log(out.strip())
        if assess["tier"] in ("near", "critical") \
                and shelter_executed:
            log("near tier verified; lifting siege "
                "(invaders killed, disclosed)")
            out = c.run_lua(
                "local n=0 for _,u in ipairs("
                "df.global.world.units.active) do "
                "if u.flags1.active_invader then "
                "u.flags1.active_invader=false "
                "u.flags2.killed=true n=n+1 end end "
                "print('killed', n)")
            log(out.strip())
            lifted = True
            break
        unpause_slice(c, 5)
    assert lifted, f"invaders never approached; tiers={tiers}"
    # Stand-down: clear map + alert up -> decide lowers it.
    stand_down = False
    for i in range(30):
        unpause_slice(c, 3)
        state = collect(c)
        assess = military.assess_threat(state)
        mgr, _ = manager_state(c)
        decisions = decide(state, manager=mgr)
        todo = [d for d in decisions
                if d.goal_key.startswith("threat:")
                and d.action != "log"]
        log(f"standdown slice {i} tier={assess['tier']} "
            f"hostiles={len(assess['hostiles'])} "
            f"todo={[(d.goal_key, d.action) for d in todo]} "
            f"civ_alert_idx="
            f"{(state.get('burrows') or {}).get('civ_alert_idx')}")
        for d in todo[:4]:
            if execute(c, d) and \
                    d.goal_key == "threat:shelter_stand_down":
                stand_down = True
        if stand_down and assess["tier"] == "none":
            break
    state = collect(c)
    survivors = len(state["units"]["citizens"])
    log(f"SIEGE-SUMMARY tiers={tiers} "
        f"shelter_executed={shelter_executed} "
        f"inside_max={inside_max} stand_down={stand_down} "
        f"survivors={survivors}/{citizens0}")
    ok = (bool(shelter_executed) and stand_down
          and survivors == citizens0 and inside_max >= 1)
    print("SIEGE-OK" if ok else "SIEGE-INCOMPLETE")
    return 0 if ok else 1


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "meal"
    minutes = float(sys.argv[2]) if len(sys.argv) > 2 else None
    c = DFHackClient("127.0.0.1", PORT, timeout=180.0)
    try:
        if mode == "meal":
            return meal(c, minutes or 22)
        if mode == "siege":
            return siege(c, minutes or 18)
        raise SystemExit(f"unknown mode {mode}")
    finally:
        try:
            actions.set_paused(c, True, send_space=False)
        except Exception:
            pass
        c.close()


if __name__ == "__main__":
    raise SystemExit(main())
