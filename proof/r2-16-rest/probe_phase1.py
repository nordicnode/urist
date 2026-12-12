#!/usr/bin/env python3
"""R2-16 remainder phase 1 (scratch RPC 5001 only).

Baseline, mayor + captain-of-the-guard appointments (documented
programmatic route), guard-squad readback, make_cage queue_job at
the carpenter, Cage + Chain build_furniture, raw-96 dungeon civzone
over both restraints, mandate poll. Manufacture recorded in PROOF.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, events, justice, observe  # noqa: E402

OUT = Path(sys.argv[1])
result: dict = {}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def collect(c, sections=("status", "justice", "buildings", "units")):
    return observe.collect(c, sections=sections, timeout=120.0)


def mandates(c):
    return events.collect_mandates(c)


def appoint(c, position_id, hf, buckets):
    lua = f"""
local ent = df.global.world.entities.all[601]
assert(ent.id == 601)
local row = nil
for _, a in ipairs(ent.positions.assignments) do
  if a.position_id == {position_id} then row = a end
end
assert(row ~= nil and row.histfig == -1, 'row not vacant')
row.histfig = {hf}
row.histfig2 = {hf}
for _, b in ipairs({{{','.join(str(b) for b in buckets)}}}) do
  ent.assignments_by_type[b]:insert('#', row)
end
print('pos', {position_id}, 'row', row.id, 'hf', row.histfig)
"""
    return c.run_lua(lua).strip()


def main():
    c = DFHackClient("127.0.0.1", 5001, timeout=300.0)
    assert actions.get_paused(c) is True
    base = collect(c)
    result["baseline_justice"] = base.get("justice")
    result["baseline_buildings"] = (base.get("buildings") or {}).get("list")
    result["baseline_mandates"] = mandates(c)
    log(f"baseline justice={base.get('justice')} mandates={result['baseline_mandates']}")

    # Mayor: position 9, leader Lòr hf 10614, buckets RECEIVE_DIPLOMATS=2,
    # MEET_WORKERS=3, MILITARY_GOALS=18.
    result["appoint_mayor"] = appoint(c, 9, 10614, [2, 3, 18])
    # Captain of the guard: position 7, Zulban hf 10615, bucket 1.
    result["appoint_captain"] = appoint(c, 7, 10615, [1])
    log(result["appoint_mayor"] + " | " + result["appoint_captain"])
    after = collect(c)
    result["after_appoint_justice"] = after.get("justice")
    log(f"after appoint justice={after.get('justice')}")

    # Cage item via new make_cage spec at carpenter #7.
    actions.set_paused(c, False)
    q = actions.queue_job(c, 7, "make_cage")
    result["queue_make_cage"] = {"ok": q.ok, "reason": q.reason,
                                 "detail": q.detail}
    log(f"queue make_cage ok={q.ok} {q.reason} {q.detail}")
    deadline = time.monotonic() + 600
    cage_items = 0
    while time.monotonic() < deadline:
        time.sleep(5)
        out = c.run_lua(
            "local n=0 for _,it in ipairs(df.global.world.items.all) do "
            "if it:getType()==df.item_type.CAGE then n=n+1 end end "
            "print(n)").strip()
        cage_items = int(out.split()[-1])
        m = mandates(c)
        if m:
            result.setdefault("mandates_seen", []).append(m)
            log(f"MANDATES: {m}")
        if cage_items >= 1:
            break
        if actions.get_paused(c):
            actions.set_paused(c, False)
    result["cage_items"] = cage_items
    log(f"cage items={cage_items}")
    if cage_items < 1:
        actions.set_paused(c, True)
        result["verdict"] = "NO_CAGE_ITEM"
        OUT.write_text(json.dumps(result, indent=1, default=str))
        return 1

    # Build Cage + Chain side by side (game running; build waits).
    cage = actions.build_furniture(c, "Cage", (96, 104, 175),
                                   build_timeout=600)
    result["build_cage"] = {"ok": cage.ok, "reason": cage.reason,
                            "detail": cage.detail, "after": cage.after}
    log(f"build Cage ok={cage.ok} {cage.reason}")
    chain = actions.build_furniture(c, "Chain", (95, 104, 175),
                                    build_timeout=600)
    result["build_chain"] = {"ok": chain.ok, "reason": chain.reason,
                             "detail": chain.detail, "after": chain.after}
    log(f"build Chain ok={chain.ok} {chain.reason}")

    actions.set_paused(c, True)
    # Raw-96 dungeon civzone over both restraints (probe manufacture).
    result["dungeon96"] = c.run_lua(r"""
local b, err = dfhack.buildings.constructBuilding{
  type = df.building_type.Civzone,
  pos = {x = 94, y = 103, z = 175}, width = 4, height = 3,
  abstract = true}
assert(b, err)
b.type = 96
b.zone_flags.active = true
dfhack.job.checkBuildingsNow()
print('dungeon civzone', b.id, 'type', b.type, b.x1, b.y1, b.x2, b.y2, b.z)
""").strip()
    log(result["dungeon96"])

    st = collect(c)
    result["final_justice"] = st.get("justice")
    result["final_buildings"] = (st.get("buildings") or {}).get("list")
    result["final_mandates"] = mandates(c)
    buildings = (st.get("buildings") or {}).get("list") or []
    citizens = (st.get("units") or {}).get("citizens") or []
    result["jail_inventory"] = justice.jail_inventory(
        buildings, citizens=citizens)
    log(f"final justice={st.get('justice')}")
    log(f"jail={result['jail_inventory']}")
    log(f"mandates={result['final_mandates']}")
    result["verdict"] = "PHASE1_OK"
    OUT.write_text(json.dumps(result, indent=1, default=str))
    print("PHASE1-OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
