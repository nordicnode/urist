#!/usr/bin/env python3
"""R2-21 irrigation live proof (scratch :184/5084/8864).

Stack up + recorded (scratch/r2-21-irrigation/stack.json in the
main checkout), daemon loop paused, game paused on a fresh
reload of gen2-region6-01050-0-01051-02-19 (1051-03-01, tick
67718, 17 citizens, 3 buckets, 20 plump-helmet seeds, surface
plot #5, stone at z53 under soil z54).

Flow, all through harness actions / HTTP: dig stairs + stone
room z53 + soil room z54 -> irrigate refusal (no open space
above) -> channel 3x3 z54 -> irrigate refusal (no water
source) -> create_zone water_source over the west pool +
pond-on-floor refusal -> irrigate 3x3 (per-tile pond zones,
mud read back) -> HTTP POST /v1/actions/irrigate idempotent
+ catalog -> evaporation to <=1/7 -> build_farm_plot on the
mud -> set_farm_crop MUSHROOM_HELMET_PLUMP -> planted seed
items with grow_counter advancing. Results JSON to scratch.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/r2-21-irrigation")
SCRATCH = Path("/home/hatch/workspace/df-agent-harness"
               "/scratch/r2-21-irrigation")
PORT, DF_PORT = 8864, 5084
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import actions  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

RESULTS: dict = {}
c = DFHackClient("127.0.0.1", DF_PORT, timeout=60)


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def record(key, value):
    RESULTS[key] = value
    log(f"{key}: {json.dumps(value, default=str)[:400]}")


def dig(label, box, mode):
    r = actions.dig_to_completion(
        c, box, mode=mode, surface_z=55,
        entrance=(85, 95, 55), allow_new_entrance=True,
        complete_timeout=900, job_timeout=600,
        claim_timeout=600)
    record(label, {"ok": r.ok, "reason": r.reason})
    return r


def expect_refusal(label, fn):
    try:
        r = fn()
        record(label, {"ok": r.ok, "reason": r.reason,
                       "REFUSAL-MISSING": True})
    except actions._Fail as e:
        record(label, {"refused": str(e)})


def http(method, path, body=None):
    token = (SCRATCH / "state" / "token").read_text().strip()
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{path}",
        method=method,
        data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def probe_irrigation():
    return actions._run_helper(
        c, "probe_irrigation.lua",
        {"x": 87, "y": 94, "z": 53, "width": 3, "height": 3})


def main():
    record("start", {"paused": actions.get_paused(c)})
    dig("dig_down55", (85, 95, 55, 85, 95, 55), "down-stair")
    dig("dig_up54", (85, 95, 54, 85, 95, 54), "up-stair")
    dig("dig_down54", (85, 95, 54, 85, 95, 54), "down-stair")
    dig("dig_up53", (85, 95, 53, 85, 95, 53), "up-stair")
    dig("dig_room53", (86, 93, 53, 90, 97, 53), "dig")
    dig("dig_room54", (86, 93, 54, 90, 97, 54), "dig")
    expect_refusal(
        "refusal_no_open_above",
        lambda: actions.irrigate(c, 87, 94, 53))
    dig("channel54", (87, 94, 54, 89, 96, 54), "channel")
    expect_refusal(
        "refusal_no_water_source",
        lambda: actions.irrigate(c, 87, 94, 53))
    expect_refusal(
        "refusal_pond_on_floor",
        lambda: actions.create_zone(
            c, "pit_pond", (87, 94, 53), width=1, height=1,
            is_pond=True))
    r = actions.create_zone(c, "water_source", (66, 86, 53),
                            width=2, height=3)
    record("water_source", {"ok": r.ok, "reason": r.reason,
                            "detail": r.detail})
    before = probe_irrigation()
    record("probe_before", {
        "tick": before["tick"], "buckets": before["buckets"],
        "edge_standable": before["edge_standable"],
        "water_sources": before["water_sources"],
        "mud": [t["mud"] for t in before["tiles"]]})
    r = actions.irrigate(c, 87, 94, 53, wait=1800)
    record("irrigate", {"ok": r.ok, "reason": r.reason,
                        "detail": r.detail,
                        "took_ms": r.took_ms})
    after = probe_irrigation()
    record("probe_after", {
        "tick": after["tick"],
        "mud": [t["mud"] for t in after["tiles"]],
        "flow": [t["flow"] for t in after["tiles"]],
        "ring_max_flow": after["ring_max_flow"],
        "pond_zones_left": after["pond_zones"]})
    status, body = http("POST", "/v1/actions/irrigate",
                        {"x": 87, "y": 94, "z": 53,
                         "width": 3, "height": 3})
    record("http_irrigate_idempotent",
           {"status": status, "body": body})
    status, body = http("GET", "/v1/catalog/irrigate")
    record("http_catalog", {"status": status,
                            "keys": sorted(body)[:8]
                            if isinstance(body, dict) else body})

    def evaporated():
        p = probe_irrigation()
        flows = [t["flow"] for t in p["tiles"]]
        record("evap_poll", {"tick": p["tick"],
                             "flow": flows})
        return p if max(flows) <= 1 else None

    got = actions._wait_for_paused(
        c, evaporated, timeout=600, burst=1.0,
        tick_budget=None)
    record("evaporated", {"ok": got is not None})
    r = actions.build_farm_plot(c, 87, 94, 53, width=3,
                                height=3)
    record("build_plot_on_mud",
           {"ok": r.ok, "reason": r.reason,
            "detail": r.detail})
    plot_id = r.detail["building_id"]
    if not r.ok:
        # Construction wait is tick-budgeted; the PLANT holder
        # may be busy. Wait for stage 3 in bursts, then crop.
        def built():
            sec = actions._read_section(c, "buildings")
            row = next((b for b in sec.get("list") or []
                        if b.get("id") == plot_id), None)
            record("plot_stage_poll", {"row": row})
            return row if row and row.get(
                "construction_stage") == 3 else None
        got = actions._wait_for_paused(
            c, built, timeout=900, burst=1.0,
            tick_budget=None)
        record("plot_built", {"ok": got is not None,
                              "row": got})
    try:
        r = actions.set_farm_crop(c, plot_id,
                                  "MUSHROOM_HELMET_PLUMP")
    except actions._Fail as e:
        # Ripen window: digging+irrigation can eat the season
        # (live: 14 days left, plump needs 25). Set next
        # season and wait for the turn.
        record("set_crop_current_refused", {"refused": str(e)})
        cur = actions._run_helper(
            c, "probe_crop.lua",
            {"crop": "MUSHROOM_HELMET_PLUMP"})["cur_season"]
        r = actions.set_farm_crop(
            c, plot_id, "MUSHROOM_HELMET_PLUMP",
            season=(cur + 1) % 4)
    record("set_crop", {"ok": r.ok, "reason": r.reason,
                        "detail": r.detail})

    def planted():
        p = actions._run_helper(
            c, "probe_farm_plants.lua",
            {"x": 87, "y": 94, "z": 53, "width": 3,
             "height": 3})
        rows = p.get("planted") or []
        record("planted_poll", {"planted": rows})
        if rows and max((row.get("grow_counter") or 0)
                        for row in rows) > 0:
            return rows
        return None

    got = actions._wait_for_paused(
        c, planted, timeout=1800, burst=1.0, tick_budget=None)
    record("crop_growing", {"ok": got is not None,
                            "planted": got})
    record("end", {"paused": actions.get_paused(c)})
    (SCRATCH / "results.json").write_text(
        json.dumps(RESULTS, indent=1, default=str))
    log("DONE")


if __name__ == "__main__":
    main()
