#!/usr/bin/env python3
"""VG-32 live probe on scratch :98/5001/8770 (daemon loop-paused).

Manufactures the moved-on stale-suspend race with real jobs:
unpause the clean base, capture a citizen on a suspendable job
(state S0), let the game run until he is on a different
suspendable job while the S0 job is still listed, pause.

Leg A (action): suspend S0 job with state=S0.
  --baseline imports main-checkout code: precondition, no
  stale_race detail (the VG-32 poison shape).
  fixed (worktree) code: precondition + detail stale_race.
Leg B (planner, fixed only): Planner.tick on a sole-citizen
  hungry copy of S0 -> suspend fails stale-race, blocked_goals
  empty; immediate second tick on fresh sole-citizen state ->
  suspend of his CURRENT job lands (flag read back set), then
  resume cleanup.
"""
from __future__ import annotations

import copy
import json
import sys
import threading
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees/next-open")
MAIN = Path("/home/hatch/workspace/df-agent-harness")
BASELINE = "--baseline" in sys.argv
sys.path.insert(0, str((MAIN if BASELINE else WT) / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.survival import EAT_SUSPENDABLE_JOBS  # noqa: E402

SCRATCH = MAIN / "scratch" / "vg32-stale-race"
STATE_FILE = SCRATCH / "probe-state.json"


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def citizens(state):
    return (state.get("units") or {}).get("citizens") or []


def job_ids(state):
    return {j["id"] for j in (state.get("jobs") or {}).get("list") or []
            if isinstance(j, dict) and isinstance(j.get("id"), int)}


def on_suspendable(c):
    j = c.get("job")
    return (isinstance(j, dict) and j.get("type") in EAT_SUSPENDABLE_JOBS
            and isinstance(j.get("id"), int))


def main():
    c = DFHackClient("127.0.0.1", 5001, timeout=30.0)
    if BASELINE:
        saved = json.loads(STATE_FILE.read_text())
        s0, uid, jid = saved["s0"], saved["uid"], saved["jid"]
        r = actions.act(c, "suspend_job", job_id=jid, unit=uid, state=s0)
        log(f"BASELINE act suspend job={jid} unit={uid} ok={r.ok} "
            f"kind={r.error_kind} detail={r.detail} reason={r.reason}")
        assert not r.ok and "stale_race" not in r.detail
        print("BASELINE-OK no stale_race flag (backoff poison shape)")
        return 0

    # Designate a gather box so GatherPlants (suspendable) jobs
    # exist: densest shrub cluster from a lua scan.
    actions.set_paused(c, True)
    out = c.run_lua("""
local buckets={} local total=0
for _,p in ipairs(df.global.world.plants.all) do
  if p.flags.is_shrub then total=total+1
    local k=math.floor(p.pos.x/16)..','..math.floor(p.pos.y/16)..','..p.pos.z
    local b=buckets[k] or {n=0,x=p.pos.x,y=p.pos.y,z=p.pos.z}
    b.n=b.n+1 buckets[k]=b
  end
end
local best,bn=nil,-1
for _,b in pairs(buckets) do if b.n>bn then bn=b.n best=b end end
print(best.x,best.y,best.z,bn,total)
""")
    log(f"shrub cluster centre/count: {out.strip()}")
    sx, sy, sz = [int(x) for x in out.split()[:3]]
    r = actions.act(c, "designate_gather",
                    box=[max(0,sx-15), max(0,sy-15), sz, min(191,sx+15), min(191,sy+15), sz])
    log(f"designate_gather ok={r.ok} {r.reason}")
    assert r.ok, r.reason
    # Capture S0: citizen on suspendable job.
    actions.set_paused(c, False)
    s0 = uid = jid = None
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        st = collect(c, sections=("status", "units", "jobs", "stocks"))
        for cit in citizens(st):
            if on_suspendable(cit):
                s0, uid = st, cit["id"]
                jid = cit["job"]["id"]
                log(f"S0 citizen {uid} {cit.get('name')} on "
                    f"{cit['job']['type']} #{jid}")
                break
        if s0:
            break
        time.sleep(2)
    assert s0, "no citizen took a suspendable job"
    # Manufacture the moved-on/cancel shape: detach the dwarf
    # from the S0 job (job stays listed, unclaimed — the shape
    # a game cancel leaves), then let him take a new gather job.
    actions.set_paused(c, True)
    out = c.run_lua(f"""
for _,u in ipairs(df.global.world.units.active) do
  if u.id=={uid} then
    print('before', u.job.current_job and u.job.current_job.id)
    u.job.current_job=nil
    print('detached')
  end
end
""")
    log(f"detach lua: {out.strip()}")
    actions.set_paused(c, False)

    # Wait until he moved to a different suspendable job, S0 job
    # still listed.
    cur = None
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        st = collect(c, sections=("status", "units", "jobs", "stocks"))
        cit = next((x for x in citizens(st) if x["id"] == uid), None)
        if (cit and on_suspendable(cit) and cit["job"]["id"] != jid
                and jid in job_ids(st)):
            cur = st
            log(f"moved: citizen {uid} now on {cit['job']['type']} "
                f"#{cit['job']['id']}, S0 job #{jid} still listed")
            break
        time.sleep(2)
    assert cur, "citizen never moved to another suspendable job"
    actions.set_paused(c, True)
    assert actions.get_paused(c) is True
    cur = collect(c, sections=("status", "units", "jobs", "stocks",
                               "buildings"))
    cit = next(x for x in citizens(cur) if x["id"] == uid)
    assert on_suspendable(cit) and cit["job"]["id"] != jid, cit.get("job")
    assert jid in job_ids(cur)
    cur_jid = cit["job"]["id"]
    STATE_FILE.write_text(json.dumps(
        {"s0": s0, "uid": uid, "jid": jid, "cur_jid": cur_jid}))
    log(f"paused; current job #{cur_jid}; state saved for baseline leg")

    # Leg A fixed.
    r = actions.act(c, "suspend_job", job_id=jid, unit=uid, state=s0)
    log(f"FIXED act suspend job={jid} unit={uid} ok={r.ok} "
        f"kind={r.error_kind} detail={r.detail} reason={r.reason}")
    assert not r.ok and r.detail.get("stale_race") is True
    assert r.detail.get("current_job_id") == cur_jid
    jobs = {j["id"]: j for j in cur["jobs"]["list"]}
    assert jobs[jid].get("suspend") is not True

    # Leg B planner.
    from dfagent_harness.planner import Journal
    from dfagent_harness.planner import Planner
    journal = Journal(SCRATCH / "probe-journal.db")
    planner = Planner(client=c, journal=journal, backoff_s=180.0,
                      max_actions_per_tick=1,
                      max_other_actions_per_tick=0,
                      lock=threading.RLock())

    def sole(state):
        s = copy.deepcopy(state)
        s["units"]["citizens"] = [
            x for x in citizens(s) if x["id"] == uid]
        cit0 = s["units"]["citizens"][0]
        cit0.setdefault("counters", {})["hunger"] = 35000
        cit0["counters"]["thirst"] = 0
        return s

    rec1 = planner.tick(sole(s0), manager=True)
    susp1 = [x for x in rec1 if x["action"] == "suspend_job"]
    log(f"planner tick1 records={[(x['action'], x['status'], x['ok']) for x in rec1]}")
    log(f"tick1 blocked_goals={planner.blocked_goals()}")
    assert len(susp1) == 1 and susp1[0]["ok"] is False
    assert planner.blocked_goals() == [], planner.blocked_goals()

    rec2 = planner.tick(sole(cur), manager=True)
    susp2 = [x for x in rec2 if x["action"] == "suspend_job"]
    log(f"planner tick2 records={[(x['action'], x['status'], x['ok'], x.get('result')) for x in rec2]}")
    assert len(susp2) == 1 and susp2[0]["ok"] is True, susp2
    after = collect(c, sections=("jobs",))
    job_after = next(j for j in after["jobs"]["list"]
                     if j["id"] == cur_jid)
    log(f"current job #{cur_jid} suspend flag after tick2: "
        f"{job_after.get('suspend')}")
    assert job_after.get("suspend") is True
    r = actions.act(c, "resume_job", job_id=cur_jid, unit=uid)
    log(f"cleanup resume ok={r.ok} {r.reason}")
    assert r.ok
    journal.close()
    print("VG32-LIVE-OK stale_race flagged, no backoff, "
          "re-fire suspend landed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
