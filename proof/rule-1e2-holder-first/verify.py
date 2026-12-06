#!/usr/bin/env python3
"""Before/after live proof for rule-1e2-holder-first.

Same pristine 337-04-08 scratch fort, own display :106 / RPC
5006 / daemon 8791 / state dir (never the live daemon 8766 or
live fort S2). The daemon is used only for health + verified
sites, then STOPPED: its GUARD 4 re-pauses the game while the
loop is paused, and the game-running phases need the game free.

Setup per phase (fresh pristine reload): labor_toggle
HERBALIST on Bembul (sole CLOTHESMAKER holder, id 13525) +
designate a gather box, so Bembul and the other herbalists
are busy on suspendable GatherPlants jobs — the live case the
brief names (holder busy on a suspendable long job AND other
citizens busy on long jobs).

Phase 1 — clothier (mapped), observe + execute:
  place a clothier at the M1 site [100,96,65] (build_workshop
  in a thread) and poll partial collects. Every poll evaluates
  the BASE rule (376f445, loaded from git show) and the FIXED
  rule (this branch) on the SAME live state. On the first
  FIXED firing, execute its suspend decision(s) live, then
  keep polling until Bembul holds the ConstructBuilding job
  or the workshop completes. When the construction clears,
  execute the FIXED resume decisions (VG-35 loop, live).
  Run-1 lessons baked in: the gather queue drains fast, so
  the wait loop tops it up from fresh rotating boxes; a
  citizen death pauses the game, so every wait/poll loop
  re-unpauses on a stall (watchdog).
Phase 2 — craftsdwarf (unmapped) control: same setup, build
  at [109,88,65]; BASE and FIXED must agree on every poll
  (behaviour unchanged). Decision comparison only.
Phase 3 — restore: HERBALIST off on Bembul, game paused.

Logs JSONL to verify.jsonl, the first firing state to
state-firing-clothier.json, summary to verify-summary.json.

Usage (on Mikey's machine, from the worktree, scratch DF +
daemon up, loop paused):
  /home/mikey/urist/.venv/bin/python \\
    proof/rule-1e2-holder-first/verify.py
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions, observe  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness.planner import state_summary  # noqa: E402
from dfagent_harness.survival import (  # noqa: E402
    EAT_SUSPENDABLE_JOBS, _workshop_at_center,
    construction_boundary_actions as fixed_cba,
    pending_workshop_constructions)

RPC_PORT = 5006
DAEMON = "http://127.0.0.1:8791"
STATE_DIR = Path("/home/mikey/urist/scratch/rule-1e2-holder-first/state")
OUT = HERE / "verify.jsonl"
SUMMARY = HERE / "verify-summary.json"
BASE_PATH = HERE / "survival_base_376f445.py"
BEMBUL = 13525
CLOTHIER_SITE = (100, 96, 65)
CRAFT_SITE = (109, 88, 65)
# Rotating gather boxes (z=65 surface, 61x61): one box holds
# ~120 GatherPlants jobs. The queue drains fast (shrubs hug
# the fort, a gather is quick), so the wait loop tops it up
# from a FRESH box whenever it runs low — never re-marking one
# box (re-marks duplicate jobs, VG-35). Bembul missed the first
# box in run 1 because he was mid-Drink2 while the 33-job queue
# drained in ~1200 ticks.
GATHER_BOXES = [(40, 40, 65, 100, 100, 65),
                (100, 40, 65, 160, 100, 65),
                (40, 100, 65, 100, 160, 65),
                (100, 100, 65, 160, 160, 65),
                (85, 85, 65, 115, 115, 65)]


def log(obj: dict) -> None:
    obj["t_wall"] = time.time()
    with OUT.open("a") as f:
        f.write(json.dumps(obj, default=str) + "\n")
    print(json.dumps(obj, default=str)[:500], flush=True)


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
         "376f445:src/dfagent_harness/survival.py"],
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
        # The RPC server is single-threaded and the daemon's
        # poller contends for it; a half-read socket must not
        # poison the run, so retry once on a fresh connection.
        time.sleep(5)
        fresh = DFHackClient(port=RPC_PORT, timeout=30.0)
        state = observe.collect(
            fresh, sections=("status", "units", "jobs", "buildings"),
            timeout=120.0)
    return state_summary(state)


def evaluate(client: DFHackClient,
             suspended_map: dict | None = None) -> dict:
    """One poll: the live state + BASE vs FIXED decisions on it.

    ``suspended_map`` is the Planner's resume map (unit -> SET
    of job ids this script suspended and has not resumed yet):
    the rule is stateless, so without it the resume path can
    never fire and a re-suspension never happens — the same map
    the daemon's Planner holds. Pass {} when nothing is owed.
    """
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
    bembul = next((c for c in citizens if c.get("id") == BEMBUL),
                  None)
    bjob = bembul.get("job") if bembul is not None else None
    idle_all = sum(1 for c in citizens if c.get("job") is None)
    base = BASE_CBA(citizens, jobs, buildings,
                    construction_suspended=suspended_map)
    fixed = fixed_cba(citizens, jobs, buildings,
                      construction_suspended=suspended_map)
    return {
        "tick": s.get("tick"),
        "paused": s.get("paused"),
        "citizens": len(citizens),
        "idle_all": idle_all,
        "bembul_job": (bjob.get("type")
                       if isinstance(bjob, dict) else None),
        "bembul_job_id": (bjob.get("id")
                          if isinstance(bjob, dict) else None),
        "pending": pend_info,
        # Unassigned GatherPlants jobs in THIS state (a listed
        # job with a worker is already claimed). The wait/poll
        # loops top the queue up from this count — no extra
        # collect (each collect costs ~11s, a gather job lasts
        # only ~1200 ticks, so a second collect per poll would
        # halve the chance of catching Bembul busy).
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


def bembul_busy_suspendable(client: DFHackClient) -> bool:
    s = collect(client)
    b = next((c for c in s["citizen_list"]
              if c.get("id") == BEMBUL), None)
    job = b.get("job") if b is not None else None
    return (isinstance(job, dict)
            and job.get("type") in EAT_SUSPENDABLE_JOBS)


def workshop_stage(client: DFHackClient, subtype: str) -> int | None:
    s = collect(client)
    for b in s["buildings"]:
        if (isinstance(b, dict) and b.get("type") == "Workshop"
                and b.get("subtype") == subtype):
            return b.get("construction_stage")
    return None


def ensure_running(client: DFHackClient, phase: str) -> None:
    """Watchdog: a citizen death announcement pauses the game
    (run 1: Tirist Rigothnoton died at tick ~115323 and froze
    the wait loop). If the game is paused while it should be
    running, unpause it and log the re-pause."""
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


def setup_work(client: DFHackClient, phase: str,
               used_boxes: list) -> None:
    """HERBALIST on Bembul + first gather box, then unpause."""
    r = actions.labor_toggle(client, BEMBUL, "HERBALIST", True)
    log({"phase": phase, "step": "labor_toggle",
         "ok": r.ok, "reason": r.reason[:200],
         "labors_after": (r.after or {}).get("labors")})
    assert r.ok, "labor_toggle failed"
    assert "HERBALIST" in ((r.after or {}).get("labors") or []), \
        "HERBALIST did not stick on Bembul"
    assert designate_next_box(client, phase, used_boxes), \
        "no gather box had shrubs"
    actions.set_paused(client, False)
    assert not actions.get_paused(client), "unpause did not stick"
    log({"phase": phase, "step": "unpaused"})


def wait_bembul_busy(client: DFHackClient, phase: str,
                     used_boxes: list,
                     cap_s: float = 600.0) -> dict:
    t0 = time.monotonic()
    while time.monotonic() - t0 < cap_s:
        ensure_running(client, phase)
        ev = evaluate(client, {})
        ev["phase"] = phase
        ev["step"] = "wait_bembul_busy"
        log(ev)
        if ev["bembul_job"] in EAT_SUSPENDABLE_JOBS:
            return ev
        # Top up EARLY, from the same poll's count: a 164-job
        # queue drains in ~5000 ticks (15 gatherers, quick
        # gathers), so waiting until it is nearly empty leaves
        # Bembul nothing to claim. With the queue full he is
        # busy ~70-80% of polls — that is what makes the
        # 16s poll cadence enough to catch him mid-gather.
        if ev["gp_unassigned"] < 40:
            designate_next_box(client, phase, used_boxes)
        time.sleep(5)
    raise RuntimeError(f"{phase}: Bembul never took a "
                       f"suspendable job in {cap_s:.0f}s")


def run_build(client: DFHackClient, kind: str,
              pos: tuple[int, int, int]) -> dict:
    """build_workshop in a thread; returns the outcome slot."""
    slot: dict = {}

    def _go() -> None:
        try:
            c = DFHackClient(port=RPC_PORT, timeout=30.0)
            slot["result"] = actions.build_workshop(c, kind, pos)
        except Exception as exc:  # noqa: BLE001 - recorded
            slot["error"] = str(exc)

    th = threading.Thread(target=_go, daemon=True)
    th.start()
    slot["thread"] = th
    return slot


def main() -> int:
    if OUT.exists():
        OUT.unlink()
    client = DFHackClient(port=RPC_PORT, timeout=30.0)
    client.run_lua("dfh_print('hi')")
    health = req("GET", "/v1/health", timeout=15.0)
    log({"phase": "health", "health": health})
    assert health.get("df_reachable"), "scratch DF not reachable"
    # The RPC server is single-threaded and the daemon's poller
    # contends for it: a lone get_paused can time out, so retry.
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
    # Census on the full collect: the holder must be Bembul alone.
    full = observe.collect(client, timeout=120.0)
    fs = state_summary(full)
    clothes = [c for c in fs["citizen_list"]
               if "CLOTHESMAKER" in (c.get("labors") or [])]
    log({"phase": "census",
         "citizens": len(fs["citizen_list"]),
         "clothesmaker": [(c.get("name"), c.get("id"),
                           c.get("mood")) for c in clothes]})
    assert [(c.get("id")) for c in clothes] == [BEMBUL], \
        "sole CLOTHESMAKER holder is not Bembul 13525"
    # Stop the daemon: GUARD 4 would re-pause the game while the
    # loop is paused, and the game-running phases need it free.
    subprocess.run([str(WORKTREE / ".venv" / "bin" / "python"),
                    str(WORKTREE / "scripts" / "dfh.py"), "stop",
                    "--state-dir", str(STATE_DIR)],
                   cwd=str(WORKTREE), capture_output=True)
    log({"phase": "daemon_stopped"})
    time.sleep(2)

    summary: dict = {"clothier": {}, "craftsdwarf": {}}
    try:
        # ---- Phase 1: clothier (mapped), observe + execute ----
        used_boxes: list = []
        setup_work(client, "clothier", used_boxes)
        wait_bembul_busy(client, "clothier", used_boxes)
        slot = run_build(client, "clothier", CLOTHIER_SITE)
        firing_saved = False
        executed: set[int] = set()
        suspended: set[int] = set()
        taken: dict | None = None
        t0 = time.monotonic()
        while slot["thread"].is_alive() \
                or time.monotonic() - t0 < 600:
            ensure_running(client, "clothier")
            cmap = ({BEMBUL: set(suspended)} if suspended else {})
            ev = evaluate(client, cmap)
            ev["phase"] = "clothier"
            ev["step"] = "poll"
            log(ev)
            # Keep Bembul's gather chain going while the build
            # runs, so he stays busy for the firing window.
            if ev["gp_unassigned"] < 40:
                designate_next_box(client, "clothier",
                                   used_boxes)
            if ev["fixed"] and not firing_saved:
                (HERE / "state-firing-clothier.json").write_text(
                    json.dumps(
                        {"tick": ev["tick"], "pending": ev["pending"],
                         "base": ev["base"], "fixed": ev["fixed"],
                         "fixed_reasons": ev["fixed_reasons"]},
                        indent=2) + "\n")
                firing_saved = True
                summary["clothier"]["first_firing"] = ev
            for d in ev["fixed"]:
                if d["action"] != "suspend_job":
                    continue
                jid = d["kwargs"]["job_id"]
                if jid in executed:
                    continue
                r = actions.suspend_job(
                    client, jid, d["kwargs"]["unit"])
                executed.add(jid)
                suspended.add(jid)
                log({"phase": "clothier", "step": "executed_suspend",
                     "job_id": jid, "unit": d["kwargs"]["unit"],
                     "ok": r.ok, "reason": (r.reason or "")[:200]})
            if ev["bembul_job"] == "ConstructBuilding":
                taken = {"tick": ev["tick"],
                         "bembul_job_id": ev["bembul_job_id"],
                         "suspended": sorted(suspended)}
                log({"phase": "clothier", "step": "taken", **taken})
                break
            if not slot["thread"].is_alive():
                break
            time.sleep(8)
        slot["thread"].join(timeout=300)
        build = slot.get("result")
        log({"phase": "clothier", "step": "build_done",
             "ok": build.ok if build is not None else None,
             "reason": (build.reason if build is not None else
                        slot.get("error", ""))[:300],
             "taken": taken})
        summary["clothier"]["taken"] = taken
        summary["clothier"]["build_ok"] = (
            build.ok if build is not None else None)
        summary["clothier"]["firing_saved"] = firing_saved
        summary["clothier"]["suspended_executed"] = sorted(
            suspended)
        # Resume leg: the construction cleared, so the FIXED rule
        # must resume every suspended job (VG-35, live). The
        # resume path needs the map this script built.
        if suspended:
            ev = evaluate(client, {BEMBUL: set(suspended)})
            ev["phase"] = "clothier"
            ev["step"] = "resume_poll"
            log(ev)
            resumed = []
            for d in ev["fixed"]:
                if d["action"] != "resume_job":
                    continue
                jid = d["kwargs"]["job_id"]
                r = actions.resume_job(
                    client, jid, d["kwargs"]["unit"])
                resumed.append(jid)
                log({"phase": "clothier", "step": "executed_resume",
                     "job_id": jid, "ok": r.ok,
                     "reason": (r.reason or "")[:200]})
            summary["clothier"]["resumed"] = resumed
            summary["clothier"]["resume_poll"] = {
                "fixed": ev["fixed"]}

        # ---- Phase 2: craftsdwarf (unmapped) control ----
        log({"phase": "craftsdwarf", "step": "reload_pristine"})
        subprocess.run(
            [str(WORKTREE / ".venv" / "bin" / "python"),
             str(WORKTREE / "proof" / "rule-1e2-holder-first"
                 / "start_scratch.py")],
            cwd=str(WORKTREE), capture_output=True, check=True)
        client = DFHackClient(port=RPC_PORT, timeout=30.0)
        client.run_lua("dfh_print('hi')")
        assert actions.get_paused(client), \
            "game not paused after control reload"
        used_boxes = []
        setup_work(client, "craftsdwarf", used_boxes)
        wait_bembul_busy(client, "craftsdwarf", used_boxes)
        slot2 = run_build(client, "craftsdwarf", CRAFT_SITE)
        agree = True
        polls = 0
        t0 = time.monotonic()
        while slot2["thread"].is_alive() \
                or time.monotonic() - t0 < 600:
            ensure_running(client, "craftsdwarf")
            ev = evaluate(client, {})
            ev["phase"] = "craftsdwarf"
            ev["step"] = "poll"
            log(ev)
            if ev["gp_unassigned"] < 40:
                designate_next_box(client, "craftsdwarf",
                                   used_boxes)
            polls += 1
            if ev["base"] != ev["fixed"]:
                agree = False
            if not slot2["thread"].is_alive():
                break
            time.sleep(8)
        slot2["thread"].join(timeout=300)
        build2 = slot2.get("result")
        log({"phase": "craftsdwarf", "step": "build_done",
             "ok": build2.ok if build2 is not None else None,
             "reason": (build2.reason if build2 is not None else
                        slot2.get("error", ""))[:300],
             "polls": polls, "base_eq_fixed_every_poll": agree})
        summary["craftsdwarf"]["polls"] = polls
        summary["craftsdwarf"]["base_eq_fixed_every_poll"] = agree
        summary["craftsdwarf"]["build_ok"] = (
            build2.ok if build2 is not None else None)
    finally:
        # Restore: HERBALIST off on Bembul, game paused.
        try:
            r = actions.labor_toggle(client, BEMBUL, "HERBALIST",
                                     False)
            log({"phase": "restore", "step": "labor_toggle_off",
                 "ok": r.ok})
        except Exception as exc:  # noqa: BLE001 - best effort
            log({"phase": "restore", "step": "labor_toggle_off",
                 "failed": str(exc)[:200]})
        try:
            actions.set_paused(client, True)
            log({"phase": "restore", "step": "paused",
                 "paused": actions.get_paused(client)})
        except Exception as exc:  # noqa: BLE001 - best effort
            log({"phase": "restore", "step": "paused",
                 "failed": str(exc)[:200]})
    SUMMARY.write_text(json.dumps(summary, indent=2) + "\n")
    print("SUMMARY " + json.dumps(summary), flush=True)
    ok = (summary["clothier"].get("firing_saved")
          and summary["clothier"].get("taken") is not None
          and summary["craftsdwarf"].get(
              "base_eq_fixed_every_poll"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
