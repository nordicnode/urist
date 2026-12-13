#!/usr/bin/env python3
"""Animal-planner live proof (scratch :118/5018/8803).

Stack: copy of live Zokunthob save gen2-region6-01050-0-
01051-11-19 as animal-zok-20261212, daemon loop paused at
start. Legs:
1. GET /v1/animals — herd + summary on the real starving fort.
2. decide() on a real collect + real herd + daemon-shaped
   sites (workshop/grass/underground derived here the way
   daemon._derive_sites does) + the biome-dead farm plan entry
   for plot #5 (food-chain proof: BIOME_GLACIER /
   BIOME_SWAMP_TEMPERATE_SALTWATER).
3. Execute the planner's own animal decisions through
   actions.act in emitted order (pasture zone, assign,
   workshop builds, mark, milk/slaughter queues), re-deciding
   between rounds, unpausing for construction/jobs.
Results JSON to scratch results.json; teardown by hand after.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees/animal-planner")
SCRATCH = Path(
    "/home/hatch/workspace/df-agent-harness/scratch/animal-planner")
PORT, DF_PORT = 8803, 5018
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import actions, animals, observe, placement  # noqa: E402
from dfagent_harness.planner import decide, state_summary  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

RESULTS: dict = {}


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def http_get(path, timeout=240):
    token = (SCRATCH / "state" / "token").read_text().strip()
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{path}",
        headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def probe_herd(c):
    out = actions._run_helper(c, "probe_animals.lua", {},
                              timeout=60.0)
    return animals.normalize_probe(out)


def main():
    c = DFHackClient("127.0.0.1", DF_PORT, timeout=180)
    actions.set_paused(c, True)

    try:
        status, data = http_get("/v1/animals", timeout=60)
    except Exception as exc:
        status, data = None, {"error": str(exc)}
    log(f"GET /v1/animals -> {status}")
    if status == 200:
        RESULTS["route_summary"] = data["summary"]
        herd = {"animals": data["animals"],
                "pastures": data["pastures"]}
    else:
        herd = probe_herd(c)
        RESULTS["route_summary"] = animals.summarize(herd)
    log(f"summary {json.dumps(RESULTS['route_summary'])}")
    for a in herd["animals"]:
        log(f"  {a['race']} unit_{a['id']} sex={a['sex']} "
            f"age={a['age']} grazer={a['grazer']} "
            f"milk_ready={a['milk_ready']} owner={a['owner']} "
            f"pasture={a['pasture']} pregnant={a['pregnant']}")

    # Sequential single-section collects: parallel section
    # RPCs starve each other under 4-DF CPU contention
    # (units/stocks timed out in a full collect; each alone
    # answers). These are the sections decide() reads here.
    state = {"errors": []}
    for sec in ("status", "units", "stocks", "buildings",
                "jobs", "kitchen"):
        part = observe.collect(c, sections=(sec,),
                               timeout=150.0, lite_units=True)
        state[sec] = part.get(sec)
        state["errors"] += part.get("errors") or []
        log(f"collect {sec}: "
            f"{'ok' if part.get(sec) else part.get('errors')}")
    s0 = state_summary(state)
    log(f"collect merged: citizens={s0['citizens']} "
        f"eat_now={s0['eat_now']} drink={s0['drink']} "
        f"seeds={s0['seeds']}")
    summary = state_summary(state)
    RESULTS["state"] = {
        "tick": summary["tick"], "citizens": summary["citizens"],
        "drink": summary["drink"], "eat_now": summary["eat_now"],
        "seeds": summary["seeds"],
        "buildings": [
            {"id": b.get("id"), "type": b.get("type"),
             "subtype": b.get("subtype"), "z": b.get("z")}
            for b in summary["buildings"]
            if isinstance(b, dict)]}
    log(f"state {json.dumps(RESULTS['state'])}")

    # Sites the way daemon._derive_sites derives them.
    areas = None
    centre, surface_z, from_pos = placement.placement_anchor(
        state, areas)
    log(f"anchor centre={centre} surface_z={surface_z} "
        f"from={from_pos}")
    ws = placement.find_sites(c, "workshop", 3, 3, centre,
                              surface_z, from_pos, limit=8)
    workshop_sites = [tuple(s["pos"])
                      for s in ws.get("sites") or []]
    pasture_site = None
    for size, radius in ((8, 25), (6, 35), (5, 45),
                         (4, 45), (3, 45)):
        grass = actions._run_helper(c, "probe_grass_site.lua", {
            "cx": centre[0], "cy": centre[1], "cz": surface_z,
            "radius": radius, "width": size, "height": size,
            "from_x": from_pos[0] if from_pos else None,
            "from_y": from_pos[1] if from_pos else None,
            "from_z": from_pos[2] if from_pos else None},
            timeout=90.0)
        log(f"grass probe {size}x{size} r{radius}: {grass}")
        if grass.get("ok") and grass.get("sites"):
            pasture_site = {
                "pos": list(grass["sites"][0]["pos"]),
                "width": size, "height": size}
            break
    plots = summary["buildings"]
    dug = sorted({b["z"] for b in plots
                  if isinstance(b, dict)
                  and isinstance(b.get("z"), int)
                  and b["z"] < surface_z}, reverse=True)[:4]
    z_levels = tuple(dict.fromkeys(dug + [surface_z - 1]))
    under = placement.find_sites(
        c, "farm_plot", 3, 3, centre, surface_z, from_pos,
        limit=8, search_radius=20, z_levels=z_levels,
        subtype="subterranean")
    log(f"underground z_levels={z_levels} sites="
        f"{[(s['pos'], s.get('farm')) for s in under.get('sites') or []]}")
    underground_site = None
    found = under.get("sites") or []
    if found:
        def soil_rank(f):
            farm = f.get("farm") or {}
            soil, total = farm.get("soil_tiles"), \
                farm.get("total_tiles")
            if isinstance(soil, int) and isinstance(total, int) \
                    and total > 0 and soil == total:
                return 0
            return 1 if isinstance(soil, int) and soil > 0 else 2
        found = sorted(found, key=soil_rank)
        underground_site = tuple(found[0]["pos"])
    sites = {"workshop_sites": workshop_sites,
             "bed_sites": [], "farm_site": None,
             "surface_z": surface_z,
             "pasture_site": pasture_site,
             "underground_farm_site": underground_site,
             "food_stockpile_box": None}
    RESULTS["sites"] = {
        "workshop_sites": [list(s) for s in workshop_sites],
        "pasture_site": pasture_site,
        "underground_farm_site": (
            list(underground_site) if underground_site else None),
        "surface_z": surface_z, "centre": list(centre)}
    log(f"sites {json.dumps(RESULTS['sites'])}")

    farm_plan = {5: {"plant": None, "why": "biome-dead",
                     "biome_biomes": (
                         "BIOME_GLACIER",
                         "BIOME_SWAMP_TEMPERATE_SALTWATER")}}
    decisions = decide(state, sites=sites, animals=herd,
                       farm_plan=farm_plan)
    RESULTS["decisions_round1"] = [d.to_dict()
                                   for d in decisions]
    for d in decisions:
        log(f"  P{d.priority} {d.goal_key} {d.action} "
            f"{d.kwargs} — {d.decision}")
    animal_keys = [d.goal_key for d in decisions
                   if d.goal_key.startswith("food:")
                   or "farm-underground" in d.goal_key]
    RESULTS["animal_goal_keys"] = animal_keys
    assert animal_keys, "no animal/underground decisions"

    # Execute the planner's animal decisions in emitted order.
    executed = []
    for d in decisions:
        if not (d.goal_key.startswith("food:")
                or "farm-underground" in d.goal_key):
            continue
        if d.action == "log":
            executed.append({"goal_key": d.goal_key,
                             "action": "log",
                             "reason": d.reason})
            log(f"LOG {d.goal_key}: {d.reason}")
            continue
        log(f"EXEC {d.goal_key} {d.action} {d.kwargs}")
        res = actions.act(c, d.action, **d.kwargs)
        executed.append({"goal_key": d.goal_key,
                         "action": d.action, "ok": res.ok,
                         "reason": res.reason})
        log(f"  ok={res.ok} {res.reason}")
        if d.action == "queue_job" and res.ok:
            # Let the queued job run (milk/slaughter need a
            # worker + bucket/animal hauling).
            actions.set_paused(c, False)
            time.sleep(90)
        actions.set_paused(c, True)
    RESULTS["executed_round1"] = executed

    herd2 = probe_herd(c)
    RESULTS["herd_after"] = animals.summarize(herd2)
    log(f"herd after {json.dumps(RESULTS['herd_after'])}")
    from dfagent_harness.assembler import assemble
    snap = assemble(state, animals=herd2)
    animals_text = snap["sections"].get("animals", "")
    RESULTS["snapshot_animals_section"] = animals_text
    log(f"snapshot animals section:\n{animals_text}")
    (SCRATCH / "results.json").write_text(
        json.dumps(RESULTS, indent=1, default=str))
    log("results written")


if __name__ == "__main__":
    main()
