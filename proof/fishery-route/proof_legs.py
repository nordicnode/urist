import sys, time
sys.path.insert(0, "src")
from dfhack_rpc import DFHackClient
from dfagent_harness.actions import act
from dfagent_harness.observe import collect
from dfagent_harness.planner import state_summary

c = DFHackClient(port=5025)
def counts():
    return c.run_lua(r'''
local raw,prep=0,0
for _,it in ipairs(df.global.world.items.all) do
  if it:getType()==df.item_type.FISH_RAW then raw=raw+it.stack_size end
  if it:getType()==df.item_type.FISH then prep=prep+it.stack_size end
end
local jobs=0
for _,j in ipairs(df.global.world.jobs.list) do
  if j.job_type==df.job_type.PrepareRawFish then jobs=jobs+1 end
end
print(df.global.cur_year_tick.." raw="..raw.." prepared="..prep.." prepare_jobs="..jobs)
''', timeout=60).strip()

def advance(seconds):
    end = time.time() + seconds
    while time.time() < end:
        c.run_lua("df.global.pause_state=false", timeout=30)
        time.sleep(2)
    c.run_lua("df.global.pause_state=true", timeout=30)

print("start", counts(), flush=True)
# Labor leg: enable FISH on a citizen lacking it (13521).
state = collect(c)
summary = state_summary(state)
cand = [x for x in summary["citizen_list"]
        if "FISH" not in x.get("labors", [])][0]
print("labor candidate", cand["id"], cand["name"], flush=True)
r = act(c, "labor_toggle", unit=cand["id"], labor="FISH", on=True)
print("labor_toggle FISH ok=", r.ok, r.reason, flush=True)

# Explicit prepare leg: wait for raw>0 with no PrepareRawFish
# job queued (the game auto-queues; queue ours in a gap, or
# queue an extra copy beside the auto one — either proves the
# direct job shape lands and completes).
for i in range(10):
    print("poll", counts(), flush=True)
    cur = counts()
    raw = int(cur.split("raw=")[1].split()[0])
    if raw > 0:
        break
    advance(45)
base = int(counts().split("prepared=")[1].split()[0])
r = act(c, "queue_job", building_id=1, job="prepare_raw_fish",
        count=1)
print("queue_job prepare_raw_fish ok=", r.ok, r.reason,
      r.detail, flush=True)
for i in range(10):
    advance(45)
    cur = counts()
    print("after", cur, flush=True)
    if int(cur.split("prepared=")[1].split()[0]) > base:
        break
state = collect(c)
summary = state_summary(state)
print("final eat_now", summary["eat_now"], counts(), flush=True)
