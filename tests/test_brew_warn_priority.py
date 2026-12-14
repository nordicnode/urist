"""Drink/brew warn priority + barrel supply (2026-12-12).

Live scratch audit (copy of the live save, tick 331246, 17
citizens): drink 224u in 23 stacks, 8 empty barrels of 31,
brewable 9 fresh stacks / 13 rotten, 1 Still, 1 Carpenters,
wood 20, no stockpile. Staged to the warn band (drink 18u =
warn max(20, 17), empty barrels 0, brewable 9 stacks) the old
planner's tick 1 proposed NO brew and NO barrel step at all —
warn brew was P3 on the non-survival budget and the warn
branch had no step for 0 barrels / 0 plants / no Still, so
the fort rode warn down to critical before the chain's other
links were addressed; the second-Still build executed instead
of any barrel making. Warn cook/gather got P2 parallel in
food-buffer-rot; warn brew was its stated gap.

Fix pinned here: the whole warn drink chain runs at P2
(survival budget) in parallel — brew, brew-short/zero-plant
gather, barrel top-up to the EMPTY_BARREL_FLOOR counting
queued MakeBarrel jobs, Still build when missing — plus K1/K4
at P2, trend-warn brew at P2 with a trend barrel top-up, the
thirst-death barrel step at P1, and model make_barrel deriving
needs P2. States are the real observe fixture with targeted
mutations (the test_planner discipline); staged values mirror
the live scratch shape above.
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.decision_llm import (  # noqa: E402
    _derive_priority_domain)
from dfagent_harness.planner import (  # noqa: E402
    BARREL_SUPPLY_PER_STILL,
    _is_survival_decision,
    decide,
)

FIXTURE = (Path(__file__).resolve().parent
           / "fixtures" / "observe-athelunol.json")
BOX = (70, 87, 175, 92, 98, 175)
SITES = {"workshop_sites": [(97, 96, 175), (96, 96, 175),
                            (98, 96, 175)],
         "bed_sites": [(92, 90, 175), (93, 90, 175)],
         "farm_site": (90, 95, 175),
         "food_stockpile_box": (93, 87, 176, 97, 91, 176)}


def load_state() -> dict:
    return json.loads(FIXTURE.read_text())


def _set_stock(state, **kw):
    for key, value in kw.items():
        state["stocks"][key] = value


def _add_workshop(state, subtype, bid):
    entry = {"id": bid, "type": "Workshop", "type_id": 0,
             "subtype": subtype,
             "x1": 88, "y1": 85, "x2": 90, "y2": 87, "z": 175,
             "center": [89, 86, 175], "construction_stage": 3,
             "jobs": 0, "contained_items": 0}
    state["buildings"]["list"].append(entry)
    summary = state["buildings"]["summary"]
    for e in summary:
        if e["type"] == "Workshop":
            e["count"] += 1
            break
    else:
        summary.append({"type": "Workshop", "count": 1})
    state["buildings"]["count"] = len(state["buildings"]["list"])


def _plants(state, units, stacks=None):
    state["stocks"]["by_material"] = [
        {"type": "PLANT", "units": units,
         "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL"}]
    if stacks is not None:
        state["stocks"]["brewable_stacks"] = stacks


def _warn_state(drink=18, barrels=0, units=18, stacks=9,
                still=True, carpenter=True):
    """The staged live shape: drink at warn, brewable stacks in
    stock, empty barrels as given, Still/Carpenters as given."""
    state = load_state()
    # wood 20 per the staged shape above (fixture has 3;
    # RR3-11 caps the barrel want at wood - queued, so the
    # floor-sized counts below need the staged wood).
    _set_stock(state, drink_units=drink, empty_barrels=barrels,
               wood_units=20)
    _plants(state, units, stacks)
    if still:
        _add_workshop(state, "Still", 10)
    if carpenter:
        _add_workshop(state, "Carpenters", 11)
    return state


def _by_key(decisions, key):
    return [d for d in decisions if d.goal_key == key]


class WarnChainTests(unittest.TestCase):
    def test_warn_zero_barrels_makes_barrels_p2(self):
        # The scratch tick-1 shape: drink 18, 0 empty barrels,
        # 9 brewable stacks. Old code: no drink decision.
        decisions = decide(_warn_state(), sites=SITES,
                           gather_box=BOX)
        barrels = _by_key(decisions, "drink:barrels")
        self.assertEqual(len(barrels), 1)
        self.assertEqual(barrels[0].priority, 2)
        self.assertTrue(_is_survival_decision(barrels[0]))
        self.assertEqual(barrels[0].action, "queue_job")
        self.assertEqual(barrels[0].kwargs["job"], "make_barrel")
        self.assertEqual(barrels[0].kwargs["building_id"], 11)
        # barrel-throughput: floor = one batch per Still.
        self.assertEqual(barrels[0].kwargs["count"],
                         BARREL_SUPPLY_PER_STILL)
        self.assertIn("0 empty barrels", barrels[0].reason)
        # No brew can land without a barrel.
        self.assertFalse(_by_key(decisions, "drink:brew"))

    def test_warn_brew_and_barrel_topup_parallel_p2(self):
        # 1 empty barrel: brew what lands AND top barrels up in
        # the same tick, both on the survival budget.
        decisions = decide(_warn_state(barrels=1), sites=SITES,
                           gather_box=BOX)
        brews = _by_key(decisions, "drink:brew")
        barrels = _by_key(decisions, "drink:barrels")
        self.assertEqual(len(brews), 1)
        self.assertEqual(brews[0].priority, 2)
        self.assertTrue(_is_survival_decision(brews[0]))
        self.assertEqual(len(barrels), 1)
        self.assertEqual(barrels[0].priority, 2)
        self.assertEqual(barrels[0].kwargs["count"],
                         BARREL_SUPPLY_PER_STILL - 1)

    def test_warn_barrels_at_floor_no_step(self):
        decisions = decide(
            _warn_state(barrels=BARREL_SUPPLY_PER_STILL),
            sites=SITES, gather_box=BOX)
        self.assertFalse(_by_key(decisions, "drink:barrels"))
        brews = _by_key(decisions, "drink:brew")
        self.assertEqual(len(brews), 1)
        self.assertEqual(brews[0].priority, 2)

    def test_queued_barrels_count_toward_floor(self):
        # 0 empty + 5 MakeBarrel already queued (the full
        # per-Still floor): no duplicate order behind a slow
        # carpenter (the old critical x3 requeued every tick).
        state = _warn_state()
        # Live shape: CustomReaction / MAKE WOODEN BARREL
        # (scratch jobs 893-895), not a MakeBarrel job type.
        state["jobs"]["list"].extend(
            {"id": 893 + i, "type": "CustomReaction",
             "job_type": 211, "reaction": "MAKE WOODEN BARREL",
             "pos": [106, 101, 55]} for i in range(5))
        decisions = decide(state, sites=SITES, gather_box=BOX)
        self.assertFalse(_by_key(decisions, "drink:barrels"))

    def test_queued_barrels_partial_topup(self):
        state = _warn_state(barrels=1)
        state["jobs"]["list"].append(
            {"id": 893, "type": "CustomReaction",
             "job_type": 211, "reaction": "MAKE WOODEN BARREL",
             "pos": [106, 101, 55]})
        decisions = decide(state, sites=SITES, gather_box=BOX)
        barrels = _by_key(decisions, "drink:barrels")
        self.assertEqual(len(barrels), 1)
        # 1 empty + 1 queued against the 5 floor.
        self.assertEqual(barrels[0].kwargs["count"], 3)

    def test_warn_no_carpenter_builds_one_p2(self):
        decisions = decide(_warn_state(carpenter=False),
                           sites=SITES, gather_box=BOX)
        barrels = _by_key(decisions, "drink:barrels")
        self.assertEqual(len(barrels), 1)
        self.assertEqual(barrels[0].priority, 2)
        self.assertEqual(barrels[0].action, "build_workshop")
        self.assertEqual(barrels[0].kwargs["kind"], "carpenter")

    def test_warn_zero_plants_gathers_p2(self):
        decisions = decide(_warn_state(barrels=8, units=0,
                                       stacks=0),
                           sites=SITES, gather_box=BOX)
        gathers = _by_key(decisions, "drink:gather")
        self.assertEqual(len(gathers), 1)
        self.assertEqual(gathers[0].priority, 2)
        self.assertIn("no brewable plants", gathers[0].reason)

    def test_warn_brew_short_gather_p2(self):
        # Stacks held by queued brews: gather at P2, not P3.
        state = _warn_state(barrels=9, units=18, stacks=6)
        state["jobs"]["list"] = [
            {"id": 600 + i, "type": "CustomReaction",
             "job_type": 211,
             "reaction": "BREW_DRINK_FROM_PLANT",
             "pos": [50, 50, 175]} for i in range(6)]
        decisions = decide(state, sites=SITES, gather_box=BOX)
        gathers = _by_key(decisions, "drink:gather")
        self.assertEqual(len(gathers), 1)
        self.assertEqual(gathers[0].priority, 2)

    def test_warn_no_still_builds_still_p2(self):
        decisions = decide(_warn_state(still=False, barrels=8),
                           sites=SITES, gather_box=BOX)
        builds = _by_key(decisions, "drink:still")
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].priority, 2)
        self.assertEqual(builds[0].kwargs["kind"], "still")

    def test_above_warn_no_barrel_step_without_trend(self):
        # Superseded by barrel-throughput: above warn with 0
        # empties the STANDING supply step fires (live drink
        # 331u, decisions 973/980/989 blocked at 0 empties);
        # only the brew stays gated on the drink level. Full
        # standing-step coverage: test_barrel_throughput.py.
        decisions = decide(_warn_state(drink=224, barrels=0),
                           sites=SITES, gather_box=BOX)
        barrels = _by_key(decisions, "drink:barrels")
        self.assertEqual(len(barrels), 1)
        self.assertEqual(barrels[0].priority, 2)
        self.assertFalse(_by_key(decisions, "drink:brew"))


class TrendAndDeathTests(unittest.TestCase):
    def test_trend_warn_brew_p2(self):
        state = _warn_state(drink=60, barrels=8)
        trends = {"drink": {"level": 60, "burn_rate": 3.0,
                            "days_left": 15.0}}
        decisions = decide(state, sites=SITES, gather_box=BOX,
                           trends=trends)
        brews = _by_key(decisions, "drink:brew:trend")
        self.assertEqual(len(brews), 1)
        self.assertEqual(brews[0].priority, 2)
        self.assertTrue(_is_survival_decision(brews[0]))

    def test_trend_warn_barrel_topup_p2(self):
        # Above level warn, trend warn, barrels below floor:
        # the barrel step fires so the trend brew can land.
        state = _warn_state(drink=60, barrels=1)
        trends = {"drink": {"level": 60, "burn_rate": 3.0,
                            "days_left": 15.0}}
        decisions = decide(state, sites=SITES, gather_box=BOX,
                           trends=trends)
        barrels = _by_key(decisions, "drink:barrels")
        self.assertEqual(len(barrels), 1)
        self.assertEqual(barrels[0].priority, 2)
        # barrel-throughput: the standing step (2a2b) now
        # covers this shape before the trend branch; one copy.
        self.assertIn("standing barrel supply",
                      barrels[0].reason)

    def test_critical_barrels_queued_guard(self):
        state = _warn_state(drink=2)
        state["jobs"]["list"].extend(
            {"id": 893 + i, "type": "CustomReaction",
             "job_type": 211, "reaction": "MAKE WOODEN BARREL",
             "pos": [106, 101, 55]} for i in range(5))
        decisions = decide(state, sites=SITES, gather_box=BOX)
        self.assertFalse(_by_key(decisions, "drink:barrels"))


class ModelDerivationTests(unittest.TestCase):
    def test_model_make_barrel_is_survival(self):
        self.assertEqual(
            _derive_priority_domain(
                "queue_job", {"job": "make_barrel"}),
            ("needs", 2))
        self.assertEqual(
            _derive_priority_domain("task:make_barrel", {}),
            ("needs", 2))


if __name__ == "__main__":
    unittest.main()


class StocksLuaBarrelTests(unittest.TestCase):
    """empty_barrels means brew-available (static pin, the
    test_bed_count style — no Lua interpreter offline; the
    execution proof is the live scratch collect). Live shape:
    empty barrel 10387 idle inside food pile #15
    (104,88)-(106,90) z55 max_barrels 9, brews cancelling
    "Needs empty food storage item"."""

    LUA = (Path(__file__).resolve().parent.parent / "src"
           / "dfagent_harness" / "lua"
           / "stocks.lua").read_text()

    def test_empty_barrels_exclude_pile_and_in_job(self):
        self.assertIn("stockpile_rects", self.LUA)
        self.assertIn("df.building_type.Stockpile", self.LUA)
        self.assertIn(
            "and not it.flags.forbid and not it.flags.in_job\n"
            "        and not in_stockpile(it) then", self.LUA)


class OutcomeBarrelsRouteTests(unittest.TestCase):
    def test_barrels_route_in_drink_ladder(self):
        from dfagent_harness.outcome import (
            ROUTE_LADDERS, classify, metric_values)
        self.assertEqual(
            ROUTE_LADDERS["drink"],
            ("brew", "barrels", "gather", "farm"))
        self.assertEqual(
            classify("queue_job", {"job": "make_barrel"},
                     "drink:barrels"),
            ("drink", "barrels"))
        self.assertEqual(
            classify("build_workshop", {"kind": "carpenter"},
                     "drink:barrels"),
            ("drink", "barrels"))
        # Total barrels metric: available empties are claimed
        # between collects and false-failed live.
        self.assertEqual(
            metric_values({"items_by_type": {"BARREL": 36}})
            ["total_barrels"], 36)
        self.assertIsNone(
            metric_values({"items_by_type": {"BARREL": "x"}})
            ["total_barrels"])
        self.assertIsNone(metric_values(None)["total_barrels"])
