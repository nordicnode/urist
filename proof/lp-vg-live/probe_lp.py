#!/usr/bin/env python3
"""LP-7 + LP-5 live legs on the lp-vg-live scratch fort.

Scratch only: DFHack RPC 5001, clean-base copy lpvg-clean,
Carpenters #7, sole CARPENTER holder is one citizen. Main fort
never touched. Manufactured preconditions are recorded in the
output JSON and PROOF.md; everything measured is real game
state through observe.collect and the exact daemon surfaces
(postcondition.verify; Daemon._diagnose_suspended_jobs journaling
into a probe state dir, diagnoser primed with the T0 collect the
way a daemon tick would see it).

LP-7: queue make_barrel x2, collect before; queue x1 more;
unpause and let a sibling barrel job really complete; pause;
collect after (count net 2 -> 2, new id present). Current
postcondition.verify must pass by identity; the pre-fix module
(git show d90cd23^) on the same before/after must fail.

LP-5: remaining barrel jobs age past the 2400-tick gate while
every citizen's stress_level is manufactured to 100000
(category 0, breaking) so nobody claims them; collect and run
the daemon diagnosis path -> job_stuck journal row naming the
breaking holder. Then stress reset to 0 and the sole CARPENTER
holder is manufactured into a resting patient (current_job =
Rest job struct, wound attempted) -> diagnosis must change to
no_able_worker naming the patient, journaled. Pre-fix
suspended_job.diagnose_job on the same states is the control.
"""
from __future__ import annotations

import importlib.util
import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees/lp-vg-live")
SCRATCH = REPO / "scratch" / "lp-vg-live"
PROBE_STATE = SCRATCH / "probe-state"
DF_PORT = 5001

