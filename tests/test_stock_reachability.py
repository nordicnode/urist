"""RR4-4: usable wood/stone/gems/corpses/garments is
REACHABLE stock, the RR3-1 textile semantics generalised.

Grounded shapes: the thread-reachability live census (cavern
stock headline-rich, reachable 0) applied per kind; the live
scratch proof (proof/rr4-4-stock-reachability/PROOF.md)
stages each kind in the caverns and at the fort and consumes
reachable stock. These tests pin every consumer wiring,
malformed-probe degradation per kind, and the Lua population.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import burial, industries, materials  # noqa: E402
from dfagent_harness import moods, observe, planner, trading  # noqa: E402
from dfagent_harness import thread_reach as tr  # noqa: E402
from test_clothing import _clean_base_state  # noqa: E402

LUA = (Path(__file__).resolve().parent.parent / "src"
       / "dfagent_harness" / "lua" / "probe_thread_reach.lua")


def _stranded_stocks(**over):
    """Headline-rich, reachable-zero for every probed kind."""
    stocks = {
        "thread_units": 1164, "cloth_units": 5,
        "wood_units": 40, "stone_units": 60,
        "blocks_units": 10, "corpse_units": 2,
        "boulder_units": 30, "rough_gem_units": 12,
        "by_material": [
            {"type": "ROUGH", "material": "WHITE JADE",
             "units": 12},
            {"type": "BOULDER", "material": "LIMESTONE",
             "units": 30},
        ],
    }
    for key in ("thread", "cloth", "wood", "stone", "blocks",
                "boulder", "rough_gem", "corpse"):
        stocks[f"{key}_reachable_units"] = 0
        stocks[f"{key}_reachable_known"] = True
    stocks["cloth_reachable_units"] = 5
    stocks.update(over)
    return stocks


class TestReachableStockGeneral(unittest.TestCase):
    def test_every_kind_reachable_wins(self):
        stocks = _stranded_stocks()
        for key in tr.REACH_KEYS:
            want = 5 if key == "cloth_units" else 0
            self.assertEqual(
                tr.reachable_stock(stocks, key), want, key)
            self.assertEqual(
                tr.unreachable_stock(stocks, key),
                stocks[key] - want, key)

    def test_unknown_falls_back_headline(self):
        stocks = {"wood_units": 40, "stone_units": 60}
        self.assertEqual(tr.reachable_stock(stocks, "wood_units"), 40)
        self.assertIsNone(tr.unreachable_stock(stocks, "wood_units"))

    def test_clamp_and_malformed(self):
        stocks = {"wood_units": 3, "wood_reachable_units": 99,
                  "wood_reachable_known": True}
        self.assertEqual(tr.reachable_stock(stocks, "wood_units"), 3)
        self.assertEqual(tr.unreachable_stock(stocks, "wood_units"), 0)
        for bad in (True, -1, "3", None):
            stocks = {"wood_units": 3,
                      "wood_reachable_units": bad,
                      "wood_reachable_known": True}
            self.assertEqual(
                tr.reachable_stock(stocks, "wood_units"), 3, bad)
        self.assertIsNone(tr.reachable_stock({}, "wood_units"))
        self.assertIsNone(tr.reachable_stock(None, "wood_units"))

    def test_apply_synthesises_gem_boulder_headlines(self):
        stocks = {}
        tr.apply_to_stocks(stocks, {
            "reachable_units": 0, "levels": [],
            "wood_reachable_units": 2, "wood_total_units": 40,
            "wood_levels": [],
            "rough_gem_reachable_units": 1,
            "rough_gem_total_units": 12, "rough_gem_levels": [],
            "boulder_reachable_units": 4,
            "boulder_total_units": 30, "boulder_levels": [],
            "garments_reachable": {
                s: 1 for s in tr.GARMENT_SLOTS},
            "garments_loose_total": {
                s: 3 for s in tr.GARMENT_SLOTS},
        })
        self.assertEqual(stocks["rough_gem_units"], 12)
        self.assertEqual(stocks["boulder_units"], 30)
        self.assertEqual(
            tr.reachable_stock(stocks, "rough_gem_units"), 1)
        self.assertTrue(stocks["garments_reachable_known"])

    def test_apply_malformed_kind_degrades_alone(self):
        stocks = {}
        tr.apply_to_stocks(stocks, {
            "reachable_units": 2, "levels": [],
            "wood_reachable_units": "many",
            "stone_reachable_units": 7, "stone_levels": [],
            "garments_reachable": {"upper_clothes": 1},
            "garments_loose_total": {},
        })
        self.assertEqual(stocks["thread_reachable_units"], 2)
        self.assertNotIn("wood_reachable_known", stocks)
        self.assertEqual(stocks["stone_reachable_units"], 7)
        self.assertNotIn("garments_reachable_known", stocks)

    def test_mark_unknown_all_kinds(self):
        stocks = _stranded_stocks()
        stocks["garments_reachable_known"] = True
        tr.mark_unknown(stocks)
        for _reach, known in tr.REACH_KEYS.values():
            self.assertFalse(stocks[known])
        self.assertFalse(stocks["garments_reachable_known"])
        # Headline fallback, never stale reachable.
        self.assertEqual(tr.reachable_stock(stocks, "wood_units"), 40)


class TestConsumers(unittest.TestCase):
    def test_materials_precondition_stranded(self):
        stocks = _stranded_stocks()
        self.assertEqual(
            materials.stock_count(stocks, "wood_units"), 0)
        self.assertEqual(
            materials.stock_count(stocks, "stone_units"), 0)
        shortage = materials.check_job("make_barrel", stocks)
        self.assertTrue(shortage)

    def test_planner_summary_reachable(self):
        state = _clean_base_state()
        state["stocks"].update(_stranded_stocks())
        summary = planner.state_summary(state)
        self.assertEqual(summary["wood"], 0)
        self.assertEqual(summary["wood_total"], 40)
        self.assertEqual(summary["wood_unreachable"], 40)
        self.assertEqual(summary["stone"], 0)
        self.assertEqual(summary["stone_unreachable"], 60)
        self.assertEqual(summary["corpse_units"], 0)
        self.assertEqual(summary["corpse_total"], 2)
        self.assertEqual(summary["corpse_unreachable"], 2)
        self.assertEqual(summary["blocks_units"], 0)

    def test_burial_need_reachable_only(self):
        counts = burial.burial_counts({
            "dead_count": 2, "corpse_units": 0,
            "corpse_total": 2, "corpse_unreachable": 2,
            "coffin_units": 0, "buildings": [], "jobs": [],
            "manager_orders": []})
        self.assertEqual(counts["need"], 0)
        line = burial.burial_snapshot_line({
            "dead_count": 2, "corpse_units": 0,
            "corpse_total": 2, "corpse_unreachable": 2,
            "coffin_units": 0, "buildings": [], "jobs": [],
            "manager_orders": []})
        self.assertIn("stranded out of reach", line)

    def test_industries_gems_and_wood(self):
        state = _clean_base_state()
        state["stocks"].update(_stranded_stocks())
        chains = industries.chain_status(state)["chains"]
        self.assertEqual(
            chains["gems"]["inputs"]["rough_gems"], 0)
        self.assertEqual(chains["wood"]["inputs"]["wood"], 0)
        floor = industries.gem_floor(
            _stranded_stocks(), reserved=1)
        self.assertEqual(floor["total"], 0)
        self.assertEqual(floor["usable"], 0)

    def test_mood_demands_reachable(self):
        stocks = _stranded_stocks()
        for item_type in ("WOOD", "BOULDER", "ROUGH", "BLOCKS"):
            res = moods.demand_have_need(
                [{"item_type": item_type, "quantity": 1}],
                stocks)
            self.assertEqual(
                res["demands"][0]["have"], 0, item_type)
            self.assertFalse(res["demands"][0]["satisfied"])

    def test_trading_survival_wood(self):
        needs = trading._survival_needs(
            _stranded_stocks(), citizens=7)
        wood = [n for n in needs if n["item"] == "wood"]
        self.assertTrue(wood)
        self.assertEqual(wood[0]["have"], 0)

    def test_observe_gloss_names_stranded(self):
        state = _clean_base_state()
        state["stocks"].update(_stranded_stocks())
        state["stocks"]["garments_reachable"] = {
            s: 0 for s in tr.GARMENT_SLOTS}
        state["stocks"]["garments_loose_total"] = {
            s: 1 for s in tr.GARMENT_SLOTS}
        state["stocks"]["garments_reachable_known"] = True
        for citizen in state["units"]["citizens"]:
            citizen.update({"age": 60, "sex": 0})
        text = observe.render_text(state)
        self.assertIn("wood 40 (0 reachable, 40 unreachable)",
                      text)
        self.assertIn("Stranded out of reach:", text)
        self.assertIn("12 rough gem(s)", text)
        self.assertIn("6 garment(s)", text)


class TestGarmentsOnHand(unittest.TestCase):
    def test_reachable_loose_is_on_hand(self):
        from dfagent_harness import clothing as cl
        state = _clean_base_state()
        state["stocks"]["garments"] = {
            "upper_clothes": 20, "upper_armor": 3,
            "lower": 20, "footwear": 20, "hand": 20,
            "head": 20}
        state["stocks"]["garments_reachable"] = {
            "upper_clothes": 2, "upper_armor": 1, "lower": 2,
            "footwear": 2, "hand": 2, "head": 2}
        state["stocks"]["garments_loose_total"] = {
            "upper_clothes": 9, "upper_armor": 3, "lower": 9,
            "footwear": 9, "hand": 9, "head": 9}
        state["stocks"]["garments_reachable_known"] = True
        summary = cl.compute_clothing(state)
        self.assertEqual(summary["on_hand"]["upper"], 2)
        self.assertEqual(summary["upper_armor"], 1)
        self.assertEqual(
            summary["garments_unreachable"]["upper"], 7)
        lines = cl.clothing_snapshot_lines(summary)
        self.assertIn("stranded out of reach", lines[0])


class TestProbePopulationGeneral(unittest.TestCase):
    def test_lua_kinds_and_populations(self):
        lua = LUA.read_text()
        for token in ("df.item_type.WOOD", "df.item_type.BOULDER",
                      "df.item_type.ROUGH", "df.item_type.BLOCKS",
                      "df.item_type.CORPSE", "df.item_type.ARMOR",
                      "df.item_type.PANTS", "garments_loose_total",
                      "getContainer(it) == nil",
                      "canWalkBetween"):
            self.assertIn(token, lua)
        self.assertNotIn("world.items.all", lua)


if __name__ == "__main__":
    unittest.main()
