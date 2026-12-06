#!/usr/bin/env python3
"""Before/after live proof for rule-1e2-per-kind-able-check.

Same pristine 337-04-08 scratch fort, own display :107 / RPC
5007 / daemon 8792 / state dir (never the live daemon 8766 or
live fort S2). The daemon is used only for health + verified
sites, then STOPPED: its GUARD 4 re-pauses the game while the
loop is paused, and the game-running phases need the game free.

Two mapped kinds pending at once — clothier (sole
CLOTHESMAKER holder Bembul #13525) and carpenter (sole
CARPENTER holder Kib #13524, census.json, live 2026-12-06) —
the known corner the union code got wrong: an idle holder of
the OTHER kind counted as able and blocked the suspend, and a
holder of the other kind could be suspended for a job he
cannot take. (Mason was the first choice, but the pristine
fort has 0 accessible boulders — probe_material BOULDER 0,
WOOD 199, live 2026-12-06 — so a mason's workshop cannot be
placed there without digging stone first; carpenter builds
from WOOD, which is plentiful.)

Phase 1 — clothier busy, carpenter idle: HERBALIST on Bembul
+ gather boxes so he is busy on suspendable GatherPlants
jobs; PAUSE; place BOTH workshops while paused (the same
act_build.lua placement build_workshop uses, minus its
wait/unpause — while paused no idle dwarf can claim either
job, so both constructions are pending in one frozen live
state). On that frozen state BASE (36f178b, union) must be
silent and FIXED must fire exactly one suspend — Bembul's
gather job, for the clothier only. Then unpause, execute the
suspend live, and watch Bembul take the clothier's
ConstructBuilding job while Kib takes the carpenter's on his
own (no suspend for him — the per-kind idle gate). The poll
loop then waits until both constructions clear and executes
the FIXED resume decisions live (VG-35).
Phase 2 — mirror after a pristine reload: HERBALIST on Kib,
carpenter busy, clothier idle; BASE silent, FIXED suspends
Kib only; execute, Kib takes the carpenter's construction
while Bembul takes the clothier's.

Run 2 (2026-12-06) did NOT discriminate: at the phase-1
firing poll Kib was on StoreItemInBag — a NON-suspendable
job, not idle — so BASE and FIXED both fired the same single
suspend (Bembul's GatherPlants #13526, tick 120067).
Lesson 1: the firing state needs the idle holder actually
IDLE, so run 3 waits for the conjunction (busy holder on a
suspendable job AND idle holder idle) and re-checks it frozen
after pausing, retrying up to 3 times. Lesson 2: Kib claimed
the carpenter's construction and built it to stage 3
between two take polls, so job-only take detection missed
him; run 3 also counts a placed workshop reaching
construction_stage >= 1 as the holder having taken it
(only that kind's holder can work it).
Lesson 3: Bembul DID take the clothier's construction
(worker 13525, live probe tick 134658) after the run was
stopped — the events happen; the detection was the gap.

Run 3 (2026-12-06) DID discriminate phase 1: frozen tick
120234, clothier job 13669 + carpenter job 13670 pending,
Bembul on GatherPlants #13519, Kib idle — BASE silent [],
FIXED exactly one suspend (#13519, Bembul). Live: suspend
executed, Kib took the carpenter's job 13670 at tick
120244, VG-35 re-suspension fired 6 times on Bembul's new
gathers. Then the script crashed on a VG-26 stale re-suspend
(job #13741 finished between decision and action) — run 4
wraps suspend/resume executions in a stale-skip and stops
topping up gather boxes in the take loop, so the busy holder
runs out of nearby gathers and takes his construction.

Run 4 (2026-12-06) passed phase 1 end to end: frozen tick
120217, clothier job 13680 + carpenter job 13681 pending,
Bembul on GatherPlants #13547, Kib idle — BASE silent [],
FIXED one suspend (#13547, Bembul). Live: suspend executed,
Kib took the carpenter's job 13681 at tick 121332, Bembul
took the clothier's job 13680 at tick 123398, both cleared,
no re-suspension needed. Phase 2 failed at placement: the
clothier site (100,96,65) was blocked by a unit standing at
(100,97) while paused. Run 5 falls back to the daemon's
other verified workshop sites when the primary site is busy.

Logs JSONL to verify.jsonl, the firing states to
state-firing-phase1.json / state-firing-phase2.json, summary
to verify-summary.json.

Usage (on Mikey's machine, from the worktree, scratch DF +
daemon up, loop paused):
  /home/mikey/urist/.venv/bin/python \
    proof/rule-1e2-per-kind-able-check/verify.py
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions, observe  # noqa: E402
from dfagent_harness.actions import WORKSHOP_CATALOG  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness.planner import state_summary  # noqa: E402
from dfagent_harness.survival import (  # noqa: E402
    EAT_SUSPENDABLE_JOBS, _workshop_at_center,
    construction_boundary_actions as fixed_cba,
    pending_workshop_constructions)

RPC_PORT = 5007
DAEMON = "http://127.0.0.1:8792"
STATE_DIR = Path(
    "/home/mikey/urist/scratch/rule-1e2-per-kind-able-check/state")
OUT = HERE / "verify.jsonl"
SUMMARY = HERE / "verify-summary.json"
BASE_PATH = HERE / "survival_base_36f178b.py"
BEMBUL = 13525
KIB = 13524
CLOTHIER_SITE = (100, 96, 65)
CARPENTER_SITE = (109, 88, 65)
# Rotating gather boxes (z=65 surface, 61x61): one box holds
# ~120 GatherPlants jobs. The queue drains fast, so the wait
# loop tops it up from a FRESH box whenever it runs low —
# never re-marking one box (re-marks duplicate jobs, VG-35).
GATHER_BOXES = [(40, 40, 65, 100, 100, 65),
                (100, 40, 65, 160, 100, 65),
                (40, 100, 65, 100, 160, 65),
                (100, 100, 65, 160, 160, 65),
                (85, 85, 65, 115, 115, 65)]


def log(obj: dict) -> None:
    obj["t_wall"] = time.time()
    with OUT.open("a") as f:
        f.write(json.dumps(obj, default=str) + "\n")
    print(json.dumps(obj, default=str)[:600], flush=True)


def req(method: str, path: str, body: dict | None = None,
        timeout: float = 120.0) -> dict:
    token = (STATE_DIR / "token").read_text().strip()
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(
        DAEMON + path, data=data, method=method,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.loads(resp.read())


def load_base_cba():
    subprocess.run(
        ["git", "show",
         "36f178b:src/dfagent_harness/survival.py"],
        cwd=str(WORKTREE), stdout=BASE_PATH.open("wb"), check=True)
    spec = importlib.util.spec_from_file_location(
        "dfagent_harness.survival_base", str(BASE_PATH))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "dfagent_harness"
    sys.modules["dfagent_harness.survival_base"] = mod
    spec.loader.exec_module(mod)
    return mod.construction_boundary_actions


BASE_CBA = load_base_cba()


def collect(client: DFHackClient) -> dict:
    try:
        state = observe.collect(
            client, sections=("status", "units", "jobs", "buildings"),
            timeout=120.0)
    except Exception:  # noqa: BLE001 - one retry, fresh client
        time.sleep(5)
        fresh = DFHackClient(port=RPC_PORT, timeout=30.0)
        state = observe.collect(
            fresh, sections=("status", "units", "jobs", "buildings"),
            timeout=120.0)
    return state_summary(state)


def evaluate(client: DFHackClient,
             suspended_map: dict | None = None) -> dict:
    """One poll: the live state + BASE vs FIXED decisions on it."""
    s = collect(client)
    citizens = s["citizen_list"]
    jobs = s["jobs"]
    buildings = s["buildings"]
    pending = pending_workshop_constructions(citizens, jobs,
                                             buildings)
    pend_info = []
    for job in pending:
        b = _workshop_at_center(buildings, job.get("pos"))
        pend_info.append({
            "job_id": job.get("id"),
            "pos": list(job.get("pos") or []),
            "subtype": b.get("subtype") if b else None,
            "building_id": b.get("id") if b else None,
            "stage": b.get("construction_stage") if b else None})
    holders = {}
    for uid in (BEMBUL, KIB):
        c = next((x for x in citizens if x.get("id") == uid), None)
        job = c.get("job") if c is not None else None
        holders[str(uid)] = {
            "name": c.get("name") if c else None,
            "job": job.get("type") if isinstance(job, dict) else None,
            "job_id": job.get("id") if isinstance(job, dict) else None,
            "labors": c.get("labors") if c else None}
    base = BASE_CBA(citizens, jobs, buildings,
                    construction_suspended=suspended_map)
    fixed = fixed_cba(citizens, jobs, buildings,
                      construction_suspended=suspended_map)
    # Workshop construction stages, by building id: a placed
    # workshop at stage >= 1 was worked on by its kind's holder
    # (only a holder can claim that construction), so stage is
    # the fallback take detector when a claim+build completes
    # between two polls (run 2: Kib's carpenter hit stage 3
    # unseen by job-only detection).
    workshops = {}
    for b in buildings:
        if not isinstance(b, dict) or "construction_stage" not in b:
            continue
        workshops[b.get("id")] = {
            "subtype": b.get("subtype"),
            "stage": b.get("construction_stage"),
            "jobs": b.get("jobs")}
    return {
        "tick": s.get("tick"),
        "paused": s.get("paused"),
        "citizens": len(citizens),
        "idle_all": sum(1 for c in citizens
                        if c.get("job") is None),
        "holders": holders,
        "pending": pend_info,
        "workshops": workshops,
        "gp_unassigned": sum(
            1 for j in jobs
            if isinstance(j, dict)
            and j.get("type") == "GatherPlants"
            and not j.get("worker")),
        "base": [{"action": d["action"], "kwargs": d["kwargs"],
                  "goal_key": d["goal_key"]} for d in base],
        "fixed": [{"action": d["action"], "kwargs": d["kwargs"],
                   "goal_key": d["goal_key"]} for d in fixed],
        "fixed_reasons": [d["reason"] for d in fixed],
    }


def ensure_running(client: DFHackClient, phase: str) -> None:
    """Watchdog: a citizen death announcement pauses the game;
    if the game is paused while it should be running, unpause
    it and log the re-pause."""
    try:
        if actions.get_paused(client):
            actions.set_paused(client, False)
            log({"phase": phase, "step": "re_unpaused",
                 "note": "game was paused mid-phase (likely a "
                         "death announcement); unpaused again"})
    except Exception as exc:  # noqa: BLE001 - next poll retries
        log({"phase": phase, "step": "re_unpause_failed",
             "error": str(exc)[:200]})


def designate_next_box(client: DFHackClient, phase: str,
                       used: list) -> bool:
    """Designate the next fresh gather box; False when none left."""
    for box in GATHER_BOXES:
        if list(box) in used:
            continue
        try:
            g = actions.designate_gather(client, box)
            used.append(list(box))
            log({"phase": phase, "step": "designate_gather",
                 "box": list(box), "ok": g.ok,
                 "reason": (g.reason or "")[:200]})
            return True
        except Exception as exc:  # noqa: BLE001 - try next box
            log({"phase": phase, "step": "designate_gather",
                 "box": list(box), "failed": str(exc)[:200]})
    return False


def setup_work(client: DFHackClient, phase: str, uid: int,
               used_boxes: list) -> None:
    """HERBALIST on the busy holder + first gather box, unpause."""
    r = actions.labor_toggle(client, uid, "HERBALIST", True)
    log({"phase": phase, "step": "labor_toggle",
         "unit": uid, "ok": r.ok, "reason": r.reason[:200],
         "labors_after": (r.after or {}).get("labors")})
    assert r.ok, "labor_toggle failed"
    assert "HERBALIST" in ((r.after or {}).get("labors") or []), \
        "HERBALIST did not stick"
    assert designate_next_box(client, phase, used_boxes), \
        "no gather box had shrubs"
    actions.set_paused(client, False)
    assert not actions.get_paused(client), "unpause did not stick"
    log({"phase": phase, "step": "unpaused"})


def wait_holder_busy(client: DFHackClient, phase: str, uid: int,
                     used_boxes: list,
                     cap_s: float = 600.0) -> dict:
    t0 = time.monotonic()
    while time.monotonic() - t0 < cap_s:
        ensure_running(client, phase)
        ev = evaluate(client, {})
        ev["phase"] = phase
        ev["step"] = "wait_holder_busy"
        log(ev)
        if ev["holders"][str(uid)]["job"] in EAT_SUSPENDABLE_JOBS:
            return ev
        if ev["gp_unassigned"] < 40:
            designate_next_box(client, phase, used_boxes)
        time.sleep(5)
    raise RuntimeError(f"{phase}: holder {uid} never took a "
                       f"suspendable job in {cap_s:.0f}s")


def wait_conjunction(client: DFHackClient, phase: str,
                     busy_uid: int, idle_uid: int,
                     used_boxes: list,
                     cap_s: float = 600.0) -> dict:
    """Wait until the busy holder is on a suspendable job AND
    the idle holder is idle at the same poll — the frozen
    firing state only discriminates BASE vs FIXED in that
    conjunction (run 2: Kib was mid-StoreItemInBag, a
    non-suspendable job, so both rules fired identically)."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < cap_s:
        ensure_running(client, phase)
        ev = evaluate(client, {})
        ev["phase"] = phase
        ev["step"] = "wait_conjunction"
        log(ev)
        bh = ev["holders"][str(busy_uid)]
        ih = ev["holders"][str(idle_uid)]
        if (bh["job"] in EAT_SUSPENDABLE_JOBS
                and ih["job"] is None):
            return ev
        if ev["gp_unassigned"] < 40:
            designate_next_box(client, phase, used_boxes)
        time.sleep(5)
    raise RuntimeError(
        f"{phase}: busy {busy_uid} + idle {idle_uid} "
        f"conjunction never held in {cap_s:.0f}s")


