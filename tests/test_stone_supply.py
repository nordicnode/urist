"""Stone supply chain (2026-12-13).

Live evidence (decisions 899-901): stone stock 0 blocking
mason/smelter/forge/wood-furnace builds while the model
improvised a dig; brew blocked on 0 empty barrels with 109
brewable plants (the wood/barrel chain binding in parallel).
The old planner dug only at stone exactly 0, at expansion P5,
suppressed on any drink decision, on rule ticks only — the
safety net carried no dig, so on model ticks stone refilled
only when the model thought of it. No reserve floor existed:
every consumer drew the same stock to zero. No stone
stockpile rule, no HAUL_STONE ensure; MINE toggled only by
decide() rule 1c.

Fix pinned here: below STONE_FLOOR the planner digs (needs
P2, parallel with the drink/wood chains), ensures MINE (want
2) / HAUL_STONE hands and a stone stockpile, rides the safety
net on model ticks; craft relief burns only surplus stone
above the floor; model digs and stone stockpiles derive needs
P2. States are the real observe fixture (stone 0, one MINE
holder, every citizen HAUL_STONE, wagon only) with targeted
mutations mirroring the live shape.
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.decision_llm import (  # noqa: E402
    _derive_priority_domain)
from dfagent_harness.planner import (  # noqa: E402
    Decision, _is_survival_decision, _safety_net_decisions,
    decide)
from dfagent_harness.stone_supply import (  # noqa: E402
    STONE_FLOOR, stone_stockpile_state, stone_supply_steps)

FIXTURE = (Path(__file__).resolve().parent
           / "fixtures" / "observe-athelunol.json")
SITE = {"stairs": (97, 97, 175),
        "room": (94, 94, 174, 100, 100, 174),
        "surface_z": 175}
SITES = {"workshop_sites": [(97, 96, 175)],
         "bed_sites": [(92, 90, 175)],
         "food_stockpile_box": (93, 87, 175, 97, 91, 175),
         "wood_stockpile_box": (88, 87, 175, 92, 91, 175),
         "stone_stockpile_box": (83, 87, 175, 87, 91, 175)}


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


def _stone_state(stone=0):
    """The live shape: stone low, food+wood piles, no stone
    pile, one MINE holder, all HAUL_STONE."""
    state = load_state()
    _set_stock(state, stone_units=stone, wood_units=20,
               drink_units=60)
    _add_building(state, "Stockpile", None, 15, cats=["food"])
    _add_building(state, "Stockpile", None, 16, cats=["wood"])
    return state


def _stone_decisions(state, **kw):
    kw.setdefault("sites", SITES)
    kw.setdefault("dig_site", SITE)
    return [d for d in decide(state, **kw)
            if d.goal_key in ("expansion:dig",
                              "expansion:dig:held",
                              "stone:stockpile")
            or d.goal_key.startswith("labor:MINE")
            or d.goal_key.startswith("labor:HAUL_STONE")]


class StoneSupplyRuleTests(unittest.TestCase):
    def test_below_floor_digs_stockpiles_and_toggles_p2(self):
        got = _stone_decisions(_stone_state())
        by_key = {d.goal_key: d for d in got}
        self.assertIn("expansion:dig", by_key)
        self.assertIn("stone:stockpile", by_key)
        dig = by_key["expansion:dig"]
        self.assertEqual(dig.action, "dig_to_completion")
        self.assertEqual(dig.kwargs["box"], [97, 97, 175,
                                             97, 97, 175])
        self.assertEqual(dig.kwargs["mode"], "down-stair")
        self.assertEqual(dig.kwargs["entrance"], [97, 97])
        self.assertEqual((dig.priority, dig.domain), (2, "needs"))
        self.assertTrue(_is_survival_decision(dig))
        self.assertIn("stone 0u", dig.reason)
        self.assertIn(f"{STONE_FLOOR}u reserve floor", dig.reason)
        pile = by_key["stone:stockpile"]
        self.assertEqual(pile.action, "create_stockpile")
        self.assertEqual(pile.kwargs["category"], "stone")
        self.assertEqual(pile.kwargs["pos"], [83, 87, 175])
        # One MINE holder in the fixture, want two: one toggle.
        mine = [d for d in got
                if d.goal_key.startswith("labor:MINE")]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0].kwargs["labor"], "MINE")
        # Every citizen holds HAUL_STONE: no haul toggle.
        self.assertFalse([d for d in got
                          if d.goal_key.startswith(
                              "labor:HAUL_STONE")])

    def test_below_floor_not_only_at_zero(self):
        # The old §5 dig fired only at stone exactly 0; a fort
        # at 5u still stalls the next mason/smelter/forge round.
        got = _stone_decisions(_stone_state(stone=5))
        self.assertIn("expansion:dig",
                      {d.goal_key for d in got})

    def test_at_floor_silent_when_pile_exists(self):
        state = _stone_state(stone=STONE_FLOOR)
        _add_building(state, "Stockpile", None, 17, cats=["stone"])
        # No dig/pile; rule 1c's MINE toggle (at/above floor)
        # is pre-existing and not a stone-supply step.
        keys = {d.goal_key for d in _stone_decisions(state)}
        self.assertNotIn("expansion:dig", keys)
        self.assertNotIn("stone:stockpile", keys)

    def test_pile_retries_at_floor(self):
        # Standing infrastructure (wood-pile lesson): a failed
        # first pile attempt must retry after stone rises.
        got = _stone_decisions(_stone_state(stone=20))
        self.assertIn("stone:stockpile",
                      {d.goal_key for d in got})
        self.assertNotIn("expansion:dig",
                         {d.goal_key for d in got})

    def test_unknown_stone_silent(self):
        state = _stone_state()
        del state["stocks"]["stone_units"]
        keys = {d.goal_key for d in _stone_decisions(state)}
        self.assertNotIn("expansion:dig", keys)
        self.assertNotIn("stone:stockpile", keys)

    def test_in_flight_dig_jobs_cover_deficit(self):
        # 48 queued Dig tiles ~ 12 boulders: the floor is
        # already on its way, no second designation joins.
        state = _stone_state()
        state["jobs"]["list"] = [
            {"id": 1000 + i, "type": "Dig"} for i in range(48)]
        got = _stone_decisions(state)
        self.assertNotIn("expansion:dig",
                         {d.goal_key for d in got})

    def test_no_pick_held_log_in_critical_band(self):
        state = _stone_state()
        state["items"]["picks"] = {"in_play": 0, "on_ground": 0,
                                   "held_by_citizen": 0,
                                   "forbidden": 0}
        got = _stone_decisions(state)
        by_key = {d.goal_key: d for d in got}
        self.assertNotIn("expansion:dig", by_key)
        held = by_key["expansion:dig:held"]
        self.assertEqual(held.action, "log")
        self.assertIn("no pick", held.reason)

    def test_no_site_held_at_any_below_floor_stone(self):
        # Live scratch 2026-12-13: dig site exhausted at
        # stone 5u and the journal said nothing; the held log
        # names the binding constraint at any below-floor
        # stone, not only the critical band.
        for stone in (0, 5):
            got = _stone_decisions(_stone_state(stone=stone),
                                   dig_site=None)
            self.assertIn("expansion:dig:held",
                          {d.goal_key for d in got})

    def test_haul_stone_recovery_when_nobody_holds_it(self):
        state = _stone_state()
        for c in state["units"]["citizens"]:
            c["labors"] = [lab for lab in c["labors"]
                           if lab != "HAUL_STONE"]
        # Two MINE holders, so the one-toggle-per-tick rule
        # does not defer the haul toggle behind a MINE toggle.
        state["units"]["citizens"][1]["labors"].append("MINE")
        got = _stone_decisions(state)
        haul = [d for d in got
                if d.goal_key.startswith("labor:HAUL_STONE")]
        self.assertEqual(len(haul), 1)

    def test_pile_never_takes_food_or_wood_box(self):
        # No food/wood pile yet and the stone box equals theirs:
        # the stone pile waits rather than claiming their site.
        state = load_state()
        _set_stock(state, stone_units=0, wood_units=20)
        sites = dict(SITES)
        sites["stone_stockpile_box"] = sites["food_stockpile_box"]
        got = _stone_decisions(state, sites=sites)
        self.assertNotIn("stone:stockpile",
                         {d.goal_key for d in got})

    def test_pile_takes_first_free_candidate_box(self):
        # Live scratch: third verified site was the occupied
        # fort centre; food/wood piles existed and the first
        # verified site stood free.
        sites = dict(SITES)
        sites["stone_stockpile_boxes"] = [
            (80, 80, 175, 84, 84, 175),
            (83, 87, 175, 87, 91, 175)]
        got = _stone_decisions(_stone_state(), sites=sites)
        pile = [d for d in got
                if d.goal_key == "stone:stockpile"][0]
        self.assertEqual(pile.kwargs["pos"], [80, 80, 175])

    def test_shelter_digging_stands_down(self):
        summary = {"stone": 0, "has_stocks": True,
                   "has_units": True, "citizens": 7,
                   "citizen_list": load_state()["units"]
                   ["citizens"],
                   "stone_stockpile": True,
                   "food_stockpile": True,
                   "wood_stockpile": True,
                   "jobs": [], "buildings": []}
        steps = stone_supply_steps(
            summary, SITE, None, shelter_digging=True)
        self.assertNotIn("expansion:dig",
                         {s["goal_key"] for s in steps})


class SafetyNetTests(unittest.TestCase):
    def test_net_carries_dig_pile_and_labor(self):
        net = _safety_net_decisions(
            _stone_state(), [], SITES, [], dig_site=SITE)
        keys = {d.goal_key for d in net}
        self.assertIn("expansion:dig", keys)
        self.assertIn("stone:stockpile", keys)
        self.assertTrue(any(k.startswith("labor:MINE")
                            for k in keys))
        for d in net:
            if d.goal_key in ("expansion:dig", "stone:stockpile"):
                self.assertEqual(d.fallback_reason, "safety_net")
                self.assertEqual((d.priority, d.domain),
                                 (2, "needs"))

    def test_net_drops_held_log(self):
        net = _safety_net_decisions(
            _stone_state(), [], SITES, [], dig_site=None)
        self.assertNotIn("expansion:dig:held",
                         {d.goal_key for d in net})

    def test_model_dig_suppresses_net_dig(self):
        model = [Decision(2, "needs", "dig", "model dig",
                          "dig_to_completion",
                          {"box": [97, 97, 175, 97, 97, 175],
                           "mode": "down-stair"},
                          goal_key="llm:dig")]
        net = _safety_net_decisions(
            _stone_state(), [], SITES, model, dig_site=SITE)
        self.assertNotIn("expansion:dig",
                         {d.goal_key for d in net})


class ReserveConsumerTests(unittest.TestCase):
    def _craft_state(self, stone, wood):
        state = _stone_state(stone=stone)
        _set_stock(state, wood_units=wood)
        _add_building(state, "Workshop", "Craftsdwarfs", 10)
        citizen = state["units"]["citizens"][0]
        state["units"]["citizens"] = [citizen]
        citizen["labors"] = ["STONE_CRAFT", "WOOD_CRAFT",
                             "MINE", "HAUL_STONE"]
        citizen.setdefault("needs", []).append(
            {"need": "CraftObject", "focus": -70330})
        return state

    def test_craft_relief_does_not_burn_reserve_stone(self):
        # Stone at the floor is mason/smelter/forge reserve;
        # wood at/below its floor too: no craft material.
        got = decide(self._craft_state(STONE_FLOOR, 1),
                     sites=SITES, dig_site=SITE)
        self.assertFalse([d for d in got
                          if d.goal_key == "needs:craft"])

    def test_craft_relief_waits_with_reserve_stone_present(self):
        # Bare make_craft carries no material: surplus wood +
        # reserve stone in stock burned the stone live
        # (1u -> 0u). The craft waits for the dig refill.
        got = decide(self._craft_state(1, 85),
                     sites=SITES, dig_site=SITE)
        self.assertFalse([d for d in got
                          if d.goal_key == "needs:craft"])

    def test_craft_relief_burns_surplus_stone(self):
        got = decide(self._craft_state(STONE_FLOOR + 5, 0),
                     sites=SITES, dig_site=SITE)
        crafts = [d for d in got if d.goal_key == "needs:craft"]
        self.assertEqual(len(crafts), 1)
        self.assertIn(f"stone {STONE_FLOOR + 5}u",
                      crafts[0].reason)


class ModelDerivationTests(unittest.TestCase):
    def test_dig_and_stone_pile_are_needs_p2(self):
        self.assertEqual(
            _derive_priority_domain("dig_to_completion", {}),
            ("needs", 2))
        self.assertEqual(
            _derive_priority_domain("designate_dig", {}),
            ("needs", 2))
        self.assertEqual(
            _derive_priority_domain(
                "create_stockpile", {"category": "stone"}),
            ("needs", 2))


class StockpileStateTests(unittest.TestCase):
    def test_categories(self):
        self.assertTrue(stone_stockpile_state(
            [{"type": "Stockpile",
              "stockpile_categories": ["stone"]}]))
        self.assertFalse(stone_stockpile_state(
            [{"type": "Stockpile",
              "stockpile_categories": ["food", "wood"]}]))
        self.assertIsNone(stone_stockpile_state(
            [{"type": "Stockpile"}]))
        self.assertIsNone(stone_stockpile_state(None))
        self.assertFalse(stone_stockpile_state([]))


class MalformedInputTests(unittest.TestCase):
    def test_steps_never_raise(self):
        for summary in (None, [], "stone", {"stone": "0"},
                        {"stone": True}, {"stone": -1},
                        {"stone": 0, "citizen_list": "x",
                         "jobs": "x", "picks": "x"}):
            steps = stone_supply_steps(
                summary, "site", "box", food_box=1,
                wood_box=[1, 2], claimed_stockpile_pos="x")
            self.assertIsInstance(steps, list)


if __name__ == "__main__":
    unittest.main()
