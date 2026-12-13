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
        # Rotten/forbidden plants are NOT brewable (the game
        # cancels their brew with "Needs unrotten ..."): they
        # branch to their own counters and only the else arm
        # reaches brewable_stacks. Classification matches the
        # probe: rotten first, then forbidden.
        self.assertIn("if it.flags.rotten then", block)
        self.assertIn(
            "brewable_rotten_stacks = brewable_rotten_stacks + 1",
            block)
        # Container-forbidden plants branch here too since
        # stocks-forbidden-audit.
        self.assertIn("elseif it.flags.forbid or container_forbidden(it) then", block)
        self.assertIn(
            "brewable_forbidden_stacks = "
            "brewable_forbidden_stacks + 1",
            block)
        rotten_idx = LUA.index("if it.flags.rotten then")
        forbid_idx = LUA.index("elseif it.flags.forbid or container_forbidden(it) then")
        count_idx = LUA.index(
            "brewable_stacks = brewable_stacks + 1")
        self.assertLess(loop_idx, rotten_idx)
        self.assertLess(rotten_idx, forbid_idx)
        self.assertLess(forbid_idx, count_idx)
        self.assertLess(count_idx, cont_idx)
        # The trader-held early-out sits inside the loop, before
        # the count (a merchant's plants never count as the
        # fort's), and the count sits before the loop's continue.
        count_idx = LUA.index("brewable_stacks = brewable_stacks + 1")
        self.assertLess(loop_idx, trader_idx)
        self.assertLess(trader_idx, count_idx)
        self.assertLess(count_idx, cont_idx)
        decl_idx = LUA.index("local brewable_stacks = 0")
        self.assertLess(decl_idx, loop_idx)

    def test_empty_barrels_exclude_forbidden(self):
        # G6 twin live 2026-12-12: both empty barrels forbidden,
        # stocks still read empty_barrels=2, so task:brew queued
        # a job the game cancelled ("Needs empty ...") instead
        # of failing fast naming have/need. Forbidden barrels
        # are not brewable capacity — same rule as forbidden
        # brewable plants and the well components.
        # brew-warn-priority widened the same rule: in_job and
        # stockpile-resident empties are also not brew-available
        # (food pile claimed them; brews cancelled live).
        self.assertIn(
            "if t == df.item_type.BARREL and is_empty_barrel(it)\n"
            "        and not it.flags.forbid and not it.flags.in_job\n"
            "        and not in_stockpile(it) then",
            LUA)
        self.assertIn("empty_barrels = empty_barrels + 1", LUA)

    def test_stacks_key_emitted_in_result(self):
        self.assertIn("brewable_stacks = brewable_stacks,", LUA)

    def test_rotten_and_forbidden_keys_emitted_in_result(self):
        # The unusable stacks are reported separately so the
        # model can tell a rotten stock from an empty one.
        self.assertIn(
            "brewable_rotten_stacks = brewable_rotten_stacks,", LUA)
        self.assertIn(
            "brewable_forbidden_stacks = "
            "brewable_forbidden_stacks,", LUA)

    def test_add_mat_skips_rotten_forbidden_plants(self):
        # The by_material brewable units are the same population
        # as the stacks: a rotten/forbidden PLANT never reaches
        # the breakdown, so the units can never contradict the
        # stacks (0 stacks with N units). Since stocks-
        # forbidden-audit the skip is the shared usable()
        # definition for every type, not PLANT-only.
        fn_idx = LUA.index("local function add_mat(itype, it)")
        # Guard must precede the first material work in add_mat.
        # Do NOT pin the decode call text: tick-collect-latency
        # moved decode into a memoised helper (CI red 3000402/
        # abc0f6f: substring not found after add_mat). Anchor on
        # add_mat's own body end instead.
        end_idx = LUA.index("\n  end\n", fn_idx)
        guard = LUA[fn_idx:end_idx]
        self.assertIn(
            "if not usable(it, perishable_types[itype]) then",
            guard)
        # And it returns before any material read.
        self.assertLess(guard.index("usable(it"),
                        guard.index("getMaterial"))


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


class TestCheckJobBrewRottenOnly(unittest.TestCase):
    def test_rotten_only_stock_shorts_on_stacks(self):
        # The corrected picture: 6 rotten stacks read as 0
        # brewable stacks and 0 brewable units (stocks.lua
        # excludes them from both), 8 empty barrels. A brew
        # must fail fast on the stack — never queue and cancel
        # with "Needs unrotten" in the game.
        stocks = {
            "empty_barrels": 8,
            "brewable_stacks": 0,
            "brewable_rotten_stacks": 6,
            "by_material": []}
        short = materials.check_job("brew", stocks, count=1)
        # Both rows short, and agreeing: 0 stacks AND 0 units —
        # the two numbers can never contradict on the corrected
        # picture (the old picture read N stacks with N units of
        # rotten stock and passed the check).
        self.assertEqual(len(short), 2)
        self.assertEqual(short[0]["label"], "1 brewable plant stack")
        self.assertEqual(short[0]["need"], 1)
        self.assertEqual(short[0]["have"], 0)
        self.assertIn("designate_gather", short[0]["fix"])
        self.assertEqual(short[1]["label"], "1 brewable plant")
        self.assertEqual(short[1]["have"], 0)

    def test_rotten_only_stock_shorts_brew_fruit_too(self):
        stocks = {
            "empty_barrels": 8,
            "brewable_stacks": 0,
            "brewable_rotten_stacks": 6,
            "by_material": []}
        short = materials.check_job("brew_fruit", stocks, count=1)
        self.assertEqual(len(short), 2)
        self.assertEqual(short[0]["label"], "1 brewable plant stack")
        self.assertEqual(short[1]["label"], "1 brewable plant")