def place_workshop_paused(
        client: DFHackClient, kind: str,
        positions: list[tuple[int, int, int]]) -> tuple[int, tuple]:
    """Place a workshop while the game is paused, using the same
    pre-placement steps build_workshop runs (site probe,
    material probe, own-labor fail-fast, act_build.lua) but
    without its wait/unpause: the ConstructBuilding job appears
    while paused, so no idle dwarf can claim it before the
    firing state is collected. Tries each candidate position
    in order — a dwarf standing on the primary site while
    paused cannot move, so a busy site is skipped for the next
    verified site (run 4 phase 2: clothier site blocked by a
    unit at 100,97). Returns (building id, position used)."""
    spec = WORKSHOP_CATALOG[kind]
    width, height = spec["width"], spec["height"]
    mat = None
    for mat_type in spec.get("materials") or [spec["material"]]:
        probe = actions._run_helper(
            client, "probe_material.lua", {"item_type": mat_type},
            timeout=30.0)
        assert probe.get("ok", False), \
            f"material read-back failed: {probe}"
        if probe.get("accessible", 0) >= 1:
            mat = probe
            break
    assert mat is not None, f"no accessible material for {kind}"
    actions._fail_fast_no_construction_labor(client, kind,
                                             timeout=30.0)
    for pos in positions:
        site = actions._run_helper(
            client, "probe_site.lua",
            {"x": pos[0], "y": pos[1], "z": pos[2],
             "width": width, "height": height,
             "from_x": None, "from_y": None, "from_z": None},
            timeout=30.0)
        assert site.get("ok", False), \
            f"site read-back failed: {site}"
        if not site.get("free", False):
            log({"step": "site_busy_skipped", "kind": kind,
                 "pos": list(pos),
                 "problems": site.get("problems")})
            continue
        out = actions._helper_or_fail(
            client, "act_build.lua",
            {"type": spec["type"], "subtype": spec["subtype"],
             "x": pos[0], "y": pos[1], "z": pos[2],
             "width": width, "height": height,
             "mat_type": mat.get("mat_type"),
             "mat_index": mat.get("mat_index")},
            timeout=30.0)
        building_id = out["id"]
        after = actions._read_section(client, "buildings",
                                      timeout=30.0)
        placed = next((b for b in after.get("list") or []
                       if b.get("id") == building_id), None)
        assert placed is not None, \
            f"workshop #{building_id} placed but not found on re-read"
        placed_mat = actions._run_helper(
            client, "probe_bldg_mat.lua",
            {"building_id": building_id},
            timeout=30.0)
        log({"step": "placed_paused", "kind": kind,
             "building_id": building_id, "pos": list(pos),
             "mat": placed_mat.get("mat_name"),
             "mat_type": mat.get("mat_type")})
        return building_id, pos
    raise AssertionError(
        f"no free site for {kind} among {positions}")


