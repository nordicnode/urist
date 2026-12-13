"""Food buffer / rotten stock (2026-12-12).

Live evidence: embark fort decisions 690-701, edible food
12-14u vs threshold 15, 10-13 rotten plant stacks, gather /
cook / brew cycling with no buffer. Scratch probe of the live
save (tick 267926): ZERO stockpiles of any kind, 12 rotten
stacks / 25u on the ground where gathered (~55 tiles from the
kitchen), 5 fresh stacks on the ground, 1 meal in the kitchen.
Food never spoils in a stockpile and rots everywhere else, so
storage was the missing link. The old planner rule proposed
the food stockpile at expansion P5; the journal shows 6
proposals in 701 decisions, every one deferred by the
non-survival budget cap, and decide() never runs on model
ticks at all.

Fix pinned here: buildings.lua carries stockpile categories,
the planner reads food storage as a tri-state, the step is
needs P2 (survival budget), rides the safety net on model
ticks, the model derivation treats a food stockpile as
survival, and the snapshot suggestion names it. States are
the real observe fixture with targeted mutations (the
test_planner discipline); building entries use the live
buildings.lua shape (id/type/x1..z/center/jobs/
contained_items + stockpile_categories).
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.assembler import suggest  # noqa: E402
from dfagent_harness.decision_llm import (  # noqa: E402
    _derive_priority_domain)
from dfagent_harness.planner import (  # noqa: E402
    FOOD_STOCKPILE_GOAL,
    Decision,
    _is_survival_decision,
    _merge_safety_net,
    _safety_net_decisions,
    decide,
    food_stockpile_decision,
    food_stockpile_state,
    state_summary,
)

FIXTURE = (Path(__file__).resolve().parent
           / "fixtures" / "observe-athelunol.json")
SITES = {"workshop_sites": [(97, 96, 175)],
         "bed_sites": [(92, 90, 175)],
         "farm_site": (90, 95, 175),
         "food_stockpile_box": (105, 93, 55, 109, 97, 55)}


def load_state() -> dict:
    return json.loads(FIXTURE.read_text())


def _pile(categories, bid=50):
    """A stockpile entry in the live buildings.lua shape.
    categories=None omits the field (pre-fix collect)."""
    entry = {"id": bid, "type": "Stockpile", "type_id": 30,
             "x1": 105, "y1": 93, "x2": 109, "y2": 97, "z": 55,
             "center": [107, 95, 55], "jobs": 0,
             "contained_items": 0}
    if categories is not None:
        entry["stockpile_categories"] = categories
        entry["max_barrels"] = 25
    return entry


def _with_piles(state, piles):
    state["buildings"]["list"].extend(piles)
    for pile in piles:
        for e in state["buildings"]["summary"]:
            if e["type"] == "Stockpile":
                e["count"] += 1
                break
        else:
            state["buildings"]["summary"].append(
                {"type": "Stockpile", "count": 1})
    state["buildings"]["count"] = len(state["buildings"]["list"])
    return state


class FoodStockpileStateTests(unittest.TestCase):
    def test_no_stockpile_is_false(self):
        # The live shape: wagon + workshops, no stockpile.
        self.assertIs(food_stockpile_state(
            [{"type": "Wagon"}, {"type": "Workshop"}]), False)
        self.assertIs(food_stockpile_state([]), False)

    def test_food_pile_is_true(self):
        self.assertIs(food_stockpile_state(
            [_pile(["food"])]), True)
        self.assertIs(food_stockpile_state(
            [_pile(["wood"]), _pile(["food", "refuse"], bid=51)]),
            True)

    def test_non_food_pile_is_false(self):
        # A wood pile stores no food — the category-blind read
        # would hide the rot gap behind it.
        self.assertIs(food_stockpile_state(
            [_pile(["wood"])]), False)
        self.assertIs(food_stockpile_state(
            [_pile([])]), False)

    def test_old_collect_without_categories_is_unknown(self):
        self.assertIsNone(food_stockpile_state([_pile(None)]))
        # A known food pile still wins over an unknown one.
        self.assertIs(food_stockpile_state(
            [_pile(None), _pile(["food"], bid=51)]), True)
        # Unknown + known non-food stays unknown (the unknown
        # one might be food).
        self.assertIsNone(food_stockpile_state(
            [_pile(None), _pile(["wood"], bid=51)]))

    def test_malformed_never_raises(self):
        for bad in (None, "x", 3, [None, "x", {"type": "Stockpile",
                        "stockpile_categories": "food"},
                    {"type": "Stockpile",
                     "stockpile_categories": [1, None]}]):
            with self.subTest(bad=bad):
                result = food_stockpile_state(bad)
                self.assertIn(result, (True, False, None))
        self.assertIsNone(food_stockpile_state(None))
        self.assertIsNone(food_stockpile_state("x"))


class DecideFoodStockpileTests(unittest.TestCase):
    def _stockpile_decisions(self, state, sites=SITES):
        return [d for d in decide(state, sites=sites, manager=True)
                if d.goal_key == FOOD_STOCKPILE_GOAL]

    def test_no_stockpile_fires_survival_step(self):
        decisions = self._stockpile_decisions(load_state())
        self.assertEqual(len(decisions), 1)
        d = decisions[0]
        self.assertEqual((d.domain, d.priority), ("needs", 2))
        self.assertTrue(_is_survival_decision(d))
        self.assertEqual(d.action, "create_stockpile")
        self.assertEqual(d.kwargs, {"category": "food",
                                    "pos": [105, 93, 55],
                                    "width": 5, "height": 5})

    def test_wood_only_pile_still_fires(self):
        state = _with_piles(load_state(), [_pile(["wood"])])
        self.assertEqual(len(self._stockpile_decisions(state)), 1)

    def test_food_pile_silences(self):
        state = _with_piles(load_state(), [_pile(["food"])])
        self.assertEqual(self._stockpile_decisions(state), [])

    def test_unknown_category_abstains(self):
        state = _with_piles(load_state(), [_pile(None)])
        self.assertEqual(self._stockpile_decisions(state), [])

    def test_no_site_is_held_log_not_silence(self):
        sites = dict(SITES, food_stockpile_box=None)
        decisions = decide(load_state(), sites=sites, manager=True)
        held = [d for d in decisions
                if d.goal_key == "expansion:food-stockpile:held"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0].action, "log")
        self.assertIn("no verified", held[0].reason)

    def test_dead_fort_gets_no_storage(self):
        state = load_state()
        state["units"]["citizens"] = []
        self.assertEqual(self._stockpile_decisions(state), [])

    def test_summary_carries_tri_state(self):
        self.assertIs(state_summary(load_state())["food_stockpile"],
                      False)
        state = _with_piles(load_state(), [_pile(["food"])])
        self.assertIs(state_summary(state)["food_stockpile"], True)
        state = load_state()
        del state["buildings"]
        self.assertIsNone(state_summary(state)["food_stockpile"])


class SafetyNetFoodStockpileTests(unittest.TestCase):
    def test_net_carries_step_on_model_tick(self):
        net = _safety_net_decisions(load_state(), None, SITES, [],
                                    manager=True)
        steps = [d for d in net if d.goal_key == FOOD_STOCKPILE_GOAL]
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0].decider, "rule")
        self.assertEqual(steps[0].fallback_reason, "safety_net")
        self.assertTrue(_is_survival_decision(steps[0]))

    def test_net_silent_when_food_pile_exists(self):
        state = _with_piles(load_state(), [_pile(["food"])])
        net = _safety_net_decisions(state, None, SITES, [],
                                    manager=True)
        self.assertEqual(
            [d for d in net if d.goal_key == FOOD_STOCKPILE_GOAL],
            [])

    def test_net_respects_blocked(self):
        net = _safety_net_decisions(
            load_state(), None, SITES, [], manager=True,
            blocked=frozenset({FOOD_STOCKPILE_GOAL}))
        self.assertEqual(
            [d for d in net if d.goal_key == FOOD_STOCKPILE_GOAL],
            [])

    def test_merge_dedups_model_food_stockpile(self):
        model = [Decision(2, "needs", "create a food stockpile",
                          "model said so", "create_stockpile",
                          {"category": "food",
                           "pos": [100, 90, 55],
                           "width": 5, "height": 5},
                          goal_key="model:stockpile")]
        net = _safety_net_decisions(load_state(), None, SITES,
                                    model, manager=True)
        merged = _merge_safety_net(model, net, {}, 0)
        piles = [d for d in merged
                 if d.action == "create_stockpile"]
        self.assertEqual(len(piles), 1)
        self.assertEqual(piles[0].goal_key, "model:stockpile")


class ModelDerivationTests(unittest.TestCase):
    def test_food_stockpile_is_survival(self):
        self.assertEqual(
            _derive_priority_domain(
                "create_stockpile", {"category": "food"}),
            ("needs", 2))

    def test_other_categories_stay_expansion(self):
        # Wood is needs P2 since wood-supply (felled logs hauled
        # to one pile feed the barrel chain; pinned in
        # tests/test_wood_supply.py) — refuse/None stay expansion.
        for cat in ("refuse", None):
            with self.subTest(category=cat):
                self.assertEqual(
                    _derive_priority_domain(
                        "create_stockpile", {"category": cat}),
                    ("expansion", 5))


class SuggestFoodStockpileTests(unittest.TestCase):
    def _state(self, piles):
        state = load_state()
        state["stocks"] = dict(state["stocks"])
        state["stocks"]["drink_units"] = 215
        # A still exists so the proactive still/brew branches
        # stay quiet and storage is the suggestion under test.
        state["buildings"]["list"].append(
            {"id": 1, "type": "Workshop", "subtype": "Still",
             "x1": 101, "y1": 97, "x2": 103, "y2": 99, "z": 55,
             "center": [102, 98, 55], "jobs": 0,
             "contained_items": 0})
        return _with_piles(state, piles)

    def test_suggests_food_stockpile_with_site(self):
        out = suggest(self._state([]), [], sites=SITES, live=True)
        self.assertIn("NO FOOD STOCKPILE EXISTS", out)
        self.assertIn("create_stockpile category=food", out)
        self.assertIn("105, 93, 55", out)

    def test_no_suggestion_when_food_pile_exists(self):
        out = suggest(self._state([_pile(["food"])]), [],
                      sites=SITES, live=True)
        self.assertNotIn("FOOD STOCKPILE", out or "")

    def test_unknown_category_abstains(self):
        out = suggest(self._state([_pile(None)]), [],
                      sites=SITES, live=True)
        self.assertNotIn("FOOD STOCKPILE", out or "")


class StepGateTests(unittest.TestCase):
    def test_malformed_box_never_fires(self):
        summary = {"has_buildings": True, "has_units": True,
                   "citizens": 17, "food_stockpile": False}
        for bad in (None, "x", [1, 2, 3], [105, 93, 55, 109, 97],
                    [105, 93, 55, 109, 97, "55"],
                    [105, 93, 55, 109, 97, True]):
            with self.subTest(box=bad):
                self.assertIsNone(
                    food_stockpile_decision(summary, bad))
        self.assertIsNotNone(food_stockpile_decision(
            summary, (105, 93, 55, 109, 97, 55)))


if __name__ == "__main__":
    unittest.main()
