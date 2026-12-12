#!/usr/bin/env python3
"""R2-16 phase 8 (post-VM-restart rebuild): full staging + violation.

Scratch RPC 5001 only, fresh clean base. Appointments (mayor
5410, captain 5411, sheriff 5413) via documented route PLUS
histfig position links (df.new(type object) — the link the
string-name route could not construct; mandate generation
proved to need it, phase 3). justice_active set true as
recorded manufacture (appointments+links alone did not flip
it in ~35k ticks pre-restart; flip mechanism still open).
Cage/Chain/dungeon96 rebuilt, mandate cycled to Make, forced
expiry unfulfilled, justice_event transitions polled at 2 s
for crime + punishment firing and clearing.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import (  # noqa: E402
    actions, attention, events, justice, observe)

OUT = Path(sys.argv[1])
result: dict = {"events": [], "announcements": [], "cycles": []}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def snapshot(c, full=False):
    sections = ("status", "justice", "reports", "units",
                "buildings") if full else (
                    "status", "justice", "reports")
    st = observe.collect(c, sections=sections, timeout=120.0)
    st["mandates"] = events.collect_mandates(c)
    return st


def main():
    c = DFHackClient("127.0.0.1", 5001, timeout=300.0)
    assert actions.get_paused(c) is True
    result["staging"] = c.run_lua(r"""
local ent = df.global.world.entities.all[601]
assert(ent.id == 601)
local function appoint(pos_id, hf, buckets)
  local row = nil
  for _, a in ipairs(ent.positions.assignments) do
    if a.position_id == pos_id then row = a end
  end
  assert(row ~= nil and row.histfig == -1)
  row.histfig = hf; row.histfig2 = hf
  for _, b in ipairs(buckets) do
    ent.assignments_by_type[b]:insert('#', row)
  end
  local fig = df.historical_figure.find(hf)
  local link = df.new(df.histfig_entity_link_positionst)
  link.entity_id = 601; link.link_strength = 100
  link.assignment_id = row.id; link.start_year = df.global.cur_year
  fig.entity_links:insert('#', link)
  print('appointed pos', pos_id, 'row', row.id, 'hf', hf)
end
appoint(9, 10614, {2, 3, 18})   -- mayor Lor
appoint(7, 10615, {1})          -- captain Zulban
appoint(6, 10617, {1})          -- sheriff Ral
print('justice_active before', df.global.ui.justice_active)
df.global.ui.justice_active = true
print('justice_active after', df.global.ui.justice_active)
df.unit.find(5410).status.mandate_timeout = 1
""").strip()
    log(result["staging"])

    actions.set_paused(c, False)
    q = actions.queue_job(c, 7, "make_cage")
    result["queue_make_cage"] = {"ok": q.ok, "reason": q.reason}
    log(f"make_cage {q.ok} {q.reason}")
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        time.sleep(5)
        n = int(c.run_lua(
            "local n=0 for _,it in ipairs(df.global.world.items.all) "
            "do if it:getType()==df.item_type.CAGE then n=n+1 end "
            "end print(n)").strip().split()[-1])
        if n >= 1:
            break
        if actions.get_paused(c):
            actions.set_paused(c, False)
    cage = actions.build_furniture(c, "Cage", (96, 104, 175),
                                   build_timeout=600)
    chain = actions.build_furniture(c, "Chain", (95, 104, 175),
                                    build_timeout=600)
    result["build_cage"] = {"ok": cage.ok, "reason": cage.reason}
    result["build_chain"] = {"ok": chain.ok, "reason": chain.reason}
    log(f"cage {cage.ok} {cage.reason}; chain {chain.ok} {chain.reason}")
    actions.set_paused(c, True)
    result["dungeon96"] = c.run_lua(r"""
local b, err = dfhack.buildings.constructBuilding{
  type = df.building_type.Civzone,
  pos = {x = 94, y = 103, z = 175}, width = 4, height = 3,
  abstract = true}
assert(b, err)
b.type = 96
b.zone_flags.active = true
dfhack.job.checkBuildingsNow()
print('dungeon civzone', b.id, 'type', b.type)
""").strip()
    log(result["dungeon96"])

    prev = snapshot(c)
    seen = {a.get("id") for a in
            (prev.get("reports") or {}).get("announcements") or []}
    saw_crime = saw_pun = False

    def poll_until(pred, budget=600):
        nonlocal prev, saw_crime, saw_pun
        deadline = time.monotonic() + budget
        actions.set_paused(c, False)
        while time.monotonic() < deadline:
            time.sleep(2)
            try:
                st = snapshot(c)
            except Exception as exc:  # noqa: BLE001
                log(f"collect failed {exc!r}")
                continue
            tick = (st.get("status") or {}).get("year_tick")
            ev = justice.justice_event(prev, st, tick=tick)
            if ev:
                result["events"].append({"tick": tick, "events": ev})
                log(f"EVENTS tick={tick}: {ev}")
            for ann in (st.get("reports") or {}).get(
                    "announcements") or []:
                if ann.get("id") not in seen:
                    seen.add(ann.get("id"))
                    result["announcements"].append(
                        {k: ann.get(k) for k in
                         ("id", "announcement_type", "text", "time")})
                    log(f"ann {ann.get('announcement_type')}: "
                        f"{ann.get('text')}")
            j = st.get("justice") or {}
            if j.get("crimes"):
                saw_crime = True
            if j.get("punishments"):
                saw_pun = True
            prev = st
            if pred(st):
                return st
            if actions.get_paused(c):
                actions.set_paused(c, False)
        return prev

    for cycle in range(8):
        if not events.collect_mandates(c):
            actions.set_paused(c, True)
            c.run_lua("df.unit.find(5410).status.mandate_timeout = 1")
            prev = snapshot(c)
            poll_until(lambda s: bool(s["mandates"]))
        mandates = events.collect_mandates(c)
        result["cycles"].append({"cycle": cycle, "mandate": mandates})
        log(f"cycle {cycle}: {mandates}")
        if not mandates:
            break
        actions.set_paused(c, True)
        c.run_lua("local m=df.global.world.mandates[0] "
                  "m.timeout_counter = m.timeout_limit - 3")
        prev = snapshot(c)
        poll_until(lambda s: not s["mandates"])
        if mandates[0].get("mode") == 1:
            poll_until(
                lambda s: saw_crime and saw_pun and not
                (s.get("justice") or {}).get("punishments"),
                budget=420)
            if saw_crime:
                break
    actions.set_paused(c, True)
    final = snapshot(c, full=True)
    result["final_justice"] = final.get("justice")
    result["final_mandates"] = final["mandates"]
    section = justice.parse_justice_probe(final.get("justice") or {})
    citizens = (final.get("units") or {}).get("citizens") or []
    result["summaries"] = [justice.summarize_case(
        cr, section["incidents"], citizens)
        for cr in section["crimes"]]
    result["snapshot_lines"] = justice.justice_snapshot_lines(final)
    result["attention"] = [
        a for a in attention.build_attention(final, None)
        if a.get("kind") in ("crime", "punishment_downgrade",
                             "no_sheriff", "jail_short",
                             "mandate_expiring")]
    result["citizens"] = [{k: u.get(k) for k in
                           ("id", "name", "pos", "mood_name")}
                          for u in citizens]
    result["verdict"] = (
        "VIOLATION_PUNISHMENT" if saw_crime and saw_pun
        else "CRIME_ONLY" if saw_crime else "NO_CRIME")
    OUT.write_text(json.dumps(result, indent=1, default=str))
    print(result["verdict"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