def run_phase(client: DFHackClient, phase: str, busy_uid: int,
              busy_kind: str, busy_site: tuple[int, int, int],
              idle_uid: int, idle_kind: str,
              idle_site: tuple[int, int, int],
              extra_sites: list[tuple[int, int, int]] | None = None
              ) -> dict:
    """One mirror phase. Returns its summary dict."""
    summary: dict = {"busy_uid": busy_uid, "busy_kind": busy_kind,
                     "idle_uid": idle_uid, "idle_kind": idle_kind}
    used_boxes: list = []
    setup_work(client, phase, busy_uid, used_boxes)
    wait_holder_busy(client, phase, busy_uid, used_boxes)
    # PAUSE, then place BOTH kinds while paused: no idle dwarf
    # can claim either job until the game runs again, so both
    # constructions are pending in one frozen live state.
    # The conjunction must still hold in the frozen state
    # (the busy holder can finish his job between the last
    # running poll and the pause), so re-check frozen and
    # retry up to 3 times.
    for attempt in range(3):
        wait_conjunction(client, phase, busy_uid, idle_uid,
                         used_boxes)
        assert actions.set_paused(client, True), "pause failed"
        assert actions.get_paused(client), "pause did not stick"
        frozen = evaluate(client, {})
        frozen["phase"] = phase
        frozen["step"] = "frozen_check"
        log(frozen)
        fbh = frozen["holders"][str(busy_uid)]
        fih = frozen["holders"][str(idle_uid)]
        if (fbh["job"] in EAT_SUSPENDABLE_JOBS
                and fih["job"] is None):
            break
        log({"phase": phase, "step": "frozen_check_retry",
             "attempt": attempt, "busy_job": fbh["job"],
             "idle_job": fih["job"]})
        actions.set_paused(client, False)
    else:
        raise RuntimeError(
            f"{phase}: conjunction never held frozen after 3 tries")
    log({"phase": phase, "step": "paused_for_placements"})
    # Candidate positions: the primary site first, then the
    # daemon's other verified workshop sites (a dwarf standing
    # on the primary site while paused cannot move — run 4).
    # The second placement must not reuse the first's position.
    extra = [s for s in (extra_sites or [])
             if s != busy_site and s != idle_site]
    busy_bid, busy_pos = place_workshop_paused(
        client, busy_kind, [busy_site] + extra)
    idle_bid, idle_pos = place_workshop_paused(
        client, idle_kind,
        [idle_site] + [s for s in extra if s != busy_pos])
    summary["busy_pos"] = list(busy_pos)
    summary["idle_pos"] = list(idle_pos)
    log({"phase": phase, "step": "both_kinds_placed_paused",
         "busy_building_id": busy_bid, "idle_building_id": idle_bid})
    ev = evaluate(client, {})
    ev["phase"] = phase
    ev["step"] = "firing_poll_paused"
    log(ev)
    (HERE / f"state-firing-{phase}.json").write_text(
        json.dumps({"tick": ev["tick"], "pending": ev["pending"],
                    "holders": ev["holders"],
                    "idle_holder_idle": (
                        ev["holders"][str(idle_uid)]["job"] is None),
                    "base": ev["base"], "fixed": ev["fixed"],
                    "fixed_reasons": ev["fixed_reasons"]},
                   indent=2) + "\n")
    summary["firing"] = ev
    summary["idle_holder_idle"] = (
        ev["holders"][str(idle_uid)]["job"] is None)
    summary["base_silent"] = ev["base"] == []
    summary["fixed_fired"] = len(ev["fixed"]) == 1 and ev["fixed"][0][
        "action"] == "suspend_job" and ev["fixed"][0]["kwargs"][
        "unit"] == busy_uid
    # Unpause, execute the FIXED suspend live, then poll until
    # the busy holder has taken his kind's construction, the
    # idle holder has taken his own, and both constructions
    # have cleared — executing fresh FIXED suspends (VG-35
    # re-suspension) and resumes (VG-35) as they appear.
    # A suspend/resume can go stale (VG-26 race: the job
    # finished between the decision and the action) — log it
    # and move on; the next poll re-decides from fresh state.
    # (Run 3 crashed here on a stale re-suspend of #13741.)
    actions.set_paused(client, False)
    assert not actions.get_paused(client), "unpause did not stick"
    executed: set[int] = set()
    suspended: set[int] = set()
    resumed: list[int] = []
    for d in ev["fixed"]:
        if d["action"] != "suspend_job":
            continue
        jid = d["kwargs"]["job_id"]
        try:
            r = actions.suspend_job(client, jid, d["kwargs"]["unit"])
        except actions._Fail as exc:  # noqa: SLF001 - VG-26 race
            log({"phase": phase, "step": "stale_suspend_skipped",
                 "job_id": jid, "unit": d["kwargs"]["unit"],
                 "error": str(exc)[:200]})
            executed.add(jid)
            continue
        executed.add(jid)
        suspended.add(jid)
        log({"phase": phase, "step": "executed_suspend",
             "job_id": jid, "unit": d["kwargs"]["unit"],
             "ok": r.ok, "reason": (r.reason or "")[:200]})
    summary["suspended_executed"] = sorted(suspended)
    taken: dict | None = None
    idle_taken: dict | None = None
    cleared = False
    t0 = time.monotonic()
    while time.monotonic() - t0 < 900:
        ensure_running(client, phase)
        owed = {busy_uid: set(suspended) - set(resumed)} \
            if suspended - set(resumed) else {}
        ev2 = evaluate(client, owed)
        ev2["phase"] = phase
        ev2["step"] = "poll_take"
        log(ev2)
        # No gather top-ups in the take loop: let the queue
        # drain so the busy holder runs out of nearby gathers
        # and takes his construction (run 3: fresh boxes kept
        # him chaining gathers through 6 re-suspends).
        for d in ev2["fixed"]:
            jid = d["kwargs"]["job_id"]
            if d["action"] == "suspend_job" and jid not in executed:
                try:
                    r = actions.suspend_job(client, jid,
                                            d["kwargs"]["unit"])
                except actions._Fail as exc:  # noqa: SLF001
                    log({"phase": phase,
                         "step": "stale_suspend_skipped",
                         "job_id": jid,
                         "unit": d["kwargs"]["unit"],
                         "error": str(exc)[:200]})
                    executed.add(jid)
                    continue
                executed.add(jid)
                suspended.add(jid)
                log({"phase": phase, "step": "executed_suspend",
                     "job_id": jid, "unit": d["kwargs"]["unit"],
                     "ok": r.ok, "reason": (r.reason or "")[:200]})
            elif d["action"] == "resume_job" and jid not in resumed:
                try:
                    r = actions.resume_job(client, jid,
                                           d["kwargs"]["unit"])
                except actions._Fail as exc:  # noqa: SLF001
                    log({"phase": phase,
                         "step": "stale_resume_skipped",
                         "job_id": jid,
                         "error": str(exc)[:200]})
                    resumed.append(jid)
                    continue
                resumed.append(jid)
                log({"phase": phase, "step": "executed_resume",
                     "job_id": jid, "ok": r.ok,
                     "reason": (r.reason or "")[:200]})
        bh = ev2["holders"][str(busy_uid)]
        ih = ev2["holders"][str(idle_uid)]
        # Take detection, job-first, building-stage fallback:
        # a placed workshop at stage >= 1 was worked on by its
        # kind's holder (only a holder can claim that job), so
        # it proves the take even when claim+build completes
        # between two polls (run 2: Kib's carpenter hit stage 3
        # unseen by job-only detection).
        busy_stage = (ev2.get("workshops") or {}).get(busy_bid, {})
        idle_stage = (ev2.get("workshops") or {}).get(idle_bid, {})
        if taken is None:
            if bh["job"] == "ConstructBuilding":
                taken = {"tick": ev2["tick"],
                         "job_id": bh["job_id"],
                         "evidence": "job",
                         "suspended": sorted(suspended)}
            elif (busy_stage.get("stage") or 0) >= 1:
                taken = {"tick": ev2["tick"],
                         "job_id": None,
                         "evidence": (
                             "building_stage_"
                             f"{busy_stage.get('stage')}"),
                         "suspended": sorted(suspended)}
            if taken is not None:
                log({"phase": phase, "step": "busy_holder_took",
                     **taken})
        if idle_taken is None:
            if ih["job"] == "ConstructBuilding":
                idle_taken = {"tick": ev2["tick"],
                              "job_id": ih["job_id"],
                              "evidence": "job"}
            elif (idle_stage.get("stage") or 0) >= 1:
                idle_taken = {"tick": ev2["tick"],
                              "job_id": None,
                              "evidence": (
                                  "building_stage_"
                                  f"{idle_stage.get('stage')}")}
            if idle_taken is not None:
                log({"phase": phase, "step": "idle_holder_took_own",
                     **idle_taken})
        if taken is not None and idle_taken is not None \
                and not ev2["pending"]:
            cleared = True
            break
        time.sleep(8)
    log({"phase": phase, "step": "take_loop_done",
         "taken": taken, "idle_taken": idle_taken,
         "pending_cleared": cleared, "resumed": resumed})
    summary["taken"] = taken
    summary["idle_taken"] = idle_taken
    summary["pending_cleared"] = cleared
    summary["resumed"] = resumed
    return summary


