#!/usr/bin/env python3
"""THR-B live observation on merged main (47b719c in c9656ef):
aged starved decision executes under fresh P1 pressure,
survival still first.

Scratch DF (:175 / RPC 5075, brew-warn-base live-save copy, no
daemon). Drives the real Planner.tick model path: a stub model
decider returns decisions in the live shapes (needs:craft P4
queue_job make_craft on the idle Craftsdwarfs #10; fresh P1
production queue_job make_barrel on Carpenters #3; threat P1
set_civilian_alert on the existing Shelter burrow), the safety
net merges and sorts for real, budgets spend for real, act()
executes against the game for real, and the journal records it.

Disclosed staging: the deferral age. Ages are Planner state
(_deferred_first_seen, reset on daemon restart), so the driver
seeds it to the two ages the live journal actually showed for
needs:craft (3215, then 26544 — the live journal's actual needs:craft ages, ids 965/971)
instead of advancing the scratch game ~10k ticks between legs.
Everything else — collect, merge, sort, budgets, execution,
verification, journal — is the production path.

Leg 1 (age 3215, below STARVED_AGE_TICKS): fresh P1 production
executes, aged craft defers (the pre-fix behaviour, preserved
below the threshold).
Leg 2 (age 26544, starved, plus threat P1 and TWO fresh P1
production rows): threat executes first, aged craft executes
on the non-survival slot, both fresh P1 rows defer. Game effects verified by re-collect: alert
raised, craft job present at #10.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

REPO = Path("/home/hatch/workspace/df-agent-harness")
WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/thr-b-live-obs")
SCRATCH = REPO / "scratch" / "thr-b-live-obs"
sys.path.insert(0, str(WT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness.clock import absolute_tick_from_state  # noqa: E402
from dfagent_harness.decision_llm import ModelAttempt  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    STARVED_AGE_TICKS, Decision, Journal, Planner)


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def craft() -> Decision:
    return Decision(
        priority=4, domain="needs",
        decision="make a wood craft (craft relief)",
        reason="a citizen's CraftObject need is deeply unmet "
               "(live shape, THR-B bar 2 proof)",
        action="queue_job",
        kwargs={"building_id": 10, "job": "make_craft",
                "count": 1},
        goal_key="needs:craft")


def fresh_production(goal_key: str) -> Decision:
    return Decision(
        priority=1, domain="production",
        decision="make a barrel", reason="fresh P1 production "
                                        "(THR-B bar 2 proof)",
        action="queue_job",
        kwargs={"building_id": 3, "job": "make_barrel",
                "count": 1},
        goal_key=goal_key)


def fresh_cage() -> Decision:
    # Distinct kwargs from fresh-2 (identical rows dedup in
    # merge — observed); make_cage at Carpenters #3 is the
    # live jail:cages shape (journal id 1188).
    return Decision(
        priority=1, domain="production",
        decision="make a cage", reason="fresh P1 production "
                                        "(THR-B live obs proof)",
        action="queue_job",
        kwargs={"building_id": 3, "job": "make_cage",
                "count": 1},
        goal_key="production:fresh-3")


def threat() -> Decision:
    return Decision(
        priority=1, domain="threat",
        decision="raise the civilian alert",
        reason="hostiles on the map (THR-B bar 2 proof)",
        action="set_civilian_alert",
        kwargs={"burrow_name": "Shelter",
                "alert_name": "Shelter Alert"},
        goal_key="threat:shelter_alert")


class StubDecider:
    """Model-decider seam: returns the leg's decisions."""

    def __init__(self) -> None:
        self.decisions: list[Decision] = []

    def decide(self, snapshot_text, tick=None, dig_site=None,
               buildings=None, jobs=None):
        return ModelAttempt(decisions=list(self.decisions),
                            decider="llm:thr-b-proof",
                            fallback_reason=None)


def show(records) -> None:
    for r in records:
        log(f"  record {r.get('goal_key')} P{r.get('priority')} "
            f"{r.get('domain')} -> {r.get('status')}"
            + (f" age={r['age_ticks']} "
               f"eff={r['effective_priority']}"
               if "age_ticks" in r else ""))