sys.path.insert(0, str(WT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, postcondition  # noqa: E402
from dfagent_harness.daemon import Daemon, DaemonConfig  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.suspended_job import diagnose_job  # noqa: E402

OUT: dict = {"manufactured": [], "lp7": {}, "lp5": {}}


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def barrel_jobs(state: dict) -> list[dict]:
    return [j for j in state["jobs"]["list"]
            if j.get("reaction") == "MAKE WOODEN BARREL"]


def load_old(module: str):
    src = subprocess.run(
        ["git", "-C", str(WT), "show",
         f"d90cd23^:src/dfagent_harness/{module}.py"],
        capture_output=True, text=True, check=True).stdout
    path = SCRATCH / f"old_{module}.py"
    path.write_text(src)
    spec = importlib.util.spec_from_file_location(
        f"dfagent_harness.old_{module}", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def journal_rows(kind: str) -> list[dict]:
    db = sqlite3.connect(str(PROBE_STATE / "journal.db"))
    rows = db.execute(
        "SELECT id, tick, kind, detail FROM daemon_events "
        "WHERE kind=? ORDER BY id", (kind,)).fetchall()
    db.close()
    return [{"id": r[0], "tick": r[1], "kind": r[2],
             "detail": r[3]} for r in rows]


def main() -> int:
    c = DFHackClient("127.0.0.1", DF_PORT, timeout=30.0)
    c.connect()
    if actions.get_paused(c) is not True:
        raise SystemExit("scratch fort not paused at probe start")
    state = collect(c)
    carp = next(b for b in state["buildings"]["list"]
                if b.get("subtype") == "Carpenters")
    holders = [u for u in state["units"]["citizens"]
               if "CARPENTER" in (u.get("labors") or [])]
    log(f"Carpenters #{carp['id']}, CARPENTER holders "
        f"{[(u['id'], u['name']) for u in holders]}, "
        f"tick {state['status']['year_tick']}")
    OUT["carpenters_id"] = carp["id"]
    OUT["carpenter_holders"] = [
        {"id": u["id"], "name": u["name"]} for u in holders]
    # ---- LP-7: concurrent completion -------------------------
    # Seed two barrel jobs if none exist (a rerun after a failed
    # probe may already carry queued barrels; the shape only
    # needs >=2 before, +1 queued, one sibling completing).
    if len(barrel_jobs(state)) < 2:
        r = actions.queue_job(c, carp["id"], "make_barrel", count=2)
        log(f"queue x2: ok={r.ok} {r.detail}")
    before = collect(c)
    before_ids = [j["id"] for j in barrel_jobs(before)]
    r = actions.queue_job(c, carp["id"], "make_barrel", count=1)
    log(f"queue x1: ok={r.ok} {r.detail}")
    mid = collect(c)
    mid_ids = [j["id"] for j in barrel_jobs(mid)]
    new_id = next(i for i in mid_ids if i not in before_ids)
    log(f"before {before_ids} mid {mid_ids} new {new_id}")
    OUT["lp7"].update({"before_ids": before_ids, "mid_ids": mid_ids,
                       "new_id": new_id,
                       "tick_before": before["status"]["year_tick"]})
    # Let a sibling really complete: unpause, poll jobs only.
    actions.set_paused(c, False)
    t0 = time.monotonic()
    after_ids = mid_ids
    while time.monotonic() - t0 < 900:
        time.sleep(1.0)
        js = collect(c, sections=("jobs", "status"))
        after_ids = [j["id"] for j in barrel_jobs(js)]
        if len(after_ids) <= len(before_ids) and new_id in after_ids:
            break
    actions.set_paused(c, True)
    if actions.get_paused(c) is not True:
        raise SystemExit("pause did not stick after LP-7 advance")
    after = collect(c)
    after_ids = [j["id"] for j in barrel_jobs(after)]
    log(f"after {after_ids} tick {after['status']['year_tick']} "
        f"({time.monotonic() - t0:.0f}s unpaused)")
    OUT["lp7"].update({
        "after_ids": after_ids,
        "tick_after": after["status"]["year_tick"],
        "unpaused_s": round(time.monotonic() - t0, 1),
        "citizens_after": [
            {"id": u["id"], "name": u["name"],
             "job": (u.get("job") or {}).get("type")}
            for u in after["units"]["citizens"]]})
    kwargs = {"building_id": carp["id"], "job": "make_barrel",
              "count": 1}
    verdict = postcondition.verify("queue_job", kwargs, before, after)
    old_pc = load_old("postcondition")
    old_verdict = old_pc.verify("queue_job", kwargs, before, after)
    OUT["lp7"]["verdict"] = {"outcome": verdict.outcome,
                             "reason": verdict.reason}
    OUT["lp7"]["old_verdict"] = {"outcome": old_verdict.outcome,
                                 "reason": old_verdict.reason}
    log(f"LP-7 current: {verdict.outcome}: {verdict.reason}")
    log(f"LP-7 old:     {old_verdict.outcome}: {old_verdict.reason}")

    # ---- LP-5: age remaining barrel jobs under breaking stress
    if PROBE_STATE.exists():
        import shutil
        shutil.rmtree(PROBE_STATE)
    daemon = Daemon(
        config=DaemonConfig(http_port=8779, df_port=DF_PORT,
                            display=":98",
                            df_dir=str(REPO / "scratch"
                                       / "m2-embark" / "df"),
                            loop_paused=True, diary_enabled=False),
        state_dir=PROBE_STATE)
    daemon.client = c
    # Queue a deep barrel backlog so aged jobs remain even if the
    # breaking holder completes some between breakdown bouts.
    r = actions.queue_job(c, carp["id"], "make_barrel", count=6)
    log(f"LP-5 backlog queue x6: ok={r.ok} {r.detail}")
    t0_state = collect(c)
    t0_tick = t0_state["status"]["year_tick"]
    aged_ids = [j["id"] for j in barrel_jobs(t0_state)]
    primed = daemon._suspended_jobs.observe(t0_state)
    log(f"LP-5 T0 tick {t0_tick} barrel jobs {aged_ids} "
        f"primed diagnoses {len(primed)}")
    OUT["lp5"].update({"t0_tick": t0_tick, "aged_job_ids": aged_ids})
    lua = c.run_lua(
        "local n=0 for _,u in ipairs(df.global.world.units.active) do "
        "if dfhack.units.isCitizen(u,true) and not dfhack.units.isDead(u) "
        "then u.status.current_soul.personality.stress_level=100000 "
        "n=n+1 end end print('stressed',n)")
    OUT["manufactured"].append(
        f"all citizens stress_level=100000 via lua: {lua.strip()}")
    log(f"manufactured stress: {lua.strip()}")
    actions.set_paused(c, False)
    t_start = time.monotonic()
    tick = t0_tick
    pauses = 0
    while tick < t0_tick + 2600:
        if time.monotonic() - t_start > 1200:
            raise SystemExit(f"advance stalled at tick {tick}")
        time.sleep(2.0)
        st = collect(c, sections=("status",))["status"]
        tick = st["year_tick"]
        # Announcement auto-pauses (tantrum/melancholy) halt the
        # advance; the probe is the driver, so re-unpause.
        if tick < t0_tick + 2600 and actions.get_paused(c):
            pauses += 1
            actions.set_paused(c, False)
    OUT["lp5"]["advance_auto_pauses"] = pauses
    actions.set_paused(c, True)
    if actions.get_paused(c) is not True:
        raise SystemExit("pause did not stick after LP-5 advance")
    t1_state = collect(c)
    log(f"LP-5 T1 tick {t1_state['status']['year_tick']} "
        f"({time.monotonic() - t_start:.0f}s unpaused) barrel "
        f"{[(j['id'], j.get('suspend')) for j in barrel_jobs(t1_state)]}")
    OUT["lp5"].update({
        "t1_tick": t1_state["status"]["year_tick"],
        "advance_s": round(time.monotonic() - t_start, 1),
        "citizens_t1": [
            {"id": u["id"], "name": u["name"], "idle": u.get("idle"),
             "job": (u.get("job") or {}).get("type"),
             "mood_name": u.get("mood_name"),
             "stress": u.get("stress")}
            for u in t1_state["units"]["citizens"]],
        "barrel_t1": [{"id": j["id"], "suspend": j.get("suspend")}
                      for j in barrel_jobs(t1_state)]})
    # A suspended flag would mask the dwarf-side cause; if the
    # game set it, clear it (recorded manufacture) and re-collect
    # so the aged unassigned shape is what gets diagnosed.
    if any(j.get("suspend") for j in barrel_jobs(t1_state)):
        out = c.run_lua(
            "local n=0 for _,j in ipairs(df.global.world.jobs.list) do "
            "if j.reaction_name=='MAKE WOODEN BARREL' "
            "and j.flags.suspend "
            "then j.flags.suspend=false n=n+1 end end "
            "print('unsuspended',n)")
        OUT["manufactured"].append(
            f"cleared game-set suspend flag on barrel jobs: "
            f"{out.strip()}")
        log(f"manufactured unsuspend: {out.strip()}")
        t1_state = collect(c)
    daemon._diagnose_suspended_jobs(t1_state, [])
    stuck = [d for d in daemon._suspended_jobs.stuck_now()
             if d.get("reaction") == "MAKE WOODEN BARREL"]
    OUT["lp5"]["breaking_diagnoses"] = stuck
    for d in stuck:
        log(f"LP-5 breaking: job {d['job_id']} cause {d['cause']}: "
            f"{d['detail']}")
    old_sj = load_old("suspended_job")
    pending = t1_state["status"]["year_tick"] - t0_tick
    OUT["lp5"]["old_breaking"] = [
        old_sj.diagnose_job(j, t1_state, pending)
        for j in barrel_jobs(t1_state)]
    for d in OUT["lp5"]["old_breaking"]:
        if d:
            log(f"LP-5 old (breaking state): job {d['job_id']} "
                f"cause {d['cause']}")

    # ---- LP-5 patient leg ------------------------------------
    lua = c.run_lua(
        "local n=0 for _,u in ipairs(df.global.world.units.active) do "
        "if dfhack.units.isCitizen(u,true) and not dfhack.units.isDead(u) "
        "then u.status.current_soul.personality.stress_level=0 "
        "n=n+1 end end print('reset',n)")
    OUT["manufactured"].append(
        f"all citizens stress_level reset to 0 via lua: {lua.strip()}")
    log(f"manufactured stress reset: {lua.strip()}")
    state = collect(c)
    holders = [u for u in state["units"]["citizens"]
               if "CARPENTER" in (u.get("labors") or [])]
    patient = next((u for u in holders
                    if u.get("mood_name") in (None, "none")), None)
    if patient is None:
        # Every holder went insane under the stress manufacture:
        # move CARPENTER to a sane citizen (harness labor_toggle)
        # so the patient shape is sane-resting, as LP-5 names it.
        sane = next(u for u in state["units"]["citizens"]
                    if u.get("mood_name") in (None, "none"))
        for u in holders:
            actions.labor_toggle(c, u["id"], "CARPENTER", False)
        actions.labor_toggle(c, sane["id"], "CARPENTER", True)
        OUT["manufactured"].append(
            f"CARPENTER moved from insane holders "
            f"{[u['id'] for u in holders]} to sane citizen "
            f"{sane['id']} via labor_toggle")
        patient = sane
        state = collect(c)
    log(f"patient: {patient['id']} {patient['name']} "
        f"mood {patient.get('mood_name')}")
    OUT["lp5"]["patient"] = {"id": patient["id"],
                             "name": patient["name"]}
    lua = c.run_lua(
        f"local u=df.unit.find({patient['id']}) "
        "local job=df.job:new() "
        "job.job_type=df.job_type.Rest "
        "job.id=df.global.job_next_id "
        "df.global.job_next_id=df.global.job_next_id+1 "
        "job.pos.x, job.pos.y, job.pos.z = u.pos.x, u.pos.y, u.pos.z "
        "u.job.current_job=job "
        "local wok, werr = pcall(function() "
        "local w=df.unit_wound:new() w.id=999001 "
        "u.body.wounds:insert('#', w) end) "
        "print('rest job', job.id, 'wound', wok, werr)")
    OUT["manufactured"].append(
        f"patient current_job=Rest struct (+wound attempt) via "
        f"lua: {lua.strip()}")
    log(f"manufactured Rest: {lua.strip()}")
    t2_state = collect(c)
    pat = next(u for u in t2_state["units"]["citizens"]
               if u["id"] == patient["id"])
    OUT["lp5"]["patient_t2"] = {
        "id": pat["id"], "name": pat["name"], "idle": pat.get("idle"),
        "job": pat.get("job"), "wound_count": pat.get("wound_count"),
        "stress": pat.get("stress"), "mood_name": pat.get("mood_name")}
    log(f"patient collect: job={pat.get('job')} "
        f"wounds={pat.get('wound_count')} stress={pat.get('stress')}")
    daemon._diagnose_suspended_jobs(t2_state, [])
    stuck = [d for d in daemon._suspended_jobs.stuck_now()
             if d.get("reaction") == "MAKE WOODEN BARREL"]
    OUT["lp5"]["patient_diagnoses"] = stuck
    for d in stuck:
        log(f"LP-5 patient: job {d['job_id']} cause {d['cause']}: "
            f"{d['detail']}")
    OUT["lp5"]["old_patient"] = [
        old_sj.diagnose_job(j, t2_state, pending)
        for j in barrel_jobs(t2_state)]
    OUT["lp5"]["current_patient_direct"] = [
        diagnose_job(j, t2_state, pending)
        for j in barrel_jobs(t2_state)]
    for d in OUT["lp5"]["old_patient"]:
        if d:
            log(f"LP-5 old (patient state): job {d['job_id']} "
                f"cause {d['cause']}: {d['detail']}")
    OUT["lp5"]["journal_job_stuck"] = journal_rows("job_stuck")
    for row in OUT["lp5"]["journal_job_stuck"]:
        if "BARREL" in (row["detail"] or ""):
            log(f"journal job_stuck #{row['id']} tick {row['tick']}: "
                f"{row['detail']}")
    # Cleanup manufacture: drop the Rest struct.
    c.run_lua(f"local u=df.unit.find({patient['id']}) "
              "u.job.current_job=nil print('rest cleared')")
    OUT["manufactured"].append("patient Rest struct removed after leg")
    (SCRATCH / "lp-probe.json").write_text(
        json.dumps(OUT, indent=2, default=str))
    log("wrote lp-probe.json")
    c.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
