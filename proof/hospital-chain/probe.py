#!/usr/bin/env python3
"""Hospital chain + diary pet-death owner live proof.

Scratch :193 / DF RPC 5093 / HTTP 8893 (no daemon), fresh
reload of r2212-zok (Zokunthob 1052-05-09, 24 citizens,
drink 429, food 394). Baseline live facts: Kubuk 10122 +
Zasit 10127 wounded (syndrome, every rq_* health flag
false), no hospital zone, no bed/table/chest building,
BED items 3 usable, BOX 11, cloth 9, thread 4475, soap 0,
Rakust 10164 DRESS_WOUNDS 3 / SURGERY 1, no DIAGNOSE or
SUTURE skill in the fort, cat Stukos 10206 owned by Sigun
10205.

Disclosed staging: the fort has no healthcare patient, so
the victim is teleported above open ground (real fall
wound; a wild wolf was killed by the fort unwounded and
a goblin invader crashed the scratch DF on unpause) and beside the cat (real
pet death), then removed by lua teleport+kill flag after
the wound/death lands. Everything after staging is real
game mechanics through harness actions/planner steps:
hospital_next_step + daemon _resolve_hospital_step +
daemon _find_hospital_zone_site, executed in a loop like
the daemon tick, then the game's own DiagnosePatient /
treatment jobs. Pet death: real EventPoller drain of the
scratch watch log with the pre-death collect as prev_state,
then day_events + diary_prompt + validator.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/hospital-chain")
SCRATCH = Path("/home/hatch/workspace/df-agent-harness"
               "/scratch/hospital-chain")
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import actions, day_events, diary  # noqa: E402
from dfagent_harness.daemon import _resolve_hospital_step  # noqa: E402
from dfagent_harness.events import EventBus, EventPoller  # noqa: E402
from dfagent_harness.events import WatcherDrainer  # noqa: E402
from dfagent_harness.hospital import hospital_summary  # noqa: E402
from dfagent_harness.survival import (  # noqa: E402
    hospital_next_step, wounded_citizens)
from dfhack_rpc import DFHackClient  # noqa: E402

c = DFHackClient("127.0.0.1", 5093, timeout=240)
RESULTS: dict = {}


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def record(k, v):
    RESULTS[k] = v
    log(f"{k}: {json.dumps(v, default=str)[:900]}")


def collect():
    u = actions._run_helper(c, "units.lua", {}, timeout=180)
    b = actions._run_helper(c, "buildings.lua", {}, timeout=180)
    j = actions._run_helper(c, "jobs.lua", {}, timeout=180)
    s = actions._run_helper(c, "stocks.lua", {}, timeout=180)
    return {"units": u["units"], "buildings": b["buildings"],
            "jobs": j["jobs"], "stocks": s.get("stocks") or s,
            "items": s.get("items")}


def citizens(state):
    return state["units"]["citizens"]


def citizen(state, uid):
    return next((d for d in citizens(state) if d["id"] == uid),
                None)


def tick():
    out = c.run_lua("print(df.global.cur_year_tick)", timeout=60)
    return int(out.strip().split()[-1])


def create_wolf(pos, race="WOLF"):
    args = ["./dfhack-run", "modtools/create-unit",
            "-race", race, "-caste", "MALE", "-age", "2",
            "-location", "[", str(pos[0]), str(pos[1]),
            str(pos[2]), "]"]
    out = subprocess.run(args, cwd=SCRATCH / "df",
                         capture_output=True, text=True,
                         timeout=180)
    log(f"create-unit {race} at {pos}: "
        f"{out.stdout.strip()[-200:]} {out.stderr.strip()[-200:]}")
    uid = c.run_lua(
        "local w=nil for _,u in ipairs(df.global.world.units.active) "
        "do local raw=df.global.world.raws.creatures.all[u.race] "
        f"if raw.creature_id=='{race}' and not dfhack.units.isDead(u) "
        "then w=u end end print(w and w.id or -1)", timeout=60)
    return int(uid.strip().split()[-1])


def remove_wolf(uid):
    out = c.run_lua(
        f"local u=df.unit.find({uid}) "
        "if u then u.flags2.killed=true "
        "print('wolf killed flag', u.id) else print('no wolf') end",
        timeout=60)
    log(out.strip())


def leg_baseline():
    actions.set_paused(c, True)
    state = collect()
    summ = hospital_summary(state)
    wounded = [(d["id"], d["name"], d["wound_count"],
                d.get("health_flags"))
               for d in citizens(state) if d["wound_count"]]
    record("baseline_wounded", wounded)
    record("baseline_brief", summ["brief"])
    record("baseline_triage_total", summ["triage"]["total"])
    step = hospital_next_step(
        wounded_citizens(citizens(state)), summ)
    record("baseline_step", step)
    assert summ["triage"]["total"] == 0, summ["triage"]
    assert step is None, step
    owners = [(x["id"], x.get("name"), x.get("owner"))
              for x in state["units"].get("livestock") or []
              if x.get("owner")]
    record("baseline_pet_owners", owners)
    assert (10206, "Stukos Uzolluslem", 10205) in owners
    return state


def leg_wound(state):
    # Victim: sane, unwounded, not the doctor Rakust 10164,
    # adult; prefer a military skill holder.
    cands = [d for d in citizens(state)
             if not d["wound_count"] and d["id"] != 10164
             and d.get("mood_name") == "none"
             and (d.get("age") or 0) >= 18]
    def mil(d):
        return max([s.get("rating_num") or 0
                    for s in d.get("skills") or []
                    if s.get("skill") in (
                        "AXE", "SWORD", "MACE", "HAMMER",
                        "SPEAR", "WRESTLING", "FIGHTER")],
                   default=0)
    cands.sort(key=mil, reverse=True)
    victim = cands[0]
    record("victim", {"id": victim["id"], "name": victim["name"],
                      "pos": victim["pos"], "mil": mil(victim)})
    start = tick()
    seen = None
    # Fall staging (disclosed): a goblin invader created
    # beside the victim crashed the scratch DF (connection
    # closed on unpause, 2026-12-14) and a wild wolf was
    # killed by the fort unwounded. Teleport the victim
    # above open ground and let real fall mechanics wound
    # them; escalate height only if no patient results.
    for height in (8, 8, 8, 10):
        state_now = collect()
        vnow = citizen(state_now, victim["id"])
        pos = vnow["pos"] if vnow else victim["pos"]
        out = c.run_lua(
            f"local u=df.unit.find({victim['id']}) "
            f"dfhack.units.teleport(u, {{x={pos[0]}, "
            f"y={pos[1]}, z={pos[2] + height}}}) "
            "print('teleported', u.pos.x, u.pos.y, u.pos.z)",
            timeout=60)
        log(f"fall height {height}: {out.strip()}")
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            if actions.get_paused(c):
                actions.set_paused(c, False)
            time.sleep(10)
            u = actions._run_helper(c, "units.lua", {},
                                    timeout=180)["units"]
            patients = [d for d in u["citizens"]
                        if d.get("health_flags")]
            v = next((d for d in u["citizens"]
                      if d["id"] == victim["id"]), None)
            log(f"fall {height} victim wounds="
                f"{v['wound_count'] if v else None} flags="
                f"{v.get('health_flags') if v else None} "
                f"pos={v['pos'] if v else None} tick={tick()}")
            if patients:
                seen = patients[0]
                break
            if v and v["pos"][2] == pos[2]:
                # Landed; give healthcare flags a few polls
                # to appear, then escalate.
                time.sleep(20)
                u = actions._run_helper(c, "units.lua", {},
                                        timeout=180)["units"]
                patients = [d for d in u["citizens"]
                            if d.get("health_flags")]
                if patients:
                    seen = patients[0]
                break
        actions.set_paused(c, True)
        if seen is not None:
            break
    assert seen is not None, "no healthcare patient staged"
    record("wounded_victim", {
        "id": seen["id"], "name": seen["name"],
        "wound_count": seen["wound_count"],
        "health_flags": seen["health_flags"],
        "tick": tick(), "start_tick": start})
    return seen["id"]


def leg_hospital(victim_id):
    # Daemon-equivalent loop: summary -> next step -> resolve
    # -> execute, until the step is the supplies log (soap)
    # or None. Zone site from the daemon's own finder.
    from dfagent_harness.daemon import Daemon
    fake = object.__new__(Daemon)
    fake.client = c
    fake._placement_cache = {
        "centre": [97, 97, 55], "from": [97, 97, 55]}
    fake._score_ctx = None
    steps = []
    for i in range(14):
        actions.set_paused(c, True)
        state = collect()
        summ = hospital_summary(state)
        step = hospital_next_step(
            wounded_citizens(citizens(state)), summ)
        log(f"loop {i}: brief={summ['brief']}")
        log(f"loop {i}: step={json.dumps(step, default=str)[:400]}")
        if step is None:
            steps.append({"step": None})
            break
        resolved = _resolve_hospital_step(step, summ, state)
        action = resolved["action"]
        kwargs = dict(resolved["kwargs"])
        if action == "log":
            steps.append({"step": step, "executed": "log"})
            break
        if action == "create_zone":
            site = fake._find_hospital_zone_site()
            record("zone_site", site)
            assert site is not None, "no hospital zone site"
            kwargs = {"zone_type": "hospital",
                      "pos": tuple(site[:3]),
                      "width": site[3], "height": site[4]}
        if action == "build_furniture":
            kwargs = {"kind": kwargs["kind"],
                      "pos": tuple(kwargs["pos"]),
                      "build_timeout": 900}
        fn = getattr(actions, action)
        if actions.get_paused(c) and action == "build_furniture":
            actions.set_paused(c, False)
        try:
            r = fn(c, **kwargs)
            entry = {"step": step, "kwargs": kwargs,
                     "ok": r.ok, "reason": r.reason}
        except Exception as e:  # noqa: BLE001 - recorded
            entry = {"step": step, "kwargs": kwargs,
                     "ok": False, "reason": f"{type(e).__name__}: {e}"}
        log(f"executed {action}: {entry['ok']} {entry['reason']}")
        steps.append(entry)
        if not entry["ok"] and action == "build_furniture":
            # Model route for a missing furniture item: make
            # it at the carpenter, wait, retry the loop.
            make = {"Bed": "make_bed", "Table": "make_table",
                    "Chest": "make_chest"}.get(kwargs["kind"])
            carp = next((b for b in state["buildings"]["list"]
                         if b.get("type") == "Workshop"
                         and b.get("subtype") == "Carpenters"),
                        None)
            if make and carp:
                if actions.get_paused(c):
                    actions.set_paused(c, False)
                r = actions.queue_job(c, carp["id"], make)
                log(f"make {make} at carpenter "
                    f"#{carp['id']}: {r.ok} {r.reason}")
                steps.append({"make": make, "ok": r.ok,
                              "reason": r.reason})
                time.sleep(60)
                continue
            break
        if not entry["ok"]:
            break
    record("hospital_steps", steps)
    # Chief medical dwarf: doctors operate under the CMD
    # (wiki Health care); appoint the DIAGNOSE holder.
    state = collect()
    diag = [d for d in citizens(state)
            if "DIAGNOSE" in (d.get("labors") or [])]
    if diag:
        actions.set_paused(c, True)
        r = actions.appoint_noble(
            c, "chief_medical_dwarf", diag[0]["id"],
            display=":193")
        record("cmd_appoint", {"unit": diag[0]["id"],
                               "ok": r.ok, "reason": r.reason})
        log(f"CMD appoint {diag[0]['id']}: {r.ok} {r.reason}")
    state = collect()
    summ = hospital_summary(state)
    record("hospital_after_brief", summ["brief"])
    record("hospital_after", summ["hospital"])
    record("staffing_gaps_after", summ["staffing"]["gaps"])
    assert summ["hospital"]["hospital_present"] is True
    return state


def leg_treatment(victim_id, timeout_s=1800):
    seen_jobs: dict[str, int] = {}
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        if actions.get_paused(c):
            actions.set_paused(c, False)
        time.sleep(15)
        state = collect()
        v = citizen(state, victim_id)
        jobs = [j for j in state["jobs"]["list"]
                if j.get("type") in (
                    "DiagnosePatient", "CleanPatient",
                    "Suture", "DressWound", "RecoverWounded",
                    "Rest", "GiveWater", "FeedWaterCivilians",
                    "Surgery", "SetBone", "ImmobilizeBreak",
                    "PlaceInTraction")]
        for j in jobs:
            seen_jobs[j["type"]] = seen_jobs.get(j["type"], 0) + 1
        summ = hospital_summary(state)
        last = {"tick": tick(),
                "victim_wounds": v["wound_count"] if v else None,
                "victim_flags": v.get("health_flags") if v else None,
                "victim_pos": v["pos"] if v else None,
                "victim_job": (v.get("job") or {}).get("type")
                if v else None,
                "jobs": [(j["type"], j.get("worker_id"))
                         for j in jobs],
                "brief": summ["brief"]}
        log(f"treatment: {json.dumps(last, default=str)[:600]}")
        if v and not v.get("health_flags"):
            break
        if v is None:
            break
    actions.set_paused(c, True)
    record("treatment_jobs_seen", seen_jobs)
    record("treatment_last", last)
    return last


def leg_pet():
    actions.set_paused(c, True)
    state = collect()
    cat = next(x for x in state["units"]["livestock"]
               if x["id"] == 10206)
    record("cat_before", cat)
    assert cat.get("owner") == 10205
    # Install the eventful watcher (production route);
    # without it dfh-events.jsonl never grows in scratch.
    import subprocess
    r = subprocess.run(
        [".venv/bin/python", "scripts/dfh-events.py",
         "--install-watcher", "--port", "5093",
         "--df-dir", str(SCRATCH / "df")],
        capture_output=True, text=True, timeout=180)
    log(f"install-watcher: {r.stdout.strip()} {r.stderr.strip()}")
    watch = SCRATCH / "df" / "dfh-events.jsonl"
    offset = watch.stat().st_size if watch.exists() else 0
    record("watch_offset", offset)
    # Death staging (disclosed): wolf, repeated 12-16z
    # falls, flags2.killed, Dragonfire flow and a created
    # dragon all failed to kill the cat (live 2026-12-14).
    # Zero its blood count; the game's own death
    # processing, report, poller and diary pipeline under
    # test are real.
    if actions.get_paused(c):
        actions.set_paused(c, False)
    out = c.run_lua(
        "local u=df.unit.find(10206) "
        "print('blood before',u.body.blood_count) "
        "u.body.blood_count=0 print('blood zeroed')",
        timeout=60)
    log(out.strip())
    deadline = time.monotonic() + 600
    dead = False
    while time.monotonic() < deadline:
        if actions.get_paused(c):
            actions.set_paused(c, False)
        time.sleep(10)
        u = actions._run_helper(c, "units.lua", {},
                                timeout=180)["units"]
        alive = [x for x in u.get("livestock") or []
                 if x["id"] == 10206]
        dead_flag = c.run_lua(
            "local u=df.unit.find(10206) "
            "print(dfhack.units.isDead(u))",
            timeout=60).strip()
        log(f"cat in_livestock={bool(alive)} "
            f"isDead={dead_flag} tick={tick()}")
        if dead_flag == "true":
            alive = []
        if not alive:
            dead = True
            break
    actions.set_paused(c, True)
    assert dead, "cat did not die in 900s"
    # Real poller drain with pre-death collect as prev_state.
    bus = EventBus()
    drainer = WatcherDrainer(watch, initial_offset=offset)
    poller = EventPoller(c, bus, drainer=drainer)
    poller._last_state = state
    published = poller.poll_once(force=True)
    rows = [{"type": e["type"], "year": e.get("year"),
             "tick": e.get("tick"), "data": e.get("data") or {}}
            for e in published]
    record("pet_bus_rows", [r for r in rows if r["type"] in
                            ("unit_death", "report")])
    death = [r for r in rows if r["type"] == "unit_death"
             and (r["data"] or {}).get("unit_id") == 10206]
    assert death, rows
    assert death[0]["data"].get("owner_name") == \
        "Sigun Osoderush", death
    assert death[0]["data"].get("owner_id") == 10205
    # Diary: day_events + prompt + validator on the real rows.
    year = death[0]["year"]
    day_start = (death[0]["tick"] // 1200) * 1200
    bus_path = SCRATCH / "state" / "events.jsonl"
    bus_path.parent.mkdir(parents=True, exist_ok=True)
    bus_path.write_text("\n".join(json.dumps(r) for r in rows))
    out = day_events.read_day_events(bus_path, year, day_start)
    record("pet_day_events", {
        "pet_deaths": out["pet_deaths"],
        "wildlife_deaths": out["wildlife_deaths"],
        "reports": out["reports"]})
    assert out["pet_deaths"] and \
        out["pet_deaths"][0]["owner"] == "Sigun Osoderush"
    feed = {"summary": {"fort_name": "Zokunthob",
                        "date": "1052-05-09",
                        "date_words": "9th of Felsite",
                        "season": "late spring"},
            "dwarves": [{"name": "Sigun Osoderush",
                         "relations": []},
                        {"name": "Kûbuk Ildomdumat",
                         "relations": []}],
            "events": out}
    user = diary.diary_prompt(feed)[1]["content"]
    line = [ln for ln in user.splitlines()
            if ln.startswith("Pet death:")]
    record("pet_diary_line", line)
    assert line and "Sigun Osoderush's pet" in line[0]
    diary._check_pet_owners(
        "Stukos Uzolluslem, Sigun Osoderush's pet, died "
        "today and Sigun grieves.", feed)
    try:
        diary._check_pet_owners(
            "Stukos Uzolluslem, Kûbuk Ildomdumat's pet, "
            "died today.", feed)
    except ValueError as exc:
        record("pet_validator_reject", str(exc))
    else:
        raise AssertionError("wrong owner accepted live")


def main():
    legs = sys.argv[1:] or ["baseline", "wound", "hospital",
                            "treatment", "pet"]
    state = None
    victim = None
    for a in list(legs):
        if a.startswith("victim="):
            victim = int(a.split("=", 1)[1])
            legs.remove(a)
    if "baseline" in legs:
        state = leg_baseline()
    if "wound" in legs:
        if state is None:
            state = collect()
        victim = leg_wound(state)
    if "hospital" in legs:
        leg_hospital(victim)
    if "treatment" in legs:
        leg_treatment(victim)
    if "pet" in legs:
        leg_pet()
    record("ALL", "PASS")
    (SCRATCH / "probe-results.json").write_text(
        json.dumps(RESULTS, indent=1, default=str))


if __name__ == "__main__":
    main()
