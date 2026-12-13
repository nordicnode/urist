"""Fishery-route live proof on scratch S2 embark (fishable pool).

Drives the real chain through the harness API: planner decide()
with the probe_fishing payload -> execute the fish decision via
actions.act -> advance the game (re-unpausing past announcement
autopause) -> repeat until prepared fish exist and eat_now rose.
"""
import sys, time, json
sys.path.insert(0, "src")
from dfhack_rpc import DFHackClient
from dfagent_harness import fishing
from dfagent_harness.actions import act, _run_helper
from dfagent_harness.observe import collect
from dfagent_harness.planner import decide, state_summary

c = DFHackClient(port=5025)
LOG = []
def log(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    LOG.append(s)

def counts():
    out = c.run_lua(r'''
local raw,prep=0,0
for _,it in ipairs(df.global.world.items.all) do
  if it:getType()==df.item_type.FISH_RAW then raw=raw+it.stack_size end
  if it:getType()==df.item_type.FISH then prep=prep+it.stack_size end
end
print(df.global.cur_year_tick.." raw="..raw.." prepared="..prep)
''', timeout=60).strip()
    return out

def advance(seconds):
    end = time.time() + seconds
    while time.time() < end:
        c.run_lua("df.global.pause_state=false", timeout=30)
        time.sleep(2)
    c.run_lua("df.global.pause_state=true", timeout=30)

def prepared_count():
    return int(counts().split("prepared=")[1])

# Baseline + probe
state = collect(c)
summary = state_summary(state)
log("baseline eat_now", summary["eat_now"], "citizens",
    summary["citizens"], counts())
BASE_PREPARED = prepared_count()
probe = fishing.normalize_probe(_run_helper(
    c, "probe_fishing.lua",
    {"cx": 95, "cy": 97, "cz": 65, "radius": 70}, timeout=90))
log("probe", json.dumps(probe))
log("viability", fishing.viability(probe))

# Workshop sites: verified-free rects from placement.find_sites,
# the same derivation the daemon feeds the planner.
from dfagent_harness.placement import find_sites
def fresh_sites():
    out = find_sites(c, "workshop", 3, 3, (95, 97), 65,
                     (95, 97, 65), limit=6, search_radius=25,
                     timeout=60)
    return {"workshop_sites": [tuple(s["pos"])
                               for s in out["sites"]],
            "farm_site": None, "food_stockpile_box": None}
sites = fresh_sites()
log("verified workshop sites", sites["workshop_sites"])

# Embark supplies sit in the wagon: no accessible BOULDER/WOOD
# for the fishery build until the wagon is deconstructed (the
# planner's own embark chain does this; here it is setup).
c.run_lua("df.global.pause_state=true", timeout=30)
state = collect(c)
summary = state_summary(state)
wagons = [b for b in summary["buildings"]
          if b.get("type") == "Wagon"]
log("wagons", wagons)
for wagon in wagons:
    result = act(c, "deconstruct_building",
                 building_id=wagon["id"])
    log("deconstruct wagon", wagon["id"], "ok=", result.ok,
        "reason=", result.reason)
    advance(60)

for round_no in range(1, 16):
    state = collect(c)
    summary = state_summary(state)
    decisions = decide(state, sites=sites, fishing=probe)
    fish = [d for d in decisions
            if d.goal_key.startswith("food:fish")
            or d.goal_key == "food:fishery"]
    log(f"round {round_no} eat_now={summary['eat_now']} "
        f"{counts()} fish_decisions="
        f"{[(d.action, d.kwargs, d.goal_key) for d in fish]}")
    acted = False
    for d in fish:
        if d.action == "log":
            log(" held:", d.reason)
            continue
        result = act(c, d.action, **d.kwargs)
        log(" act", d.action, d.kwargs, "ok=", result.ok,
            "reason=", result.reason, "detail=", result.detail,
            "fix=", result.fix)
        acted = True
        if not result.ok and d.action == "build_workshop":
            sites = fresh_sites()
    if prepared_count() > BASE_PREPARED:
        break
    advance(45 if acted else 90)

log("final", counts())
state = collect(c)
summary = state_summary(state)
log("final eat_now", summary["eat_now"],
    "items_by_type FISH/FISH_RAW",
    summary["items_by_type"].get("FISH"),
    summary["items_by_type"].get("FISH_RAW"))
log("buildings", [(b.get("type"), b.get("subtype"),
                   b.get("construction_stage"))
                  for b in summary["buildings"]
                  if b.get("subtype") == "Fishery"])
with open("scratch/fishery-route/proof.log", "w") as f:
    f.write("\n".join(LOG) + "\n")
