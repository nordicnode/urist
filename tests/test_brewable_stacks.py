"""Brewable stacks: one brew job consumes one whole plant STACK.

Grounding (DF wiki, Still page): "A single stack of plants will
be brewed for each task" — so the brewable UNIT count overstates
the brews the plants support when one stack holds many units
(57 units in 3 stacks brew 3 drinks, not 57). stocks.lua counts
the stacks (brewable PLANT items in play); the Python side reads
the plain ``brewable_stacks`` key — no by_material fallback
exists, because a stack count cannot be derived from a unit
total, so an old collect without the key reads as unknown,
never as a guess.

No Lua interpreter exists offline, so the Lua rule is pinned
statically here (the same fail-without-the-fix style as the
stocks-stone / bed tests) and the execution proof is the live
probe on scratch: a fort with known brewable stacks reads the
same count back, and a forced brew shortfall names the stack
limit.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import materials  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    _brew_affordable, state_summary)

LUA = (Path(__file__).resolve().parent.parent / "src"
       / "dfagent_harness" / "lua" / "stocks.lua").read_text()


class TestStocksLuaBrewableStacks(unittest.TestCase):
    def test_counts_brewable_plant_items_in_play(self):
        # The count is the number of brewable PLANT items (each
        # item IS one stack — getStackSize is the units in it),
        # accumulated inside the IN_PLAY loop AFTER the
        # trader-held early-out (so a merchant's plants never
        # count as the fort's) and before the loop's continue
        # label. The guard is the same plant_is_brewable the
        # by_material flag uses, so the stack count and the unit
        # count cover exactly the same population — units >=
        # stacks always, and the two can never contradict.
        trader_idx = LUA.index("if is_trader_held(it) then")
        loop_idx = LUA.index(
            "for _, it in ipairs(df.global.world.items.other.IN_PLAY)")
        cont_idx = LUA.index("::continue::")
        block = LUA[loop_idx:cont_idx]
        self.assertIn(
            "if t == df.item_type.PLANT and plant_is_brewable(it)"
            " then",
            block, "PLANT + brewable guard missing from the count")
        self.assertIn("brewable_stacks = brewable_stacks + 1", block)
        # The trader-held early-out sits inside the loop, before
        # the count (a merchant's plants never count as the
        # fort's), and the count sits before the loop's continue.
        count_idx = LUA.index("brewable_stacks = brewable_stacks + 1")
        self.assertLess(loop_idx, trader_idx)
        self.assertLess(trader_idx, count_idx)
        self.assertLess(count_idx, cont_idx)
        decl_idx = LUA.index("local brewable_stacks = 0")
        self.assertLess(decl_idx, loop_idx)

    def test_stacks_key_emitted_in_result(self):
        self.assertIn("brewable_stacks = brewable_stacks,", LUA)


class TestBrewableStacksStockCount(unittest.TestCase):
    def test_present_key_reads(self):
        self.assertEqual(
            materials.brewable_plant_stacks({"brewable_stacks": 3}), 3)
        self.assertEqual(
            materials.stock_count({"brewable_stacks": 3},
                                  "brewable_stacks"), 3)

    def test_missing_key_is_unknown_not_zero(self):
        # An old collect without the key must not invent a
        # shortage (or a surplus): unknown, never 0.
        self.assertIsNone(materials.brewable_plant_stacks({}))
        self.assertIsNone(materials.stock_count({}, "brewable_stacks"))

    def test_malformed_value_degrades_to_unknown(self):
        for bad in ("three", True, 2.5, None):
            with self.subTest(bad=bad):
                self.assertIsNone(
                    materials.brewable_plant_stacks(
                        {"brewable_stacks": bad}))
                self.assertIsNone(
                    materials.stock_count({"brewable_stacks": bad},
                                          "brewable_stacks"))


class TestCheckJobBrewStacks(unittest.TestCase):
    def _stocks(self, units, stacks, barrels):
        return {
            "empty_barrels": barrels,
            "brewable_stacks": stacks,
            "by_material": [
                {"type": "PLANT",
                 "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
                 "brewable": True, "units": units}]}

    def test_brew_short_on_stacks_names_stack(self):
        # 57 units in 3 stacks, 8 barrels, x5: the units and the
        # barrels cover the ask, the stacks do not — the shortage
        # names the stack, not the plants.
        short = materials.check_job(
            "brew", self._stocks(57, 3, 8), count=5)
        self.assertEqual(len(short), 1)
        self.assertEqual(short[0]["label"], "1 brewable plant stack")
        self.assertEqual(short[0]["need"], 5)
        self.assertEqual(short[0]["have"], 3)
        self.assertIn("designate_gather", short[0]["fix"])

    def test_brew_fruit_short_on_stacks_names_stack(self):
        short = materials.check_job(
            "brew_fruit", self._stocks(57, 3, 8), count=5)
        self.assertEqual(len(short), 1)
        self.assertEqual(short[0]["label"], "1 brewable plant stack")

    def test_brew_covered_when_stacks_cover(self):
        self.assertEqual(
            materials.check_job(
                "brew", self._stocks(57, 5, 8), count=5), [])

    def test_brew_old_collect_without_stacks_uses_units(self):
        # No stacks key: the row is unknown, never a shortage —
        # the units row still governs, exactly as before.
        stocks = self._stocks(57, 3, 8)
        del stocks["brewable_stacks"]
        self.assertEqual(
            materials.check_job("brew", stocks, count=5), [])
        stocks = self._stocks(2, 3, 8)
        del stocks["brewable_stacks"]
        short = materials.check_job("brew", stocks, count=5)
        self.assertEqual(len(short), 1)
        self.assertEqual(short[0]["label"], "1 brewable plant")


class TestBrewAffordableStacks(unittest.TestCase):
    def _summary(self, units, stacks, barrels):
        summary = {
            "by_material": [
                {"type": "PLANT",
                 "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
                 "brewable": True, "units": units}],
            "barrels": barrels,
            "jobs": []}
        if stacks is not None:
            summary["brewable_stacks"] = stacks
        return summary

    def test_stacks_cap_brews(self):
        # VG-47's mirror rule: _brew_affordable caps at what the
        # fail-fast will accept, and the fail-fast now counts
        # stacks — 57 units in 3 stacks with 8 barrels brew 3.
        self.assertEqual(
            _brew_affordable(self._summary(57, 3, 8)), 3)

    def test_old_summary_without_stacks_uses_units(self):
        self.assertEqual(
            _brew_affordable(self._summary(57, None, 8)), 8)

    def test_malformed_stacks_ignored(self):
        summary = self._summary(57, "three", 8)
        self.assertEqual(_brew_affordable(summary), 8)

    def test_state_summary_carries_stacks(self):
        state = {"status": {}, "stocks": {"brewable_stacks": 3},
                 "units": {}, "buildings": {}, "jobs": {},
                 "items": {}}
        self.assertEqual(state_summary(state)["brewable_stacks"], 3)
        state["stocks"] = {}
        self.assertIsNone(state_summary(state)["brewable_stacks"])
