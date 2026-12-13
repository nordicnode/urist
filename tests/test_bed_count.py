"""Phantom beds: placed beds counted as placeable bed stock.

Live grounding (Udibendok scratch fort, 2026-12-02): the fort's
3 BED items (ids 4913/4921/4932) are all in_building in Bed
buildings #11/#9/#10 (on_ground false, in_job false, forbid
false) — yet items_by_type BED read 3, so the bed rule proposed
place-a-bed (live decision 3806, tick 295115: "3 beds for 5
citizens; 3 bed item(s) in stock") and build_furniture failed
with "no BED item in stock to place a Bed". The action already
checks probe_material's accessible count (not in_building, not
in_job) — the planner did not.

The fix, pinned here in the same fail-without-the-fix style as
the stocks-stone tests (no Lua interpreter exists offline, so
the Lua rule is pinned statically and the execution proof is the
live probe — fixed stocks.lua run against the scratch fort reads
bed_units 0 / bed_stacks 0 with by_type BED still 3 and the 3
Bed buildings still in the world):

(a) stocks.lua accumulates usable beds (BED items not in_building
    and not in_job) inside the IN_PLAY loop, after the
    trader-held check, in the same guarded block as usable
    stone/wood;
(b) the stocks section's bed_units/bed_stacks come from those
    accumulators;
(c) the planner chain: the fixed collect's shape (bed_units 0,
    by_type BED 3) queues make_bed instead of proposing a
    place-a-bed it cannot perform; the loose-bed shape
    (bed_units 2) still places.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_planner import (  # noqa: E402
    _add_bed,
    _add_building,
    _set_stock,
    _sites,
    load_state,
)
from dfagent_harness.planner import decide, state_summary  # noqa: E402

LUA = (Path(__file__).resolve().parent.parent / "src"
       / "dfagent_harness" / "lua" / "stocks.lua").read_text()


class TestStocksLuaBeds(unittest.TestCase):
    def _guarded_block(self):
        # The in_building-guarded accumulation: everything from
        # the guard to the loop's continue label.
        # usable() guard since stocks-forbidden-audit.
        guard_idx = LUA.index("if is_usable then")
        cont_idx = LUA.index("::continue::")
        return LUA[guard_idx:cont_idx]

    def test_bed_counts_skip_in_building_and_in_job_items(self):
        # A placed bed (in_building) must not count toward
        # bed_units/bed_stacks, and neither must a bed reserved
        # by a job (in_job — being hauled, or taken by a
        # Construct job): the place-a-bed action's own
        # availability probe (probe_material.lua "accessible")
        # applies the same two flags, so the planner count and
        # the action check agree by construction. The guard sits
        # inside the IN_PLAY loop AFTER the trader-held early-out
        # (so trader-held beds are excluded by both rules) and
        # before the loop's continue label.
        trader_idx = LUA.index("if is_trader_held(it) then")
        # usable() guard since stocks-forbidden-audit.
        guard_idx = LUA.index("if is_usable then")
        cont_idx = LUA.index("::continue::")
        self.assertLess(trader_idx, guard_idx)
        self.assertLess(guard_idx, cont_idx)
        block = self._guarded_block()
        self.assertIn("df.item_type.BED", block,
                      "BED missing from the usable-bed count")
        self.assertIn("not it.flags.in_job", block,
                      "BED branch must also exclude in_job items")
        self.assertIn("bed_units = bed_units + qty", block)
        self.assertIn("bed_stacks = bed_stacks + 1", block)

    def test_stocks_section_uses_usable_bed_counts(self):
        # The bed headlines come from the usable-bed
        # accumulators, never from the raw by_type sums.
        table = LUA[LUA.index("result = {"):LUA.index("dfh_print(result)")]
        self.assertIn("bed_units = bed_units", table)
        self.assertIn("bed_stacks = bed_stacks", table)
        self.assertNotIn("get(df.item_type.BED)", LUA,
                         "raw get(BED) must not feed a headline")

    def test_in_building_guard_still_shared(self):
        # One guard, in one place: the usable-stock accumulation
        # (stone/wood/bed). by_type / by_material / totals keep
        # their raw IN_PLAY-minus-trader meaning (a placed bed or
        # slab still shows in by_type — the slab route's gating
        # still reads by_type SLAB, separate work), so no second
        # gate may silently change them.
        # Two reads since stocks-probe-timeout: this shared
        # usable-stock guard, plus the trader-walk flag fast
        # path (neither in_inventory nor in_building => no
        # container/holder/building to find). The fast path
        # gates only the trader classification, never the
        # usable-stock accumulation or the raw tables.
        self.assertEqual(LUA.count("it.flags.in_building"), 2)


class TestBedRuleShape(unittest.TestCase):
    def _live_shape(self, bed_units):
        # The live fort's shape: 3 placed beds (Bed buildings
        # #11/#9/#10, holding BED items 4913/4921/4932), 7
        # citizens, a carpenter, wood 3 (fixture). by_type BED
        # reads 3 whatever bed_units says — the old rule fired
        # on that 3.
        state = load_state()
        _add_building(state, "Workshop", "Carpenters", bid=12)
        state["items"]["by_type"].append(
            {"type": "BED", "units": 3, "stacks": 3})
        for i, pos in enumerate(((90, 90, 175), (91, 90, 175),
                                 (94, 90, 175))):
            # Not on a verified bed site: the fixture's bed_sites
            # are (92, 90, 175) / (93, 90, 175) and must stay free
            # for the place branch to have somewhere to propose.
            _add_bed(state, pos, bid=11 + i)
        if bed_units is not None:
            _set_stock(state, bed_units=bed_units,
                       bed_stacks=bed_units)
        return state

    def test_placed_beds_only_queue_make_bed(self):
        # The fixed shape (bed_units 0, by_type BED 3): no
        # place-a-bed proposal — the rule's correct outcome is
        # make_bed at the carpenter (the fort genuinely needs
        # more beds: 3 placed for 7 citizens).
        state = self._live_shape(bed_units=0)
        decisions = decide(state, sites=_sites())
        places = [d for d in decisions
                  if d.goal_key == "production:bed"]
        self.assertEqual(places, [])
        makes = [d for d in decisions
                 if d.goal_key == "production:make_bed"]
        self.assertEqual(len(makes), 1)
        self.assertEqual(makes[0].action, "queue_job")
        self.assertEqual(makes[0].kwargs["job"], "make_bed")
        self.assertEqual(makes[0].kwargs["building_id"], 12)
        self.assertEqual(makes[0].kwargs["count"], 3)
        self.assertIn("no bed items in stock", makes[0].reason)

    def test_loose_bed_still_places(self):
        # A loose bed in stock (bed_units 2) still places, and
        # the reason names the placeable count, not the placed
        # beds.
        state = self._live_shape(bed_units=2)
        decisions = decide(state, sites=_sites())
        places = [d for d in decisions
                  if d.goal_key == "production:bed"]
        self.assertEqual(len(places), 1)
        self.assertEqual(places[0].action, "build_furniture")
        self.assertIn("2 bed item(s) in stock", places[0].reason)
        makes = [d for d in decisions
                 if d.goal_key == "production:make_bed"]
        self.assertEqual(makes, [])

    def test_summary_reads_bed_units_not_by_type(self):
        # bed_units 0 with by_type BED 3 reads as 0 placeable;
        # bed_units 2 reads as 2.
        state = self._live_shape(bed_units=0)
        self.assertEqual(state_summary(state)["bed_items"], 0)
        state = self._live_shape(bed_units=2)
        self.assertEqual(state_summary(state)["bed_items"], 2)

    def test_summary_falls_back_to_by_type_without_key(self):
        # A collect predating the key (old snapshots, and the
        # fixture's own stocks section) keeps the old behavior
        # instead of reading as zero beds in stock.
        state = self._live_shape(bed_units=None)
        self.assertEqual(state_summary(state)["bed_items"], 3)

    def test_summary_malformed_bed_units_falls_back(self):
        # A malformed new key (non-int) falls back to by_type
        # BED, never to a guessed zero.
        state = self._live_shape(bed_units=0)
        state["stocks"]["bed_units"] = "3"
        self.assertEqual(state_summary(state)["bed_items"], 3)
        state["stocks"]["bed_units"] = True
        self.assertEqual(state_summary(state)["bed_items"], 3)


if __name__ == "__main__":
    unittest.main()
