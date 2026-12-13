"""Food-chain regression tests (Zokunthob, 2026-12-12).

Live-grounded values (scratch copy of the 1051-11-19 save +
live snapshot 1051-11-20 tick 359133): edible 0, raw_food_stacks
1 (the stack is RYE, inedible, brew-forbidden by the planner's
own K2 rule), brewable_stacks 1 counted as "1 more brews
possible", PrepareMeal orders 28/29/30 amount_left 2+5+5=12,
shrubs z55: CABBAGE 315 + LEEK 328 (edible, not brewable),
RYE 306 / GRAPE 401 / RASPBERRY 379 (brewable, inedible),
WEED_RAT 41 (both). Decisions 538-577: gather ok repeatedly,
cook "have -11 free of 1 (12 held)", brew cancelled "Needs
unrotten DRINK_MAT-producing plants", craft-relief blocked
every tick.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import materials  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    _cook_affordable, _safety_net_decisions, decide)
from test_kitchen import _kitchen_section  # noqa: E402
from test_planner import _add_building, _set_stock, load_state  # noqa: E402


def _shrub_field(shrubs):
    """probe_shrubs.lua compact field string for shrub dicts
    (flags 1=marked 2=brewable 4=edible 8=dead); a malformed
    dict becomes a malformed token, mirroring the old probe's
    malformed-entry shapes."""
    tokens = []
    for s in shrubs:
        pos = s.get("pos") if isinstance(s, dict) else None
        if (not isinstance(pos, list) or len(pos) != 3
                or not isinstance(s.get("marked"), bool)):
            tokens.append("junk")
            continue
        flags = ((1 if s["marked"] else 0)
                 + (2 if s.get("brewable") is True else 0)
                 + (4 if s.get("edible") is True else 0)
                 + (8 if s.get("dead") is True else 0))
        tokens.append(f"{pos[0]},{pos[1]},{pos[2]},{flags};")
    return "".join(tokens)


def _plant_entry(plant, units, brewable=True, edible=None,
                 brew_excluded=None):
    entry = {"type": "PLANT",
             "material": f"PLANT:{plant}:STRUCTURAL",
             "brewable": brewable, "units": units}
    if edible is not None:
        entry["edible"] = edible
    if brew_excluded is not None:
        entry["brew_excluded"] = brew_excluded
    return entry


class TestBrewableExclusion(unittest.TestCase):
    def test_brew_excluded_rye_not_brewable(self):
        stocks = {"by_material": [
            _plant_entry("RYE", 1, edible=False,
                         brew_excluded=True)]}
        self.assertEqual(materials.brewable_plants(stocks), 0)
        self.assertEqual(
            materials.brewable_plant_units(stocks), {})
        # The Kitchen annotation still sees the excluded stock.
        self.assertEqual(
            materials.brewable_plants(
                stocks, include_excluded=True), 1)
        self.assertEqual(
            materials.brewable_plant_units(
                stocks, include_excluded=True), {"RYE": 1})

    def test_edible_brewable_units_skip_inedible(self):
        stocks = {"by_material": [
            _plant_entry("RYE", 5, edible=False),
            _plant_entry("WEED_RAT", 3, edible=True),
            # Old collect, no edible flag: reads as edible.
            _plant_entry("BERRY_SUN", 2)]}
        self.assertEqual(
            materials.edible_brewable_plant_units(stocks),
            {"WEED_RAT": 3, "BERRY_SUN": 2})

    def test_malformed_entries_never_raise(self):
        stocks = {"by_material": [
            None, "x", {"type": "PLANT", "units": "9"},
            _plant_entry("RYE", True, edible=False,
                         brew_excluded=True)]}
        self.assertEqual(materials.brewable_plants(stocks), 0)
        self.assertEqual(
            materials.edible_brewable_plant_units(stocks), {})
        self.assertEqual(
            materials.edible_brewable_plant_units(None), {})


class TestCookableCount(unittest.TestCase):
    def test_stock_count_prefers_cookable(self):
        self.assertEqual(materials.stock_count(
            {"cookable_stacks": 0, "raw_food_stacks": 1,
             "food_stacks": 1}, "cookable_stacks"), 0)
        self.assertEqual(materials.stock_count(
            {"raw_food_stacks": 4, "food_stacks": 9},
            "cookable_stacks"), 4)
        self.assertEqual(materials.stock_count(
            {"food_stacks": 9}, "cookable_stacks"), 9)
        self.assertIsNone(materials.stock_count(
            {"cookable_stacks": True}, "cookable_stacks"))

    def test_cook_affordable_reads_cookable_not_raw(self):
        # Live shape: raw 1 (RYE), cookable 0, orders hold 12.
        summary = {"cookable_stacks": 0, "raw_food_stacks": 1,
                   "food_stacks": 1, "jobs": [],
                   "manager_orders": [
                       {"job_type_name": "PrepareMeal",
                        "amount_left": 12}]}
        self.assertEqual(_cook_affordable(summary), 0)
        summary["cookable_stacks"] = 14
        self.assertEqual(_cook_affordable(summary), 2)


def _food_state(drink=57, food=0, entries=None):
    state = load_state()
    _set_stock(state, drink_units=drink, food_units=food)
    state["stocks"]["by_material"] = entries or []
    state["stocks"]["edible_raw_units"] = food
    _add_building(state, "Workshop", "Still", bid=10)
    _add_building(state, "Workshop", "Kitchen", bid=11)
    return state


def _kitchen(decisions, prefix):
    return [d for d in decisions
            if d.goal_key.startswith(prefix)]


class TestKitchenFoodChain(unittest.TestCase):
    def test_k2_never_bans_inedible_brewable(self):
        state = _food_state(entries=[
            _plant_entry("RYE", 5, edible=False),
            _plant_entry("WEED_RAT", 3, edible=True)])
        decisions = decide(state)
        k2 = _kitchen(decisions, "kitchen:brew:")
        self.assertEqual(
            [d.kwargs["plant"] for d in k2], ["WEED_RAT"])

    def test_k3_clears_brew_ban_when_drink_critical(self):
        state = _food_state(drink=2, food=0, entries=[
            _plant_entry("WEED_RAT", 3, edible=True,
                         brew_excluded=True)])
        _kitchen_section(state, [("WEED_RAT", "brew")])
        decisions = decide(state)
        k3 = _kitchen(decisions, "kitchen:clear:brew:")
        self.assertEqual(len(k3), 1)
        self.assertEqual(k3[0].kwargs["enable"], False)
        self.assertEqual(k3[0].priority, 2)

    def test_k3_clears_inedible_brew_ban_at_any_level(self):
        # The live fort: drink 57 (not critical), food 0, the
        # only brewable stack brew-forbidden RYE.
        state = _food_state(entries=[
            _plant_entry("RYE", 1, edible=False,
                         brew_excluded=True)])
        _kitchen_section(state, [("RYE", "brew"),
                                 ("WEED_RAT", "brew")])
        decisions = decide(state)
        k3 = _kitchen(decisions, "kitchen:clear:brew:")
        self.assertEqual(
            [d.kwargs["plant"] for d in k3], ["RYE"])

    def test_k3_clears_cook_ban_when_food_critical(self):
        state = _food_state(drink=2, food=0, entries=[
            _plant_entry("WEED_RAT", 3, edible=True)])
        _kitchen_section(state, [("WEED_RAT", "cook")])
        decisions = decide(state)
        k3 = _kitchen(decisions, "kitchen:clear:cook:")
        self.assertEqual(len(k3), 1)
        self.assertEqual(k3[0].priority, 2)


class TestGatherDerivationEdible(unittest.TestCase):
    def _box(self, shrubs):
        from dfagent_harness.daemon import Daemon, DaemonConfig
        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(config=DaemonConfig(),
                            state_dir=Path(tmp))
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = {
                "surface_z": 55,
                "areas": [{"kind": "surface",
                           "bbox": {"x0": 0, "y0": 0,
                                    "x1": 192, "y1": 192}}]}
            state = {"units": {"citizens": [
                {"pos": [97, 97, 55]}]}}
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True,
                                  "field": _shrub_field(shrubs)}):
                box = daemon._derive_gather_box(state)
            daemon.journal.close()
            daemon.store.close()
            return box

    @staticmethod
    def _shrub(x, y, brewable, edible, species):
        return {"pos": [x, y, 55], "des": [x, y, 55],
                "marked": False, "species": species,
                "brewable": brewable, "edible": edible,
                "dead": False}

    def test_edible_cluster_beats_sparse_brewable(self):
        shrubs = [self._shrub(60, 38, True, False, "RYE"),
                  self._shrub(61, 38, True, False, "GRAPE")]
        shrubs += [self._shrub(100 + i, 100, False, True,
                               "CABBAGE") for i in range(6)]
        self.assertEqual(self._box(shrubs),
                         (95, 95, 55, 105, 105, 55))

    def test_edible_only_returns_box_not_none(self):
        shrubs = [self._shrub(100 + i, 100, False, True,
                              "LEEK") for i in range(3)]
        self.assertIsNotNone(self._box(shrubs))

    def test_neither_edible_nor_brewable_returns_none(self):
        shrubs = [self._shrub(100, 100, False, False,
                              "RED_BEAN")]
        self.assertIsNone(self._box(shrubs))

    def test_near_box_beats_far_richer_box(self):
        # Live: 24 useful shrubs 112 tiles out vs 17 at 12 tiles;
        # distance must cost, not just tie-break.
        shrubs = [self._shrub(160 + i % 5, 5 + i // 5, False,
                              True, "CABBAGE") for i in range(10)]
        shrubs += [self._shrub(85 + i % 3, 92 + i // 3, False,
                               True, "LEEK") for i in range(6)]
        box = self._box(shrubs)
        self.assertLess(box[0], 100)


class TestBlockedReliefNotReemitted(unittest.TestCase):
    def test_craft_relief_blocked_skips_safety_net(self):
        # Live: futile craft-relief journaled blocked every tick
        # (decisions 532-575) while food was critical.
        state = _food_state()
        _add_building(state, "Workshop", "Craftsdwarfs", bid=12)
        # Surplus both materials (above the wood/stone reserve
        # floors) so craft relief queues — stone-supply.
        _set_stock(state, wood_units=85, stone_units=20)
        citizens = state["units"]["citizens"]
        for c in citizens:
            c.setdefault("needs", []).append(
                {"need": "CraftObject", "level": 5,
                 "focus": -50000})
            if "STONE_CRAFT" not in c.get("labors", []):
                c.setdefault("labors", []).append("STONE_CRAFT")
        open_net = _safety_net_decisions(state, None, None, [])
        self.assertTrue(any(
            d.goal_key == "needs:craft" for d in open_net))
        blocked_net = _safety_net_decisions(
            state, None, None, [],
            blocked=frozenset({"needs:craft"}))
        self.assertFalse(any(
            d.goal_key == "needs:craft" for d in blocked_net))
        decided = decide(
            state, blocked=frozenset({"needs:craft"}))
        self.assertFalse(any(
            d.goal_key == "needs:craft" for d in decided))


if __name__ == "__main__":
    unittest.main()
