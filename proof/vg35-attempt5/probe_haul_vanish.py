#!/usr/bin/env python3
"""Probe: suspended StoreItemInStockpile vanish timing, fine bursts.

Prerequisite (probe setup, stated in PROOF): a wood stockpile
whose settings.wood.mats vector was filled (the harness action
leaves it empty and no haul job ever spawns — see PROOF).
Loop paused (no eat re-adoption), direct suspend of Rakust's
haul job, game advanced in ~10-tick Lua pause bursts.
"""
from __future__ import annotations

import time

from common import act, citizens, client, http, state, tick

LUA = """
local node = df.global.world.jobs.list
local found = 'gone'
while node ~= nil do
  local job = node.item
  node = node.next
  if job ~= nil and job.id == %d then
    local w = 'none'
    for _, r in ipairs(job.general_refs) do
      if r:getType() == df.general_ref_type.UNIT_WORKER then
        w = tostring(r.unit_id)
      end
    end
    found = 'suspend=' .. tostring(job.flags.suspend) .. ' worker=' .. w
  end
end
local u = df.unit.find(5408)
local cur = 'none'
if u and u.job.current_job then
  cur = df.job_type[u.job.current_job.job_type] ..
        '#' .. u.job.current_job.id
end
print(df.global.cur_year_tick, found, 'rakust=' .. cur)
"""


def main():
    c = client()
    print(http("POST", "/v1/control/daemon/resume", {}))
    target = None
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline and target is None:
        st = state(c, sections=("status", "units", "jobs"))
        for u in citizens(st):
            j = u.get("job") or {}
            if u.get("id") == 5408 and \
                    j.get("type") == "StoreItemInStockpile":
                target = (u, j)
        if target is None:
            time.sleep(3)
    if target is None:
        print("Rakust never hauling")
        return 1
    print(http("POST", "/v1/control/daemon/pause", {}))
    time.sleep(4)
    c.run_lua("df.global.pause_state=true")
    st = state(c, sections=("status", "units", "jobs"))
    rak = next(x for x in citizens(st) if x.get("id") == 5408)
    mj = rak.get("job") or {}
    print(f"paused tick {(st.get('status') or {}).get('year_tick')} "
          f"rakust {mj.get('type')}#{mj.get('id')} pos {rak.get('pos')}")
    if mj.get("type") != "StoreItemInStockpile":
        print("moved on; rerun")
        return 2
    jid = mj["id"]
    code, body = act("suspend_job", job_id=jid, unit=5408)
    print("suspend", code, body.get("ok"), body.get("reason"))
    if not body.get("ok"):
        return 3
    start = tick(c)
    print(f"watch start tick {start} job {jid}")
    last = None
    while tick(c) - start < 8000:
        c.run_lua("df.global.pause_state=false")
        time.sleep(0.1)
        c.run_lua("df.global.pause_state=true")
        out = c.run_lua(LUA % jid).strip()
        parts = out.split()
        t = int(parts[0])
        sig = " ".join(parts[1:])
        if sig != last:
            print(f"tick {t} (+{t - start}) {sig}", flush=True)
            last = sig
        if "gone" in sig:
            print(f"RESULT haul#{jid} GONE +{t - start} ticks")
            return 0
    print(f"RESULT haul#{jid} still present after 8000 ticks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
