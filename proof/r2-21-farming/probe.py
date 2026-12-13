#!/usr/bin/env python3
"""R2-21 animal handling live proof (scratch :115/5015/8800).

Stack already up + recorded (stack.json in the main checkout
scratch dir); this probe drives the harness API + HTTP route
only. Clean base r221-clean 125-04-01: yak 5418 + water
buffalo 5419 (milkable grazers, no pasture), dogs 5414/5415,
cats 5416/5417, carpenter workshop #7.

Flow: GET /v1/animals -> refusals -> create pen_pasture zone
-> assign yak+buffalo -> build farmer's + butcher's workshops
-> unpause, yak led into pasture -> queue milk_creature,
milk-ready flips off -> mark dog for slaughter, dog
slaughtered (meat in stock / unit gone). Results JSON to
scratch results.json; teardown by hand after.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/urist-worktrees/r2-21-farming")
SCRATCH = REPO / "scratch" / "r2-21-farming"
PORT, DF_PORT = 8800, 5015
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import actions, animals  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

RESULTS: dict = {}


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def http_get(path):
    token = (SCRATCH / "state" / "token").read_text().strip()
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{path}",
        headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def probe(c):
    out = actions._run_helper(c, "probe_animals.lua", {})
    return animals.normalize_probe(out)


def wait_for(c, label, pred, timeout_s=900):
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = pred()
        if last:
            log(f"{label}: {last}")
            return last
        time.sleep(5)
    raise SystemExit(f"timeout waiting for {label}; last={last}")


def main():
    c = DFHackClient("127.0.0.1", DF_PORT, timeout=120)
    actions.set_paused(c, True)

    status, data = http_get("/v1/animals")
    assert status == 200, data
    summary = data["summary"]
    RESULTS["route_before"] = summary
    log(f"route summary {summary}")
    assert summary["grazers_unpastured"] == [5418, 5419]
    assert summary["milk_ready"] == [5418, 5419]
    status, data = http_get("/v1/animals?bogus=1")
    assert status == 400, (status, data)
    RESULTS["route_bad_filter"] = status

    # Refusals (nothing written).
    refusals = {}
    for label, call in (
            ("assign_to_workshop",
             lambda: actions.act(c, "assign_pasture",
                                 unit_id=5418, building_id=7)),
            ("mark_citizen",
             lambda: actions.act(c, "mark_slaughter",
                                 unit_id=5407)),
            ("assign_bogus_unit",
             lambda: actions.act(c, "assign_pasture",
                                 unit_id=999999, building_id=7))):
        res = call()
        refusals[label] = {"ok": res.ok, "reason": res.reason}
        log(f"refusal {label}: ok={res.ok} {res.reason}")
        assert not res.ok
    RESULTS["refusals"] = refusals

    # Pasture zone on grass (verified zone site 92,87,176).
    res = actions.act(c, "create_zone", zone_type="pen_pasture",
                      pos=[92, 87, 176], width=5, height=5)
    log(f"create_zone ok={res.ok} {res.reason}")
    assert res.ok, res.reason
    zone_id = res.detail["building_id"]
    RESULTS["zone_id"] = zone_id

    for uid in (5418, 5419):
        res = actions.act(c, "assign_pasture", unit_id=uid,
                          building_id=zone_id)
        log(f"assign {uid} ok={res.ok} {res.reason}")
        assert res.ok, res.reason
    # Unassign + reassign buffalo (both halves removed/added).
    res = actions.act(c, "unassign_pasture", unit_id=5419)
    assert res.ok, res.reason
    assert probe(c)["animals"][5]["pasture"] is None
    res = actions.act(c, "assign_pasture", unit_id=5419,
                      building_id=zone_id)
    assert res.ok, res.reason

    status, data = http_get("/v1/animals")
    assert status == 200
    RESULTS["route_after_assign"] = data["summary"]
    log(f"after assign {data['summary']}")
    assert data["summary"]["grazers_unpastured"] == []
    assert data["summary"]["pastures_over_capacity"] == [zone_id]

    # Workshops at verified sites (non-overlapping picks).
    status, sites = http_get("/v1/sites?kind=workshop&w=3&h=3")
    assert status == 200 and sites["sites"], sites
    picks = []
    for site in sites["sites"]:
        x, y, z = site["pos"]
        if all(z != pz or abs(x - px) >= 3 or abs(y - py) >= 3
               for px, py, pz in picks):
            picks.append((x, y, z))
        if len(picks) == 2:
            break
    assert len(picks) == 2, picks
    RESULTS["workshop_sites"] = picks
    log(f"workshop sites {picks}")

    # Construction/milk/butcher labors: the clean base has no
    # CARPENTER/MASON/MILK holder (live 2026-12-12: the
    # farmer's workshop sat at stage 0 for 18934 ticks).
    for uid in range(5407, 5414):
        for labor in ("CARPENTER", "MASON", "MILK", "BUTCHER"):
            res = actions.act(c, "labor_toggle", unit=uid,
                              labor=labor, on=True)
            assert res.ok, res.reason
    actions.set_paused(c, False)
    built = {}
    for kind, pos in (("farmers", picks[0]),
                      ("butcher", picks[1])):
        res = actions.act(c, "build_workshop", kind=kind,
                          pos=list(pos))
        log(f"build {kind} ok={res.ok} {res.reason}")
        assert res.ok, res.reason
        built[kind] = res.detail.get("building_id")
    RESULTS["workshops"] = built

    # Yak led into the pasture by a dwarf (real mechanics).
    def yak_inside():
        n = probe(c)
        yak = next(a for a in n["animals"] if a["id"] == 5418)
        x, y, z = yak["pos"]
        if 92 <= x <= 96 and 87 <= y <= 91 and z == 176:
            return {"yak_pos": yak["pos"], "job": yak["job"]}
        return None
    RESULTS["yak_in_pasture"] = wait_for(
        c, "yak in pasture", yak_inside, timeout_s=1200)

    # Milk: queue at farmer's workshop (MILK labor enabled
    # above).
    res = actions.act(c, "queue_job",
                      building_id=built["farmers"],
                      job="milk_creature")
    log(f"queue milk ok={res.ok} {res.reason}")
    assert res.ok, res.reason
    RESULTS["milk_job"] = res.detail

    def milked():
        n = probe(c)
        ready = [a["id"] for a in n["animals"]
                 if a["milk_ready"]]
        if len(ready) < 2:
            return {"milk_ready_now": ready}
        return None
    RESULTS["milked"] = wait_for(c, "milked", milked,
                                 timeout_s=1200)

    # Slaughter: mark an unowned dog; butcher does the work.
    res = actions.act(c, "mark_slaughter", unit_id=5414,
                      enable=True)
    log(f"mark dog ok={res.ok} {res.reason}")
    assert res.ok, res.reason
    res = actions.act(c, "queue_job",
                      building_id=built["butcher"],
                      job="slaughter_animal")
    log(f"queue slaughter ok={res.ok} {res.reason}")
    assert res.ok, res.reason
    RESULTS["slaughter_job"] = res.detail

    def slaughtered():
        n = probe(c)
        ids = [a["id"] for a in n["animals"]]
        if 5414 not in ids:
            return {"animals_now": ids}
        return None
    RESULTS["slaughtered"] = wait_for(
        c, "dog slaughtered", slaughtered, timeout_s=1200)

    actions.set_paused(c, True)
    status, data = http_get("/v1/animals")
    assert status == 200
    RESULTS["route_final"] = data["summary"]
    log(f"final {data['summary']}")
    (SCRATCH / "results.json").write_text(
        json.dumps(RESULTS, indent=1))
    log("PROOF OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
