#!/usr/bin/env python3
"""R2-16 remainder variant: guard squad + officer labors off.

Prior runs (api/api2/api3, allbits): Chain+Cage designated
is_room (extents 1 and 3 both tried) still downgraded prison
sentences to beatings; officer (sheriff) was off fishing with
no punishment job while captain idled at the jail. Hypothesis:
assignment needs the fortress-guard squad (captain's squad) —
appointment alone creates none (r2-16-rest). This probe, on
the api3 fort (restraints already designated), constructs the
guard squad by lua (recorded manufacture, same shape as
r2-16-rest phase 10: df.new(df.squad), leader captain,
sheriff as second member, histfig squad links, unit military
fields), strips both officers' labors, then cycles mandates
to a Make mandate, forces expiry, and watches punishment +
officer/criminal jobs. Scratch RPC 5071 only.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, events, observe  # noqa: E402

result = {"samples": [], "cycles": []}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main():
    c = DFHackClient("127.0.0.1", 5071, timeout=300.0)
    actions.set_paused(c, True)
    result["setup"] = c.run_lua(r"""
local sq = df.new(df.squad)
sq.id = 0
sq.entity_id = 601
sq.leader_position = 7
sq.leader_assignment = 9
sq.alias = 'Fortress Guard'
for i = 0, 9 do
  local p = df.new(df.squad_position)
  p.occupant = -1
  sq.positions:insert('#', p)
end
sq.positions[0].occupant = 10615
sq.positions[1].occupant = 10617
df.global.ui.squads.list:insert('#', sq)
df.global.world.squads.all:insert('#', sq)
local ent = df.global.world.entities.all[601]
for _, a in ipairs(ent.positions.assignments) do
  if a.id == 9 then a.squad_id = 0 end
end
for _, m in ipairs({{5411, 10615, 0}, {5413, 10617, 1}}) do
  local u = df.unit.find(m[1])
  u.military.squad_id = 0
  u.military.squad_position = m[3]
  local fig = df.historical_figure.find(m[2])
  local link = df.new(df.histfig_entity_link_squadst)
  link.entity_id = 601
  link.link_strength = 100
  link.squad_id = 0
  link.squad_position = m[3]
  link.start_year = df.global.cur_year
  fig.entity_links:insert('#', link)
  for i = 0, 94 do
    pcall(function() u.status.labors[i] = false end)
  end
end
print('squads', #df.global.ui.squads.list, sq.alias,
  sq.positions[0].occupant, sq.positions[1].occupant)
""").strip()
    log("setup: " + result["setup"])

    def jobs():
        return c.run_lua(r"""
for _, p in ipairs(df.global.ui.punishments) do
  if p.prison_counter > 0 or p.chain >= 0 then
    for _, id in ipairs({p.criminal, p.officer, 5411, 5413}) do
      local u = df.unit.find(id)
      local j = u and u.job.current_job
      print(id, u and u.pos.x, u and u.pos.y, u and u.pos.z,
        j and df.job_type[j.job_type] or 'none')
    end
  end
end
""").strip()

    verdict = "NO_CRIME"
    for cycle in range(12):
        if verdict == "JAILED":
            break
        if not events.collect_mandates(c):
            actions.set_paused(c, True)
            c.run_lua(
                "df.unit.find(5410).status.mandate_timeout = 1")
            deadline = time.monotonic() + 600
            actions.set_paused(c, False)
            while time.monotonic() < deadline:
                time.sleep(2)
                if events.collect_mandates(c):
                    break
                if actions.get_paused(c):
                    actions.set_paused(c, False)
        mandates = events.collect_mandates(c)
        result["cycles"].append(mandates)
        log(f"cycle {cycle}: {mandates}")
        if not mandates:
            break
        actions.set_paused(c, True)
        c.run_lua("local m=df.global.world.mandates[0] "
                  "m.timeout_counter = m.timeout_limit - 3")
        deadline = time.monotonic() + 900
        actions.set_paused(c, False)
        last_jobs = ""
        while time.monotonic() < deadline:
            time.sleep(2)
            try:
                st = observe.collect(
                    c, sections=("status", "justice"),
                    timeout=120.0)
            except Exception as exc:  # noqa: BLE001
                log(f"collect failed {exc!r}")
                continue
            tick = (st.get("status") or {}).get("year_tick")
            puns = [p for p in (st.get("justice") or {}).get(
                "punishments") or []
                if p.get("prison_counter") or p.get("chain", -1) >= 0
                or p.get("beating")]
            active = False
            for p in puns:
                sample = {"tick": tick, **{
                    k: p.get(k) for k in (
                        "criminal", "officer", "beating",
                        "hammer_strikes", "prison_counter",
                        "chain")}}
                if sample["prison_counter"] or \
                        sample["chain"] >= 0:
                    active = True
                if not result["samples"] or \
                        result["samples"][-1] != sample:
                    result["samples"].append(sample)
                    log(f"PUNISHMENT {sample}")
                if isinstance(p.get("chain"), int) \
                        and p["chain"] >= 0:
                    verdict = "JAILED"
                elif p.get("beating") and verdict != "JAILED" \
                        and not p.get("prison_counter"):
                    verdict = "DOWNGRADED"
            if active:
                j = jobs()
                if j and j != last_jobs:
                    last_jobs = j
                    log("JOBS:\n" + j)
            if verdict == "JAILED":
                break
            if not events.collect_mandates(c) and not active:
                break
            if actions.get_paused(c):
                actions.set_paused(c, False)
        if mandates[0].get("mode") == 1 and verdict != "NO_CRIME":
            break
    if verdict == "JAILED":
        deadline = time.monotonic() + 180
        actions.set_paused(c, False)
        while time.monotonic() < deadline:
            time.sleep(5)
            st = observe.collect(
                c, sections=("status", "justice"), timeout=120.0)
            tick = (st.get("status") or {}).get("year_tick")
            for p in (st.get("justice") or {}).get(
                    "punishments") or []:
                sample = {"tick": tick, **{
                    k: p.get(k) for k in (
                        "criminal", "officer", "beating",
                        "hammer_strikes", "prison_counter",
                        "chain")}}
                if result["samples"][-1] != sample:
                    result["samples"].append(sample)
                    log(f"SERVING {sample}")
            log("JOBS:\n" + jobs())
            if actions.get_paused(c):
                actions.set_paused(c, False)
    actions.set_paused(c, True)
    result["verdict"] = verdict
    result["final"] = c.run_lua(r"""
for _, b in ipairs(df.global.world.buildings.all) do
  local t = df.building_type[b:getType()]
  if t == 'Chain' or t == 'Cage' then
    print(t, b.id, b.x1, b.y1, b.z, 'is_room', b.is_room)
  end
end
for _, u in ipairs(df.global.world.units.active) do
  if u.race == df.global.ui.race_id then
    print('unit', u.id, u.pos.x, u.pos.y, u.pos.z)
  end
end
""").strip()
    out = Path("/home/hatch/workspace/df-agent-harness/scratch"
               "/r2-16-remainder/results-squad.json")
    out.write_text(json.dumps(result, indent=2, default=str))
    log(f"VERDICT {verdict} -> {out}")
    return 0 if verdict == "JAILED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
