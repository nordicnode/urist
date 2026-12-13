#!/usr/bin/env python3
"""Live proof driver: outcome verification + route escalation.

Scratch only (RPC 5017, display :117, save outcome-zok-20261212,
a copy of the starving Zokunthob 1051-11-19 backup: edible 0,
26 citizens). Drives the real Planner (real decide(), real
act(), real collects) — the only staging is the gather box:

  success: the food-chain derived rich box [80,89,55,90,99,55]
           (5 edible + 12 brewable shrubs on this save). The
           gather must record an expectation and verify when
           edible stock rises.
  fail:    the rich gather box staged, then every GatherPlants
           job suspended (jobs spawned, workers never yield —
           the ok=1-without-yield shape). After the window the
           planner must NOT repeat gather and must escalate
           (cook/butcher/farm as available) or journal the
           blocked diagnosis. (An inedible-only box was tried
           first: background yield raised eat_now 0->4 and the
           fort-level metric verified — attribution is
           fort-level by design, recorded in PROOF.md.)

Usage: driver.py success|fail
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import observe  # noqa: E402
from dfagent_harness.actions import set_paused  # noqa: E402
from unittest import mock  # noqa: E402

from dfagent_harness.planner import (  # noqa: E402
    Decision, Journal, Planner, state_summary)

RICH_BOX = (80, 89, 55, 90, 99, 55)
BARREN_BOX = (0, 0, 40, 10, 10, 40)  # underground: no shrubs


def log(*args):
    print(*args, flush=True)


def collect(client):
    state = observe.collect(client, ("all",), timeout=180.0)
    s = state_summary(state)
    log("collect tick", s["tick"], "year", s["year"],
        "citizens", s["citizens"], "eat_now", s["eat_now"],
        "drink", s["drink"], "cookable", s["cookable_stacks"],
        "brewable_stacks", s["brewable_stacks"],
        "livestock", s["livestock"],
        "errors", state.get("errors"))
    return state, s


def game_tick(client):
    for attempt in range(5):
        try:
            return int(client.run_lua(
                "print(df.global.cur_year_tick)",
                timeout=120.0).strip())
        except Exception as exc:  # CPU contention: RPC stalls
            log("tick read retry", attempt, exc)
            client.reset()
            time.sleep(5)
    raise RuntimeError("game tick unreadable")


def advance(client, ticks):
    """Unpause, wait ~ticks game ticks, pause again."""
    start = game_tick(client)
    deadline = time.time() + 1200
    while time.time() < deadline:
        # Re-assert unpause each poll: a paused-loop daemon or
        # an announcement popup can re-pause the game, and a
        # silent paused advance burns the whole deadline.
        try:
            set_paused(client, False)
        except Exception as exc:
            log("unpause retry", exc)
            client.reset()
        time.sleep(5)
        if game_tick(client) - start >= ticks:
            break
    set_paused(client, True)
    end = game_tick(client)
    log(f"advanced {start} -> {end} ({end - start} ticks)")
    return end - start


def events(journal):
    rows = [e for e in journal.recent_events(limit=100)
            if e["kind"].startswith("outcome_")]
    for e in reversed(rows):
        log("EVENT", e["kind"], e["detail"])
    return rows


def inedible_box(client):
    """11x11 surface box with live unmarked inedible shrubs and
    zero edible shrubs, scanned from the real shrub probe."""
    from dfagent_harness.actions import _run_helper
    out = _run_helper(client, "probe_plants.lua",
                      {"x0": 0, "y0": 0, "z0": 55, "x1": 255,
                       "y1": 255, "z1": 55, "kind": "shrub"},
                      timeout=180.0)
    plants = [p for p in out.get("plants", [])
              if not p.get("dead") and not p.get("marked")]
    log("shrub scan", len(plants), "live unmarked")
    best = None
    for p in plants:
        x, y, _z = p["pos"]
        box_plants = [q for q in plants
                      if x <= q["pos"][0] <= x + 10
                      and y <= q["pos"][1] <= y + 10]
        inedible = [q for q in box_plants if not q.get("edible")]
        edible = [q for q in box_plants if q.get("edible")]
        if edible or len(inedible) < 5:
            continue
        if best is None or len(inedible) > best[0]:
            best = (len(inedible), (x, y, 55, x + 10, y + 10, 55),
                    sorted({q.get("species") for q in inedible}))
    log("inedible box", best)
    return best[1] if best else None


def main():
    phase = sys.argv[1]
    client = DFHackClient(port=5017, timeout=120.0)
    journal = Journal(ROOT / "proof/outcome-verify"
                      / f"journal-{phase}.db")
    planner = Planner(client=client, journal=journal,
                      backoff_s=0.0, display=":117")
    set_paused(client, True)
    state, s = collect(client)
    box = RICH_BOX
    # Tick 1 is the staged route: pending PrepareMeal orders
    # block the rule engine's own gather branch on this save
    # (meal in flight), so the gather decision is staged and
    # everything else — act(), collect, outcome recording,
    # later decide()/escalation — is the real planner.
    staged = Decision(2, "needs", "gather plants for food",
                      "staged route for outcome proof",
                      "designate_gather", {"box": list(box)},
                      goal_key="food:gather")
    with mock.patch("dfagent_harness.planner.decide",
                    return_value=[staged]):
        records = planner.tick(state, manager=None,
                               gather_box=box)
    log("tick1 records", json.dumps(records, default=str)[:2000])
    events(journal)
    if phase == "fail":
        # Stage the no-yield route: suspend every GatherPlants
        # job in the fort (this tick's and any left in the save).
        from dfagent_harness.actions import act as _act
        state, s = collect(client)
        jobs = [j for j in s["jobs"]
                if isinstance(j, dict)
                and j.get("type") == "GatherPlants"]
        log("suspending", len(jobs), "GatherPlants jobs")
        for j in jobs:
            r = _act(client, "suspend_job", job_id=j["id"])
            log("suspend", j["id"], r.ok, r.reason[:80])
    # Advance past the gather window (3600) in two legs so a
    # mid-window collect can catch the peak.
    advance(client, 2000)
    state, s = collect(client)
    records = planner.tick(state, manager=None,
                           gather_box=RICH_BOX)
    log("tick2 records", json.dumps(records, default=str)[:2000])
    events(journal)
    advance(client, 2200)
    state, s = collect(client)
    sites = None
    try:
        from dfagent_harness.placement import find_sites
        citizens = s["citizen_list"]
        pos = citizens[0]["pos"]
        found = find_sites(client, "workshop", 3, 3,
                           (pos[0], pos[1]), 55,
                           tuple(pos), limit=3, timeout=120.0)
        log("find_sites", found)
        ws = [tuple(x["pos"]) if isinstance(x, dict) else tuple(x)
              for x in found.get("sites", [])]
        if ws:
            sites = {"workshop_sites": ws}
        else:
            # Verified free in the success phase on this fort
            # (find_sites score 56); build_workshop re-verifies
            # the site at build time either way.
            sites = {"workshop_sites": [(94, 101, 55)]}
            log("find_sites empty; fallback verified site", sites)
    except Exception as exc:
        log("find_sites failed", exc)
    records = planner.tick(state, manager=None,
                           gather_box=RICH_BOX, sites=sites)
    log("tick3 records", json.dumps(records, default=str)[:3000])
    rows = events(journal)
    log("planner status", planner.status())
    kinds = [e["kind"] for e in rows]
    if phase == "success":
        ok = "outcome_verified" in kinds
    else:
        ok = ("outcome_failed" in kinds
              and ("outcome_escalated" in kinds
                   or "outcome_blocked" in kinds))
    log("PHASE", phase, "OK" if ok else "NOT-PROVEN", kinds)
    journal.close()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
