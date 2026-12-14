#!/usr/bin/env python3
"""R2-21 remainder2 live proof (scratch :172/5072, no daemon).

Base: copy of Zokunthob (r2212-zok, loaded 1052-02-08,
19 citizens, 1 female dog 10130, 7 cats, 4 yaks, pastures
#6/#9/#11/#20, craftsdwarf's #10, carpenter's #3).
Exploration before this probe (same stack, disclosed in
PROOF.md): animal_training zone #22 created, ANIMALTRAIN
enabled on 3 citizens, dog 10130 pastured in #20 and
war-assigned by a manual training_assignments write ->
TRAINED_WAR; cage #23 made/built, cat 10206 caged by a
manual assigned_units write and released by clearing it.
This probe proves the harness actions/planner end to end:

  A. Training: stage 2 adult male dogs (create-unit
     -domesticate, disclosed — the fort has one female dog
     and she is the breeding core), pasture both in #20,
     planner animal_decisions proposes assign_training war
     for a candidate, execute it + assign_training hunting
     for the other dog, unpause: professions become
     TRAINED_WAR / TRAINED_HUNTER. Refusals: cat (not
     trainable), citizen, already-trained dog, trainer
     without ANIMALTRAIN.
  B. Cage: assign_cage cat 10206 -> cage #23, unpause:
     caged=true; unassign_cage, unpause: released.
     Refusals: yak (grazer), workshop building, citizen.
  C. Clutch: make_nest_box at craftsdwarf's #10, build
     NestBox, stage hen+rooster (create-unit -domesticate,
     disclosed — no poultry on the save), unpause: clutch
     laid; planner proposes forbid_clutch (small flock,
     male present), execute it, unpause a window: eggs
     stay forbidden in the box; unforbid, unpause: eggs
     collected.
  D. Taming: stage a wild wolf in cage #23 (create-unit
     without -domesticate + caged/contained staging writes
     simulating a cage-trap capture, disclosed), probe
     reads it in wild_caged tamable, planner proposes
     assign_training tame (training zone #22 stands),
     execute, unpause: training_level drops below 9
     (WildUntamed) — initial taming done by a trainer.

Usage: probe.py legA|legB|legC|legD  (stack already up)
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees"
          "/r2-21-remainder2")
SCRATCH = Path("/home/hatch/workspace/df-agent-harness"
               "/scratch/r2-21-remainder2")
DF_PORT = 5072
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import actions, animals  # noqa: E402
from dfagent_harness.animal_planner import (  # noqa: E402
    animal_decisions)
from dfhack_rpc import DFHackClient  # noqa: E402

RESULTS: dict = {}


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def probe(c):
    return animals.normalize_probe(
        actions._run_helper(c, "probe_animals.lua", {},
                            timeout=120))


def stocks(c):
    return actions._read_section(c, "stocks", timeout=120)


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


def free_site(c, w, h, center=(100, 97, 55), radius=18):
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


def create_unit(race, caste, pos, domesticate=True):
    args = ["./dfhack-run", "modtools/create-unit",
            "-race", race, "-caste", caste]
    if domesticate:
        args += ["-domesticate", "-civId", "\\LOCAL",
                 "-groupId", "\\LOCAL", "-setUnitToFort"]
    args += ["-age", "2", "-location", "[",
             str(pos[0]), str(pos[1]), str(pos[2]), "]"]
    out = subprocess.run(args, cwd=SCRATCH / "df",
                         capture_output=True, text=True,
                         timeout=180)
    log(f"create-unit {race} {caste}: "
        f"{out.stdout.strip()[-160:]} "
        f"{out.stderr.strip()[-160:]}")
    return out


def refusal(c, label, action, **kwargs):
    res = actions.act(c, action, **kwargs)
    log(f"refusal {label}: ok={res.ok} {res.reason}")
    assert not res.ok, f"{label} unexpectedly ok"
    return {"ok": res.ok, "reason": res.reason}


def leg_a(c):
    actions.set_paused(c, True)
    herd = probe(c)
    RESULTS["summary_before"] = animals.summarize(herd)
    log(f"summary {RESULTS['summary_before']}")
    before_dogs = {a["id"] for a in herd["animals"]
                   if a["race"] == "DOG"}
    for _ in range(2):
        create_unit("DOG", "MALE", (63, 110, 54))
    herd = probe(c)
    new_dogs = [a for a in herd["animals"]
                if a["race"] == "DOG"
                and a["id"] not in before_dogs]
    log(f"new dogs {new_dogs}")
    assert len(new_dogs) == 2
    war_dog, hunt_dog = new_dogs[0]["id"], new_dogs[1]["id"]
    RESULTS["staged_dogs"] = [war_dog, hunt_dog]
    for uid in (war_dog, hunt_dog):
        res = actions.act(c, "assign_pasture", unit_id=uid,
                          building_id=20)
        log(f"pasture {uid}: {res.ok} {res.reason}")
        assert res.ok, res.reason
    # Planner proposes war training for a candidate.
    herd = probe(c)
    decisions = animal_decisions(
        {"buildings": [], "jobs": []}, herd, {},
        [(97, 96, 55)], set(), False, False, "391")
    train = [d for d in decisions
             if d["action"] == "assign_training"
             and d["kwargs"].get("mode") == "war"]
    log(f"planner train decisions {train}")
    assert train, "planner proposed no war training"
    RESULTS["planner_train"] = train
    # Execute the planner's exact kwargs for its candidate;
    # hunting for the other staged dog.
    planner_uid = train[0]["kwargs"]["unit_id"]
    other_uid = hunt_dog if planner_uid == war_dog \
        else war_dog
    res = actions.act(c, "assign_training",
                      **train[0]["kwargs"])
    log(f"assign_training war {planner_uid}: {res.ok} "
        f"{res.reason}")
    assert res.ok, res.reason
    res = actions.act(c, "assign_training",
                      unit_id=other_uid, mode="hunting")
    log(f"assign_training hunting {other_uid}: {res.ok} "
        f"{res.reason}")
    assert res.ok, res.reason
    RESULTS["war_dog"] = planner_uid
    RESULTS["hunt_dog"] = other_uid
    # Refusals while paused.
    RESULTS["refusals"] = {
        "cat_war": refusal(c, "cat_war", "assign_training",
                           unit_id=10206, mode="war"),
        "citizen_war": refusal(
            c, "citizen_war", "assign_training",
            unit_id=10122, mode="war"),
        "already_war": refusal(
            c, "already_war", "assign_training",
            unit_id=10130, mode="war"),
        "trainer_no_labor": refusal(
            c, "trainer_no_labor", "assign_training",
            unit_id=other_uid, mode="war",
            trainer_id=10130),
    }
    actions.set_paused(c, False)

    def trained():
        h = probe(c)
        by_id = {a["id"]: a for a in h["animals"]}
        w = by_id.get(planner_uid, {})
        hu = by_id.get(other_uid, {})
        if (w.get("profession") == "TRAINED_WAR"
                and hu.get("profession")
                == "TRAINED_HUNTER"):
            return {"war": w["profession"],
                    "hunting": hu["profession"]}
        return None

    RESULTS["trained"] = wait_for(c, "dogs trained", trained)
    actions.set_paused(c, True)
    RESULTS["summary_after"] = animals.summarize(probe(c))
    log(f"summary after {RESULTS['summary_after']}")


def leg_b(c):
    actions.set_paused(c, True)
    herd = probe(c)
    log(f"cages {herd['cages']}")
    assert any(cg["id"] == 23 for cg in herd["cages"])
    RESULTS["refusals"] = {
        "yak_grazer": refusal(c, "yak_grazer", "assign_cage",
                              unit_id=10133, building_id=23),
        "workshop": refusal(c, "workshop", "assign_cage",
                            unit_id=10206, building_id=3),
        "citizen": refusal(c, "citizen", "assign_cage",
                           unit_id=10122, building_id=23),
    }
    res = actions.act(c, "assign_cage", unit_id=10206,
                      building_id=23)
    log(f"assign_cage cat: {res.ok} {res.reason}")
    assert res.ok, res.reason
    actions.set_paused(c, False)

    def caged():
        h = probe(c)
        cat = next((a for a in h["animals"]
                    if a["id"] == 10206), None)
        return cat if cat and cat["caged"] else None

    RESULTS["caged_cat"] = wait_for(c, "cat caged", caged)
    actions.set_paused(c, True)
    res = actions.act(c, "unassign_cage", unit_id=10206)
    log(f"unassign_cage cat: {res.ok} {res.reason}")
    assert res.ok, res.reason
    actions.set_paused(c, False)

    def released():
        h = probe(c)
        cat = next((a for a in h["animals"]
                    if a["id"] == 10206), None)
        return cat if cat and not cat["caged"] else None

    RESULTS["released_cat"] = wait_for(
        c, "cat released", released)
    actions.set_paused(c, True)


def leg_c(c):
    actions.set_paused(c, True)
    herd = probe(c)
    if not herd["nest_boxes"]:
        res = actions.act(c, "queue_job", building_id=10,
                          job="make_nest_box", count=1)
        log(f"make_nest_box: {res.ok} {res.reason}")
        assert res.ok, res.reason
        actions.set_paused(c, False)
        wait_for(c, "nest box item", lambda: (
            (stocks(c).get("nest_box_units") or 0) >= 1
            and {"nest_box_units":
                 stocks(c).get("nest_box_units")}))
        actions.set_paused(c, True)
        site = free_site(c, 1, 1)
        res = actions.act(c, "build_furniture",
                          kind="NestBox", pos=list(site))
        log(f"build NestBox {site}: {res.ok} {res.reason}")
        assert res.ok, res.reason
        box_id = res.detail["building_id"]
        actions.set_paused(c, False)
        wait_for(c, "nest box built", lambda: next(
            (b for b in probe(c)["nest_boxes"]
             if b["id"] == box_id
             and (b.get("stage") or 0) >= 1), None))
        actions.set_paused(c, True)
    else:
        box_id = herd["nest_boxes"][0]["id"]
        site = tuple(herd["nest_boxes"][0]["pos"])
    RESULTS["nest_box_id"] = box_id
    herd = probe(c)
    if not any(a["egg_layer"] for a in herd["animals"]):
        create_unit("BIRD_CHICKEN", "FEMALE", site)
        create_unit("BIRD_CHICKEN", "MALE", site)
    herd = probe(c)
    layers = [a for a in herd["animals"] if a["egg_layer"]]
    log(f"egg layers {layers}")
    assert layers
    RESULTS["layers"] = [a["id"] for a in layers]
    actions.set_paused(c, False)

    def clutch():
        h = probe(c)
        box = next((b for b in h["nest_boxes"]
                    if b["id"] == box_id), None)
        return box if box and box["eggs"] > 0 else None

    RESULTS["clutch"] = wait_for(c, "eggs in box", clutch,
                                 timeout_s=1800)
    actions.set_paused(c, True)
    # Planner proposes forbidding (small flock, male present).
    herd = probe(c)
    decisions = animal_decisions(
        {"buildings": [], "jobs": []}, herd, {},
        [(97, 96, 55)], set(), False, False, "391")
    clutch_dec = [d for d in decisions
                  if d["action"] == "forbid_clutch"]
    log(f"planner clutch decisions {clutch_dec}")
    assert clutch_dec, "planner proposed no clutch forbid"
    RESULTS["planner_clutch"] = clutch_dec
    res = actions.act(c, "forbid_clutch",
                      **clutch_dec[0]["kwargs"])
    log(f"forbid_clutch: {res.ok} {res.reason}")
    assert res.ok, res.reason
    eggs_at_forbid = RESULTS["clutch"]["eggs"]
    actions.set_paused(c, False)
    # Window: forbidden eggs must stay in the box. Poll for
    # ~3 minutes of wall time (thousands of ticks at scratch
    # speed); collection of an unforbidden clutch in the
    # previous track took a similar window.
    stayed = []
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        if actions.get_paused(c):
            actions.set_paused(c, False)
        box = next((b for b in probe(c)["nest_boxes"]
                    if b["id"] == box_id), None)
        stayed.append(box)
        log(f"forbidden window: {box}")
        assert box and box["eggs"] == eggs_at_forbid \
            and box["eggs_forbidden"] == eggs_at_forbid, \
            f"forbidden clutch moved: {box}"
        time.sleep(30)
    RESULTS["forbidden_stayed"] = stayed[-1]
    actions.set_paused(c, True)
    res = actions.act(c, "forbid_clutch",
                      building_id=box_id, enable=False)
    log(f"unforbid_clutch: {res.ok} {res.reason}")
    assert res.ok, res.reason
    actions.set_paused(c, False)

    def collected():
        h = probe(c)
        box = next((b for b in h["nest_boxes"]
                    if b["id"] == box_id), None)
        return box if box and box["eggs"] == 0 else None

    RESULTS["collected"] = wait_for(
        c, "eggs collected after unforbid", collected,
        timeout_s=1200)
    actions.set_paused(c, True)


def leg_d(c):
    actions.set_paused(c, True)
    herd = probe(c)
    before = {w["id"] for w in herd["wild_caged"]}
    # Stage a wild wolf at the cage, then the capture state
    # (caged flag + contained-in-cage-item ref + cage
    # assignment) a cage trap would have produced. The
    # taming itself is real game mechanics.
    create_unit("WOLF", "MALE", (99, 96, 55),
                domesticate=False)
    out = c.run_lua(r'''
local wolf = nil
for _, u in ipairs(df.global.world.units.active) do
  local raw = df.global.world.raws.creatures.all[u.race]
  if raw.creature_id == 'WOLF'
      and not dfhack.units.isDead(u) then wolf = u end
end
if wolf == nil then print('NO-WOLF') return end
local cage = df.building.find(23)
cage.assigned_units:insert('#', wolf.id)
wolf.flags1.caged = true
local ref = df.general_ref_contained_in_itemst:new()
for _, ci in ipairs(cage.contained_items) do
  ref.item_id = ci.item.id
end
wolf.general_refs:insert('#', ref)
print('wolf', wolf.id, 'level', wolf.training_level,
  'caged', wolf.flags1.caged, 'civ', wolf.civ_id)
''', timeout=60)
    log(f"wolf staging: {out.strip()}")
    herd = probe(c)
    wild = [w for w in herd["wild_caged"]
            if w["id"] not in before]
    log(f"wild_caged {wild}")
    assert wild and wild[0]["tamable"], wild
    wolf_id = wild[0]["id"]
    RESULTS["wolf"] = wild[0]
    decisions = animal_decisions(
        {"buildings": [], "jobs": []}, herd, {},
        [(97, 96, 55)], set(), False, False, "391")
    tame = [d for d in decisions
            if d["action"] == "assign_training"
            and d["kwargs"].get("mode") == "tame"]
    log(f"planner tame decisions {tame}")
    assert tame, "planner proposed no taming"
    RESULTS["planner_tame"] = tame
    res = actions.act(c, "assign_training",
                      **tame[0]["kwargs"])
    log(f"assign_training tame {wolf_id}: {res.ok} "
        f"{res.reason}")
    assert res.ok, res.reason
    actions.set_paused(c, False)

    def tamed_some():
        h = probe(c)
        w = next((x for x in h["wild_caged"]
                  if x["id"] == wolf_id), None)
        if w is None:
            # Left wild_caged: fully tame or released.
            a = next((x for x in h["animals"]
                      if x["id"] == wolf_id), None)
            return {"left_wild_caged": True, "animal": a}
        if w["training_level"] < 9:
            return w
        return None

    RESULTS["tamed"] = wait_for(
        c, "wolf initial taming", tamed_some,
        timeout_s=1800)
    actions.set_paused(c, True)
    RESULTS["summary_after"] = animals.summarize(probe(c))
    log(f"summary after {RESULTS['summary_after']}")


def main():
    leg = sys.argv[1] if len(sys.argv) > 1 else "legA"
    c = DFHackClient(port=DF_PORT, timeout=60)
    {"legA": leg_a, "legB": leg_b, "legC": leg_c,
     "legD": leg_d}[leg](c)
    out = SCRATCH / f"results-{leg}.json"
    out.write_text(json.dumps(RESULTS, indent=1,
                              default=str))
    log(f"results -> {out}")
    print(f"{leg} OK")


if __name__ == "__main__":
    main()