def reload_pristine() -> DFHackClient:
    log({"phase": "reload", "step": "reload_pristine"})
    # NOTE: the worktree has no .venv of its own; use the
    # main repo venv (same as the daemon-stop call below).
    subprocess.run(
        [str(Path("/home/mikey/urist/.venv/bin/python")),
         str(HERE / "start_scratch.py")],
        cwd=str(WORKTREE), capture_output=True, check=True)
    client = DFHackClient(port=RPC_PORT, timeout=30.0)
    client.run_lua("dfh_print('hi')")
    assert actions.get_paused(client), \
        "game not paused after reload"
    return client


def main() -> int:
    if OUT.exists():
        OUT.unlink()
    client = DFHackClient(port=RPC_PORT, timeout=30.0)
    client.run_lua("dfh_print('hi')")
    health = req("GET", "/v1/health", timeout=15.0)
    log({"phase": "health", "health": health})
    assert health.get("df_reachable"), "scratch DF not reachable"
    paused = False
    for _ in range(5):
        try:
            paused = actions.get_paused(client)
            break
        except Exception as exc:  # noqa: BLE001 - retry
            log({"phase": "health", "step": "get_paused_retry",
                 "error": str(exc)[:200]})
            time.sleep(5)
    assert paused, "game not paused at start"
    sites = req("GET", "/v1/sites?kind=workshop", timeout=120.0)
    log({"phase": "sites",
         "n": len(sites.get("sites") or []),
         "first": (sites.get("sites") or [])[:3]})
    # Verified workshop sites as placement fallbacks (a dwarf
    # standing on the primary site while paused blocks it).
    extra_sites = [tuple(s["pos"]) for s in (sites.get("sites") or [])
                   if s.get("pos")]
    full = observe.collect(client, timeout=120.0)
    fs = state_summary(full)
    clothes = [c for c in fs["citizen_list"]
               if "CLOTHESMAKER" in (c.get("labors") or [])]
    carpenters = [c for c in fs["citizen_list"]
                  if "CARPENTER" in (c.get("labors") or [])]
    log({"phase": "census",
         "citizens": len(fs["citizen_list"]),
         "clothesmaker": [(c.get("name"), c.get("id"))
                          for c in clothes],
         "carpenter": [(c.get("name"), c.get("id"))
                       for c in carpenters]})
    assert [c.get("id") for c in clothes] == [BEMBUL], \
        "sole CLOTHESMAKER holder is not Bembul 13525"
    assert [c.get("id") for c in carpenters] == [KIB], \
        "sole CARPENTER holder is not Kib 13524"
    # Stop the daemon: GUARD 4 would re-pause the game while the
    # loop is paused, and the game-running phases need it free.
    subprocess.run([str(Path("/home/mikey/urist/.venv/bin/python")),
                    str(WORKTREE / "scripts" / "dfh.py"), "stop",
                    "--state-dir", str(STATE_DIR)],
                   cwd=str(WORKTREE), capture_output=True)
    log({"phase": "daemon_stopped"})
    time.sleep(2)

    summary: dict = {}
    try:
        # Phase 1: clothier busy (Bembul), carpenter idle (Kib).
        summary["phase1"] = run_phase(
            client, "phase1", BEMBUL, "clothier", CLOTHIER_SITE,
            KIB, "carpenter", CARPENTER_SITE,
            extra_sites=extra_sites)
        # Phase 2: mirror after a pristine reload.
        client = reload_pristine()
        summary["phase2"] = run_phase(
            client, "phase2", KIB, "carpenter", CARPENTER_SITE,
            BEMBUL, "clothier", CLOTHIER_SITE,
            extra_sites=extra_sites)
    finally:
        # Restore: HERBALIST off on both holders, game paused.
        for uid in (BEMBUL, KIB):
            try:
                r = actions.labor_toggle(client, uid, "HERBALIST",
                                         False)
                log({"phase": "restore", "step": "labor_toggle_off",
                     "unit": uid, "ok": r.ok})
            except Exception as exc:  # noqa: BLE001 - best effort
                log({"phase": "restore", "step": "labor_toggle_off",
                     "unit": uid, "failed": str(exc)[:200]})
        try:
            actions.set_paused(client, True)
            log({"phase": "restore", "step": "paused",
                 "paused": actions.get_paused(client)})
        except Exception as exc:  # noqa: BLE001 - best effort
            log({"phase": "restore", "step": "paused",
                 "failed": str(exc)[:200]})
    SUMMARY.write_text(json.dumps(summary, indent=2) + "\n")
    print("SUMMARY " + json.dumps(summary), flush=True)
    ok = all(summary[p].get("base_silent")
             and summary[p].get("fixed_fired")
             and summary[p].get("taken") is not None
             and summary[p].get("idle_taken") is not None
             for p in ("phase1", "phase2"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
