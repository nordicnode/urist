#!/usr/bin/env python3
"""VG-49/LP-26 claim leg + mood-spiral recovery (USE_CASES #3).

Scratch :192 / RPC 5092 (bringup.py), clean base. Modes:
  claim     holder-exclusion toggle -> able dwarf claims a
            waiting GatherPlants job (the leg cut by memory
            pressure in proof/lp26-vg49-relief), labor strip.
  recovery  stage 3 citizens category-1 (able, still working)
            with deeply unmet Socialize/CraftObject/EatGoodMeal
            needs, then run decide()+act() slices while the
            game runs; sample stress level/category, need
            focus, jobs and justice crimes. Verdict printed:
            stress trend, focus trend, tantrum crimes.
Staging is disclosed in PROOF.md; everything after staging is
harness decide()/act() plus the game's own claiming/need jobs.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees/vg49-lp26-claim-mood")
sys.path.insert(0, str(WT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import (  # noqa: E402
    actions, dialogs, idle, placement)
from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.planner import _summary, decide  # noqa: E402

BREAKING = (5411, 5407)  # zulban, äs on the clean base
PORT = 5092


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def citizen(state, cid):
    for c in state["units"]["citizens"]:
        if c["id"] == cid:
            return c
    raise SystemExit(f"citizen {cid} not in collect")


def need_focus(cit, need):
    vals = [n["focus"] for n in cit.get("needs") or []
            if n.get("need") == need
            and isinstance(n.get("focus"), int)]
    return min(vals) if vals else None


def crimes(state):
    j = state.get("justice") or {}
    cs = j.get("crimes") if isinstance(j, dict) else None
    return cs if isinstance(cs, list) else []


def unpause_slice(c, seconds):
    try:
        dialogs.dismiss_current(c)
    except Exception:
        pass
    actions.set_paused(c, False, send_space=False)
    time.sleep(seconds)
    actions.set_paused(c, True, send_space=False)


def claim(c):
    state = collect(c)
    log(f"loaded tick={state['status'].get('tick')} "
        f"citizens={len(state['units']['citizens'])}")
    for cit in state["units"]["citizens"]:
        log(f" {cit['id']} {cit['name']} stress={cit.get('stress')} "
            f"job={(cit.get('job') or {}).get('type')} "
            f"needs={[(n['need'], n['focus']) for n in cit.get('needs') or []]}")
    print(c.run_lua(r'''
for i,u in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(u) then
    if u.id==5411 or u.id==5407 then
      u.status.current_soul.personality.stress_level=100000
      for k,v in pairs(u.status.labors) do
        u.status.labors[k]=false
      end
      u.status.labors.BREWER=true
      u.status.labors.HERBALIST=true
      u.status.labors.PLANT=true
      u.status.labors.COOK=true
    else
      u.status.labors.HERBALIST=false
    end
  end
end
print("staged: 5411+5407 stress 100000, labors "
  .."BREWER/HERBALIST/PLANT/COOK; HERBALIST off others")
'''))
    state = collect(c)
    for cid in BREAKING:
        cit = citizen(state, cid)
        assert cit["stress"]["category"] == 0, cit["stress"]
    r = actions.act(c, "designate_gather",
                    box=[90, 90, 175, 110, 105, 175], mark=True)
    log(f"designate_gather ok={r.ok} {r.reason}")
    state = collect(c)
    for cit in state["units"]["citizens"]:
        job = cit.get("job") or {}
        if job.get("type") in ("Drink2", "Fish") \
                and isinstance(job.get("id"), int):
            r = actions.act(c, "suspend_job", job_id=job["id"])
            log(f"suspend {job['type']} #{job['id']}: "
                f"ok={r.ok} {r.reason}")
    state = collect(c)
    summary = _summary(state)
    log(f"mass_idleness={idle.mass_idleness(summary['citizen_list'])}")
    gather = [j for j in summary["jobs"]
              if j.get("type") == "GatherPlants"]
    gather_ids = {j.get("id") for j in gather}
    log(f"waiting GatherPlants jobs: {len(gather)} ids={sorted(x for x in gather_ids if x)}")
    assert gather, "no GatherPlants jobs designated"
    step = idle.idle_hands_step(summary)
    log(f"idle_hands_step: {step}")
    assert step is not None, "idle hands silent (holder bug)"
    assert step["kwargs"]["labor"] == "HERBALIST", step
    able_id = step["kwargs"]["unit"]
    assert able_id not in BREAKING, step
    r = actions.act(c, step["action"], **step["kwargs"])
    log(f"toggle HERBALIST on {able_id}: ok={r.ok} {r.reason}")
    assert r.ok
    # Labor strip via decide() (regression leg).
    stripped = []
    for tick in range(12):
        state = collect(c, sections=("status", "units",
                                     "stocks", "buildings",
                                     "jobs"))
        strips = [d for d in decide(state)
                  if d.goal_key.startswith("needs:labor-strip:")]
        log(f"decide tick {tick}: strips="
            f"{[d.goal_key for d in strips]}")
        if not strips:
            break
        for d in strips:
            r = actions.act(c, d.action, **d.kwargs)
            log(f" {d.goal_key}: ok={r.ok} {r.reason}")
            assert r.ok, r.reason
            stripped.append(d.goal_key)
    state = collect(c, sections=("status", "units"))
    for cid in BREAKING:
        assert citizen(state, cid)["labors"] == ["COOK"]
    assert len(stripped) == 6, stripped
    # Claim leg: unpause in slices; the toggled able dwarf must
    # claim one of the waiting GatherPlants jobs himself.
    claimed = None
    for i in range(40):
        unpause_slice(c, 2)
        state = collect(c, sections=("status", "units"),
                        lite_units=True)
        cit = citizen(state, able_id)
        job = cit.get("job") or {}
        holders = [(x["id"], (x.get("job") or {}).get("type"),
                    (x.get("job") or {}).get("id"))
                   for x in state["units"]["citizens"]
                   if (x.get("job") or {}).get("type")
                   == "GatherPlants"]
        log(f" watch {i} tick={state['status'].get('tick')} "
            f"able {able_id} job={job} pos={cit.get('pos')} "
            f"gather_claimants={holders}")
        if job.get("type") == "GatherPlants" \
                and job.get("id") in gather_ids:
            claimed = job
            break
        # A gather job may complete between slices; a claimant
        # record for the able dwarf on a waiting id also counts
        # only if seen live above, so keep watching otherwise.
    assert claimed is not None, "able dwarf never claimed gather"
    log(f"CLAIM-OK able dwarf {able_id} claimed GatherPlants "
        f"job {claimed['id']} (was waiting, holders were "
        f"category-0 only); breaking labors stripped to COOK")
    return able_id


def probe_categories(c):
    """stress_level -> category map, paused, restored after."""
    out = c.run_lua(r'''
local u
for i,x in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(x) then u=x break end
end
local orig=u.status.current_soul.personality.stress_level
local parts={}
for _,lvl in ipairs({0,1000,3000,5000,7500,10000,15000,20000,
    25000,30000,40000,50000,60000,70000,80000,90000,100000}) do
  u.status.current_soul.personality.stress_level=lvl
  parts[#parts+1]=lvl.."="..dfhack.units.getStressCategory(u)
end
u.status.current_soul.personality.stress_level=orig
print("CATMAP "..table.concat(parts," ").." restored="..orig)
''')
    print(out)
    return out


def cat1_level(c):
    """A stress_level inside category 1, probed live (paused,
    restored): scan getStressCategory, pick the lower quarter
    of the category-1 band so recovery can cross to 2."""
    out = c.run_lua(r"""
