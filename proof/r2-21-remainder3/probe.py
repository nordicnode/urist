#!/usr/bin/env python3
"""R2-21 remainder3 live proof (scratch :173/5073, no daemon).

Base: copy of Zokunthob (r2213-zok, loaded 1052-02-08,
19 citizens, drink 510, food 389, wood 12, farm plot #5
3x3 crop RYE with RYE seeds 10 / reserve 14, RYE plant
104u, kitchen #2, carpenter's #3, yaks 10133/10134
milk-ready, 3 empty buckets, ash/potash/lye 0, no
farmer's workshop / ashery / wood furnace, no MILK holder).

  A. Seed reserve: decide() on a real collect emits
     kitchen:seed-reserve:RYE; execute it; kitchen section
     reads the RYE cook ban back; decide() again emits
     neither the ban nor a K3 clear. Non-brewable leg:
     set_kitchen_exclusion CABBAGE cook reads back with
     plant_brewable=false (widened kitchen.lua), then
     cleared.
  B. Milk completion: animal_decisions on the real herd +
     summary with eat_crit staged by argument (food is
     389 on this save; disclosed) — bucket gate first
     (3 buckets forbidden -> make_bucket decision, no milk
     queue; unforbidden after), then build farmer's
     workshop, planner MILK labor toggle + milk queue,
     unpause until milk_units >= 1 and a yak leaves
     milk_ready.
  C. Lye potash route: build wood furnace + ashery
     (blocks via construct_blocks_wood), make_ash x3,
     decide() emits production:make_lye, execute, lye
     bucket appears (lye_units 1, token read live);
     make_lye x2 more (ash 0, lye 3); refusal make_lye at
     ash 0. Direct MakePotashFromLye queue_job DISPROVED
     (legC2/C3 + exp_lye/exp2 variants: "Needs lye" cancels
     and silent vanishings, lye untouched); manager order
     x1 completed (exp3: lye 3->2, potash 0->1). legC4:
     potash bar forbidden (simulates spent, disclosed),
     fertilizer_decisions emits food:potash-lye manager
     order amount 1 (one lye kept for soap), execute,
     lye 2->1, new potash bar lands.

Usage: probe.py legA|legB|legC  (stack already up)
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees"
          "/r2-21-remainder3")
SCRATCH = Path("/home/hatch/workspace/df-agent-harness"
               "/scratch/r2-21-remainder3")
DF_PORT = 5073
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import actions, animals, observe  # noqa: E402
from dfagent_harness.animal_planner import (  # noqa: E402
    animal_decisions, fertilizer_decisions)
from dfagent_harness.planner import decide, state_summary  # noqa: E402
from dfagent_harness.seed_reserve import seed_reserve_rows  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

RESULTS: dict = {}


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def collect(c):
    state = {"errors": []}
    for sec in ("status", "units", "stocks", "buildings",
                "jobs", "kitchen"):
        part = observe.collect(c, sections=(sec,),
                               timeout=150.0, lite_units=True)
        state[sec] = part.get(sec)
        state["errors"] += part.get("errors") or []
    return state


def stocks(c):
    out = actions._read_section(c, "stocks", timeout=120)
    return out.get("stocks", out)


def herd(c):
    return animals.normalize_probe(
        actions._run_helper(c, "probe_animals.lua", {},
                            timeout=120))


def wait_for(c, label, pred, timeout_s=1500):
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        if actions.get_paused(c):
            actions.set_paused(c, False)
        last = pred()
        if last:
            log(f"{label}: {last}")
            return last
        time.sleep(15)
    raise SystemExit(f"timeout {label}; last={last}")


def free_site(c, w=3, h=3, center=(100, 97, 55), radius=20):
    cx, cy, cz = center
    for r in range(radius):
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                if max(abs(dx), abs(dy)) != r:
                    continue
                x, y = cx + dx, cy + dy
                site = actions._run_helper(
                    c, "probe_site.lua",
                    {"x": x, "y": y, "z": cz, "width": w,
                     "height": h}, timeout=60)
                if site.get("ok") and site.get("free"):
                    return (x, y, cz)
    raise SystemExit(f"no free {w}x{h} site near {center}")


def act(c, action, **kwargs):
    res = actions.act(c, action, **kwargs)
    log(f"act {action} {kwargs}: ok={res.ok} {res.reason}")
    assert res.ok, f"{action} failed: {res.reason}"
    return res


def leg_a(c):
    actions.set_paused(c, True)
    state = collect(c)
    summary = state_summary(state)
    rows = seed_reserve_rows(summary)
    log(f"seed rows {rows}")
    RESULTS["seed_rows"] = rows
    assert any(r["crop"] == "RYE" and r["breached"]
               for r in rows)
    decisions = decide(state)
    keys = [d.goal_key for d in decisions]
    log(f"decide goals {keys}")
    RESULTS["goals_before"] = keys
    seed = [d for d in decisions
            if d.goal_key == "kitchen:seed-reserve:RYE"]
    assert len(seed) == 1, keys
    RESULTS["seed_decision"] = seed[0].to_dict()
    act(c, seed[0].action, **seed[0].kwargs)
    kitchen = actions._read_section(c, "kitchen", timeout=120)
    k = kitchen.get("kitchen", kitchen)
    log(f"kitchen after ban {k}")
    RESULTS["kitchen_after_ban"] = k
    assert any(e.get("plant") == "RYE"
               and e.get("type") == "cook"
               for e in k.get("brewable") or [])
    state2 = collect(c)
    keys2 = [d.goal_key for d in decide(state2)]
    log(f"decide goals after {keys2}")
    RESULTS["goals_after"] = keys2
    assert "kitchen:seed-reserve:RYE" not in keys2
    assert "kitchen:clear:cook:RYE" not in keys2
    # Non-brewable crop ban visibility (widened kitchen.lua).
    act(c, "set_kitchen_exclusion", plant="CABBAGE",
        exc_type="cook", enable=True)
    kitchen = actions._read_section(c, "kitchen", timeout=120)
    k = kitchen.get("kitchen", kitchen)
    log(f"kitchen cabbage {k}")
    RESULTS["kitchen_cabbage"] = k
    assert any(e.get("plant") == "CABBAGE"
               and e.get("type") == "cook"
               and e.get("plant_brewable") is False
               for e in k.get("brewable") or [])
    act(c, "set_kitchen_exclusion", plant="CABBAGE",
        exc_type="cook", enable=False)
    kitchen = actions._read_section(c, "kitchen", timeout=120)
    k = kitchen.get("kitchen", kitchen)
    RESULTS["kitchen_cabbage_cleared"] = k
    assert not any(e.get("plant") == "CABBAGE"
                   for e in k.get("brewable") or [])


def leg_b(c):
    actions.set_paused(c, True)
    h = herd(c)
    log(f"herd {animals.summarize(h)}")
    state = collect(c)
    summary = state_summary(state)
    RESULTS["bucket_units_before"] = summary.get(
        "bucket_units")
    # Bucket gate: forbid the 3 empty buckets (ids read live
    # in exploration: 6717/6726/6727; re-read here).
    lua = r'''
local ids={}
for _,it in ipairs(df.global.world.items.other.IN_PLAY) do
  if tostring(df.item_type[it:getType()])=='BUCKET'
      and not it.flags.forbid then
    local empty=true
    for _,ci in ipairs(it.general_refs) do end
    ids[#ids+1]=it.id
  end
end
print(table.concat(ids,","))
'''
    out = c.run_lua(lua, timeout=60)
    log(f"bucket ids raw {out!r}")
    bucket_ids = [int(x) for x in
                  str(out).strip().split(",") if x.strip()]
    # Only empty buckets count in bucket_units; forbid all
    # unforbidden buckets so the headline reads 0.
    for bid in bucket_ids:
        act(c, "set_item_forbidden", item_id=bid, enable=True)
    state = collect(c)
    summary = state_summary(state)
    log(f"bucket_units forbidden {summary.get('bucket_units')}")
    RESULTS["bucket_units_forbidden"] = summary.get(
        "bucket_units")
    assert summary.get("bucket_units") == 0
    # Farmers must exist for the gate leg; build it first if
    # absent via the planner's own build decision.
    decisions = animal_decisions(
        summary, h, {}, [free_site(c)], set(),
        True, False, "0 (staged crit)")
    log(f"gate decisions {[(d['goal_key'], d['action']) for d in decisions]}")
    RESULTS["gate_decisions"] = decisions
    for bid in bucket_ids:
        act(c, "set_item_forbidden", item_id=bid, enable=False)
    build = [d for d in decisions
             if d["goal_key"] == "food:farmers"]
    if build:
        act(c, build[0]["action"], **build[0]["kwargs"])

        def farmers_built():
            b = actions._read_section(
                c, "buildings", timeout=120)
            for x in b.get("list") or []:
                if x.get("subtype") == "Farmers" and \
                        x.get("construction_stage") == 3:
                    return x["id"]
            return None
        farmers_id = wait_for(c, "farmers built",
                              farmers_built)
        actions.set_paused(c, True)
    else:
        farmers_id = [b["id"] for b in summary["buildings"]
                      if b.get("subtype") == "Farmers"][0]
    RESULTS["farmers_id"] = farmers_id
    # Bucket-gate decision with the shop standing: forbid
    # again, decide, unforbid.
    for bid in bucket_ids:
        act(c, "set_item_forbidden", item_id=bid, enable=True)
    state = collect(c)
    summary = state_summary(state)
    assert summary.get("bucket_units") == 0
    decisions = animal_decisions(
        summary, h, {}, [free_site(c)], set(),
        True, False, "0 (staged crit)")
    log(f"bucket gate {[(d['goal_key'], d['kwargs']) for d in decisions]}")
    RESULTS["bucket_gate_decisions"] = decisions
    goals = [d["goal_key"] for d in decisions]
    assert "food:milk-bucket" in goals, goals
    assert "food:milk" not in goals, goals
    for bid in bucket_ids:
        act(c, "set_item_forbidden", item_id=bid, enable=False)
    # Real milk: planner labor toggle + queue, execute both.
    state = collect(c)
    summary = state_summary(state)
    h = herd(c)
    milk_before = animals.summarize(h)["milk_ready"]
    decisions = animal_decisions(
        summary, h, {}, [free_site(c)], set(),
        True, False, "0 (staged crit)")
    log(f"milk decisions {[(d['goal_key'], d['action'], d['kwargs']) for d in decisions]}")
    RESULTS["milk_decisions"] = decisions
    RESULTS["milk_ready_before"] = milk_before
    for d in decisions:
        if d["goal_key"].startswith("labor:MILK") or \
                d["goal_key"] == "food:milk":
            act(c, d["action"], **d["kwargs"])

    def milked():
        s = stocks(c)
        ready = animals.summarize(herd(c))["milk_ready"]
        log(f"  milk_units={s.get('milk_units')} "
            f"milk_ready={ready}")
        if (s.get("milk_units") or 0) >= 1 and \
                len(ready) < len(milk_before):
            return {"milk_units": s.get("milk_units"),
                    "milk_ready": ready}
        return None
    RESULTS["milked"] = wait_for(c, "milk completed", milked)
    actions.set_paused(c, True)


def leg_c(c):
    actions.set_paused(c, True)
    s = stocks(c)
    log(f"stocks ash={s.get('ash_units')} "
        f"lye={s.get('lye_units')} "
        f"potash={s.get('potash_units')} "
        f"buckets={s.get('bucket_units')} "
        f"wood={s.get('wood_units')}")
    RESULTS["stocks_before"] = {
        k: s.get(k) for k in ("ash_units", "lye_units",
                               "potash_units",
                               "bucket_units", "wood_units")}
    # Wood furnace + ash x3.
    site = free_site(c)
    act(c, "build_workshop", kind="woodfurnace",
        pos=list(site))

    def built(subtype):
        def pred():
            b = actions._read_section(
                c, "buildings", timeout=120)
            for x in b.get("list") or []:
                if x.get("subtype") == subtype and \
                        x.get("construction_stage") == 3:
                    return x["id"]
            return None
        return pred
    furnace_id = wait_for(c, "wood furnace built",
                          built("WoodFurnace"))
    actions.set_paused(c, True)
    RESULTS["furnace_id"] = furnace_id
    act(c, "queue_job", building_id=furnace_id,
        job="make_ash", count=3)
    # Blocks for the ashery while ash burns.
    state = collect(c)
    summary = state_summary(state)
    carpenters = [b["id"] for b in summary["buildings"]
                  if b.get("subtype") == "Carpenters"][0]
    act(c, "queue_job", building_id=carpenters,
        job="construct_blocks_wood", count=1)

    def ash_ready():
        s = stocks(c)
        log(f"  ash={s.get('ash_units')} "
            f"blocks={s.get('blocks_units')}")
        if (s.get("ash_units") or 0) >= 3 and \
                (s.get("blocks_units") or 0) >= 1:
            return {"ash": s.get("ash_units"),
                    "blocks": s.get("blocks_units")}
        return None
    RESULTS["ash_ready"] = wait_for(c, "ash+blocks", ash_ready)
    actions.set_paused(c, True)
    site = free_site(c)
    act(c, "build_workshop", kind="ashery", pos=list(site))
    ashery_id = wait_for(c, "ashery built", built("Ashery"))
    actions.set_paused(c, True)
    RESULTS["ashery_id"] = ashery_id
    # Planner make_lye decision on a real collect.
    state = collect(c)
    decisions = decide(state)
    lye_dec = [d for d in decisions
               if d.goal_key == "production:make_lye"]
    log(f"make_lye decisions {[d.to_dict() for d in lye_dec]}")
    assert len(lye_dec) == 1, [d.goal_key for d in decisions]
    RESULTS["make_lye_decision"] = lye_dec[0].to_dict()
    act(c, lye_dec[0].action, **lye_dec[0].kwargs)

    def lye1():
        s = stocks(c)
        log(f"  lye={s.get('lye_units')} "
            f"ash={s.get('ash_units')}")
        return s.get("lye_units") if \
            (s.get("lye_units") or 0) >= 1 else None
    RESULTS["lye_after_planner"] = wait_for(c, "lye 1", lye1)
    actions.set_paused(c, True)
    # Token read-back, live.
    lua = r'''
for _,it in ipairs(df.global.world.items.other.IN_PLAY) do
  if tostring(df.item_type[it:getType()])=='LIQUID_MISC' then
    local tok=dfhack.matinfo.decode(
      it:getMaterial(), it:getMaterialIndex())
    print("LIQUID_MISC id="..it.id.." stack="..it.stack_size
      .." token="..(tok and tok:getToken() or "?"))
  end
end
'''
    RESULTS["liquid_tokens"] = str(
        c.run_lua(lua, timeout=60))
    log(f"liquid tokens {RESULTS['liquid_tokens']}")
    # Two more lye: ash 2 -> 0, lye 1 -> 3. Empty buckets:
    # 3 - 1 (ashery component) - 1 (first lye) = 1, so make
    # one more bucket first (the x2 queue refuses on the
    # bucket shortage naming make_bucket — live 04:06).
    act(c, "queue_job", building_id=carpenters,
        job="make_bucket", count=1)

    def buckets2():
        s = stocks(c)
        log(f"  buckets={s.get('bucket_units')}")
        return s.get("bucket_units") if \
            (s.get("bucket_units") or 0) >= 2 else None
    RESULTS["buckets_before_lye_x2"] = wait_for(
        c, "2 empty buckets", buckets2)
    actions.set_paused(c, True)
    act(c, "queue_job", building_id=ashery_id,
        job="make_lye", count=2)

    def lye3():
        s = stocks(c)
        log(f"  lye={s.get('lye_units')} "
            f"ash={s.get('ash_units')}")
        if (s.get("lye_units") or 0) >= 3 and \
                (s.get("ash_units") or 0) == 0:
            return {"lye": s.get("lye_units"),
                    "ash": s.get("ash_units")}
        return None
    RESULTS["lye3"] = wait_for(c, "lye 3 ash 0", lye3)
    actions.set_paused(c, True)
    # Refusal: make_lye with no ash.
    res = actions.act(c, "queue_job", building_id=ashery_id,
                      job="make_lye", count=1)
    log(f"refusal make_lye ash0: ok={res.ok} {res.reason}")
    RESULTS["refusal_make_lye_ash0"] = {
        "ok": res.ok, "reason": res.reason}
    assert not res.ok
    # Fertilizer lye route on the real summary.
    state = collect(c)
    summary = state_summary(state)
    out = fertilizer_decisions(
        summary, [free_site(c)], set(), False, False, "389")
    log(f"fertilizer decisions {out}")
    RESULTS["fertilizer_decisions"] = out
    assert len(out) == 1
    assert out[0]["goal_key"] == "food:potash-lye", out
    act(c, out[0]["action"], **out[0]["kwargs"])

    def potash_done():
        s = stocks(c)
        log(f"  potash={s.get('potash_units')} "
            f"lye={s.get('lye_units')}")
        if (s.get("potash_units") or 0) >= 2 and \
                (s.get("lye_units") or 0) == 1:
            return {"potash": s.get("potash_units"),
                    "lye": s.get("lye_units")}
        return None
    RESULTS["potash_done"] = wait_for(
        c, "potash from lye", potash_done)
    actions.set_paused(c, True)


def leg_c2(c):
    """Continuation after legC's bucket-shortage stop
    (lye 1, ash 2, ashery #23, carpenter's #3)."""
    actions.set_paused(c, True)
    s = stocks(c)
    log(f"stocks ash={s.get('ash_units')} "
        f"lye={s.get('lye_units')} "
        f"buckets={s.get('bucket_units')}")
    assert s.get("lye_units") == 1
    assert s.get("ash_units") == 2
    act(c, "queue_job", building_id=3,
        job="make_bucket", count=1)

    def buckets2():
        s = stocks(c)
        log(f"  buckets={s.get('bucket_units')}")
        return s.get("bucket_units") if \
            (s.get("bucket_units") or 0) >= 2 else None
    RESULTS["buckets_before_lye_x2"] = wait_for(
        c, "2 empty buckets", buckets2)
    actions.set_paused(c, True)
    act(c, "queue_job", building_id=23,
        job="make_lye", count=2)

    def lye3():
        s = stocks(c)
        log(f"  lye={s.get('lye_units')} "
            f"ash={s.get('ash_units')}")
        if (s.get("lye_units") or 0) >= 3 and \
                (s.get("ash_units") or 0) == 0:
            return {"lye": s.get("lye_units"),
                    "ash": s.get("ash_units")}
        return None
    RESULTS["lye3"] = wait_for(c, "lye 3 ash 0", lye3)
    actions.set_paused(c, True)
    res = actions.act(c, "queue_job", building_id=23,
                      job="make_lye", count=1)
    log(f"refusal make_lye ash0: ok={res.ok} {res.reason}")
    RESULTS["refusal_make_lye_ash0"] = {
        "ok": res.ok, "reason": res.reason}
    assert not res.ok
    state = collect(c)
    summary = state_summary(state)
    out = fertilizer_decisions(
        summary, [free_site(c)], set(), False, False, "389")
    log(f"fertilizer decisions {out}")
    RESULTS["fertilizer_decisions"] = out
    assert len(out) == 1
    assert out[0]["goal_key"] == "food:potash-lye", out
    act(c, out[0]["action"], **out[0]["kwargs"])

    def potash_done():
        s = stocks(c)
        log(f"  potash={s.get('potash_units')} "
            f"lye={s.get('lye_units')}")
        if (s.get("potash_units") or 0) >= 2 and \
                (s.get("lye_units") or 0) == 1:
            return {"potash": s.get("potash_units"),
                    "lye": s.get("lye_units")}
        return None
    RESULTS["potash_done"] = wait_for(
        c, "potash from lye", potash_done)
    actions.set_paused(c, True)


def leg_c3(c):
    """Continuation after the MakePotashFromLye "Needs lye"
    cancel: resolve_material stamped LYE 11/-1, the lye
    item carries 11/0. Fixed in resolve_material.lua
    (ground index -1 in a live item); re-run the
    fertilizer decision + queue from lye 3 / ash 0."""
    actions.set_paused(c, True)
    s = stocks(c)
    log(f"stocks ash={s.get('ash_units')} "
        f"lye={s.get('lye_units')} "
        f"potash={s.get('potash_units')}")
    assert s.get("lye_units") == 3
    assert s.get("ash_units") == 0
    state = collect(c)
    summary = state_summary(state)
    out = fertilizer_decisions(
        summary, [free_site(c)], set(), False, False, "389")
    log(f"fertilizer decisions {out}")
    RESULTS["fertilizer_decisions"] = out
    assert len(out) == 1
    assert out[0]["goal_key"] == "food:potash-lye", out
    act(c, out[0]["action"], **out[0]["kwargs"])

    def potash_done():
        s = stocks(c)
        log(f"  potash={s.get('potash_units')} "
            f"lye={s.get('lye_units')}")
        if (s.get("potash_units") or 0) >= 2 and \
                (s.get("lye_units") or 0) == 1:
            return {"potash": s.get("potash_units"),
                    "lye": s.get("lye_units")}
        return None
    RESULTS["potash_done"] = wait_for(
        c, "potash from lye", potash_done)
    actions.set_paused(c, True)


def leg_c4(c):
    """Planner lye-order leg from lye 2 / potash 1 / ash 0
    (exp3's manager order already proved the mechanism;
    this proves the planner decision executes end to end).
    The potash bar is forbidden first so potash_units reads
    0 (simulates potash spent; disclosed staging)."""
    actions.set_paused(c, True)
    lua = r"""
for _,it in ipairs(df.global.world.items.other.IN_PLAY) do
  local tok=dfhack.matinfo.decode(
    it:getMaterial(), it:getMaterialIndex())
  if tok and tok:getToken()=='POTASH' then print(it.id) end
end
"""
    out = str(c.run_lua(lua, timeout=60)).strip()
    potash_ids = [int(x) for x in out.split() if x.isdigit()]
    log(f"potash item ids {potash_ids}")
    assert potash_ids
    for pid in potash_ids:
        act(c, "set_item_forbidden", item_id=pid, enable=True)
    s = stocks(c)
    log(f"stocks ash={s.get('ash_units')} "
        f"lye={s.get('lye_units')} "
        f"potash={s.get('potash_units')}")
    RESULTS["stocks_before_order"] = {
        k: s.get(k) for k in ("ash_units", "lye_units",
                               "potash_units")}
    assert s.get("potash_units") == 0
    assert s.get("lye_units") == 2
    assert s.get("ash_units") == 0
    state = collect(c)
    summary = state_summary(state)
    out_dec = fertilizer_decisions(
        summary, [free_site(c)], set(), False, False, "389",
        manager=True)
    log(f"fertilizer decisions {out_dec}")
    RESULTS["fertilizer_decisions"] = out_dec
    assert len(out_dec) == 1
    assert out_dec[0]["goal_key"] == "food:potash-lye"
    assert out_dec[0]["action"] == "manager_order_create"
    act(c, out_dec[0]["action"], **out_dec[0]["kwargs"])

    def done():
        s = stocks(c)
        log(f"  potash={s.get('potash_units')} "
            f"lye={s.get('lye_units')}")
        if (s.get("potash_units") or 0) >= 1 and \
                (s.get("lye_units") or 0) == 1:
            return {"potash": s.get("potash_units"),
                    "lye": s.get("lye_units")}
        return None
    RESULTS["order_done"] = wait_for(c, "lye order", done)
    actions.set_paused(c, True)
    for pid in potash_ids:
        act(c, "set_item_forbidden", item_id=pid, enable=False)
    s = stocks(c)
    RESULTS["stocks_after_unforbid"] = {
        k: s.get(k) for k in ("ash_units", "lye_units",
                               "potash_units")}
    log(f"after unforbid {RESULTS['stocks_after_unforbid']}")


def leg_b2(c):
    """Continuation: milk jobs 3671/3672 queued at farmers
    #24 but no MILK holder and the toggle never fired —
    lite collect citizen_list carries no labors field.
    Fixed in animal_planner (unknown labors = no known
    holder); re-decide, execute the toggle, wait for milk.
    """
    actions.set_paused(c, True)
    state = collect(c)
    summary = state_summary(state)
    h = herd(c)
    milk_before = animals.summarize(h)["milk_ready"]
    log(f"milk_ready {milk_before}")
    decisions = animal_decisions(
        summary, h, {}, [free_site(c)], set(),
        True, False, "0 (staged crit)")
    log(f"decisions {[(d['goal_key'], d['action'], d['kwargs']) for d in decisions]}")
    RESULTS["decisions"] = decisions
    RESULTS["milk_ready_before"] = milk_before
    toggles = [d for d in decisions
               if d["goal_key"].startswith("labor:MILK")]
    assert toggles, [d["goal_key"] for d in decisions]
    for d in toggles:
        act(c, d["action"], **d["kwargs"])

    def milked():
        s = stocks(c)
        ready = animals.summarize(herd(c))["milk_ready"]
        log(f"  milk_units={s.get('milk_units')} "
            f"milk_ready={ready}")
        if (s.get("milk_units") or 0) >= 1 and \
                len(ready) < len(milk_before):
            return {"milk_units": s.get("milk_units"),
                    "milk_ready": ready}
        return None
    RESULTS["milked"] = wait_for(c, "milk completed", milked)
    actions.set_paused(c, True)
    lua = r"""
for _,it in ipairs(df.global.world.items.other.IN_PLAY) do
  if tostring(df.item_type[it:getType()])=='LIQUID_MISC' then
    local tok=dfhack.matinfo.decode(
      it:getMaterial(), it:getMaterialIndex())
    print('LIQUID_MISC', it.id, it.stack_size,
      tok and tok:getToken() or '?')
  end
end
"""
    RESULTS["liquid_tokens"] = str(c.run_lua(lua, timeout=60))
    log(f"liquids {RESULTS['liquid_tokens']}")


def main():
    leg = sys.argv[1]
    c = DFHackClient(port=DF_PORT, timeout=180)
    {"legA": leg_a, "legB": leg_b, "legC": leg_c,
     "legC2": leg_c2,
     "legC3": leg_c3,
     "legC4": leg_c4,
     "legB2": leg_b2}[leg](c)
    out = SCRATCH / f"results-{leg}.json"
    out.write_text(json.dumps(RESULTS, indent=1, default=str))
    log(f"wrote {out}")


if __name__ == "__main__":
    main()
