"""Stocks forbidden/unusable counting audit (2026-12-13).

Live grounding (scratch copy of the live save, tick 373492,
17 citizens, paused): the old stocks.lua counted forbidden /
rotten / planted / built-in items as usable stock for every
headline except wood/blocks/well-parts/brewable-plants.

- drink_units 20 included 3u forbidden (meal/drink census:
  DRINK 10561 9u + 10662 8u usable, 9858 3u forbidden);
  17u read in_job with NO job in the world referencing them,
  so in_job is not part of the general usable definition.
- seeds_units 142 included 9 plump-helmet seeds planted in
  farm plot #17 (in_building, no container); usable 133, and
  the by_material plump-seed row 20 -> 11.
- barrels 41 included 29 forbidden; usable 12.
- ANY_EDIBLE_RAW contains prepared meals (FOOD 10529, 3u):
  edible_raw 99 included the meal and eat_now added it again
  (102); raw-only edible is 96, eat-now 99 exactly once.
- Staged: forbidding barrel 10496 (9u drink inside, contents
  unforbidden) drops drink 17 -> 8; forbidding the meal and
  all 5 cloth drops food 230 -> 227, cloth 5 -> 0.
- Staged: 5 forbidden granite boulders + 1 forbidden bed
  read stone 0 / bed 0; the old-count shape (stone 5) makes
  decide() propose a STONE_CRAFT craft-relief labor toggle
  against stone no dwarf can fetch.

One usable definition in stocks.lua (not forbidden, not
rotten for perishables, not construction material, not in a
forbidden container) now feeds every headline, by_material,
and by_type usable_units; raw by_type/category counts stay
inventory. No Lua interpreter offline: the Lua rule is
pinned statically, execution proof is the live scratch run
(proof/stocks-forbidden-audit/PROOF.md).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness.assembler import _cookable_stacks  # noqa: E402
from dfagent_harness.clothing import _items_by_type  # noqa: E402
from dfagent_harness.materials import eat_now_units, item_count  # noqa: E402
from dfagent_harness.planner import state_summary  # noqa: E402

LUA = (Path(__file__).resolve().parent.parent / "src"
       / "dfagent_harness" / "lua" / "stocks.lua").read_text()


class TestStocksLuaUsable(unittest.TestCase):
    def test_one_usable_definition(self):
        self.assertIn("local function usable(it, perishable)", LUA)
        self.assertIn("if it.flags.forbid then return false end", LUA)
        self.assertIn(
            "if perishable and it.flags.rotten then return false end",
            LUA)
        self.assertIn(
            "if it.flags.in_building and not it.flags.in_inventory",
            LUA)
        self.assertIn("container_forbidden(it)", LUA)

    def test_headlines_read_usable_not_raw(self):
        # No headline may come from the raw by_type sums.
        for raw in ("get(df.item_type.DRINK)", "get(df.item_type.SEEDS)",
                    "get(df.item_type.CLOTH)", "get(df.item_type.THREAD)",
                    "get(df.item_type.BAR)", "get(df.item_type.ANVIL)",
                    "get(df.item_type.BARREL)", "get(df.item_type.FOOD)"):
            self.assertNotIn(raw, LUA)
        self.assertIn("local drink = getu(df.item_type.DRINK)", LUA)
        self.assertIn("seeds_units = getu(df.item_type.SEEDS).units", LUA)

    def test_by_material_and_by_type_usable(self):
        self.assertIn(
            "if not usable(it, perishable_types[itype]) then", LUA)
        self.assertIn("usable_units = ue and ue.units or 0", LUA)
        self.assertIn("usable_stacks = ue and ue.stacks or 0", LUA)

    def test_edible_raw_excludes_meals(self):
        self.assertIn(
            "if it:getType() ~= df.item_type.FOOD then", LUA)

    def test_placeable_adds_in_job(self):
        self.assertIn(
            "t == df.item_type.BED and not it.flags.in_job", LUA)
        self.assertIn(
            "t == df.item_type.COFFIN and not it.flags.in_job", LUA)


class TestConsumersReadUsable(unittest.TestCase):
    # Live shapes: meal 3u raw, 0 usable after forbidding;
    # beds 3 placed (raw) 0 usable; slab/door same shape.
    ITEMS = {"by_type": [
        {"type": "FOOD", "stacks": 1, "units": 3,
         "usable_stacks": 0, "usable_units": 0},
        {"type": "BED", "stacks": 3, "units": 3,
         "usable_stacks": 0, "usable_units": 0},
        {"type": "MEAT", "stacks": 2, "units": 5,
         "usable_stacks": 1, "usable_units": 2},
    ]}

    def test_eat_now_forbidden_meal_not_counted(self):
        stocks = {"edible_raw_units": 96, "food_units": 227}
        self.assertEqual(eat_now_units(stocks, self.ITEMS), 96)

    def test_eat_now_meal_counted_once(self):
        items = {"by_type": [
            {"type": "FOOD", "stacks": 1, "units": 3,
             "usable_stacks": 1, "usable_units": 3}]}
        stocks = {"edible_raw_units": 96, "food_units": 230}
        self.assertEqual(eat_now_units(stocks, items), 99)

    def test_item_count_usable_and_old_collect_fallback(self):
        self.assertEqual(item_count(self.ITEMS, "BED"), 0)
        old = {"by_type": [{"type": "BED", "stacks": 3, "units": 3}]}
        self.assertEqual(item_count(old, "BED"), 3)

    def test_item_count_malformed(self):
        for bad in (None, {}, {"by_type": "x"},
                    {"by_type": [{"type": "FOOD", "units": True,
                                  "usable_units": {"x": 1}}]},
                    {"by_type": [None, 3]}):
            self.assertIn(item_count(bad, "FOOD"), (None, 0))

    def test_summary_items_by_type_usable(self):
        state = {"stocks": {}, "items": self.ITEMS,
                 "units": {"citizens": []}, "status": {},
                 "buildings": {"list": [], "summary": []},
                 "jobs": {"list": []}}
        summary = state_summary(state)
        self.assertEqual(summary["items_by_type"]["BED"], 0)
        self.assertEqual(summary["items_by_type"]["FOOD"], 0)

    def test_clothing_fallback_usable(self):
        state = {"items": self.ITEMS}
        self.assertEqual(_items_by_type(state)["BED"], 0)

    def test_cookable_fallback_usable_stacks(self):
        state = {"stocks": {"edible_raw_stacks": 10},
                 "items": self.ITEMS}
        # 10 edible-raw + 1 usable meat stack (not 2 raw).
        self.assertEqual(_cookable_stacks(state), 11)


if __name__ == "__main__":
    unittest.main()
