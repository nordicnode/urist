"""Standing empty-barrel supply (barrel-throughput, 2026-12-13).

Live journal shape: drink 331u (warn ~25, decision 963),
brewable plants 109-156, wood 12-17, 1 Still (bldg_1), idle
Carpenters (bldg_3). The model brewed in batches sized to the
empties on hand (x3/x5/x6, decisions 959/967/970/976),
draining them to 0; brewing then BLOCKED at 0 empty barrels
(973/980/989) until the model improvised make_barrel itself.
The barrel floor only fired inside the drink
warn/critical/trend/death branches — at drink 331 none ran,
and under the LLM decider the rule engine only runs as the
safety net, which had no barrel step (wood/stone supply ride
it; barrels did not).

Fix pinned here: a standing supply step at needs P2 in
decide() and the safety net, gated only on a Still standing,
brewable plants in stock, citizens alive and wood not known
0, topping empties + queued MakeBarrel jobs (live shape:
CustomReaction / "MAKE WOODEN BARREL", scratch jobs 893-895)
up to one brew batch per Still (5, cap 10). States are the
real observe fixture with targeted mutations; staged values
mirror the live journal shape above.
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.planner import (  # noqa: E402
    BARREL_SUPPLY_CAP,
    BARREL_SUPPLY_PER_STILL,
    Decision,
    _barrel_floor,
    _safety_net_decisions,
    decide,
    state_summary,
)

FIXTURE = (Path(__file__).resolve().parent
           / "fixtures" / "observe-athelunol.json")
BOX = (70, 87, 175, 92, 98, 175)
SITES = {"workshop_sites": [(97, 96, 175), (96, 96, 175),
                            (98, 96, 175)],
         "bed_sites": [(92, 90, 175), (93, 90, 175)],
         "farm_site": (90, 95, 175),
         "food_stockpile_box": (93, 87, 176, 97, 91, 176)}


def _add_workshop(state, subtype, bid):
    state["buildings"]["list"].append(
        {"id": bid, "type": "Workshop", "type_id": 0,
         "subtype": subtype, "x1": 88, "y1": 85, "x2": 90,
         "y2": 87, "z": 175, "center": [89, 86, 175],
         "construction_stage": 3, "jobs": 0,
         "contained_items": 0})
    state["buildings"]["count"] = len(state["buildings"]["list"])


def _live_state(drink=331, barrels=0, plants=147, wood=12,
                stills=1, carpenter=True):
    """The live blocked shape (decisions 963/973): drink far
    above warn, plants and wood in stock, empties as given."""
    state = json.loads(FIXTURE.read_text())
    state["stocks"].update(drink_units=drink,
                           empty_barrels=barrels,
                           wood_units=wood)
    state["stocks"]["by_material"] = [
        {"type": "PLANT", "units": plants,
         "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL"}]
    state["stocks"]["brewable_stacks"] = 30
    for i in range(stills):
        _add_workshop(state, "Still", 10 + i)
    if carpenter:
        _add_workshop(state, "Carpenters", 20)
    return state


def _barrels(decisions):
    return [d for d in decisions if d.goal_key == "drink:barrels"]


class StandingSupplyTests(unittest.TestCase):
    def test_blocked_shape_makes_barrels_above_warn(self):
        decisions = decide(_live_state(), sites=SITES,
                           gather_box=BOX)
        barrels = _barrels(decisions)
        self.assertEqual(len(barrels), 1)
        self.assertEqual(barrels[0].priority, 2)
        self.assertEqual(barrels[0].domain, "needs")
        self.assertEqual(barrels[0].action, "queue_job")
        self.assertEqual(barrels[0].kwargs["job"], "make_barrel")
        self.assertEqual(barrels[0].kwargs["building_id"], 20)
        self.assertEqual(barrels[0].kwargs["count"],
                         BARREL_SUPPLY_PER_STILL)
        self.assertIn("standing barrel supply", barrels[0].reason)
        self.assertIn("331u", barrels[0].reason)

    def test_partial_empties_top_up_to_floor(self):
        # Decision 987 shape: 1 empty left, batch capped at 1.
        decisions = decide(_live_state(barrels=1), sites=SITES,
                           gather_box=BOX)
        barrels = _barrels(decisions)
        self.assertEqual(len(barrels), 1)
        self.assertEqual(barrels[0].kwargs["count"],
                         BARREL_SUPPLY_PER_STILL - 1)

    def test_at_floor_no_step(self):
        decisions = decide(
            _live_state(barrels=BARREL_SUPPLY_PER_STILL),
            sites=SITES, gather_box=BOX)
        self.assertFalse(_barrels(decisions))

    def test_queued_barrels_count_toward_floor(self):
        state = _live_state()
        state["jobs"]["list"].extend(
            {"id": 893 + i, "type": "CustomReaction",
             "job_type": 211, "reaction": "MAKE WOODEN BARREL",
             "pos": [106, 101, 55]}
            for i in range(BARREL_SUPPLY_PER_STILL))
        decisions = decide(state, sites=SITES, gather_box=BOX)
        self.assertFalse(_barrels(decisions))

    def test_floor_scales_per_still_and_caps(self):
        two = state_summary(_live_state(stills=2))
        self.assertEqual(_barrel_floor(two),
                         2 * BARREL_SUPPLY_PER_STILL)
        many = state_summary(_live_state(stills=5))
        self.assertEqual(_barrel_floor(many), BARREL_SUPPLY_CAP)
        decisions = decide(_live_state(stills=2), sites=SITES,
                           gather_box=BOX)
        self.assertEqual(_barrels(decisions)[0].kwargs["count"],
                         2 * BARREL_SUPPLY_PER_STILL)

    def test_no_plants_no_step(self):
        decisions = decide(_live_state(plants=0), sites=SITES,
                           gather_box=BOX)
        self.assertFalse(_barrels(decisions))

    def test_no_still_no_step(self):
        decisions = decide(_live_state(stills=0), sites=SITES,
                           gather_box=BOX)
        self.assertFalse(_barrels(decisions))

    def test_known_zero_wood_stands_down(self):
        # The queue would fail its precondition every tick;
        # wood supply refills the reserve first.
        decisions = decide(_live_state(wood=0), sites=SITES,
                           gather_box=BOX)
        self.assertFalse(_barrels(decisions))

    def test_no_carpenter_builds_one(self):
        decisions = decide(_live_state(carpenter=False),
                           sites=SITES, gather_box=BOX)
        barrels = _barrels(decisions)
        self.assertEqual(len(barrels), 1)
        self.assertEqual(barrels[0].action, "build_workshop")
        self.assertEqual(barrels[0].kwargs["kind"], "carpenter")

    def test_critical_copy_not_duplicated(self):
        # Drink critical, 0 empties: the P1 critical step is
        # the one copy; the standing P2 step stands down.
        decisions = decide(_live_state(drink=2), sites=SITES,
                           gather_box=BOX)
        barrels = _barrels(decisions)
        self.assertEqual(len(barrels), 1)
        self.assertEqual(barrels[0].priority, 1)


class SafetyNetTests(unittest.TestCase):
    def test_rides_safety_net_on_model_tick(self):
        net = _safety_net_decisions(_live_state(), [], SITES, [])
        barrels = _barrels(net)
        self.assertEqual(len(barrels), 1)
        self.assertEqual(barrels[0].priority, 2)
        self.assertEqual(barrels[0].decider, "rule")
        self.assertEqual(barrels[0].fallback_reason,
                         "safety_net")

    def test_model_make_barrel_suppresses_net_copy(self):
        model = [Decision(2, "needs", "make barrels", "model",
                          "queue_job",
                          {"building_id": 20,
                           "job": "make_barrel", "count": 3},
                          goal_key="drink:barrels")]
        net = _safety_net_decisions(_live_state(), [], SITES,
                                    model)
        self.assertFalse(_barrels(net))

    def test_blocked_goal_suppresses_net_copy(self):
        net = _safety_net_decisions(
            _live_state(), [], SITES, [],
            blocked=frozenset({"drink:barrels"}))
        self.assertFalse(_barrels(net))


if __name__ == "__main__":
    unittest.main()
