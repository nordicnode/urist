"""Ore boulders in by_material: the stocks gate fix.

Live grounding (region2 scratch fort, 2026-12-04, smelt-ore
track): 7 native-gold boulders lay in the open (IN_PLAY,
token INORGANIC:NATIVE_GOLD, verified live) but
stocks.by_material carried NO boulder row — the add_mat gate
in stocks.lua covered only the 12 food/drink/bar/wood/cloth
types. So industries.ore_on_hand, flux_have, ore_have_need,
and the alloy ore reagents ALWAYS read unknown, the "ore
before smelter" planner rule could never fire, and no smelt
rule keyed on ore_on_hand could either. The gate now includes
BOULDER + ROUGH (ROUGH: cut-gem rough shares the gate — the
same blind spot would hide it).

The fix, pinned here in the same fail-without-the-fix style as
the VG-17 tests (no Lua interpreter exists offline, so the Lua
rule is pinned statically and the execution proof is the live
probe — the fixed stocks.lua run against the scratch fort reads
a BOULDER|NATIVE_GOLD row with 7 units while the boulders lie
in the open):

(a) stocks.lua's add_mat gate includes BOULDER and ROUGH;
(b) the gate still covers the original 12 types (no regression);
(c) the planner chain: the fixed collect's shape (ore on hand)
    fires the smelter build, the blind shape (no ore row) does
    not.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_planner import _add_building, _set_stock, _sites, load_state  # noqa: E402

from dfagent_harness.planner import decide  # noqa: E402

LUA = (Path(__file__).resolve().parent.parent / "src"
       / "dfagent_harness" / "lua" / "stocks.lua").read_text()


class TestStocksLuaBoulderGate(unittest.TestCase):
    def _gate(self):
        # The add_mat gate: since stocks-probe-timeout it is a
        # set built once before the IN_PLAY loop (one hash
        # lookup per item instead of a 15-way df.item_type
        # chain), consulted as mat_gate[t] at the call. The
        # gated type list lives in the set construction.
        start = LUA.index("local mat_gate = {}")
        end = LUA.index("mat_gate[gated] = true", start)
        gate = LUA[start:end]
        self.assertIn("if mat_gate[t] then", LUA)
        return gate

    def test_gate_includes_boulder_and_rough(self):
        gate = self._gate()
        self.assertIn("df.item_type.BOULDER", gate,
                      "BOULDER missing from the by_material gate — "
                      "ore boulders stay invisible to ore_on_hand")
        self.assertIn("df.item_type.ROUGH", gate,
                      "ROUGH missing from the by_material gate — "
                      "cut-gem rough stays invisible")

    def test_gate_keeps_original_types(self):
        gate = self._gate()
        for t in ("DRINK", "FOOD", "MEAT", "FISH", "PLANT", "SEEDS",
                  "BAR", "WOOD", "CLOTH", "THREAD", "SKIN_TANNED",
                  "POWDER_MISC"):
            self.assertIn(f"df.item_type.{t}", gate,
                          f"{t} dropped from the by_material gate")


class TestOreRowFiresSmelterBuild(unittest.TestCase):
    def _state(self, ore_rows):
        state = load_state()
        _set_stock(state, drink_units=38, food_units=32,
                   wood_units=118, stone_units=26, fuel_units=2,
                   ash_units=1, anvil_units=1, blocks_units=0,
                   metal_bar_units=0)
        state["stocks"]["fuel_by_kind"] = {"charcoal": 2, "coke": 0}
        state["stocks"]["by_material"] = [
            {"type": "BOULDER", "material": "LIMESTONE",
             "units": 6},
            {"type": "BOULDER", "material": "MARBLE", "units": 6},
        ] + ore_rows
        state["jobs"] = {"list": []}
        _add_building(state, "Workshop", "Carpenters", bid=7)
        _add_building(state, "Workshop", "Kitchen", bid=8)
        _add_building(state, "Workshop", "Loom", bid=11)
        _add_building(state, "Workshop", "Clothiers", bid=12)
        _add_building(state, "Furnace", "WoodFurnace", bid=13)
        return state

    def _goals(self, state):
        return [d.goal_key for d in decide(state, sites=_sites())]

    def test_blind_shape_does_not_build_smelter(self):
        # No ore row: the "ore before smelter" rule cannot fire
        # (the pre-fix collect never carried one).
        state = self._state([])
        self.assertNotIn("production:smelter", self._goals(state))

    def test_fixed_shape_builds_smelter(self):
        # One ore row: the rule fires.
        state = self._state([
            {"type": "BOULDER", "material": "GALENA", "units": 3}])
        self.assertIn("production:smelter", self._goals(state))