def main() -> int:
    c = DFHackClient("127.0.0.1", 5075, timeout=60)
    state_dir = SCRATCH / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    journal_path = state_dir / "journal.db"
    if journal_path.exists():
        journal_path.unlink()
    journal = Journal(journal_path)
    stub = StubDecider()
    planner = Planner(client=c, journal=journal, backoff_s=0.0,
                      max_actions_per_tick=2,
                      max_other_actions_per_tick=1,
                      model_decider=stub)

    # -- Leg 1: age 3215 (below threshold) --------------------
    state = collect(c)
    now = absolute_tick_from_state(state)
    log(f"leg1 collect tick={now} date="
        f"{(state.get('status') or {}).get('date')} "
        f"paused={(state.get('status') or {}).get('paused')}")
    assert isinstance(now, int)
    assert 3215 < STARVED_AGE_TICKS <= 26544
    planner._deferred_first_seen["needs:craft"] = now - 3215
    stub.decisions = [craft(), fresh_production("production:fresh-1")]
    records = planner.tick(state, snapshot_text="thr-b proof")
    show(records)
    by_goal = {r["goal_key"]: r["status"] for r in records}
    assert by_goal.get("production:fresh-1") == "executed", by_goal
    assert by_goal.get("needs:craft") == "deferred", by_goal
    log("LEG1 PASS: age 3215 craft deferred behind fresh P1 "
        "production (below starved threshold)")

    # -- Leg 2: age 26544 (starved) + threat P1 + 2x fresh P1 --
    state = collect(c)
    now = absolute_tick_from_state(state)
    log(f"leg2 collect tick={now}")
    planner._deferred_first_seen["needs:craft"] = now - 26544
    stub.decisions = [fresh_production("production:fresh-2"),
                      fresh_cage(),
                      craft(), threat()]
    records = planner.tick(state, snapshot_text="thr-b proof")
    show(records)
    order = [(r["goal_key"], r["status"]) for r in records]
    by_goal = dict(order)
    assert by_goal.get("threat:shelter_alert") == "executed", order
    assert by_goal.get("needs:craft") == "executed", order
    assert by_goal.get("production:fresh-2") == "deferred", order
    assert by_goal.get("production:fresh-3") == "deferred", order
    executed = [g for g, s in order if s == "executed"]
    assert executed[0] == "threat:shelter_alert", executed
    assert executed.index("needs:craft") < len(executed), executed
    log(f"LEG2 PASS: executed order {executed}; fresh P1 "
        "production deferred behind starved craft")

    # -- Game effects ------------------------------------------
    state = collect(c)
    burrows = state.get("burrows") or {}
    log(f"burrows after: civ_alert_idx="
        f"{burrows.get('civ_alert_idx')} alerts="
        f"{json.dumps(burrows.get('alerts'))}")
    assert burrows.get("civ_alert_idx") not in (0, None), burrows
    jobs = (state.get("jobs") or {}).get("list") or []
    # Jobs carry pos, not building_id: Craftsdwarfs #10 centre
    # is [101, 90, 55] on this save (collect-verified).
    craft_jobs = [j for j in jobs if isinstance(j, dict)
                  and j.get("type") == "MakeCrafts"
                  and j.get("pos") == [101, 90, 55]]
    log(f"MakeCrafts jobs at Craftsdwarfs #10: "
        f"{[(j.get('id'), j.get('name'), j.get('pos')) for j in craft_jobs]}")
    assert craft_jobs, "craft job not present in game"
    log(f"paused at end: "
        f"{(state.get('status') or {}).get('paused')}")
    rows = journal.recent_decisions(limit=30)
    for r in reversed(rows):
        if r["goal_key"] in ("needs:craft", "production:fresh-1",
                             "production:fresh-2", "production:fresh-3",
                             "threat:shelter_alert"):
            log(f"journal #{r['id']} {r['goal_key']} "
                f"P{r['priority']} {r['status']} "
                f"detail={r.get('detail')}")
    journal.close()
    c.close()
    log("PROOF-OK thr-b live observation on merged main")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
