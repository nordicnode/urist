#!/usr/bin/env python3
"""R2-21 remainder live proof (scratch :170/5070, no daemon).

Leg A (copy of Zokunthob 1051-11-22, food 12): sheep 10167
shear-ready, chicken/goose both male, farm plot #5.
  1. probe_animals: shear_ready [10167], egg_layers [],
     nest_boxes [].
  2. build farmer's workshop, queue shear_creature via the
     planner decision shape, unpause: wool thread appears /
     shear_ready flips off.
  3. make_nest_box at craftsdwarf's #7, build_furniture
     NestBox; stage a hen (modtools/create-unit BIRD_CHICKEN
     FEMALE -domesticate — disclosed staging, no female
     poultry exists on any save; claim/lay/collect are real
     game mechanics), unpause: eggs in box > 0, then a food
     hauler collects (eggs leave the box / EGG in stock).
  4. mark_gelding refusals (female cat, citizen) + mark
     surplus yak 10235, queue geld_animal, unpause: gelded.
Leg B (zok3 copy again; clean-base citizens scatter and
the dig never landed): fertilizer chain — dig stone,
wood furnace + ashery (wood blocks at carpenter), make_ash,
make_potash_from_ash (potash_units read-back), farm plot +
crop + set_fertilize, unpause: FertilizeField haul raises
current_fertilization, potash stock falls.

Usage: probe.py legA|legB  (stack already up + recorded)
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees/r2-21-remainder")
SCRATCH = Path("/home/hatch/workspace/df-agent-harness/scratch"
               "/r2-21-remainder")
DF_PORT = 5070
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import actions, animals  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

RESULTS: dict = {}


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def probe(c):
    return animals.normalize_probe(
        actions._run_helper(c, "probe_animals.lua", {}))


def stocks(c):
    return actions._read_section(c, "stocks", timeout=120)


def buildings(c):
    return actions._read_section(c, "buildings", timeout=120)


def citizens(c):
    u = actions._read_section(c, "units", timeout=120)
    return [x["id"] for x in u.get("citizens") or []]


def enable_labors(c, labors):
    ids = citizens(c)
    for labor in labors:
        # Up to 3 holders: one dwarf holding every labor
        # serialises the whole chain (second MakeAsh sat
        # unworked 20 min live 2026-12-13).
        done = 0
        for uid in ids[:6]:
            res = actions.act(c, "labor_toggle", unit=uid,
                              labor=labor, on=True)
            if res.ok:
                done += 1
                if done >= 3:
                    break
        log(f"labor {labor}: {res.ok} {res.reason[:80]}")


def free_site(c, w, h, center=(97, 97, 55), radius=18):
    cx, cy, cz = center
    for r in range(0, radius):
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


def wait_for(c, label, pred, timeout_s=1200):
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = pred()
        if last:
            log(f"{label}: {last}")
            return last
        time.sleep(10)
    raise SystemExit(f"timeout {label}; last={last}")


def leg_a(c):
    actions.set_paused(c, True)
    herd = probe(c)
    summary = animals.summarize(herd)
    RESULTS["summary_before"] = summary
    log(f"summary {summary}")
    # Resumable: a first run already shorn + built the box
    # (stage-1 furniture read fixed mid-proof); legs below
    # skip work already done and say so in the log.
    log(f"shear_ready={summary['shear_ready']} "
        f"egg_layers={summary['egg_layers']} "
        f"boxes={summary['nest_box_count']}")

    if summary["shear_ready"]:
        enable_labors(c, ["SHEARER", "GELD", "WOOD_CRAFT",
                          "CARPENTER", "MASON", "HAUL_FOOD",
                          "HAUL_ANIMALS", "PLANT"])

    # Farmer's workshop + shear.
    existing = next(
        (b for b in buildings(c).get("list") or []
         if b.get("subtype") == "Farmers"
         and b.get("construction_stage") == 3), None)
    if existing:
        farmers_id = existing["id"]
        log(f"farmers already built #{farmers_id}")
    else:
        site = free_site(c, 3, 3)
        res = actions.act(c, "build_workshop", kind="farmers",
                          pos=list(site))
        log(f"build farmers {site}: {res.ok} {res.reason}")
        assert res.ok, res.reason
        farmers_id = res.detail["building_id"]
    RESULTS["farmers_id"] = farmers_id
    actions.set_paused(c, False)
    wait_for(c, "farmers built", lambda: next(
        (b for b in buildings(c).get("list") or []
         if b["id"] == farmers_id
         and b.get("construction_stage") == 3), None))
    actions.set_paused(c, True)
    thread_before = stocks(c).get("thread_units")
    if 10167 not in summary["shear_ready"]:
        log("sheep already shorn in first run; thread "
            "3474 -> 3479 recorded there")
        RESULTS["shear"] = {"already_done_first_run": True}
        RESULTS["thread_before"] = 3474
        RESULTS["thread_after"] = 3479
    else:
        res = actions.act(c, "queue_job",
                          building_id=farmers_id,
                          job="shear_creature", count=1)
        log(f"queue shear: {res.ok} {res.reason}")
        assert res.ok, res.reason
        actions.set_paused(c, False)

        def sheared():
            h = probe(c)
            sheep = next(a for a in h["animals"]
                         if a["id"] == 10167)
            return ({"shear_ready": False}
                    if not sheep["shear_ready"] else None)
        RESULTS["shear"] = wait_for(c, "sheep shorn", sheared)
        actions.set_paused(c, True)
        RESULTS["thread_before"] = thread_before
        RESULTS["thread_after"] = stocks(c).get("thread_units")
        log(f"thread {thread_before} -> "
            f"{RESULTS['thread_after']}")

    # Nest box: make at craftsdwarf's #7, place it.
    built_box = next(
        (b for b in probe(c)["nest_boxes"]
         if (b.get("stage") or 0) >= 1), None)
    if built_box:
        box_id = built_box["id"]
        site = tuple(built_box["pos"])
        RESULTS["nest_box_id"] = box_id
        RESULTS["nest_box_pos"] = list(site)
        log(f"nest box already built #{box_id} at {site}")
    else:
        box_id = site = None
    wood_before = stocks(c).get("wood_units")
    if box_id is None:
        res = actions.act(c, "queue_job", building_id=7,
                          job="make_nest_box", count=1)
        log(f"queue make_nest_box: {res.ok} {res.reason}")
        assert res.ok, res.reason
        actions.set_paused(c, False)
        wait_for(c, "nest box item", lambda: (
            stocks(c).get("nest_box_units") or 0) >= 1
            and {"nest_box_units":
                 stocks(c).get("nest_box_units")})
        actions.set_paused(c, True)
        RESULTS["wood_before_nest"] = wood_before
        RESULTS["nest_box_units"] = stocks(c).get(
            "nest_box_units")
        site = free_site(c, 1, 1)
        res = actions.act(c, "build_furniture",
                          kind="NestBox", pos=list(site))
        log(f"build NestBox {site}: {res.ok} {res.reason}")
        assert res.ok, res.reason
        box_id = res.detail["building_id"]
        RESULTS["nest_box_id"] = box_id
        RESULTS["nest_box_pos"] = list(site)
        actions.set_paused(c, False)
        wait_for(c, "nest box built", lambda: next(
            (b for b in probe(c)["nest_boxes"]
             if b["id"] == box_id
             and (b.get("stage") or 0) >= 1), None))
        actions.set_paused(c, True)

    # Stage a hen beside the box (disclosed; see docstring).
    import subprocess
    out = subprocess.run(
        ["./dfhack-run", "modtools/create-unit",
         "-race", "BIRD_CHICKEN", "-caste", "FEMALE",
         "-domesticate", "-civId", "\\LOCAL",
         "-groupId", "\\LOCAL", "-setUnitToFort",
         "-age", "2",
         "-location", "[", str(site[0]), str(site[1]),
         str(site[2]), "]"],
        cwd=SCRATCH / "df", capture_output=True, text=True,
        timeout=120)
    log(f"create-unit hen: {out.stdout.strip()[-200:]} "
        f"{out.stderr.strip()[-200:]}")
    herd = probe(c)
    hens = [a for a in herd["animals"] if a["egg_layer"]]
    RESULTS["hens"] = hens
    log(f"egg layers now: {hens}")
    assert hens, "staged hen not an egg layer in probe"
    summary = animals.summarize(herd)
    RESULTS["summary_with_hen"] = summary
    actions.set_paused(c, False)

    def eggs():
        h = probe(c)
        box = next((b for b in h["nest_boxes"]
                    if b["id"] == box_id), None)
        return box if box and box["eggs"] > 0 else None
    RESULTS["clutch"] = wait_for(c, "eggs in box", eggs,
                                 timeout_s=1800)
    # Collection: eggs leave the box into food stock.
    def collected():
        h = probe(c)
        box = next((b for b in h["nest_boxes"]
                    if b["id"] == box_id), None)
        return ({"box_eggs": 0}
                if box and box["eggs"] == 0 else None)
    try:
        RESULTS["collected"] = wait_for(
            c, "eggs collected", collected, timeout_s=900)
    except SystemExit:
        RESULTS["collected"] = None
        log("eggs not collected within window (hen sitting?)")
    actions.set_paused(c, True)
    RESULTS["stocks_after_eggs"] = {
        k: stocks(c).get(k) for k in
        ("food_units", "edible_raw_units", "nest_box_units")}

    # Gelding: refusals then the real mark + job.
    refusals = {}
    for label, uid in (("female_cat", 10131),
                       ("citizen", citizens(c)[0])):
        res = actions.act(c, "mark_gelding", unit_id=uid)
        refusals[label] = {"ok": res.ok, "reason": res.reason}
        log(f"geld refusal {label}: {res.ok} {res.reason}")
        assert not res.ok
    RESULTS["geld_refusals"] = refusals
    res = actions.act(c, "mark_gelding", unit_id=10235)
    log(f"mark geld yak 10235: {res.ok} {res.reason}")
    assert res.ok, res.reason
    res = actions.act(c, "queue_job", building_id=farmers_id,
                      job="geld_animal", count=1)
    log(f"queue geld: {res.ok} {res.reason}")
    assert res.ok, res.reason
    actions.set_paused(c, False)

    def gelded():
        h = probe(c)
        yak = next((a for a in h["animals"]
                    if a["id"] == 10235), None)
        return yak if yak and yak["gelded"] else None
    RESULTS["gelded"] = wait_for(c, "yak gelded", gelded)
    actions.set_paused(c, True)
    RESULTS["summary_after"] = animals.summarize(probe(c))


def leg_b(c):
    actions.set_paused(c, True)
    st = stocks(c)
    RESULTS["stocks_before"] = {
        k: st.get(k) for k in
        ("wood_units", "stone_units", "ash_units",
         "potash_units", "blocks_units")}
    log(f"stocks {RESULTS['stocks_before']}")
    bld = buildings(c).get("list") or []
    RESULTS["buildings_before"] = [
        (b["id"], b["type"], b.get("subtype")) for b in bld]
    # NestBox placement with no nest box item: subtype-aware
    # precondition refuses naming make_nest_box (final code).
    res = None
    for site in ((98, 99, 55), (95, 99, 55), (101, 99, 55),
                 (98, 96, 55), (98, 102, 55)):
        res = actions.act(c, "build_furniture", kind="NestBox",
                          pos=list(site))
        if "make_nest_box" in res.reason:
            break
    RESULTS["nest_box_no_item_refusal"] = {
        "ok": res.ok, "reason": res.reason}
    log(f"nest box no-item refusal: {res.ok} {res.reason}")
    assert not res.ok and "make_nest_box" in res.reason
    enable_labors(c, ["CARPENTER", "MASON", "BURN_WOOD",
                      "POTASH_MAKING", "PLANT", "HAUL_FOOD"])
    # Centre on a citizen.
    # Carpenter anchor: citizens scatter on clean base,
    # builds must sit near stock/stone.
    center = (106, 101, 55)  # zok3 carpenter anchor
    RESULTS["center"] = list(center)
    log(f"center {center}")

    def build(kind, site):
        # sites live-scanned free 3x3 (floor, no building);
        # a unit standing on the site is transient — unpause
        # briefly and retry, then walk nearby offsets.
        res = None
        for dx, dy in ((0, 0), (0, 4), (4, 0), (-4, 0),
                       (0, -4), (4, 4), (-4, 4)):
            for _try in range(3):
                res = actions.act(
                    c, "build_workshop", kind=kind,
                    pos=[site[0] + dx, site[1] + dy, site[2]])
                log(f"build {kind} {(site[0]+dx, site[1]+dy, site[2])}: "
                    f"{res.ok} {res.reason[:100]}")
                if res.ok or "unit at" not in res.reason:
                    break
                actions.set_paused(c, False)
                time.sleep(20)
                actions.set_paused(c, True)
            if res.ok:
                break
        assert res.ok, res.reason
        bid = res.detail["building_id"]
        actions.set_paused(c, False)
        wait_for(c, f"{kind} built", lambda: next(
            (b for b in buildings(c).get("list") or []
             if b["id"] == bid
             and b.get("construction_stage") == 3), None))
        actions.set_paused(c, True)
        return bid

    carpenter = next(
        (b for b in buildings(c).get("list") or []
         if b.get("subtype") == "Carpenters"), None)
    assert carpenter, "clean base carpenter missing"
    mason_id = carpenter["id"]
    ashery_built = any(
        b.get("subtype") == "Ashery"
        for b in buildings(c).get("list") or [])
    if not ashery_built and (
            stocks(c).get("blocks_units") or 0) < 1:
        res = actions.act(c, "queue_job",
                          building_id=mason_id,
                          job="construct_blocks_wood", count=1)
        log(f"queue blocks: {res.ok} {res.reason}")
        assert res.ok, res.reason
    if not ashery_built:
        actions.set_paused(c, False)
        wait_for(c, "blocks", lambda: (
            stocks(c).get("blocks_units") or 0) >= 1
            and {"blocks": stocks(c).get("blocks_units")})
        actions.set_paused(c, True)

    # Stone for the fire-safe wood furnace: real dig —
    # down-stair from surface, up-down through soil, dig
    # the stone layer (z53 stone, live tile read; first site
    # (106,101) was the carpenter footprint — "Inappropriate
    # dig square" cancels, live announcement read).
    def boulders():
        st = stocks(c)
        return ((st.get("stone_units") or 0)
                - (st.get("blocks_units") or 0))
    furnace_built = any(
        b.get("subtype") == "WoodFurnace"
        for b in buildings(c).get("list") or [])
    if not furnace_built and boulders() < 2:
        enable_labors(c, ["MINE"])
        for box, mode in (
                ((99, 94, 55, 99, 94, 55), "down-stair"),
                ((99, 94, 54, 99, 94, 54),
                 "up-down-stair"),
                ((99, 94, 53, 99, 94, 53),
                 "up-down-stair"),
                # Strips around the centre 3x3: designate_dig
                # is all-or-nothing, so a box covering the
                # already-dug centre refuses whole (live
                # 2026-12-13); strips are valid fresh or
                # resumed, and 40 tiles at ~25% boulder yield
                # clears the 2-boulder bar (3x3 gave 1).
                ((96, 91, 53, 97, 97, 53), "dig"),
                ((101, 91, 53, 102, 97, 53), "dig"),
                ((98, 91, 53, 100, 92, 53), "dig"),
                ((98, 96, 53, 100, 97, 53), "dig"),
                # 7x7: boulder yield ~25%/tile, 3x3 gave 1 boulder
                # (2026-12-13 rerun); dig box overwrites centre;
                # re-carve the stair last (live-found)
                ((99, 94, 53, 99, 94, 53),
                 "up-down-stair")):
            res = actions.act(c, "designate_dig", box=box,
                              mode=mode)
            log(f"dig {mode} {box}: {res.ok} {res.reason}")
            # Resumable: already-dug stairs refuse re-designation.
            assert res.ok or "STAIR" in res.reason, res.reason
        actions.set_paused(c, False)
        wait_for(c, "stone dug", lambda: boulders() >= 2
                 and {"boulders": boulders()},
                 timeout_s=1800)
        actions.set_paused(c, True)
    RESULTS["stone_units"] = stocks(c).get("stone_units")
    def reuse(subtype, kind, site):
        b = next((x for x in buildings(c).get("list") or []
                  if x.get("subtype") == subtype), None)
        if b:
            log(f"reuse {kind} #{b['id']}")
            return b["id"]
        return build(kind, site)
    furnace_id = reuse("WoodFurnace", "woodfurnace",
                       (101, 94, 55))
    ashery_id = reuse("Ashery", "ashery", (114, 94, 55))
    RESULTS["shops"] = {"mason": mason_id,
                        "woodfurnace": furnace_id,
                        "ashery": ashery_id}
    # Ash: queue only the shortfall; a resumed run may
    # already carry queued MakeAsh jobs, and the material
    # check counts them (live 2026-12-13: queue x2 refused
    # "need 3 in total, have 1" with 1 ash + 1 queued).
    for _round in range(4):
        st = stocks(c)
        have = (st.get("ash_units") or 0) + \
            (st.get("potash_units") or 0)
        if have >= 2:
            break
        jobs = actions._read_section(c, "jobs", timeout=120)
        queued = sum(r.get("count") or 0 for r in
                     jobs.get("counts_by_type") or []
                     if r.get("type") == "MakeAsh")
        if have + queued < 2:
            res = actions.act(
                c, "queue_job", building_id=furnace_id,
                job="make_ash", count=2 - have - queued)
            log(f"queue make_ash: {res.ok} {res.reason}")
            assert res.ok, res.reason
        actions.set_paused(c, False)
        wait_for(c, "ash", lambda: (
            stocks(c).get("ash_units") or 0) >= 2
            and {"ash": stocks(c).get("ash_units")},
            timeout_s=1800)
        actions.set_paused(c, True)
    # Refusal: potash beyond ash stock fails fast.
    res = actions.act(c, "queue_job", building_id=ashery_id,
                      job="make_potash_from_ash", count=99)
    RESULTS["potash_overqueue_refusal"] = {
        "ok": res.ok, "reason": res.reason}
    log(f"potash x99 refusal: {res.ok} {res.reason}")
    assert not res.ok
    if (stocks(c).get("potash_units") or 0) < 2:
        res = actions.act(c, "queue_job",
                          building_id=ashery_id,
                          job="make_potash_from_ash", count=2)
        log(f"queue potash x2: {res.ok} {res.reason}")
        assert res.ok, res.reason
        actions.set_paused(c, False)
        wait_for(c, "potash", lambda: (
            stocks(c).get("potash_units") or 0) >= 2
            and {"potash": stocks(c).get("potash_units"),
                 "ash": stocks(c).get("ash_units")})
        actions.set_paused(c, True)
    RESULTS["potash_made"] = {
        k: stocks(c).get(k) for k in
        ("ash_units", "potash_units")}

    # Farm plot: reuse zok3 plot #5 if present.
    existing = next(
        (b for b in buildings(c).get("list") or []
         if b.get("type") == "FarmPlot"), None)
    if existing:
        plot_id = existing["id"]
        RESULTS["plot_id"] = plot_id
        RESULTS["plot_reused"] = True
        log(f"reuse farm plot #{plot_id}")
    res = None
    for r in range(0, 25) if not existing else []:
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                if max(abs(dx), abs(dy)) != r:
                    continue
                x, y = center[0] + dx, center[1] + dy
                res = actions.act(
                    c, "build_farm_plot", x=x, y=y,
                    z=center[2], width=3, height=3)
                if res.ok:
                    break
            if res and res.ok:
                break
        if res and res.ok:
            break
    if not existing:
        log(f"build farm plot: {res.ok} {res.reason}")
        assert res.ok, res.reason
        plot_id = res.detail["building_id"]
        RESULTS["plot_id"] = plot_id
        actions.set_paused(c, False)
        wait_for(c, "plot built", lambda: next(
            (b for b in buildings(c).get("list") or []
             if b["id"] == plot_id
             and b.get("construction_stage") == 3), None))
        actions.set_paused(c, True)
    # Crop: try the seeded underground/surface staples.
    crop_res = None
    for plant in ("RYE", "CABBAGE", "QUINOA",
                  "WHITE_MILLET", "LEEK",
                  "MUSHROOM_HELMET_PLUMP", "GRASS_WHEAT_CAVE",
                  "BUSH_QUARRY", "GRASS_TAIL_PIG",
                  "BERRY_SUN", "GRASS_LONGLAND"):
        # Current season first, then spring: late winter
        # refuses every 25-day crop (20 days left, live
        # 2026-12-14) but a spring crop can be set ahead.
        for season in (None, 0, 1, 2, 3):
            kw = {} if season is None else {"season": season}
            crop_res = actions.act(c, "set_farm_crop",
                                   building_id=plot_id,
                                   plant=plant, **kw)
            log(f"set crop {plant} season={season}: "
                f"{crop_res.ok} {crop_res.reason[:100]}")
            if crop_res.ok:
                break
        if crop_res.ok:
            RESULTS["crop"] = plant
            break
    assert crop_res and crop_res.ok, crop_res.reason
    # Refusal: fertilize a workshop.
    res = actions.act(c, "set_fertilize",
                      building_id=ashery_id, enable=True)
    RESULTS["fertilize_workshop_refusal"] = {
        "ok": res.ok, "reason": res.reason}
    log(f"fertilize workshop refusal: {res.ok} {res.reason}")
    assert not res.ok
    res = actions.act(c, "set_fertilize", building_id=plot_id,
                      enable=True)
    log(f"set_fertilize: {res.ok} {res.reason}")
    assert res.ok, res.reason
    RESULTS["fertilize_set"] = res.detail
    potash_before = stocks(c).get("potash_units")
    actions.set_paused(c, False)

    def fertilized():
        b = next((x for x in buildings(c).get("list") or []
                  if x["id"] == plot_id), None)
        if b and (b.get("current_fertilization") or 0) > 0:
            return b
        return None
    # FertilizeField spawns seasonally, not on flag set:
    # 30 min unpaused in late winter produced planting but
    # no haul (live 2026-12-14); allow a season boundary.
    plot_after = wait_for(c, "plot fertilized", fertilized,
                          timeout_s=5400)
    actions.set_paused(c, True)
    RESULTS["plot_after"] = plot_after
    RESULTS["potash_before_haul"] = potash_before
    RESULTS["potash_after_haul"] = stocks(c).get("potash_units")
    log(f"plot {plot_after} potash {potash_before} -> "
        f"{RESULTS['potash_after_haul']}")


def main():
    leg = sys.argv[1]
    c = DFHackClient("127.0.0.1", DF_PORT, timeout=180)
    try:
        if leg == "legA":
            leg_a(c)
        else:
            leg_b(c)
    finally:
        try:
            actions.set_paused(c, True)
        except Exception:
            pass
        out = SCRATCH / f"results-{leg}.json"
        out.write_text(json.dumps(RESULTS, indent=1,
                                  default=str))
        log(f"results -> {out}")


if __name__ == "__main__":
    main()
