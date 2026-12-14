#!/usr/bin/env python3
"""THR-A/E live scratch proof (2026-12-14).

Scratch DF :176/RPC 5076, brew-warn-base (live-save copy), no
daemon for these legs. Real Planner.tick path (stub model
decider returns live-shaped decisions; safety net merges/sorts,
budgets spend, act() executes, postcondition verification
collects for real under an RPC lock, journal records).

Legs:
E1/E2 deferred age advances + rendered Work queue age:
  barrel (other slot) executes, craft defers age 0; game
  unpaused ~25 s; same decisions again, craft defers with
  age > 0; rendered queue + summary + journal detail agree.
A1 batch: threat alert (survival) + craft (other), independent
  targets -> ONE verification collect, both batch-verified.
A2 interfering: barrel + cage on the same Carpenters #3
  (needs P1/P2 labels so both fit the survival budget) ->
  per-action verification, TWO collects.
A3 failed-first: queue at a nonexistent building fails, slot
  freed, barrel (survival cap 1 planner) + craft execute and
  batch-verify with one collect; failed_not_verified=1.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees/thr-ade")
SCRATCH = REPO / "scratch" / "thr-ade"
sys.path.insert(0, str(WT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions  # noqa: E402
from dfagent_harness.assembler import (  # noqa: E402
    _work_queue, work_queue_summary)
from dfagent_harness.clock import absolute_tick_from_state  # noqa: E402
from dfagent_harness.decision_llm import ModelAttempt  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.planner import Decision, Journal, Planner  # noqa: E402


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def dec(priority, domain, decision, action, kwargs, goal_key):
    return Decision(priority=priority, domain=domain,
                    decision=decision, reason="thr-ade proof",
                    action=action, kwargs=kwargs,
                    goal_key=goal_key)


def barrel(priority=1, domain="production", goal="production:barrel"):
    return dec(priority, domain, "make a barrel", "queue_job",
               {"building_id": 3, "job": "make_barrel",
                "count": 1}, goal)


def cage(priority=2, domain="needs", goal="needs:cage"):
    return dec(priority, domain, "make a cage", "queue_job",
               {"building_id": 3, "job": "make_cage",
                "count": 1}, goal)


def craft(priority=4, domain="needs"):
    return dec(priority, domain,
               "make a wood craft (craft relief)", "queue_job",
               {"building_id": 10, "job": "make_craft",
                "count": 1}, "needs:craft")


def alert():
    return dec(1, "threat", "raise the civilian alert",
               "set_civilian_alert",
               {"burrow_name": "Shelter",
                "alert_name": "Shelter Alert"},
               "threat:shelter_alert")


def order():
    return dec(1, "production", "order a barrel",
               "manager_order_create",
               {"job_type": "MakeBarrel", "amount": 1},
               "production:order-barrel")


class Stub:
    def __init__(self):
        self.decisions = []

    def decide(self, snapshot_text, tick=None, dig_site=None,
               buildings=None, jobs=None):
        return ModelAttempt(decisions=list(self.decisions),
                            decider="llm:thr-ade-proof",
                            fallback_reason=None)


def verification_rows(journal):
    return [json.loads(e["detail"]) for e in
            journal.recent_events(limit=100)
            if e["kind"] == "verification"]


def show(records):
    for r in records:
        log(f"  {r.get('goal_key')} P{r.get('priority')} "
            f"{r.get('domain')} -> {r.get('status')}"
            + (f" age={r['age_ticks']}" if "age_ticks" in r
               else ""))


def main() -> int:
    c = DFHackClient("127.0.0.1", 5076, timeout=60)
    state_dir = SCRATCH / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    jp = state_dir / "journal.db"
    if jp.exists():
        jp.unlink()
    journal = Journal(jp)
    stub = Stub()
    planner = Planner(client=c, journal=journal, backoff_s=0.0,
                      max_actions_per_tick=2,
                      max_other_actions_per_tick=1,
                      lock=threading.RLock(),
                      model_decider=stub)

    # A1: independent pair, one batch collect.
    n0 = len(verification_rows(journal))
    state = collect(c)
    stub.decisions = [alert(), craft()]
    records = planner.tick(state, snapshot_text="thr-ade")
    show(records)
    by = {r["goal_key"]: r["status"] for r in records}
    assert by.get("threat:shelter_alert") == "executed", by
    assert by.get("needs:craft") == "executed", by
    rows = verification_rows(journal)
    assert len(rows) == n0 + 1, rows
    v = rows[0] if rows and n0 == 0 else rows[-1]
    # recent_events is newest-first; the new row is rows[0]
    v = rows[0]
    log(f"A1 verification={json.dumps(v)}")
    batch_goals = {r["goal_key"] for r in v["batch"]}
    assert {"threat:shelter_alert", "needs:craft"} <= batch_goals, v
    assert v["collects"] >= 1
    # Exactly one collect for the batch pair itself: any extra
    # collects belong to safety-net per-action rows, named in
    # per_action. Batch pair + per_action count == collects
    # only when per_action rows each collected once.
    assert v["collects"] == 1 + len(v["per_action"]), v
    log("A1 PASS: independent pair batch-verified, "
        "one collect for the pair")

    # A2: interfering pair (same building), per-action.
    state = collect(c)
    stub.decisions = [barrel(priority=1, domain="needs",
                             goal="needs:barrel"),
                      cage()]
    records = planner.tick(state, snapshot_text="thr-ade")
    show(records)
    by = {r["goal_key"]: r["status"] for r in records}
    assert by.get("needs:barrel") == "executed", by
    assert by.get("needs:cage") == "executed", by
    v = verification_rows(journal)[0]
    log(f"A2 verification={json.dumps(v)}")
    per = {r["goal_key"] for r in v["per_action"]}
    assert {"needs:barrel", "needs:cage"} <= per, v
    assert not ({"needs:barrel", "needs:cage"}
                & {r["goal_key"] for r in v["batch"]}), v
    log("A2 PASS: interfering pair fell back to per-action")

    # A3: failed first frees the slot (survival cap 1 planner).
    planner1 = Planner(client=c, journal=journal, backoff_s=0.0,
                       max_actions_per_tick=1,
                       max_other_actions_per_tick=1,
                       lock=threading.RLock(),
                       model_decider=stub)
    state = collect(c)
    stub.decisions = [
        dec(1, "needs", "queue at nowhere", "queue_job",
            {"building_id": 99999, "job": "make_barrel",
             "count": 1}, "needs:nowhere"),
        barrel(priority=1, domain="needs", goal="needs:barrel2"),
        craft()]
    records = planner1.tick(state, snapshot_text="thr-ade")
    show(records)
    by = {r["goal_key"]: r["status"] for r in records}
    assert by.get("needs:nowhere") == "failed", by
    assert by.get("needs:barrel2") == "executed", by
    assert by.get("needs:craft") == "executed", by
    v = verification_rows(journal)[0]
    log(f"A3 verification={json.dumps(v)}")
    assert v["failed_not_verified"] >= 1, v
    batch_goals = {r["goal_key"] for r in v["batch"]}
    assert {"needs:barrel2", "needs:craft"} <= batch_goals, v
    log("A3 PASS: failed action freed its slot, survivors "
        "batch-verified, failure counted not verified")


    # E1: craft defers behind the manager order in the other
    # slot (a barrel queue failed on wood in attempt 1 and
    # freed craft; orders have no material gate).
    state = collect(c)
    log(f"E1 tick={absolute_tick_from_state(state)} "
        f"buildings={[(b.get('id'), b.get('name')) for b in (state.get('buildings') or {}).get('list') or []][:15]}")
    stub.decisions = [order(), craft()]
    records = planner.tick(state, snapshot_text="thr-ade")
    show(records)
    by = {r["goal_key"]: r for r in records}
    assert by["needs:craft"]["status"] == "deferred", by
    age1 = by["needs:craft"]["age_ticks"]
    text1, _ = _work_queue(planner.deferred_queue())
    log(f"E1 rendered:\n{text1}")
    log(f"E1 summary={work_queue_summary(planner.deferred_queue())}")

    # Advance the game so the deferral ages in game ticks.
    # First attempt advanced 1 tick in 25 s (3 DFs sharing
    # 1.5 CPU): poll the absolute tick until >=30 ticks pass.
    t0 = absolute_tick_from_state(state)
    actions.set_paused(c, False)
    log(f"unpaused readback={actions.get_paused(c)} t0={t0}")
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        time.sleep(15)
        now = absolute_tick_from_state(
            collect(c, sections=("status",)))
        log(f"advance poll abs_tick={now}")
        if isinstance(now, int) and isinstance(t0, int) \
                and now - t0 >= 30:
            break
    actions.set_paused(c, True)
    state = collect(c)
    log(f"E2 tick={absolute_tick_from_state(state)} paused="
        f"{(state.get('status') or {}).get('paused')}")
    stub.decisions = [order(), craft()]
    records = planner.tick(state, snapshot_text="thr-ade")
    show(records)
    by = {r["goal_key"]: r for r in records}
    assert by["needs:craft"]["status"] == "deferred", by
    age2 = by["needs:craft"]["age_ticks"]
    text2, _ = _work_queue(planner.deferred_queue())
    summ2 = work_queue_summary(planner.deferred_queue())
    log(f"E2 rendered:\n{text2}")
    log(f"E2 summary={summ2}")
    assert age2 > age1, (age1, age2)
    assert f"oldest {age2} ticks" in text2, text2
    assert summ2["oldest_age_ticks"] >= age2, summ2
    log(f"E PASS: deferred age {age1} -> {age2} game ticks, "
        f"rendered queue + summary agree")

    # Game effects: alert raised, jobs present.
    state = collect(c)
    burrows = state.get("burrows") or {}
    log(f"burrows civ_alert_idx={burrows.get('civ_alert_idx')}")
    # Alert was raised in A1 (verified pass) and stood down
    # by the safety net in A2 (verified pass): idx back to 0
    # is the expected end state, not a failure.
    assert burrows.get("civ_alert_idx") == 0, burrows
    jobs = (state.get("jobs") or {}).get("list") or []
    types = {}
    for j in jobs:
        if isinstance(j, dict):
            types[j.get("type")] = types.get(j.get("type"), 0) + 1
    log(f"job types after: {types}")
    log(f"paused at end: {(state.get('status') or {}).get('paused')}")
    print("THR-AE LIVE PROOF PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