local u
for i,x in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(x) then u=x break end
end
local orig=u.status.current_soul.personality.stress_level
local lo,hi=nil,nil
for lvl=0,100000,250 do
  u.status.current_soul.personality.stress_level=lvl
  if dfhack.units.getStressCategory(u)==1 then
    if lo==nil then lo=lvl end
    hi=lvl
  end
end
u.status.current_soul.personality.stress_level=orig
print("CAT1BAND lo="..tostring(lo).." hi="..tostring(hi))
""")
    print(out)
    import re
    m = re.search(r"lo=(\d+) hi=(\d+)", out or "")
    assert m, f"no category-1 band probed: {out!r}"
    lo, hi = int(m.group(1)), int(m.group(2))
    return lo + (hi - lo) // 4


def recovery(c, minutes=25, tick_budget=60000):
    probe_categories(c)
    state = collect(c)
    cids = [x["id"] for x in state["units"]["citizens"]]
    cohort = [x for x in cids if x not in BREAKING][:3]
    log(f"recovery cohort={cohort} breaking_pair={BREAKING}")
    # Stage: cohort category-1 level + deep needs; the
    # breaking pair stays category-0 holding COOK only (the
    # claim leg's end state), so the meal lever must toggle
    # COOK onto an able dwarf (stress_relief holder
    # exclusion) instead of reading the pair as cooks.
    # COOK is also removed from the cohort. Level verified
    # by readback assert against the CATMAP probe.
    level = cat1_level(c)
    log(f'category-1 staging level={level}')
    print(c.run_lua(r'''
local cohort={COHORT}
local inset={}
for _,id in ipairs(cohort) do inset[id]=true end
for i,u in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(u) then
    if inset[u.id] then
      u.status.labors.COOK=false
      u.status.current_soul.personality.stress_level=LEVEL
      for _,n in ipairs(u.status.current_soul.personality.needs) do
        local name=tostring(df.need_type[n.id])
        if name=="Socialize" or name=="CraftObject"
            or name=="EatGoodMeal" then
          n.focus_level=-60000
        end
      end
    end
  end
end
print("staged cohort stress LEVEL, Socialize/CraftObject/"
  .."EatGoodMeal focus -60000, COOK off cohort; breaking "
  .."pair stays category-0 COOK-only")
'''.replace("COHORT", ",".join(str(x) for x in cohort))
     .replace("LEVEL", str(level))))
    state = collect(c)
    for cid in cohort:
        cit = citizen(state, cid)
        log(f" staged {cid} {cit['name']} stress={cit['stress']} "
            f"soc={need_focus(cit, 'Socialize')} "
            f"craft={need_focus(cit, 'CraftObject')} "
            f"meal={need_focus(cit, 'EatGoodMeal')} "
            f"labors={cit.get('labors')}")
    cats = {citizen(state, x)["stress"]["category"]
            for x in cohort}
    log(f"cohort categories={cats}")
    assert cats == {1}, f"cohort not category-1: {cats}"
    start_tick = state["status"].get("tick")
    start_crimes = len(crimes(state))
    samples = []

    def sample(state, tag):
        row = {"tag": tag,
               "tick": state["status"].get("year_tick"),
               "crimes": len(crimes(state)), "cohort": {}}
        for cid in cohort:
            cit = citizen(state, cid)
            row["cohort"][str(cid)] = {
                "level": cit["stress"]["level"],
                "cat": cit["stress"]["category"],
                "soc": need_focus(cit, "Socialize"),
                "craft": need_focus(cit, "CraftObject"),
                "meal": need_focus(cit, "EatGoodMeal"),
                "job": (cit.get("job") or {}).get("type"),
                "mood": cit.get("mood_name")}
        samples.append(row)
        log("SAMPLE " + json.dumps(row))
        return row

    sample(state, "start")
    # Sites the way daemon._derive_sites derives them, so
    # decide() can build (kitchen/craftsdwarf/meeting area);
    # without sites decide() deliberately does not build.
    def derive_sites(state):
        centre, surface_z, from_pos = \
            placement.placement_anchor(state, None)
        ws = placement.find_sites(c, "workshop", 3, 3, centre,
                                  surface_z, from_pos, limit=8)
        workshop_sites = [tuple(x["pos"])
                          for x in ws.get("sites") or []]
        log(f"sites centre={centre} surface_z={surface_z} "
            f"workshop_sites={workshop_sites}")
        return {"workshop_sites": workshop_sites,
                "bed_sites": [], "farm_site": None,
                "surface_z": surface_z,
                "food_stockpile_box": None}

    sites = derive_sites(state)
    assert sites["workshop_sites"], "no workshop sites derived"
    executed = []
    deadline = time.monotonic() + minutes * 60
    i = 0
    while time.monotonic() < deadline:
        i += 1
        # decide on paused state, execute relief/survival rows,
        # then let the game run a slice.
        state = collect(c)
        # Re-derive per slice like the daemon: a site list
        # derived once goes stale the moment a build lands
        # on it (kitchen kept ordering onto the craftsdwarf
        # workshop's tiles, live 2026-12-14).
        sites = derive_sites(state)
        try:
            decisions = decide(state, sites=sites)
        except Exception as exc:  # noqa: BLE001
            log(f"decide failed: {exc!r}")
            decisions = []
        todo = [d for d in decisions
                if d.action != "log"
                and not d.action.startswith("dig")
                and d.action not in ("designate_gather",
                                     "designate_chop",
                                     "dig_to_completion")]
        todo.sort(key=lambda d: d.priority)
        for d in todo[:4]:
            r = actions.act(c, d.action, **d.kwargs)
            log(f" act {d.goal_key} {d.action} {d.kwargs}: "
                f"ok={r.ok} {r.reason}")
            executed.append((d.goal_key, r.ok))
        unpause_slice(c, 5)
        state = collect(c)
        row = sample(state, f"slice{i}")
        if start_tick and row["tick"] \
                and row["tick"] - start_tick >= tick_budget:
            break
    first, last = samples[0], samples[-1]
    log(f"RECOVERY-SUMMARY ticks {first['tick']}->{last['tick']} "
        f"crimes {start_crimes}->{last['crimes']} "
        f"executed={executed}")
    for cid in cohort:
        a = first["cohort"][str(cid)]
        b = last["cohort"][str(cid)]
        log(f" {cid}: level {a['level']}->{b['level']} "
            f"(delta {b['level'] - a['level']}) "
            f"cat {a['cat']}->{b['cat']} "
            f"soc {a['soc']}->{b['soc']} "
            f"craft {a['craft']}->{b['craft']} "
            f"meal {a['meal']}->{b['meal']} mood={b['mood']}")
    mean_a = sum(first["cohort"][str(x)]["level"]
                 for x in cohort) / len(cohort)
    mean_b = sum(last["cohort"][str(x)]["level"]
                 for x in cohort) / len(cohort)
    log(f" mean level {mean_a:.0f}->{mean_b:.0f} "
        f"delta {mean_b - mean_a:.0f}")
    print("SAMPLES-JSON " + json.dumps(samples))


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "claim"
    c = DFHackClient("127.0.0.1", PORT, timeout=60.0)
    try:
        if mode == "claim":
            claim(c)
        elif mode == "probe":
            probe_categories(c)
        elif mode == "recovery":
            minutes = float(sys.argv[2]) if len(sys.argv) > 2 else 25
            ticks = int(sys.argv[3]) if len(sys.argv) > 3 else 60000
            recovery(c, minutes, ticks)
        else:
            raise SystemExit(f"unknown mode {mode}")
    finally:
        try:
            actions.set_paused(c, True, send_space=False)
        except Exception:
            pass
        c.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
