"""One-brew experiment: does a brew get WORKED or CANCELLED on a
backup? Queues 1 brew at still #25, unpauses, polls jobs+units
every 20 s, logs the brewers' jobs and the brew's fate. Read-only
except the single queued brew; pauses at the end."""
import sys
import time

sys.path.insert(0, "/home/mikey/urist-worktrees/stuck-brew-jobs/proof/stuck-brew-jobs")
sys.path.insert(0, "/home/mikey/urist-worktrees/stuck-brew-jobs/src")
import prove_brew
from dfagent_harness import actions, observe

rf = prove_brew._load_code("worktree")
client, _pids = prove_brew.ensure_stack(rf)
state, brewers = prove_brew._verify_fort(
    client, sections=prove_brew.DIAG_SECTIONS)
print("brewers:", brewers, flush=True)
res = actions.queue_job(client, building_id=prove_brew.STILL_ID,
                        job="brew", count=1)
assert res.ok, res.reason
job_id = list(res.detail["job_ids"])[0]
print(f"queued 1 brew: job {job_id}", flush=True)
actions.set_paused(client, False)
for i in range(10):
    time.sleep(20)
    st = observe.collect(client, sections=("status", "jobs", "units"))
    tick = (st.get("status") or {}).get("year_tick")
    jobs = (st.get("jobs") or {}).get("jobs") or []
    listed = any(j.get("id") == job_id for j in jobs)
    line = f"poll {i} tick {tick}: brew listed={listed}"
    for u in (st.get("units") or {}).get("citizens") or []:
        if u.get("id") in brewers:
            j = u.get("job") or {}
            line += (f" | {u.get('name')} idle={u.get('idle')} "
                     f"job={j.get('type')}:{j.get('id')}")
    print(line, flush=True)
    if not listed:
        print(f"brew {job_id} left the jobs list at tick {tick}",
              flush=True)
        break
st = observe.collect(client, sections=("status", "reports"))
reps = (st.get("reports") or {}).get("reports") or []
for r in reps:
    t = r.get("text") or ""
    if "rew" in t:
        print(r.get("time"), "|", t[:150], flush=True)
actions.set_paused(client, True)
print("done", flush=True)
