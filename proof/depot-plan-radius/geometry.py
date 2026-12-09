#!/usr/bin/env python3
"""Geometry audit: disentangle radius vs probe_budget vs z-levels
for depot rect derivation on clean base (scratch RPC 5035, paused).
Read-only probes; appends JSONL next to this script."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions, depot_probe, observe, placement  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

LOG = HERE / "live-proof.jsonl"


def log(rec):
    rec["t_wall"] = round(time.time(), 1)
    with open(LOG, "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")
    print(json.dumps(rec, indent=1, default=str), flush=True)


def main():
    client = DFHackClient(port=5035)
    state = observe.collect(client)
    # areas: placement_anchor needs areas; daemon warms spatial.
    # Use spatial derive like daemon warm: try observe areas section.
    areas = state.get("areas")
    log({"phase": "geometry-state",
         "paused": actions.get_paused(client),
         "status": {k: (state.get("status") or {}).get(k)
                    for k in ("date", "tick", "focus", "paused")},
         "areas_type": type(areas).__name__,
         "buildings": [
             {k: b.get(k) for k in ("id", "type", "subtype",
                                    "center", "categories")}
             for b in (state.get("buildings") or {}).get("list") or []],
         "stocks": state.get("stocks")})
    # placement_anchor signature check via areas from spatial cache
    # route is daemon-side; replicate anchor from buildings median
    # if areas unavailable, and ALSO try real anchor.
    centre = surface_z = from_pos = None
    anchor_err = None
    try:
        centre, surface_z, from_pos = placement.placement_anchor(
            state, areas)
    except Exception as exc:  # noqa: BLE001
        anchor_err = f"{type(exc).__name__}: {exc}"
    log({"phase": "geometry-anchor", "centre": centre,
         "surface_z": surface_z, "from_pos": from_pos,
         "anchor_err": anchor_err})
    if centre is None:
        return 1
    ctx = placement.build_score_context(state, centre, surface_z)
    log({"phase": "geometry-ctx", "stockpiles": ctx.stockpiles,
         "entrance": ctx.entrance,
         "trade_stockpile_pos": depot_probe.trade_stockpile_pos(
             ctx.stockpiles)})
    variants = [
        ("A-daemon-r20-b12", dict(search_radius=20, probe_budget=12)),
        ("B-r30-b12", dict(search_radius=30, probe_budget=12)),
        ("C-r20-b30", dict(search_radius=20, probe_budget=30)),
        ("D-r30-b30", dict(search_radius=30, probe_budget=30)),
        ("E-r40-b30", dict(search_radius=40, probe_budget=30)),
        ("F-r30-b60", dict(search_radius=30, probe_budget=60)),
    ]
    results = {}
    for name, kw in variants:
        t0 = time.monotonic()
        found = placement.find_sites(
            client, "depot", 5, 5, centre, surface_z, from_pos,
            limit=5, ctx=ctx, **kw)
        dt = round(time.monotonic() - t0, 2)
        results[name] = found
        log({"phase": "geometry-variant", "variant": name, "kw": kw,
             "secs": dt,
             "sites": [{"pos": s["pos"], "score": s.get("score"),
                        "why": s.get("why")}
                       for s in found.get("sites") or []],
             "blocked": found.get("blocked"),
             "deadline_hit": found.get("deadline_hit")})
    # Wagon gates for the widest variant's sites.
    sites = (results["F-r30-b60"].get("sites")
             or results["D-r30-b30"].get("sites") or [])
    if sites:
        rects = depot_probe.rects_from_placement_sites(sites)
        sp = depot_probe.trade_stockpile_pos(ctx.stockpiles)
        entrance = ctx.entrance or [centre[0], centre[1], surface_z]
        corridor = [list(entrance), [centre[0], centre[1], surface_z]]
        t0 = time.monotonic()
        out = depot_probe.plan_depot_from_probe(
            client, state, rects, stockpile_pos=sp,
            corridor=corridor)
        log({"phase": "geometry-wagon-probe", "rects": rects,
             "stockpile_pos": sp, "corridor": corridor,
             "secs": round(time.monotonic() - t0, 2),
             "candidates": out["candidates"],
             "legal": out["legal"], "plan": out["plan"]})
    log({"phase": "geometry-done",
         "paused": actions.get_paused(client)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
