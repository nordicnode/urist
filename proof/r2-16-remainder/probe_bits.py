#!/usr/bin/env python3
"""R2-16 remainder experiment: which designation makes sentencing
assign a restraint?

Usage: probe_bits.py <bits-csv|room|none> [label]
- bits: civzone over Chain#9/Cage#8 (94-97 x 103-105 x 175),
  type ActivityZone, zone_flags.active + the named raw bits.
- room: set room rect+extents (3x3 around each restraint).
- none: control (is_room only, already known to downgrade).
Then cycle mandates to a Make mandate, force expiry, watch the
punishment: JAILED if chain>=0, DOWNGRADED if beating flips.
Scratch RPC 5071 only; manufacture as in probe_jail.py.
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

SPEC = sys.argv[1]
LABEL = sys.argv[2] if len(sys.argv) > 2 else SPEC
result = {"spec": SPEC, "label": LABEL, "samples": [], "cycles": []}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main():
    c = DFHackClient("127.0.0.1", 5071, timeout=300.0)
    actions.set_paused(c, True)
    if SPEC == "room":
        result["setup"] = c.run_lua(r"""
for _, b in ipairs(df.global.world.buildings.all) do
  local t = df.building_type[b:getType()]
  if t == 'Chain' or t == 'Cage' then
    if b.room.extents == nil then
      b.room.extents = df.reinterpret_cast(
        df.building_extents_type, df.new('uint8_t', 9))
    end
    b.room.x = b.centerx - 1
    b.room.y = b.centery - 1
    b.room.width = 3
    b.room.height = 3
    for i = 0, 8 do b.room.extents[i] = 1 end
    b.is_room = true
    local desc = ''
    pcall(function()
      desc = dfhack.buildings.getRoomDescription(b) or '' end)
    print(t, b.id, 'room', b.room.x, b.room.y, b.room.width,
      b.room.height, 'desc', desc)
  end
end
dfhack.job.checkBuildingsNow()
""").strip()
    elif SPEC.startswith("type:"):
        ztype = int(SPEC.split(":")[1])
        result["setup"] = c.run_lua(r"""
local zone = nil
for _, b in ipairs(df.global.world.buildings.all) do
  if df.building_type[b:getType()] == 'Civzone'
      and b.x1 == 94 and b.y1 == 103 then zone = b end
end
if zone == nil then
  local err
  zone, err = dfhack.buildings.constructBuilding{
    type = df.building_type.Civzone,
    pos = {x = 94, y = 103, z = 175}, width = 4, height = 3,
    abstract = true}
  assert(zone, err)
end
zone.type = ZTYPE
for i = 0, 31 do
  local ok = pcall(function() zone.zone_flags[i] = false end)
end
zone.zone_flags.active = true
dfhack.job.checkBuildingsNow()
print('zone', zone.id, 'type', zone.type,
  df.civzone_type[zone.type])
""".replace("ZTYPE", str(ztype))).strip()
    elif SPEC != "none":
        bits = [int(x) for x in SPEC.split(",") if x]
        result["setup"] = c.run_lua(r"""
local zone = nil
for _, b in ipairs(df.global.world.buildings.all) do
  if df.building_type[b:getType()] == 'Civzone'
      and b.x1 == 94 and b.y1 == 103 then zone = b end
end
if zone == nil then
  local err
  zone, err = dfhack.buildings.constructBuilding{
    type = df.building_type.Civzone,
    pos = {x = 94, y = 103, z = 175}, width = 4, height = 3,
    abstract = true}
  assert(zone, err)
end
zone.type = df.civzone_type.ActivityZone
for i = 0, 31 do
  local ok = pcall(function() zone.zone_flags[i] = false end)
end
zone.zone_flags.active = true
{BITWRITES}
dfhack.job.checkBuildingsNow()
print('zone', zone.id, 'type', zone.type)
for i = 0, 31 do
  local ok, v = pcall(function() return zone.zone_flags[i] end)
  if ok and v then print('flag on', i) end
end
""".replace("{BITWRITES}", "\n".join(
            f"zone.zone_flags[{b}] = true" for b in bits))).strip()
    log("setup: " + str(result.get("setup")))

    def snapshot():
        st = observe.collect(
            c, sections=("status", "justice", "reports"),
            timeout=120.0)
        st["mandates"] = events.collect_mandates(c)
        return st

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
        while time.monotonic() < deadline:
            time.sleep(2)
            try:
                st = snapshot()
            except Exception as exc:  # noqa: BLE001
                log(f"collect failed {exc!r}")
                continue
            tick = (st.get("status") or {}).get("year_tick")
            puns = (st.get("justice") or {}).get(
                "punishments") or []
            for p in puns:
                sample = {"tick": tick, **{
                    k: p.get(k) for k in (
                        "criminal", "officer", "beating",
                        "hammer_strikes", "prison_counter",
                        "chain")}}
                if not result["samples"] or \
                        result["samples"][-1] != sample:
                    result["samples"].append(sample)
                    log(f"PUNISHMENT {sample}")
                if isinstance(p.get("chain"), int) \
                        and p["chain"] >= 0:
                    verdict = "JAILED"
                elif p.get("beating") and verdict != "JAILED":
                    verdict = "DOWNGRADED"
            if verdict == "JAILED":
                break
            if not st["mandates"] and not puns:
                break
            if actions.get_paused(c):
                actions.set_paused(c, False)
        if mandates[0].get("mode") == 1 and verdict != "NO_CRIME":
            break
    if verdict == "JAILED":
        # Serve a while: prison_counter counting down, criminal
        # held at the restraint.
        deadline = time.monotonic() + 120
        actions.set_paused(c, False)
        while time.monotonic() < deadline:
            time.sleep(5)
            st = snapshot()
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
            if actions.get_paused(c):
                actions.set_paused(c, False)
    actions.set_paused(c, True)
    result["verdict"] = verdict
    result["final"] = c.run_lua(r"""
for _, b in ipairs(df.global.world.buildings.all) do
  local t = df.building_type[b:getType()]
  if t == 'Chain' or t == 'Cage' or t == 'Civzone' then
    print(t, b.id, b.x1, b.y1, b.x2, b.y2, b.z,
      'is_room', b.is_room)
  end
end
for _, u in ipairs(df.global.world.units.active) do
  if u.race == df.global.ui.race_id then
    print('unit', u.id, u.pos.x, u.pos.y, u.pos.z)
  end
end
""").strip()
    out = Path("/home/hatch/workspace/df-agent-harness/scratch"
               "/r2-16-remainder") / f"results-{LABEL}.json"
    out.write_text(json.dumps(result, indent=2, default=str))
    log(f"VERDICT {verdict} -> {out}")
    return 0 if verdict == "JAILED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
