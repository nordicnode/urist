"""Wood supply chain (2026-12-13).

Live scratch audit (copy of the live save, tick 364643,
17 citizens): wood 1u, empty barrels 0, drink 26u, 1 Carpenters,
3 beds, food stockpile only, 2 CUTWOOD holders, all HAUL_WOOD.
The old planner proposed a wood craft (craft relief: stone 0,
so wood) and a bed — burning the last log two ways — and no
felling step at all: designate_chop existed as an action but
no rule emitted it. 1,392 trees stood at z55 (probe_plants
kind='tree', 44.9 s wall as per-tree JSON — the compact
probe_trees.lua field replaces it).

Fix pinned here: below WOOD_FLOOR the planner fells (needs P2,
parallel with the drink chain), ensures CUTWOOD/HAUL_WOOD
hands and a wood stockpile, rides the safety net on model
ticks; craft relief / charcoal burn only surplus wood above
the floor; beds never burn the barrel reserve; model
designate_chop and wood stockpiles derive needs P2. States are
the real observe fixture with targeted mutations; staged
values mirror the live scratch shape above.
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.decision_llm import (  # noqa: E402
    _derive_priority_domain)
from dfagent_harness.planner import (  # noqa: E402
    _is_survival_decision, _safety_net_decisions, decide)
from dfagent_harness.wood_supply import (  # noqa: E402
    WOOD_FLOOR, score_chop_field, wood_stockpile_state,
    wood_supply_steps)

FIXTURE = (Path(__file__).resolve().parent
           / "fixtures" / "observe-athelunol.json")
CHOP = (98, 92, 55, 101, 100, 55)
SITES = {"workshop_sites": [(97, 96, 175)],
         "bed_sites": [(92, 90, 175)],
         "food_stockpile_box": (93, 87, 175, 97, 91, 175),
         "wood_stockpile_box": (88, 87, 175, 92, 91, 175)}


def load_state() -> dict:
    return json.loads(FIXTURE.read_text())


def _set_stock(state, **kw):
    for key, value in kw.items():
        state["stocks"][key] = value


def _add_building(state, btype, subtype, bid, cats=None):
    entry = {"id": bid, "type": btype, "type_id": 0,
             "subtype": subtype, "x1": 88, "y1": 85,
             "x2": 90, "y2": 87, "z": 175,
             "center": [89, 86, 175], "construction_stage": 3,
             "jobs": 0, "contained_items": 0}
    if cats is not None:
        entry["stockpile_categories"] = cats
    state["buildings"]["list"].append(entry)
    state["buildings"]["count"] = len(state["buildings"]["list"])


def _wood_state(wood=1, barrels=0):
    """The live scratch shape: wood low, no empty barrels, a
    carpenter, a food pile and no wood pile."""
    state = load_state()
    _set_stock(state, wood_units=wood, stone_units=0,
               empty_barrels=barrels, drink_units=26)
    _add_building(state, "Workshop", "Carpenters", 3)
    _add_building(state, "Stockpile", None, 15, cats=["food"])
    return state


def _wood_decisions(state, **kw):
    kw.setdefault("sites", SITES)
    kw.setdefault("chop_box", CHOP)
    return [d for d in decide(state, **kw)
            if d.goal_key.startswith("wood:")
            or d.goal_key.startswith("labor:CUTWOOD")
            or d.goal_key.startswith("labor:HAUL_WOOD")]


class WoodSupplyRuleTests(unittest.TestCase):
    def test_below_floor_fells_and_stockpiles_p2(self):
        got = _wood_decisions(_wood_state())
        by_key = {d.goal_key: d for d in got}
        self.assertIn("wood:chop", by_key)
        self.assertIn("wood:stockpile", by_key)
        chop = by_key["wood:chop"]
        self.assertEqual(chop.action, "designate_chop")
        self.assertEqual(chop.kwargs, {"box": list(CHOP)})
        self.assertEqual((chop.priority, chop.domain), (2, "needs"))
        self.assertTrue(_is_survival_decision(chop))
        pile = by_key["wood:stockpile"]
        self.assertEqual(pile.action, "create_stockpile")
        self.assertEqual(pile.kwargs["category"], "wood")
        self.assertEqual(pile.kwargs["pos"], [88, 87, 175])
        # Fixture citizens: one CUTWOOD holder, all HAUL_WOOD —
        # no labor toggle while hands exist.
        self.assertFalse([d for d in got
                          if d.action == "labor_toggle"])

    def test_at_floor_silent_when_pile_exists(self):
        state = _wood_state(wood=WOOD_FLOOR)
        _add_building(state, "Stockpile", None, 16, cats=["wood"])
        self.assertEqual(_wood_decisions(state), [])

    def test_pile_retries_at_floor(self):
        # Live scratch: first pile attempt failed site-not-free,
        # wood then rose past the floor — the pile step is
        # standing infrastructure and must still fire.
        got = _wood_decisions(_wood_state(wood=13))
        self.assertEqual([d.goal_key for d in got],
                         ["wood:stockpile"])

    def test_unknown_wood_silent(self):
        state = _wood_state()
        _set_stock(state, wood_units=None)
        self.assertEqual(_wood_decisions(state), [])

    def test_in_flight_fell_jobs_cover_deficit(self):
        state = _wood_state(wood=4)
        state["jobs"]["list"] = [
            {"id": 900 + i, "type": "FellTree",
             "pos": [98, 92, 55]} for i in range(2)]
        # 4 + 2*3 = 10 = floor: no new designation.
        self.assertFalse([d for d in _wood_decisions(state)
                          if d.goal_key == "wood:chop"])

    def test_backlog_cap_stops_designation(self):
        state = _wood_state(wood=0)
        state["jobs"]["list"] = [
            {"id": 900 + i, "type": "FellTree",
             "pos": [98, 92, 55]} for i in range(10)]
        self.assertFalse([d for d in _wood_decisions(state)
                          if d.goal_key == "wood:chop"])

    def test_no_chop_box_held_log_when_critical(self):
        got = _wood_decisions(_wood_state(wood=1), chop_box=None)
        held = [d for d in got if d.goal_key == "wood:chop:held"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0].action, "log")
        self.assertIn("no chop box", held[0].reason)

    def test_no_chop_box_quiet_above_barrel_batch(self):
        got = _wood_decisions(_wood_state(wood=5), chop_box=None)
        self.assertFalse([d for d in got
                          if d.goal_key.startswith("wood:chop")])

    def test_cutwood_toggle_when_no_holder(self):
        state = _wood_state()
        for c in state["units"]["citizens"]:
            c["labors"] = [l for l in c.get("labors", [])
                           if l != "CUTWOOD"]
        got = [d for d in _wood_decisions(state)
               if d.goal_key.startswith("labor:CUTWOOD")]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].kwargs["labor"], "CUTWOOD")
        self.assertTrue(got[0].kwargs["on"])
        self.assertEqual(got[0].priority, 2)

    def test_second_cutter_when_backlog(self):
        state = _wood_state(wood=0)
        state["jobs"]["list"] = [
            {"id": 900 + i, "type": "FellTree",
             "pos": [98, 92, 55]} for i in range(3)]
        got = [d for d in _wood_decisions(state)
               if d.goal_key.startswith("labor:CUTWOOD")]
        self.assertEqual(len(got), 1)

    def test_haul_wood_recovery_when_nobody_holds_it(self):
        state = _wood_state()
        for c in state["units"]["citizens"]:
            c["labors"] = [l for l in c.get("labors", [])
                           if l != "HAUL_WOOD"]
        got = [d for d in _wood_decisions(state)
               if d.goal_key.startswith("labor:HAUL_WOOD")]
        self.assertEqual(len(got), 1)

    def test_wood_pile_exists_no_stockpile_step(self):
        state = _wood_state()
        _add_building(state, "Stockpile", None, 16, cats=["wood"])
        self.assertFalse([d for d in _wood_decisions(state)
                          if d.goal_key == "wood:stockpile"])

    def test_wood_pile_never_takes_food_box(self):
        state = load_state()
        _set_stock(state, wood_units=1)
        sites = dict(SITES)
        sites["wood_stockpile_box"] = sites["food_stockpile_box"]
        got = _wood_decisions(state, sites=sites)
        self.assertFalse([d for d in got
                          if d.goal_key == "wood:stockpile"])

    def test_safety_net_carries_wood_steps(self):
        net = _safety_net_decisions(
            _wood_state(), None, SITES, [], chop_box=CHOP)
        keys = {d.goal_key for d in net}
        self.assertIn("wood:chop", keys)
        self.assertIn("wood:stockpile", keys)
        for d in net:
            if d.goal_key.startswith("wood:"):
                self.assertEqual(d.decider, "rule")
                self.assertEqual(d.fallback_reason, "safety_net")

    def test_safety_net_drops_held_log(self):
        net = _safety_net_decisions(
            _wood_state(), None, SITES, [], chop_box=None)
        self.assertFalse([d for d in net
                          if d.goal_key == "wood:chop:held"])


class WoodReserveConsumerTests(unittest.TestCase):
    def test_craft_relief_does_not_burn_reserve_wood(self):
        # Live shape: sole breaking dwarf, stone 0, wood 1,
        # craftsdwarf stands — old rule queued a wood craft
        # against the last log.
        state = _wood_state(wood=1)
        _add_building(state, "Workshop", "Craftsdwarfs", 10)
        citizen = state["units"]["citizens"][0]
        state["units"]["citizens"] = [citizen]
        citizen["labors"] = ["WOOD_CRAFT", "CUTWOOD", "HAUL_WOOD"]
        citizen.setdefault("needs", []).append(
            {"need": "CraftObject", "focus": -70330})
        got = decide(state, sites=SITES, chop_box=CHOP)
        self.assertFalse([d for d in got
                          if d.goal_key == "needs:craft"])
        self.assertTrue([d for d in got
                         if d.goal_key == "wood:chop"])

    def test_craft_relief_burns_surplus_wood(self):
        state = _wood_state(wood=85)
        _add_building(state, "Workshop", "Craftsdwarfs", 10)
        citizen = state["units"]["citizens"][0]
        state["units"]["citizens"] = [citizen]
        citizen["labors"] = ["WOOD_CRAFT"]
        citizen.setdefault("needs", []).append(
            {"need": "CraftObject", "focus": -70330})
        got = decide(state, sites=SITES, chop_box=CHOP)
        crafts = [d for d in got if d.goal_key == "needs:craft"]
        self.assertEqual(len(crafts), 1)
        self.assertIn("wood 85u", crafts[0].reason)

    def test_beds_never_burn_barrel_reserve(self):
        # Wood 3, empty barrels 0: every log is barrel reserve.
        got = decide(_wood_state(wood=3, barrels=0),
                     sites=SITES, chop_box=CHOP)
        self.assertFalse([d for d in got
                          if d.goal_key == "production:make_bed"])
        # Wood 5: beds draw only the 2 above the reserve.
        got = decide(_wood_state(wood=5, barrels=0),
                     sites=SITES, chop_box=CHOP)
        beds = [d for d in got
                if d.goal_key == "production:make_bed"]
        self.assertEqual(len(beds), 1)
        self.assertEqual(beds[0].kwargs["count"], 2)
        # Barrels at floor: reserve waived.
        got = decide(_wood_state(wood=3, barrels=3),
                     sites=SITES, chop_box=CHOP)
        beds = [d for d in got
                if d.goal_key == "production:make_bed"]
        self.assertEqual(len(beds), 1)
        self.assertEqual(beds[0].kwargs["count"], 3)


class ChopFieldScoreTests(unittest.TestCase):
    # Live nearest trees to the fort centre (97,97) z55,
    # probe_plants kind='tree' 2026-12-13 (pos tiles).
    FIELD = tuple(
        (x, y, 55, 0) for x, y in [
            (101, 100), (98, 92), (99, 103), (93, 102),
            (90, 98), (92, 103), (102, 103), (104, 101),
            (103, 104), (100, 88), (91, 89), (103, 89)])

    def test_box_covers_deficit_trees_near_centre(self):
        box, outcomes = score_chop_field(
            self.FIELD, [55], (97, 97), set(), deficit=9)
        self.assertIsNotNone(box)
        covered = [p for p in self.FIELD
                   if box[0] <= p[0] <= box[3]
                   and box[1] <= p[1] <= box[4]]
        self.assertGreaterEqual(len(covered), 3)
        self.assertEqual(box[2], 55)
        self.assertTrue(outcomes)

    def test_marked_and_jobbed_excluded(self):
        field = ((98, 92, 55, 1), (101, 100, 55, 0),
                 (99, 103, 55, 0))
        box, _ = score_chop_field(
            field, [55], (97, 97), {(101, 100, 55)}, deficit=3)
        self.assertEqual(box, (99, 103, 55, 99, 103, 55))

    def test_no_trees_none(self):
        box, _ = score_chop_field(
            (), [55], (97, 97), set(), deficit=9)
        self.assertIsNone(box)

    def test_malformed_never_raises(self):
        for args in [(None, [55], None, None, 9),
                     ("x", "y", "z", "w", "v"),
                     (self.FIELD, [55], (97, 97), set(), 0)]:
            box, _ = score_chop_field(*args)
            self.assertIsNone(box)


class WoodStockpileStateTests(unittest.TestCase):
    def test_categories(self):
        self.assertTrue(wood_stockpile_state(
            [{"type": "Stockpile",
              "stockpile_categories": ["wood"]}]))
        self.assertFalse(wood_stockpile_state(
            [{"type": "Stockpile",
              "stockpile_categories": ["food"]}]))
        self.assertIsNone(wood_stockpile_state(
            [{"type": "Stockpile"}]))
        self.assertIsNone(wood_stockpile_state(None))
        self.assertFalse(wood_stockpile_state([]))


class ModelDerivationTests(unittest.TestCase):
    def test_chop_and_wood_pile_are_needs_p2(self):
        self.assertEqual(
            _derive_priority_domain("designate_chop",
                                    {"box": list(CHOP)}),
            ("needs", 2))
        self.assertEqual(
            _derive_priority_domain(
                "create_stockpile", {"category": "wood"}),
            ("needs", 2))
        # Stone-supply: a stone pile is needs P2 like wood
        # (mined boulders hauled to one pile feed the mason).
        self.assertEqual(
            _derive_priority_domain(
                "create_stockpile", {"category": "stone"}),
            ("needs", 2))


class StocksLuaTests(unittest.TestCase):
    def test_forbidden_logs_not_usable_wood(self):
        # Live scratch 2026-12-13: 11 of 12 logs forbidden read
        # wood_units 12 under the old count — the reserve floor
        # looked met while the carpenter could fetch only 1.
        lua = (Path(__file__).resolve().parent.parent / "src"
               / "dfagent_harness" / "lua" / "stocks.lua"
               ).read_text()
        # Since stocks-forbidden-audit the forbid exclusion is
        # the shared usable() definition, not a wood-only guard.
        self.assertIn("local function usable(it, perishable)", lua)
        self.assertIn("if t == df.item_type.WOOD then", lua)


class StepsDirectTests(unittest.TestCase):
    def test_malformed_summary(self):
        self.assertEqual(wood_supply_steps(None, CHOP, None), [])
        self.assertEqual(
            wood_supply_steps({"wood": "1"}, CHOP, None), [])


if __name__ == "__main__":
    unittest.main()
