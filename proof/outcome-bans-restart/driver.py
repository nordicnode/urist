#!/usr/bin/env python3
"""Live proof driver: outcome bans across daemon restarts.

Scratch only (RPC 5018, display :118, save outcome-bans-zok, a
copy of food-zok-20261212-01051-11-21: edible 0, 26 citizens).
Journal is the scratch daemon's own journal.db in the state
dir, so the daemon-restart leg and the planner legs share one
durable record — exactly the production shape.

Phases:
  establish     staged rich gather, suspend every GatherPlants
                job (ok=1 without yield), advance past the
                3600-tick window, real tick -> outcome_failed
                + ban + escalation.
  restart-check fresh Planner on the same journal (the daemon
                restart leg is driven separately via
                scratch_daemon + GET /v1/status): a staged
                gather repeat must be dropped, escalation
                injected instead.
  expiry        advance past ban_until (verdict + 7200), fresh
                Planner, staged gather must execute again.
  rewind        after reloading the pre-failure save copy:
                fresh Planner, staged gather must execute
                (void ban pruned + outcome_cleared journaled).
"""
import json
import sys
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import observe  # noqa: E402
from dfagent_harness.actions import set_paused  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    Decision, Journal, Planner, state_summary)

RICH_BOX = (80, 89, 55, 90, 99, 55)
STATE_DIR = Path.home() / ".config" / \
    "df-agent-harness-scratch-outcome-bans"


def log(*args):
    print(*args, flush=True)


def collect(client):
    state = observe.collect(client, ("all",), timeout=180.0)
    s = state_summary(state)
    log("collect tick", s["tick"], "year", s["year"],
        "citizens", s["citizens"], "eat_now", s["eat_now"],
        "drink", s["drink"])
    return state, s


def game_tick(client):
    for attempt in range(5):
        try:
            return int(client.run_lua(
                "print(df.global.cur_year_tick)",
                timeout=120.0).strip())
        except Exception as exc:
            log("tick read retry", attempt, exc)
            client.reset()
            time.sleep(5)
    raise RuntimeError("game tick unreadable")


def advance(client, ticks, deadline_s=1500):
    start = game_tick(client)
    deadline = time.time() + deadline_s
    while time.time() < deadline:
        try:
            set_paused(client, False)
        except Exception as exc:
            log("unpause retry", exc)
            client.reset()
        time.sleep(5)
        if game_tick(client) - start >= ticks:
            break
    set_paused(client, True)
    end = game_tick(client)
    log(f"advanced {start} -> {end} ({end - start} ticks)")
    return end - start


def events(journal):
    rows = [e for e in journal.recent_events(limit=100)
            if e["kind"].startswith("outcome_")]
    for e in reversed(rows):
        log("EVENT", e["kind"], e["detail"])
    return rows


def staged_gather_tick(client, planner, journal):
    state, s = collect(client)
    staged = Decision(2, "needs", "gather plants for food",
                      "staged route for outcome-bans proof",
                      "designate_gather", {"box": list(RICH_BOX)},
                      goal_key="food:gather")
    with mock.patch("dfagent_harness.planner.decide",
                    return_value=[staged]):
        records = planner.tick(state, manager=None,
                               gather_box=RICH_BOX)
    log("records", json.dumps(
        [(r["action"], r["goal_key"], r["status"])
         for r in records]))
    log("planner status outcome",
        {k: v for k, v in planner.status().items()
         if k.startswith("outcome")})
    return records, s


def main():
    phase = sys.argv[1]
    client = DFHackClient(port=5018, timeout=120.0)
    journal = Journal(STATE_DIR / "journal.db")
    planner = Planner(client=client, journal=journal,
                      backoff_s=0.0, display=":118")
    set_paused(client, True)
    log("phase", phase, "rebuilt pending",
        [f"{e.need}:{e.route}" for e in planner._outcome.pending()],
        "rebuilt failed food",
        planner._outcome.failed_routes("food", 0))
    if phase == "establish":
        records, s = staged_gather_tick(client, planner, journal)
        from dfagent_harness.actions import act as _act
        state, s = collect(client)
        jobs = [j for j in s["jobs"]
                if isinstance(j, dict)
                and j.get("type") == "GatherPlants"]
        log("suspending", len(jobs), "GatherPlants jobs")
        for j in jobs:
            r = _act(client, "suspend_job", job_id=j["id"])
            log("suspend", j["id"], r.ok)
        advance(client, 4200)
        records, s = staged_gather_tick(client, planner, journal)
        rows = events(journal)
        kinds = [e["kind"] for e in rows]
        ok = "outcome_failed" in kinds and (
            "outcome_escalated" in kinds
            or "outcome_blocked" in kinds)
        log("PHASE establish", "OK" if ok else "NOT-PROVEN", kinds)
        journal.close()
        return 0 if ok else 1
    if phase == "restart-check":
        records, s = staged_gather_tick(client, planner, journal)
        actions = [(r["action"], r["goal_key"]) for r in records]
        rows = events(journal)
        ok = ("designate_gather", "food:gather") not in actions
        log("PHASE restart-check", "OK" if ok else "NOT-PROVEN",
            actions)
        journal.close()
        return 0 if ok else 1
    if phase == "expiry":
        # Ban until verdict + 7200; establish advanced 4200 past
        # the expectation, verdict at >= start+3600, so a further
        # 8000 ticks is safely past expiry.
        advance(client, 8000)
        journal.close()
        journal = Journal(STATE_DIR / "journal.db")
        planner = Planner(client=client, journal=journal,
                          backoff_s=0.0, display=":118")
        records, s = staged_gather_tick(client, planner, journal)
        actions = [(r["action"], r["goal_key"], r["status"])
                   for r in records]
        rows = events(journal)
        ok = any(a == "designate_gather" and st == "executed"
                 for a, _g, st in actions)
        log("PHASE expiry", "OK" if ok else "NOT-PROVEN", actions)
        journal.close()
        return 0 if ok else 1
    if phase == "rewind":
        records, s = staged_gather_tick(client, planner, journal)
        actions = [(r["action"], r["goal_key"], r["status"])
                   for r in records]
        rows = events(journal)
        cleared = [e for e in rows
                   if e["kind"] == "outcome_cleared"
                   and "rewound" in e["detail"]]
        ok = (any(a == "designate_gather" and st == "executed"
                  for a, _g, st in actions) and bool(cleared))
        log("PHASE rewind", "OK" if ok else "NOT-PROVEN", actions,
            "cleared rows", len(cleared))
        journal.close()
        return 0 if ok else 1
    log("unknown phase", phase)
    return 2


if __name__ == "__main__":
    sys.exit(main())
