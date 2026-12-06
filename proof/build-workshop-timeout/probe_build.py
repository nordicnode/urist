#!/usr/bin/env python3
"""Diagnose the build_workshop 120 s timeout, live on scratch.

Loads the pristine 337-04-08 state (see start_scratch.py), then:

- Phase 0: paused baseline — labor census (who holds
  CLOTHESMAKING / CARPENTER / MASON), idle citizens, stocks,
  pending ConstructBuilding jobs.
- Phase 1: reproduce — build_workshop("clothier", (100,96,65))
  with a 30 s bound (same code path as the 120 s default).
- Phase 2: observe ~150 s of burst ticks, sampling the
  building's construction_stage, the ConstructBuilding job's
  worker/suspend, idle citizens + their labors, and the tick.
- Phase 3: causal test — if the job sits unclaimed while idle
  dwarves exist, enable CLOTHESMAKING on one idle sane citizen
  and watch for a claim; then CARPENTER, then MASON. If no dwarf
  ever went idle, suspend one long job instead and watch for an
  idle boundary + claim.

A claim following a labor enable pins the workshop's own
construction labor as the gate (H1); a claim following a suspend
pins the idle boundary (H2); a worker id with a stuck stage pins
claimed-but-stalled (H3).

Scratch only. Ends with the game paused. Logs JSONL to
probe.jsonl next to this script; summary to probe-summary.json.

Usage (on Mikey's machine, from the worktree, scratch DF +
daemon already up on :102 / RPC 5002):
  /home/mikey/urist/.venv/bin/python \
    proof/build-workshop-timeout/probe_build.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

RPC_PORT = 5002
SITE = (100, 96, 65)
KIND = "clothier"
LABOR_SEQUENCE = ("CLOTHESMAKING", "CARPENTER", "MASON")
PHASE2_SAMPLES = 30
BURST_S = 2.0
LABOR_WATCH_SAMPLES = 12

LOG_PATH = HERE / "probe.jsonl"
SUMMARY_PATH = HERE / "probe-summary.json"


def log(rec: dict) -> None:
    rec["t_wall"] = round(time.time(), 1)
    with open(LOG_PATH, "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")
    print(json.dumps(rec, default=str), flush=True)


def read(client, section: str) -> dict:
    return actions._read_section(client, section, timeout=30.0)


def tick_of(status: dict) -> int | None:
    st = status.get("status") or {}
    return st.get("year_tick")


def citizens_of(units: dict) -> list[dict]:
    return list(units.get("citizens") or [])


def insane(c: dict) -> bool:
    mood = str(c.get("mood") or c.get("mood_name") or "")
    return mood in ("Melancholy", "Raving", "Berserk") or bool(
        c.get("insane"))


def construction_job(jobs: dict, center) -> dict | None:
    for j in jobs.get("list") or []:
        if j.get("type") == "ConstructBuilding" and \
                j.get("pos") == center:
            return j
    return None


def building_by_id(buildings: dict, bid: int) -> dict | None:
    for b in buildings.get("list") or []:
        if b.get("id") == bid:
            return b
    return None


def sample(client, bid: int, center, tag: str) -> dict:
    """One paused read of the build state."""
    if not actions.get_paused(client):
        actions.set_paused(client, True, send_space=False)
    buildings = read(client, "buildings")
    jobs = read(client, "jobs")
    units = read(client, "units")
    status = read(client, "status")
    b = building_by_id(buildings, bid)
    job = construction_job(jobs, center)
    cits = citizens_of(units)
    idle = [c for c in cits if c.get("idle") and not insane(c)]
    rec = {
        "phase": tag,
        "tick": tick_of(status),
        "building_id": bid,
        "stage": b.get("construction_stage") if b else None,
        "building_gone": b is None,
        "job": None if job is None else {
            "id": job.get("id"),
            "worker": job.get("worker"),
            "suspend": job.get("suspend"),
            "job_item_count": job.get("job_item_count"),
            "name": job.get("name"),
        },
        "n_citizens": len(cits),
        "n_idle_sane": len(idle),
        "idle": [{"id": c.get("id"), "name": c.get("name"),
                  "labors": c.get("labors")}
                 for c in idle],
    }
    if job is not None and job.get("worker") is not None:
        w = next((c for c in cits
                  if c.get("id") == job.get("worker")), None)
        rec["worker"] = None if w is None else {
            "id": w.get("id"), "name": w.get("name"),
            "job": w.get("job"), "idle": w.get("idle"),
            "pos": w.get("pos")}
    log(rec)
    return rec


def burst(client, seconds: float = BURST_S) -> None:
    actions.unpause_with_guard(client)
    time.sleep(seconds)
    actions.set_paused(client, True, send_space=False)


def watch_for_claim(client, bid, center, tag, samples):
    """Burst-sample until the job gains a worker; return the sample."""
    for _ in range(samples):
        burst(client)
        rec = sample(client, bid, center, tag)
        if rec["job"] is not None and rec["job"].get("worker") is not None:
            return rec
        if rec["building_gone"]:
            return rec
    return sample(client, bid, center, tag)


def main() -> int:
    client = DFHackClient(port=RPC_PORT)
    if not actions.get_paused(client):
        actions.set_paused(client, True, send_space=False)

    # ---- Phase 0: baseline census (paused) ----
    status = read(client, "status")
    units = read(client, "units")
    jobs = read(client, "jobs")
    buildings = read(client, "buildings")
    stocks = read(client, "stocks")
    cits = citizens_of(units)
    base = {
        "phase": "baseline",
        "tick": tick_of(status),
        "n_citizens": len(cits),
        "citizen_keys": sorted((cits[0] or {}).keys()) if cits else [],
        "holders": {
            lab: [c.get("name") for c in cits
                  if lab in (c.get("labors") or [])]
            for lab in ("CLOTHESMAKING", "CARPENTER", "MASON",
                        "WEAVING", "BUILD_CONSTRUCTION")},
        "n_idle_sane": len([c for c in cits
                            if c.get("idle") and not insane(c)]),
        "idle_names": [c.get("name") for c in cits
                       if c.get("idle") and not insane(c)],
        "pending_construct": [
            {"id": j.get("id"), "pos": j.get("pos"),
             "worker": j.get("worker"), "suspend": j.get("suspend")}
            for j in jobs.get("list") or []
            if j.get("type") == "ConstructBuilding"],
        "workshops": [
            {"id": b.get("id"), "subtype": b.get("subtype"),
             "center": b.get("center"),
             "stage": b.get("construction_stage")}
            for b in buildings.get("list") or []
            if (b.get("type") or "").lower().startswith("work")],
        "stocks": {k: stocks.get(k) for k in
                   ("wood_units", "boulder_units", "drink_units",
                    "food_units")},
    }
    log(base)

    # ---- Phase 1: reproduce (30 s bound, same code path) ----
    try:
        res = actions.build_workshop(
            client, KIND, SITE, build_timeout=30.0)
    except Exception as exc:  # noqa: BLE001 - probe must report, not crash
        log({"phase": "reproduce", "raised": repr(exc)})
        return 2
    bid = (res.detail or {}).get("building_id")
    log({"phase": "reproduce", "ok": res.ok, "reason": res.reason,
         "error_kind": res.error_kind, "took_ms": res.took_ms,
         "building_id": bid,
         "stage_at_placement": (res.detail or {}).get(
             "stage_at_placement")})
    if bid is None:
        print("reproduce: no building_id; stopping", flush=True)
        return 2
    center = None
    b = building_by_id(read(client, "buildings"), bid)
    if b is not None:
        center = b.get("center")
    log({"phase": "reproduce", "building_id": bid,
         "center": center})

    # ---- Phase 2: observe ~150 s of bursts ----
    last = None
    saw_idle = False
    claimed = False
    for _ in range(PHASE2_SAMPLES):
        burst(client)
        last = sample(client, bid, center, "observe")
        if last["n_idle_sane"] > 0:
            saw_idle = True
        if last["job"] is not None and \
                last["job"].get("worker") is not None:
            claimed = True
            break
        if last["building_gone"]:
            break

    summary: dict = {
        "building_id": bid, "center": center,
        "reproduce_ok": res.ok,
        "reproduce_error_kind": res.error_kind,
        "phase2_claimed": claimed,
        "phase2_saw_idle": saw_idle,
        "phase2_last": last,
    }

    # ---- Phase 3: causal test ----
    if last is not None and last["building_gone"]:
        summary["verdict"] = "building vanished (game cancelled)"
    elif claimed:
        summary["verdict"] = (
            "H3 claimed-but-stalled: the job gained a worker "
            "during phase 2; see worker samples")
    elif saw_idle:
        # H1 test: enable each candidate labor on an idle sane
        # citizen in turn; watch for a claim after each.
        pinned = None
        for labor in LABOR_SEQUENCE:
            units_now = read(client, "units")
            idle_now = [c for c in citizens_of(units_now)
                        if c.get("idle") and not insane(c)]
            if not idle_now:
                log({"phase": "labor-test", "labor": labor,
                     "note": "no idle citizen right now; skipping"})
                continue
            target = idle_now[0]
            tres = actions.labor_toggle(
                client, target["id"], labor, True)
            log({"phase": "labor-test", "labor": labor,
                 "target": target.get("name"),
                 "target_id": target.get("id"),
                 "toggle_ok": tres.ok, "reason": tres.reason})
            got = watch_for_claim(client, bid, center,
                                  f"labor-{labor}",
                                  LABOR_WATCH_SAMPLES)
            if got["job"] is not None and \
                    got["job"].get("worker") is not None:
                pinned = {"labor": labor,
                          "worker": got["job"]["worker"],
                          "target_id": target.get("id")}
                break
            if got["building_gone"]:
                break
        if pinned:
            summary["verdict"] = (
                "H1 PINNED: job claimed after enabling "
                f"{pinned['labor']} on idle citizen "
                f"#{pinned['target_id']} (worker "
                f"#{pinned['worker']})")
            summary["pinned"] = pinned
        else:
            summary["verdict"] = (
                "H1 REFUTED for CLOTHESMAKING/CARPENTER/MASON: "
                "job stayed unclaimed with idle dwarves present "
                "after each enable; mechanism still open")
    else:
        # No dwarf ever went idle: H2 test — suspend one long job.
        units_now = read(client, "units")
        busy = [c for c in citizens_of(units_now)
                if not c.get("idle") and not insane(c)
                and isinstance(c.get("job"), dict)
                and c["job"].get("id") is not None]
        if not busy:
            summary["verdict"] = (
                "no idle dwarf ever, and no suspendable busy "
                "citizen found; mechanism still open")
        else:
            target = busy[0]
            jid = target["job"]["id"]
            sres = actions.suspend_job(client, jid)
            log({"phase": "suspend-test",
                 "target": target.get("name"),
                 "target_id": target.get("id"),
                 "job": target.get("job"),
                 "suspend_ok": sres.ok, "reason": sres.reason})
            got = watch_for_claim(client, bid, center,
                                  "suspend", LABOR_WATCH_SAMPLES)
            if got["job"] is not None and \
                    got["job"].get("worker") is not None:
                summary["verdict"] = (
                    "H2 PINNED: suspending a long job created the "
                    "idle boundary and the job was claimed "
                    f"(worker #{got['job']['worker']})")
            elif got["n_idle_sane"] > 0:
                summary["verdict"] = (
                    "H2 PARTIAL: suspend created idle dwarves but "
                    "the job still went unclaimed — idle is not "
                    "the (only) gate")
            else:
                summary["verdict"] = (
                    "H2 REFUTED: suspend did not even create an "
                    "idle dwarf; mechanism still open")

    actions.set_paused(client, True, send_space=False)
    with open(SUMMARY_PATH, "w") as f:
        json.dump(summary, f, indent=2, default=str)
    print("SUMMARY " + json.dumps(summary, default=str), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
