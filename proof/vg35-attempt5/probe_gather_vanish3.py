#!/usr/bin/env python3
"""Probe 3: fine-grained suspended GatherPlants vanish timing.

Loop paused (no eat re-adoption), game advanced in short bursts,
job state read by one fast Lua call per burst (tick, flag, worker,
Mestthos current job id). Direct suspend is probe setup only.
"""
from __future__ import annotations

import time

from common import act, actions, citizens, client, http, state, tick

LUA = """
local jid = %d
local found = 'gone'
local node = df.global.world.jobs.list
while node ~= nil do
  local j = node.item
  node = node.next
  if j ~= nil and j.id == jid then
    local w = 'none'
    for _,r in ipairs(j.general_refs) do
      if r:getType() == df.general_ref_type.UNIT_WORKER then
        w = tostring(r.unit_id)
      end
    end
    found = 'suspend=' .. tostring(j.flags.suspend) .. ' worker=' .. w
  end
end
local u = df.unit.find(5412)
local cur = 'none'
if u and u.job.current_job then cur = tostring(u.job.current_job.id) end
print(df.global.cur_year_tick, found, 'mestthos_job=' .. cur)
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
            if u.get("id") == 5412 and j.get("type") == "GatherPlants":
                target = (u, j)
        if target is None:
            time.sleep(3)
    if target is None:
        print("Mestthos never on GatherPlants")
        return 1
    print(http("POST", "/v1/control/daemon/pause", {}))
    time.sleep(4)
    actions.set_paused(c, True)
    st = state(c, sections=("status", "units", "jobs"))
    mest = next(x for x in citizens(st) if x.get("id") == 5412)
    mj = mest.get("job") or {}
    print(f"paused tick {(st.get('status') or {}).get('year_tick')} "
          f"mestthos {mj.get('type')}#{mj.get('id')} pos {mest.get('pos')}")
    if mj.get("type") != "GatherPlants":
        print("moved on; rerun")
        return 2
    jid = mj["id"]
    code, body = act("suspend_job", job_id=jid, unit=5412)
    print("suspend", code, body.get("ok"), body.get("reason"))
    if not body.get("ok"):
        return 3
    start = tick(c)
    print(f"watch start tick {start} job {jid}")
    last = None
    while tick(c) - start < 8000:
        actions.set_paused(c, False)
        time.sleep(0.15)
        actions.set_paused(c, True)
        out = c.run_lua(LUA % jid).strip()
        parts = out.split()
        t = int(parts[0])
        sig = " ".join(parts[1:])
        if sig != last:
            print(f"tick {t} (+{t - start}) {sig}", flush=True)
            last = sig
        if "gone" in sig:
            print(f"RESULT gather#{jid} GONE +{t - start} ticks")
            return 0
    print(f"RESULT gather#{jid} still present after 8000 ticks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
