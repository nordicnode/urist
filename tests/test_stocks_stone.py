"""Phantom stone: construction material counted as usable stock.

Live grounding (Udibendok scratch fort, 2026-12-02): the fort's
ONLY boulder (id 22765, siltstone, at the mason's workshop centre
80,92,50) is contained in building #19 itself — in_building,
on_ground false, in_job false — yet stocks.lua counted it, so the
planner read stone 1, the dig-for-stone goal never fired, and
make_slab jobs queued against it (postcondition pass) and then
vanished without producing a slab (journal slab:make rows
3487-3537). The same class holds 5 logs built into workshops
(#7, #12, #13, #17, #18: willow/maple, same in_building /
on_ground-false / no-container signature), so wood is excluded
on the same rule: usable wood is 431, not 436. Food is clean —
no in_building FOOD/DRINK/PLANT/MEAT item exists on the fort —
and seeds stored in a box inside a building are NOT excluded
(they sit in a container and a dwarf can take them).

The fix, pinned here in the same fail-without-the-fix style as
the VG-17 tests (no Lua interpreter exists offline, so the Lua
rule is pinned statically and the execution proof is the live
probe — fixed stocks.lua run against the scratch fort reads
stone_units 0 / stone_stacks 0 / wood_units 431 while boulder
22765 still exists in the world):

(a) stocks.lua accumulates usable stone (BOULDER/ROUGH/BLOCKS)
    and usable wood inside the IN_PLAY loop, after the
    trader-held check, guarded by `not it.flags.in_building`;
(b) the stocks section's stone_units/stone_stacks/wood_units/
    wood_stacks come from those accumulators, never from the raw
    by_type sums (no get(BOULDER)/get(WOOD) remains);
(c) the planner chain: the fixed collect's shape (stone 0)
    fires expansion:dig, the phantom shape (stone 1) does not;
(d) the snapshot headline renders the fixed shape as stone 0.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_planner import _set_stock, load_state  # noqa: E402

from dfagent_harness.assembler import _stocks  # noqa: E402
from dfagent_harness.planner import decide, state_summary  # noqa: E402

LUA = (Path(__file__).resolve().parent.parent / "src"
       / "dfagent_harness" / "lua" / "stocks.lua").read_text()

DIG_SITE = {"stairs": (97, 97, 175),
            "room": (94, 94, 174, 100, 100, 174)}


class TestStocksLuaStone(unittest.TestCase):
    def _guarded_block(self):
        # The usable-guarded accumulation (stocks-forbidden-
        # audit: usable() carries the in_building construction
        # exclusion plus forbid/rotten/container-forbidden):
        # everything from the guard to the continue label.
        guard_idx = LUA.index("if is_usable then")
        cont_idx = LUA.index("::continue::")
        return LUA[guard_idx:cont_idx]

    def test_stone_counts_skip_in_building_items(self):
        # A boulder/rough/block with in_building=true must not
        # count toward stone_units/stone_stacks; a free boulder
        # on the ground must. The guard sits inside the IN_PLAY
        # loop AFTER the trader-held early-out (so trader-held
        # stone is excluded by both rules) and before the loop's
        # continue label.
        trader_idx = LUA.index("if is_trader_held(it) then")
        guard_idx = LUA.index("if is_usable then")
        cont_idx = LUA.index("::continue::")
        self.assertLess(trader_idx, guard_idx)
        self.assertLess(guard_idx, cont_idx)
        block = self._guarded_block()
        for t in ("BOULDER", "ROUGH", "BLOCKS"):
            self.assertIn(f"df.item_type.{t}", block,
                          f"{t} missing from the usable-stone count")
        self.assertIn("stone_units = stone_units + qty", block)
        self.assertIn("stone_stacks = stone_stacks + 1", block)

    def test_wood_counts_skip_in_building_items(self):
        # Same rule for wood: the 5 workshop logs are
        # construction material, not stock.
        block = self._guarded_block()
        self.assertIn("df.item_type.WOOD", block)
        self.assertIn("wood_units = wood_units + qty", block)
        self.assertIn("wood_stacks = wood_stacks + 1", block)

    def test_stocks_section_uses_usable_counts(self):
        # The headlines come from the usable-stock accumulators,
        # never from the raw by_type sums — the old source
        # (get(BOULDER)/get(WOOD)) is gone entirely.
        table = LUA[LUA.index("result = {"):LUA.index("dfh_print(result)")]
        for key in ("stone_units = stone_units",
                    "stone_stacks = stone_stacks",
                    "wood_units = wood_units",
                    "wood_stacks = wood_stacks"):
            self.assertIn(key, table, f"{key} missing from stocks")
        for t in ("BOULDER", "ROUGH", "BLOCKS", "WOOD"):
            self.assertNotIn(f"get(df.item_type.{t})", LUA,
                             f"raw get({t}) still feeds a headline")

    def test_in_building_used_exactly_once(self):
        # One guard, in one place: the usable-stock accumulation
        # (stone/wood, and beds since the bed-count fix — the BED
        # branch shares this guard). by_type / by_material /
        # totals keep their raw IN_PLAY-minus-trader meaning (a
        # placed bed or slab still shows in by_type — the slab
        # route's gating still reads by_type SLAB, separate
        # work), so no second gate may silently change them.
        # Two reads since stocks-probe-timeout: this shared
        # usable-stock guard, plus the trader-walk flag fast
        # path (neither in_inventory nor in_building => no
        # container/holder/building to find). The fast path
        # gates only the trader classification, never the
        # usable-stock accumulation or the raw tables.
        self.assertEqual(LUA.count("it.flags.in_building"), 2)


class TestFixedCollectShape(unittest.TestCase):
    def _digs(self, state):
        return [d for d in decide(state, dig_site=dict(DIG_SITE))
                if d.goal_key == "expansion:dig"]

    def test_phantom_stone_no_longer_suppresses_dig(self):
        # The live fort's two shapes: the old collect read stone
        # 1 (the phantom boulder) and the dig goal never fired;
        # the fixed collect reads stone 0 and the dig fires.
        # Stone-supply: the dig now fires below the 12u reserve
        # floor, so even the phantom 1u reading digs — a phantom
        # boulder can no longer stall the stone chain.
        phantom = load_state()
        _set_stock(phantom, stone_units=1, stone_stacks=1)
        self.assertEqual(len(self._digs(phantom)), 1)
        fixed = load_state()
        _set_stock(fixed, stone_units=0, stone_stacks=0)
        digs = self._digs(fixed)
        self.assertEqual(len(digs), 1)
        self.assertEqual(digs[0].action, "dig_to_completion")
        self.assertEqual(digs[0].kwargs["mode"], "down-stair")

    def test_summary_reads_fixed_shape(self):
        state = load_state()
        _set_stock(state, stone_units=0, stone_stacks=0,
                   wood_units=431, wood_stacks=431)
        summary = state_summary(state)
        self.assertEqual(summary["stone"], 0)
        self.assertEqual(summary["wood"], 431)

    def test_snapshot_headline_reads_stone_zero(self):
        # The fixed live shape (probe 2026-12-02: drink 5, food
        # 301, wood 431, stone 0) renders as stone 0 in the
        # snapshot's Stocks line.
        st = {"stocks": {"drink_units": 5, "food_units": 301,
                         "food_stacks": 130, "wood_units": 431,
                         "stone_units": 0, "by_material": []}}
        text, _short = _stocks(st, None, 0)
        head = text.split("\n")[0]
        self.assertIn("stone 0", head)
        self.assertIn("wood 431", head)


if __name__ == "__main__":
    unittest.main()
