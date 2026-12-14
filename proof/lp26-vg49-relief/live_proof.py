#!/usr/bin/env python
"""LP-26/VG-49 live proof: labor strip + holder exclusion.

Scratch stack :180 / RPC 5080 (bringup.py), clean base.
Staging (disclosed): two citizens' stress_level set to
100000 (category 0, the VG-49 Logem state) and their labors
set to the Logem shape; HERBALIST removed from everyone
else. Everything after staging is harness decide()/act()
plus the game's own job claiming.

Legs:
1. decide() emits needs:labor-strip decisions for the
   breaking dwarves (non-relief labors only).
2. Executing them via act() strips the labors (read back
   from collect); relief labor COOK stays.
3. Holder exclusion: with GatherPlants jobs waiting and
   the only HERBALIST holders breaking, idle_hands_step
   toggles HERBALIST on an able idle dwarf, who then claims
   a GatherPlants job in-game.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees/lp26-vg49-relief")
sys.path.insert(0, str(WT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, dialogs, idle  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.planner import _summary, decide  # noqa: E402

BREAKING = (5411, 5407)  # zulban, äs on the clean base


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def citizen(state, cid):
    for c in state["units"]["citizens"]:
        if c["id"] == cid:
            return c
    raise SystemExit(f"citizen {cid} not in collect")


def main():
    c = DFHackClient("127.0.0.1", 5080, timeout=60.0)
    state = collect(c)
    log(f"loaded tick={state['status'].get('tick')} "
        f"citizens={len(state['units']['citizens'])}")
    for cid in BREAKING:
        log(f" {cid} {citizen(state, cid)['name']} "
            f"stress={citizen(state, cid).get('stress')} "
            f"labors={citizen(state, cid).get('labors')}")

    # Staging: category-0 stress + Logem labor shape on the
    # two breaking dwarves; HERBALIST off everyone else.
    print(c.run_lua(r'''
for i,u in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(u) then
    if u.id==5411 or u.id==5407 then
      u.status.current_soul.personality.stress_level=100000
      for k,v in pairs(u.status.labors) do
        u.status.labors[k]=false
      end
      u.status.labors.BREWER=true
      u.status.labors.HERBALIST=true
      u.status.labors.PLANT=true
      u.status.labors.COOK=true
    else
      u.status.labors.HERBALIST=false
    end
  end
end
print("staged: 5411+5407 stress 100000, labors "
  .."BREWER/HERBALIST/PLANT/COOK; HERBALIST off others")
'''))
    state = collect(c)
    for cid in BREAKING:
        cit = citizen(state, cid)
        log(f" staged {cid} stress={cit.get('stress')} "
            f"labors={cit.get('labors')}")
        assert cit["stress"]["category"] == 0, cit["stress"]

    # Leg 3 setup first (before stripping HERBALIST):
    # designate a gather box so GatherPlants jobs wait.
    r = actions.act(c, "designate_gather",
                    box=[90, 90, 175, 110, 105, 175], mark=True)
    log(f"designate_gather ok={r.ok} {r.reason}")
    # No unpause yet: staged stress level alone does not
    # reproduce VG-49 wandering (a staged category-0 dwarf
    # claimed GatherPlants within seconds in the first run);
    # the holder leg reads the paused summary, where every
    # citizen is idle and mass idleness holds.
    # Staging: suspend the Drink/Fish jobs so mass idleness
    # holds on the 7-dwarf base (3 idle workable otherwise,
    # below idle.IDLE_MIN_ADULTS=5).
    state = collect(c)
    for cit in state["units"]["citizens"]:
        job = cit.get("job") or {}
        if job.get("type") in ("Drink2", "Fish") \
                and isinstance(job.get("id"), int):
            r = actions.act(c, "suspend_job", job_id=job["id"])
            log(f"suspend {job['type']} #{job['id']}: "
                f"ok={r.ok} {r.reason}")
    state = collect(c)
    summary = _summary(state)
    log(f"mass_idleness={idle.mass_idleness(summary['citizen_list'])}")
    gather_jobs = [j for j in summary["jobs"]
                   if j.get("type") == "GatherPlants"]
    log(f"waiting GatherPlants jobs: {len(gather_jobs)}")
    step = idle.idle_hands_step(summary)
    log(f"idle_hands_step: {step}")
    assert step is not None, "idle hands silent (holder bug)"
    assert step["kwargs"]["labor"] == "HERBALIST", step
    assert step["kwargs"]["unit"] not in BREAKING, step
    able_id = step["kwargs"]["unit"]
    r = actions.act(c, step["action"], **step["kwargs"])
    log(f"toggle HERBALIST on {able_id}: ok={r.ok} {r.reason}")
    assert r.ok

    # Legs 1-2: decide emits strips; execute until silent.
    stripped = []
    for tick in range(12):
        state = collect(c)
        decisions = decide(state)
        strips = [d for d in decisions
                  if d.goal_key.startswith("needs:labor-strip:")]
        log(f"decide tick {tick}: strips="
            f"{[d.goal_key for d in strips]}")
        if not strips:
            break
        for d in strips:
            r = actions.act(c, d.action, **d.kwargs)
            log(f" {d.goal_key}: ok={r.ok} {r.reason}")
            assert r.ok, r.reason
            stripped.append(d.goal_key)
    state = collect(c)
    for cid in BREAKING:
        cit = citizen(state, cid)
        log(f" after strip {cid} labors={cit.get('labors')}")
        assert cit["labors"] == ["COOK"], cit["labors"]
    log(f"stripped: {stripped}")
    assert len(stripped) == 6, stripped  # 2 dwarves x 3 labors

    # Leg 3 completion: able dwarf claims GatherPlants.
    claimed = None
    for i in range(10):
        try:
            dialogs.dismiss_current(c)
        except Exception:
            pass
        actions.set_paused(c, False, send_space=False)
        time.sleep(6)
        actions.set_paused(c, True, send_space=False)
        state = collect(c)
        cit = citizen(state, able_id)
        job = cit.get("job") or {}
        log(f" watch {i}: able {able_id} job={job} "
            f"pos={cit.get('pos')}")
        if job.get("type") == "GatherPlants":
            claimed = job
            break
    assert claimed is not None, "able dwarf never claimed gather"
    log(f"PROOF-OK able dwarf {able_id} claimed {claimed}; "
        f"breaking labors stripped to COOK only")
    c.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
