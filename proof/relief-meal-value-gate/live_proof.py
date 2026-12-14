#!/usr/bin/env python
"""Relief meal value gate — live proof.

Scratch :195 / RPC 5095 (bringup.py), fresh clean base.
One continuous run, two legs:

  cheap  Cohort staged category-1, EatGoodMeal focus -60000
         (disclosed). Clean-base ingredients are all cheap
         (live census: plump helmet unit 4, meat/fish unit 2;
         best superior-quality predicted meal value 17). The
         planner must emit NO meal-relief step (no kitchen
         build, no COOK toggle, no PrepareMeal order) across
         unpaused slices — before the gate it ordered meals
         that could not satisfy the need.
  rich   Six elephant-meat stacks staged via createItem
         (disclosed; unit 10, mat 5, predicted 29). The
         planner route then runs end to end: appoint manager,
         build kitchen, order capped to valuable stacks, cook,
         cohort eats a >20/unit meal (hunger + forbids staged
         as in proof/mood-meal-siege, disclosed), EatGoodMeal
         focus resets positive. No relief order may fire while
         a good meal is in stock.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees/"
          "relief-meal-value-gate")
sys.path.insert(0, str(WT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, dialogs, placement, ui  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.planner import decide, state_summary  # noqa: E402
from dfagent_harness.stress_relief import meal_value_gate  # noqa: E402

PORT = 5095
DISPLAY = ":195"
CAT1_LEVEL = 31187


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


def gate_of(state):
    return meal_value_gate(state_summary(state))


def stocks_line(state):
    s = state["stocks"]
    return {k: s.get(k) for k in (
        "cookable_stacks", "good_meal_units", "good_meal_stacks",
        "valuable_cookable_stacks", "best_cookable_meal_value",
        "cookable_value_unknown_stacks", "food_units",
        "drink_units")}


def manager_state(c):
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


def unpause_slice(c, seconds):
    try:
        dialogs.dismiss_current(c)
    except Exception:
        pass
    actions.set_paused(c, False, send_space=False)
    time.sleep(seconds)
    actions.set_paused(c, True, send_space=False)


def relief_decisions(decisions):
    return [d for d in decisions
            if d.goal_key.startswith("needs:meal")
            or (d.goal_key == "food:cook"
                and d.domain == "needs")]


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


def main(minutes=30):
    c = DFHackClient("127.0.0.1", PORT, timeout=60.0)
    state = collect(c)
    cohort = [x["id"] for x in state["units"]["citizens"]
              if need_focus(x, "EatGoodMeal") is not None][:3]
    assert len(cohort) == 3, cohort
    log(f"loaded tick={state['status'].get('year_tick')} "
        f"cohort={cohort} stocks={stocks_line(state)} "
        f"gate={gate_of(state)}")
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

    # ---- cheap leg: no relief step may fire -----------------
    cheap_slices = 0
    for i in range(1, 5):
        state = collect(c)
        mgr, mgr_id = manager_state(c)
        decisions = decide(state, sites=derive_sites(c, state),
                           manager=mgr)
        relief = relief_decisions(decisions)
        gate = gate_of(state)
        log(f"CHEAP slice {i} tick="
            f"{state['status'].get('year_tick')} "
            f"stocks={stocks_line(state)} gate={gate} "
            f"relief={[(d.goal_key, d.action) for d in relief]}")
        assert gate is not None, "no value read in collect"
        assert gate["state"] == "unsatisfiable", gate
        assert not relief, relief
        cheap_slices += 1
        unpause_slice(c, 4)
    log(f"CHEAP-OK {cheap_slices} slices, no meal-relief step")

    # ---- stage valuable ingredient (disclosed) --------------
    print(c.run_lua(r'''
local creator = df.unit.find(5412)
local mat = dfhack.matinfo.find("CREATURE:ELEPHANT:MUSCLE")
assert(mat, "no elephant muscle")
for i = 0, 5 do
  local id = dfhack.items.createItem(
    df.item_type.MEAT, -1, mat.type, mat.index, creator)
  local it = df.item.find(id)
  it.stack_size = 5
  it.pos.x, it.pos.y, it.pos.z = 95 + i, 100, 175
  it.flags.on_ground = true
  print("staged elephant meat", id, "stack", it.stack_size,
    "value", dfhack.items.getValue(it))
end
'''))
    state = collect(c)
    gate = gate_of(state)
    log(f"after staging stocks={stocks_line(state)} gate={gate}")
    assert gate is not None and gate["state"] == "valuable", gate
    assert gate["valuable_stacks"] >= 6, gate

    # ---- rich leg: planner route to focus reset -------------
    seen = {"appointed": None, "order_amounts": [],
            "validated": False, "good_max": 0,
            "hunger_staged": False, "order_while_good": 0}
    start_tick = state["status"].get("year_tick")
    deadline = time.monotonic() + minutes * 60
    i = 0
    while time.monotonic() < deadline:
        i += 1
        state = collect(c)
        mgr, mgr_id = manager_state(c)
        if mgr_id is not None and seen["appointed"] is None:
            seen["appointed"] = mgr_id
            log(f"MANAGER-APPOINTED id={mgr_id}")
        gate = gate_of(state)
        decisions = decide(state, sites=derive_sites(c, state),
                           manager=mgr)
        todo = [d for d in decisions
                if d.action != "log"
                and (d.goal_key.startswith(
                    ("nobles:", "needs:", "food:", "labor:"))
                     or d.action in ("ensure_manager_office",
                                     "manager_order_create"))]
        todo.sort(key=lambda d: d.priority)
        cohort_meal = {cid: need_focus(citizen(state, cid),
                                       "EatGoodMeal")
                       for cid in cohort}
        log(f"RICH slice {i} tick="
            f"{state['status'].get('year_tick')} "
            f"manager={mgr}/{mgr_id} gate={gate} "
            f"stocks={stocks_line(state)} "
            f"cohort_meal={cohort_meal} "
            f"todo={[(d.goal_key, d.action, d.kwargs) for d in todo[:5]]}")
        if gate is not None and gate["good_meal_units"] > 0:
            seen["order_while_good"] += len(
                relief_decisions(decisions))
        seen["good_max"] = max(
            seen["good_max"],
            (gate or {}).get("good_meal_units") or 0)
        for d in todo[:4]:
            if d.goal_key == "food:cook" \
                    and d.action == "manager_order_create":
                seen["order_amounts"].append(
                    (d.kwargs.get("amount"),
                     (gate or {}).get("valuable_stacks")))
            ok = execute(c, d)
            if d.goal_key == "nobles:manager" and ok:
                r = actions.act(c, "ensure_manager_office")
                log(f" office chain: ok={r.ok} {r.reason}")
        state = collect(c)
        jobs = state.get("jobs") or {}
        orders = [o for o in jobs.get("manager_orders") or []
                  if o.get("job_type_name") == "PrepareMeal"]
        pm_jobs = [j for j in jobs.get("list") or []
                   if j.get("type") == "PrepareMeal"]
        if pm_jobs or any(
                (o.get("amount_left") or 0)
                < (o.get("amount_total") or 0) for o in orders):
            seen["validated"] = True
        cohort_meal = {cid: need_focus(citizen(state, cid),
                                       "EatGoodMeal")
                       for cid in cohort}
        log(f" sample orders={orders} pm_jobs={len(pm_jobs)} "
            f"cohort_meal={cohort_meal}")
        if all(v is not None and v > 0
               for v in cohort_meal.values()):
            log("MEAL-SATISFIED all cohort EatGoodMeal > 0")
            break
        gate = gate_of(state)
        good = (gate or {}).get("good_meal_units") or 0
        if good >= 3 and not seen["hunger_staged"]:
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
        elif seen["hunger_staged"]:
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
            if "cohort_hungry\t0" in out \
                    or "cohort_hungry 0" in out:
                print(c.run_lua(
                    "local n=0 for _,it in ipairs("
                    "df.global.world.items.all) do "
                    "if it.flags.forbid then "
                    "it.flags.forbid=false n=n+1 end end "
                    "print('unforbidden for next cook cycle', n)"))
                seen["hunger_staged"] = False
        unpause_slice(c, 5)
    state = collect(c)
    end_meal = {cid: need_focus(citizen(state, cid),
                                "EatGoodMeal") for cid in cohort}
    log(f"SUMMARY ticks {start_tick}->"
        f"{state['status'].get('year_tick')} seen={seen} "
        f"end_meal={end_meal} stocks={stocks_line(state)}")
    capped = all(
        amount is not None and valuable is not None
        and amount <= valuable
        for amount, valuable in seen["order_amounts"])
    ok = (cheap_slices == 4
          and seen["appointed"] is not None
          and seen["validated"]
          and bool(seen["order_amounts"]) and capped
          and seen["good_max"] >= 3
          and seen["order_while_good"] == 0
          and all(v is not None and v > 0
                  for v in end_meal.values()))
    print("VALUE-GATE-OK" if ok else "VALUE-GATE-INCOMPLETE")
    print("SEEN-JSON " + json.dumps(
        {k: v for k, v in seen.items()}, default=str))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
