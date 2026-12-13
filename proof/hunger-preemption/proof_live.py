#!/usr/bin/env python3
"""Live proof (fixed code, daemon rule loop): eat + drink arms.

Each arm: designate far gather, drive clock manually until
Mestthos (HERBALIST) claims GatherPlants, pause loop, stage the
counter (hunger 39041 = live decision 698; thirst 31000 past
the 30000 drink-suspend line; other counters reset low —
disclosed probe setup), resume the daemon loop (rule decider,
survival budget 2 / other 0) and poll the journal + unit until
the boundary suspend lands ok, the counter falls below the
resume line, and the resume lands ok.
"""
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import act, client, http, state, citizens, tick  # noqa: E402

UID = 5412
JOURNAL = ("/home/hatch/workspace/df-agent-harness/scratch/"
           "hunger-preemption/state/journal.db")
LUA = """
local u = df.unit.find(%d)
print('tick=' .. df.global.cur_year_tick
  .. ' hunger=' .. u.counters2.hunger_timer
  .. ' thirst=' .. u.counters2.thirst_timer
  .. ' unit_job=' .. tostring(u.job.current_job ~= nil
       and u.job.current_job.id or nil)
  .. ':' .. tostring(u.job.current_job ~= nil
       and df.job_type[u.job.current_job.job_type] or nil))
""" % UID


def journal_rows(after_id, prefix):
    con = sqlite3.connect(f"file:{JOURNAL}?mode=ro", uri=True)
    rows = con.execute(
        "select id,tick,action,goal_key,ok,substr(result,1,140),"
        "substr(coalesce(detail,''),1,160) from decisions "
        "where id>? and goal_key like ? order by id",
        (after_id, prefix + "%")).fetchall()
    con.close()
    return rows


def max_id():
    con = sqlite3.connect(f"file:{JOURNAL}?mode=ro", uri=True)
    v = con.execute("select max(id) from decisions").fetchone()[0]
    con.close()
    return v or 0


def claim_gather(c):
    code, body = act("designate_gather",
                     box=[118, 63, 175, 126, 71, 175])
    print("gather", code, body.get("ok"), body.get("reason"),
          flush=True)
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        c.run_lua("df.global.pause_state=false")
        time.sleep(3.0)
        c.run_lua("df.global.pause_state=true")
        st = state(c, sections=("units", "jobs"))
        cit = next((x for x in citizens(st)
                    if x.get("id") == UID), None)
        job = (cit or {}).get("job") or {}
        print("claim poll tick", tick(c), job.get("type"),
              job.get("id"), (cit or {}).get("counters"),
              flush=True)
        if job.get("type") == "GatherPlants":
            return job["id"]
    return None


def arm(c, name, stage_lua, prefix, counter_idx, resume_below):
    print(f"=== ARM {name} ===", flush=True)
    print(http("POST", "/v1/control/daemon/pause", {}))
    c.run_lua("df.global.pause_state=true")
    job_id = claim_gather(c)
    if job_id is None:
        print(f"ARM {name} FAIL no gather claim")
        return False
    base = max_id()
    c.run_lua(stage_lua)
    print("staged on GatherPlants", job_id,
          c.run_lua(LUA).strip(), flush=True)
    print(http("POST", "/v1/control/daemon/resume", {}))
    deadline = time.monotonic() + 540
    seen = set()
    while time.monotonic() < deadline:
        time.sleep(10.0)
        for row in journal_rows(base, prefix):
            if row[0] not in seen:
                seen.add(row[0])
                print("JOURNAL", row, flush=True)
        out = c.run_lua(LUA).strip()
        print(name, out, flush=True)
        rows = journal_rows(base, prefix)
        suspends = [r for r in rows
                    if r[3].startswith(prefix + "-suspend")
                    and r[4] == 1]
        resumes = [r for r in rows
                   if r[3].startswith(prefix + "-resume")
                   and r[4] == 1]
        # counter value from LUA line
        val = int(out.split()[counter_idx].split("=")[1])
        if suspends and resumes and val < resume_below:
            print(f"ARM {name} OK suspends="
                  f"{[r[0] for r in suspends]} resumes="
                  f"{[r[0] for r in resumes]} counter={val}")
            print(http("POST", "/v1/control/daemon/pause", {}))
            c.run_lua("df.global.pause_state=true")
            return True
    print(f"ARM {name} FAIL timeout")
    print(http("POST", "/v1/control/daemon/pause", {}))
    c.run_lua("df.global.pause_state=true")
    return False


def main():
    c = client()
    print("start tick", tick(c), "journal max", max_id())
    import os
    only = os.environ.get("ARM_ONLY")
    ok1 = True if only == "DRINK" else arm(
        c, "EAT",
        f"local u=df.unit.find({UID}) "
        "u.counters2.hunger_timer=39041 "
        "u.counters2.thirst_timer=1000 "
        "u.counters2.sleepiness_timer=1000",
        "needs:eat", 1, 10000)
    ok2 = True if only == "EAT" else arm(
        c, "DRINK",
        f"local u=df.unit.find({UID}) "
        "u.counters2.thirst_timer=31000 "
        "u.counters2.hunger_timer=1000 "
        "u.counters2.sleepiness_timer=1000",
        "needs:drink", 2, 5000)
    print("PROOF", "OK" if ok1 and ok2 else "FAIL", ok1, ok2)
    return 0 if ok1 and ok2 else 1


if __name__ == "__main__":
    raise SystemExit(main())
