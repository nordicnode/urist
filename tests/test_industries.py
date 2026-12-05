"""Unit tests for the industries module (R2-20, docs/integrations/INTEGRATION-R2-20.md).

Pure-function tests over fabricated states grounded in
live-observed values from the region2 scratch fort (2026-12-04,
post-reload, 125-08-10, RPC 5006): wood furnace #13 (stage 3),
smelter #14 (stage 3), jeweler's #15 (stage 3), forge #16
(stage 0, placed, construction never finished), loom #11,
carpenter's #7; wood 118, stone 26, fuel 0, ash 1, anvil 1,
blocks 0, drink 0, food 0, 21 citizens; boulders limestone 6 /
marble 6 / hornblende 1 / gneiss 1 (accessible); rough gems
honey yellow beryl 10 / morion 2; galena 0 (consumed in the
failed smelt tests); make_charcoal + make_ash proven (jobs
145/146, wood 122 -> 120, bars 0 -> 2).
"""

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import industries as ind  # noqa: E402


def _bmat(*rows):
    """by_material rows: (type, material, units) triples, the
    emitted list form (stocks.lua)."""
    return [{"type": t, "material": m, "units": u}
            for (t, m, u) in rows]


def _scratch_state():
    """The scratch fort as the harness reads it (125-08-10)."""
    return {
        "status": {"date": "125-08-10", "year": 125},
        "stocks": {
            "wood_units": 118, "stone_units": 26,
            "fuel_units": 0, "fuel_by_kind": {"charcoal": 0, "coke": 0},
            "ash_units": 1, "anvil_units": 1, "blocks_units": 0,
            "metal_bar_units": 1, "leather_units": 0,
            "quern_units": 0, "millstone_units": 0,
            "drink_units": 0, "food_units": 0,
            "by_material": _bmat(
                ("BOULDER", "LIMESTONE", 6),
                ("BOULDER", "MARBLE", 6),
                ("BOULDER", "HORNBLENDE", 1),
                ("BOULDER", "GNEISS", 1),
                ("BAR", "ASH", 1),
                ("ROUGH", "HONEY YELLOW BERYL", 10),
                ("ROUGH", "MORION", 2),
            ),
        },
        "buildings": {"list": [
            {"id": 7, "type": "Workshop", "subtype": "Carpenters",
             "construction_stage": 3},
            {"id": 11, "type": "Workshop", "subtype": "Loom",
             "construction_stage": 3},
            {"id": 13, "type": "Furnace", "subtype": "WoodFurnace",
             "construction_stage": 3},
            {"id": 14, "type": "Furnace", "subtype": "Smelter",
             "construction_stage": 3},
            {"id": 15, "type": "Workshop", "subtype": "Jewelers",
             "construction_stage": 3},
            {"id": 16, "type": "Workshop", "subtype": "MetalsmithsForge",
             "construction_stage": 0},
        ]},
        "jobs": {"list": [
            {"id": 359, "type": "Dig", "worker": 5407},
            {"id": 406, "type": "ConstructBuilding", "worker": None},
            {"id": 449, "type": "StrangeMoodCrafter", "worker": 2774},
        ]},
    }


class TestChainStatus(unittest.TestCase):
    def test_scratch_fort_chains(self):
        st = ind.chain_status(_scratch_state())
        self.assertTrue(st["available"])
        chains = st["chains"]
        # Fuel chain can run: wood furnace present, wood 118.
        self.assertTrue(chains["fuel"]["present"])
        self.assertTrue(chains["fuel"]["can_run"])
        # Metal: smelter present, but ore is unknown (no headline,
        # no named token) so it cannot run.
        self.assertTrue(chains["metal"]["present"])
        self.assertFalse(chains["metal"]["can_run"])
        self.assertIn("ore", chains["metal"]["reason"])
        self.assertTrue(chains["metal"]["forge_present"])
        self.assertEqual(chains["metal"]["anvil"], 1)
        # Glass / ceramics: no glass furnace or kiln was ever built
        # on the scratch fort, so the workshop is absent (not "0
        # inputs") and the chain cannot run.
        self.assertFalse(chains["glass"]["present"])
        self.assertFalse(chains["glass"]["can_run"])
        self.assertIn("no GlassFurnace", chains["glass"]["reason"])
        self.assertFalse(chains["ceramics"]["present"])
        self.assertFalse(chains["ceramics"]["can_run"])
        self.assertIn("no Kiln", chains["ceramics"]["reason"])
        # Soap: no ashery was ever built on the scratch fort, so
        # the workshop is absent; the maker is Custom besides
        # (unverified route), so the chain can never run from a
        # read even with an ashery.
        self.assertFalse(chains["soap"]["present"])
        self.assertFalse(chains["soap"]["can_run"])
        self.assertIn("no Ashery", chains["soap"]["reason"])
        self.assertFalse(chains["soap"]["maker_present"])
        self.assertIn("Custom", chains["soap"]["maker_reason"])
        # Wood: carpenter's present, wood 118.
        self.assertTrue(chains["wood"]["can_run"])
        # Bone / leather: no workshop, no headline — missing
        # workshop, not "0 inputs".
        self.assertFalse(chains["bone"]["present"])
        self.assertFalse(chains["bone"]["can_run"])
        self.assertFalse(chains["leather"]["present"])
        # Gems: jeweler's present, rough gems 12 in by_material.
        self.assertTrue(chains["gems"]["present"])
        self.assertEqual(chains["gems"]["inputs"]["rough_gems"], 12)
        self.assertTrue(chains["gems"]["can_run"])

    def test_metal_chain_reads_ore_on_hand(self):
        # stocks-boulder-rows: the metal chain's ore input reads
        # ore_on_hand (the by_material BOULDER rows). Native gold
        # 6 read live on the region2 scratch fort 2026-12-04
        # (RPC 5004, save region2-00125-04-01-00125-08-10);
        # limestone/marble are flux, not ore, so they do not add
        # to the ore input. With fuel on hand the chain can run.
        state = _scratch_state()
        state["stocks"]["by_material"] = _bmat(
            ("BOULDER", "NATIVE_GOLD", 6),
            ("BOULDER", "LIMESTONE", 6),
            ("BOULDER", "MARBLE", 6))
        state["stocks"]["fuel_units"] = 2
        state["stocks"]["fuel_by_kind"] = {"charcoal": 2, "coke": 0}
        chains = ind.chain_status(state)["chains"]
        self.assertEqual(chains["metal"]["inputs"]["ore"], 6)
        self.assertTrue(chains["metal"]["can_run"])
        self.assertIsNone(chains["metal"]["reason"])

    def test_no_workshop_is_not_zero_inputs(self):
        state = _scratch_state()
        state["buildings"] = {"list": []}
        chains = ind.chain_status(state)["chains"]
        for name in ("metal", "fuel", "glass", "ceramics", "wood"):
            self.assertFalse(chains[name]["present"])
            self.assertFalse(chains[name]["can_run"])
            self.assertIn("no ", chains[name]["reason"])

    def test_malformed_state_is_unavailable(self):
        self.assertEqual(ind.chain_status(None), {"available": False})
        self.assertEqual(ind.chain_status("fort"), {"available": False})
        self.assertEqual(ind.chain_status({}), {"available": False})
        self.assertEqual(ind.chain_status({"stocks": None}),
                         {"available": False})
        # A bool where a count belongs is malformed, never 0.
        state = _scratch_state()
        state["stocks"]["fuel_units"] = True
        self.assertEqual(ind.chain_status(state), {"available": False})
        state = _scratch_state()
        state["stocks"]["wood_units"] = "118"
        self.assertEqual(ind.chain_status(state), {"available": False})


class TestFuelHaveNeed(unittest.TestCase):
    def test_zero_fuel_with_queued_smelt_is_a_refusal(self):
        stocks = _scratch_state()["stocks"]
        jobs = [{"id": 500, "type": "SmeltOre", "worker": None}]
        res = ind.fuel_have_need(stocks, jobs)
        self.assertEqual(res["have"], 0)
        self.assertEqual(res["need"], 1)
        self.assertEqual(res["shortfall"], 1)
        self.assertIsNotNone(res["refusal"])
        self.assertIn("charcoal first", res["refusal"])

    def test_fuel_on_hand_covers_queued_jobs(self):
        stocks = _scratch_state()["stocks"]
        stocks = dict(stocks, fuel_units=2,
                      fuel_by_kind={"charcoal": 2, "coke": 0})
        jobs = [{"id": 500, "type": "SmeltOre"},
                {"id": 501, "type": "MakeRawGlass"}]
        res = ind.fuel_have_need(stocks, jobs)
        self.assertEqual(res["have"], 2)
        self.assertEqual(res["need"], 2)
        self.assertEqual(res["shortfall"], 0)
        self.assertIsNone(res["refusal"])

    def test_non_fuel_jobs_do_not_count(self):
        stocks = _scratch_state()["stocks"]
        jobs = [{"id": 359, "type": "Dig"},
                {"id": 145, "type": "MakeCharcoal"}]
        res = ind.fuel_have_need(stocks, jobs)
        self.assertEqual(res["need"], 0)
        self.assertIsNone(res["refusal"])

    def test_absent_fuel_headline_is_unknown_not_refusal(self):
        stocks = {"wood_units": 118}
        jobs = [{"id": 500, "type": "SmeltOre"}]
        res = ind.fuel_have_need(stocks, jobs)
        self.assertIsNone(res["have"])
        self.assertIsNone(res["shortfall"])
        self.assertIsNone(res["refusal"])

    def test_malformed_inputs(self):
        self.assertEqual(ind.fuel_have_need(None, []),
                         {"available": False})
        self.assertEqual(ind.fuel_have_need("stocks", []),
                         {"available": False})
        # A non-list jobs value counts as no jobs, never a crash.
        res = ind.fuel_have_need(_scratch_state()["stocks"], "jobs")
        self.assertEqual(res["need"], 0)


class TestOreHaveNeed(unittest.TestCase):
    def test_galena_from_by_material(self):
        stocks = _scratch_state()["stocks"]
        stocks = dict(stocks, by_material=_bmat(
            ("BOULDER", "INORGANIC:GALENA", 3),
            ("BOULDER", "INORGANIC:LIMESTONE", 6),
            ("BOULDER", "INORGANIC:MARBLE", 6)))
        res = ind.ore_have_need(stocks, "GALENA", 2)
        self.assertEqual(res["have"], 3)
        # One boulder smelts to FOUR bars (live 2026-12-04:
        # 1 native-gold boulder -> 4 gold bars), so 2 bars want
        # 1 boulder — the old 1:1 need (2) was wrong.
        self.assertEqual(res["need"], 1)
        self.assertEqual(res["shortfall"], 0)
        self.assertEqual(res["flux_have"], 12)

    def test_four_bar_yield_rounds_up(self):
        stocks = _scratch_state()["stocks"]
        stocks = dict(stocks, by_material=_bmat(
            ("BOULDER", "INORGANIC:GALENA", 3)))
        # 4 bars want 1 boulder, 5 bars want 2, 0 bars want 0.
        self.assertEqual(ind.ore_have_need(stocks, "GALENA", 4)["need"], 1)
        self.assertEqual(ind.ore_have_need(stocks, "GALENA", 5)["need"], 2)
        self.assertEqual(ind.ore_have_need(stocks, "GALENA", 0)["need"], 0)
        self.assertEqual(
            ind.ore_have_need(stocks, "GALENA", 5)["shortfall"], 0)
        self.assertEqual(
            ind.ore_have_need(stocks, "GALENA", 13)["shortfall"], 1)

    def test_absent_ore_is_unknown_not_zero(self):
        # Galena was consumed in the failed smelt tests: no row.
        res = ind.ore_have_need(_scratch_state()["stocks"], "GALENA", 1)
        self.assertIsNone(res["have"])
        self.assertIsNone(res["shortfall"])
        self.assertIn("GALENA", res["reason"])

    def test_malformed_inputs(self):
        stocks = _scratch_state()["stocks"]
        self.assertEqual(ind.ore_have_need(None, "GALENA", 1),
                         {"available": False})
        self.assertEqual(ind.ore_have_need(stocks, "", 1)["available"],
                         False)
        self.assertEqual(ind.ore_have_need(stocks, "GALENA", -1)["available"],
                         False)
        self.assertEqual(ind.ore_have_need(stocks, "GALENA", "1")["available"],
                         False)


class TestSmeltProduct(unittest.TestCase):
    def test_known_ores_map_to_their_metal(self):
        # DF wiki, Ore page, "Metal created" column; gold proven
        # live 2026-12-04 (1 native-gold boulder -> 4 gold bars).
        self.assertEqual(ind.smelt_product("NATIVE_GOLD"),
                         {"ore": "NATIVE_GOLD", "product": "GOLD",
                          "bars": 4})
        self.assertEqual(ind.smelt_product("GALENA")["product"], "LEAD")
        self.assertEqual(ind.smelt_product("HEMATITE")["product"], "IRON")
        self.assertEqual(ind.smelt_product("TETRAHEDRITE")["product"],
                         "COPPER")
        self.assertEqual(ind.smelt_product("CASSITERITE")["product"], "TIN")

    def test_unsmeltable_ore_is_none_not_guessed(self):
        # PYROLUSITE / RUTILE / CHROMITE / COBALTITE / ILMENITE
        # are in ORE_TOKENS but the Ore page lists no metal for
        # them — no smelt rule fires, never a guessed product.
        for token in ("PYROLUSITE", "RUTILE", "CHROMITE",
                      "COBALTITE", "ILMENITE", "HORNBLENDE", ""):
            self.assertIsNone(ind.smelt_product(token))
        self.assertIsNone(ind.smelt_product(None))
        self.assertIsNone(ind.smelt_product(189))

    def test_four_bars_per_boulder(self):
        self.assertEqual(ind.ORE_BARS_PER_BOULDER, 4)


class TestAlloyHaveNeed(unittest.TestCase):
    def _stocks_with_bars(self):
        return {"fuel_units": 2,
                "fuel_by_kind": {"charcoal": 2, "coke": 0},
                "by_material": _bmat(
                    ("BOULDER", "LIMESTONE", 6),
                    ("BOULDER", "MARBLE", 6),
                    ("BAR", "INORGANIC:TIN", 2),
                    ("BAR", "INORGANIC:COPPER", 2),
                    ("BAR", "INORGANIC:IRON", 1),
                    ("BAR", "INORGANIC:PIG_IRON", 0),
                    ("BAR", "COAL:COKE", 1),
                )}

    def test_bronze_ore_variant(self):
        stocks = {"by_material": _bmat(
            ("BOULDER", "CASSITERITE", 1),
            ("BOULDER", "MALACHITE", 1))}
        # The ore variant names the METAL, not the ore stone:
        # the reagent is METAL_ORE:TIN, read as a BOULDER row
        # under the metal token only when the caller maps it.
        # With no such rows the reagents are unknown, not zero.
        res = ind.alloy_have_need(stocks, "BRONZE_MAKING")
        self.assertFalse(res["can_run"])
        self.assertIsNone(res["reagents"][0]["have"])

    def test_bronze_bars_variant_runs(self):
        res = ind.alloy_have_need(self._stocks_with_bars(),
                                  "BRONZE_MAKING2")
        self.assertTrue(res["can_run"])
        self.assertEqual(res["product"], "BRONZE")
        self.assertEqual(res["index"], 73)
        self.assertEqual(
            [r["need"] for r in res["reagents"]], [1, 1])

    def test_steel_refuses_without_flux(self):
        stocks = {"fuel_units": 2,
                  "fuel_by_kind": {"charcoal": 2, "coke": 0},
                  "by_material": _bmat(
                      ("BAR", "INORGANIC:IRON", 2),
                      ("BAR", "INORGANIC:PIG_IRON", 1),
                      ("BAR", "COAL:COKE", 1))}
        res = ind.alloy_have_need(stocks, "STEEL_MAKING")
        self.assertFalse(res["can_run"])
        self.assertIn("flux", res["reason"])
        # It does not substitute another stone: the flux reagent
        # is the one named unknown (no flux observed at all).
        self.assertIn("flux boulder", res["unknown"])

    def test_steel_runs_with_flux_iron_pig_iron_and_coal(self):
        stocks = self._stocks_with_bars()
        stocks["by_material"] = _bmat(
            ("BOULDER", "LIMESTONE", 2),
            ("BAR", "INORGANIC:IRON", 1),
            ("BAR", "INORGANIC:PIG_IRON", 1),
            ("BAR", "COAL:COKE", 1))
        res = ind.alloy_have_need(stocks, "STEEL_MAKING")
        self.assertTrue(res["can_run"])
        self.assertEqual(res["index"], 84)

    def test_rose_gold_sees_live_gold_bars(self):
        # Live-shaped stocks: the region2 scratch fort (125-12-02)
        # holds BAR|INORGANIC:GOLD 4, COAL:CHARCOAL 2, ASH 1.
        # The old BAR|METAL: query read the gold reagent as
        # unknown despite the bars being on hand.
        stocks = {"by_material": _bmat(
            ("BAR", "INORGANIC:GOLD", 4),
            ("BAR", "COAL:CHARCOAL", 2),
            ("BAR", "ASH", 1))}
        res = ind.alloy_have_need(stocks, "ROSE_GOLD_MAKING")
        gold = res["reagents"][0]
        self.assertEqual(gold["have"], 4)
        self.assertEqual(gold["need"], 3)
        self.assertEqual(gold["shortfall"], 0)
        self.assertIsNone(res["reagents"][1]["have"])

    def test_metal_prefix_rows_do_not_match(self):
        # METAL: is not a material class: the live matinfo probe
        # (2026-12-04, scratch fort) finds no METAL:GOLD, so a
        # row under that token must read as unknown, not as bars.
        stocks = {"by_material": _bmat(("BAR", "METAL:GOLD", 4))}
        res = ind.alloy_have_need(stocks, "ROSE_GOLD_MAKING")
        self.assertIsNone(res["reagents"][0]["have"])

    def test_adamantine_wafers_sees_inorganic_thread(self):
        # Token verified by the live matinfo probe (2026-12-04):
        # INORGANIC:ADAMANTINE is the game's token, METAL: is
        # not a material class. No adamantine-thread row has
        # been observed on any fort (this fort holds silk only),
        # so this pins the token, not an observed row.
        stocks = {"by_material": _bmat(
            ("THREAD", "INORGANIC:ADAMANTINE", 15000))}
        res = ind.alloy_have_need(stocks, "ADAMANTINE_WAFERS")
        self.assertTrue(res["can_run"])
        self.assertEqual(res["reagents"][0]["have"], 15000)
        self.assertEqual(res["reagents"][0]["shortfall"], 0)

    def test_unknown_alloy(self):
        res = ind.alloy_have_need(self._stocks_with_bars(), "MITHRIL")
        self.assertFalse(res["available"])
        self.assertIn("unknown alloy", res["reason"])


class TestLedgers(unittest.TestCase):
    def test_soap_ledger_ash_known_lye_unknown(self):
        res = ind.soap_ledger(_scratch_state()["stocks"])
        self.assertEqual(res["ash"], 1)
        self.assertIsNone(res["lye"])
        self.assertIsNone(res["tallow"])
        self.assertIsNone(res["soap_bars"])
        self.assertEqual(res["potash_from_ash"], 1)
        self.assertIn("LYE_COUNT", res["reason"])

    def test_wood_ledger_claims_and_days(self):
        stocks = _scratch_state()["stocks"]
        jobs = [{"type": "MakeCharcoal"}, {"type": "MakeCharcoal"},
                {"type": "ConstructBed"}]
        res = ind.wood_ledger(stocks, jobs, burn_per_day=2)
        self.assertEqual(res["wood"], 118)
        self.assertEqual(res["claims"]["total"], 3)
        self.assertEqual(res["unclaimed"], 115)
        self.assertEqual(res["days_remaining"], 59)

    def test_wood_ledger_no_burn_rate_is_unknown_days(self):
        res = ind.wood_ledger(_scratch_state()["stocks"], [])
        self.assertIsNone(res["days_remaining"])

    def test_bone_reserve_breach_is_decision_owed(self):
        stocks = {"bone_units": 5}
        res = ind.bone_reserve(stocks, reserved=3, use=3)
        self.assertEqual(res["usable"], 2)
        self.assertTrue(res["decision_owed"])
        res = ind.bone_reserve(stocks, reserved=3, use=2)
        self.assertFalse(res["decision_owed"])

    def test_bone_reserve_unknown_without_headline(self):
        res = ind.bone_reserve(_scratch_state()["stocks"], reserved=2)
        self.assertIsNone(res["bone"])
        self.assertIsNone(res["usable"])
        self.assertFalse(res["decision_owed"])
        self.assertIn("CORPSEPIECE", res["reason"])

    def test_bone_reserve_malformed_reserve(self):
        self.assertEqual(
            ind.bone_reserve({"bone_units": 5}, reserved=-1)["available"],
            False)
        self.assertEqual(
            ind.bone_reserve({"bone_units": 5}, reserved="3")["available"],
            False)

    def test_gem_floor_from_by_material(self):
        res = ind.gem_floor(_scratch_state()["stocks"], reserved=2)
        self.assertEqual(res["rough"]["HONEY YELLOW BERYL"], 10)
        self.assertEqual(res["rough"]["MORION"], 2)
        self.assertEqual(res["total"], 12)
        self.assertEqual(res["usable"], 10)
        self.assertFalse(res["decision_owed"])
        res = ind.gem_floor(_scratch_state()["stocks"], reserved=2, use=11)
        self.assertTrue(res["decision_owed"])

    def test_gem_floor_no_rough_rows(self):
        stocks = {"by_material": _bmat(("BOULDER", "LIMESTONE", 6))}
        res = ind.gem_floor(stocks, reserved=0)
        self.assertIsNone(res["total"])
        self.assertIn("ROUGH", res["reason"])


class TestSnapshotLinesAndEvents(unittest.TestCase):
    def test_no_lines_when_everything_running(self):
        state = _scratch_state()
        # Give the fort fuel so the fuel chain is not short, and a
        # smelter ore row so metal is not the exception: the
        # snapshot only lists chains whose workshop is present
        # and that cannot run.
        state["stocks"]["fuel_units"] = 2
        state["stocks"]["fuel_by_kind"] = {"charcoal": 2, "coke": 0}
        lines = ind.industries_snapshot_lines(state)
        # Metal is still short (ore unknown), glass/ceramics short
        # (sand/clay unknown), soap short (maker Custom): those
        # are the exceptions, capped at 3.
        self.assertLessEqual(len(lines), 3)
        self.assertTrue(any("metal" in ln for ln in lines))

    def test_fuel_out_line_first(self):
        state = _scratch_state()
        state["jobs"]["list"].append(
            {"id": 500, "type": "SmeltOre", "worker": None})
        lines = ind.industries_snapshot_lines(state)
        self.assertTrue(lines)
        self.assertIn("fuel out", lines[0])

    def test_limit_is_honoured(self):
        lines = ind.industries_snapshot_lines(_scratch_state(), limit=1)
        self.assertLessEqual(len(lines), 1)

    def test_event_fires_on_transition_only(self):
        prev = ind.chain_status(_scratch_state())
        # The fuel chain could run before (wood 118, furnace
        # present); now the wood hits zero.
        curr_state = _scratch_state()
        curr_state["stocks"]["wood_units"] = 0
        curr = ind.chain_status(curr_state)
        event = ind.industry_event(prev, curr, tick=100)
        self.assertIsNotNone(event)
        self.assertEqual(event["kind"], "industry_shortage")
        self.assertEqual(event["chain"], "fuel")
        self.assertEqual(event["input"], "wood")
        self.assertEqual(event["tick"], 100)
        # Already short in prev: no event.
        self.assertIsNone(ind.industry_event(curr, curr))
        # Still running: no event.
        self.assertIsNone(ind.industry_event(prev, prev))

    def test_event_malformed_inputs(self):
        self.assertIsNone(ind.industry_event(None, {}))
        self.assertIsNone(ind.industry_event({}, None))
        self.assertIsNone(ind.industry_event(
            {"available": False}, {"available": True}))


class TestOreOnHand(unittest.TestCase):
    """R2-20: ore_on_hand — the planner's rule-2 ore check."""

    def test_galena_row_found(self):
        # The scratch fort (125-08-10) holds no ore: limestone,
        # marble, hornblende, gneiss only.
        res = ind.ore_on_hand(_scratch_state()["stocks"])
        self.assertTrue(res["available"])
        self.assertEqual(res["ore"], {})
        self.assertEqual(res["total"], 0)

    def test_ore_rows_only(self):
        stocks = copy.deepcopy(_scratch_state()["stocks"])
        stocks["by_material"] = [
            {"type": "BOULDER", "material": "GALENA", "units": 3},
            {"type": "BOULDER", "material": "LIMESTONE", "units": 6},
            {"type": "BOULDER", "material": "NATIVE_GOLD", "units": 1},
            {"type": "BAR", "material": "INORGANIC:GOLD", "units": 150},
        ]
        res = ind.ore_on_hand(stocks)
        self.assertEqual(res["ore"], {"GALENA": 3, "NATIVE_GOLD": 1})
        self.assertEqual(res["total"], 4)

    def test_prefixed_materials_read(self):
        # Live 2026-12-04: by_material rows carry the material
        # with its prefix (INORGANIC:NATIVE_GOLD); a bare-token
        # comparison read no ore at all and the smelt task failed
        # "no BOULDER row" with 6 gold boulders on the fort.
        stocks = {"by_material": _bmat(
            ("BOULDER", "INORGANIC:NATIVE_GOLD", 6),
            ("BOULDER", "INORGANIC:GALENA", 2))}
        res = ind.ore_on_hand(stocks)
        self.assertEqual(res["ore"],
                         {"NATIVE_GOLD": 6, "GALENA": 2})

    def test_bare_token_matches_prefixed_row(self):
        # _by_material_units: exact match wins, else the bare
        # token matches a prefixed live row.
        stocks = {"by_material": _bmat(
            ("BOULDER", "INORGANIC:LIMESTONE", 6),
            ("BOULDER", "INORGANIC:MARBLE", 4))}
        self.assertEqual(ind.flux_have(stocks), 10)
        self.assertEqual(
            ind._by_material_units(stocks, "BOULDER|LIMESTONE"), 6)
        self.assertIsNone(
            ind._by_material_units(stocks, "BOULDER|GNEISS"))
        exact = {"by_material": _bmat(
            ("BOULDER", "LIMESTONE", 3),
            ("BOULDER", "INORGANIC:LIMESTONE", 6))}
        self.assertEqual(
            ind._by_material_units(exact, "BOULDER|LIMESTONE"), 3)

    def test_headline_wins(self):
        stocks = {"ore_by_kind": {"GALENA": 2, "LIMESTONE": 9}}
        res = ind.ore_on_hand(stocks)
        self.assertEqual(res["ore"], {"GALENA": 2})
        # A prefixed headline key reads the same way.
        stocks = {"ore_by_kind": {"INORGANIC:GALENA": 2}}
        self.assertEqual(ind.ore_on_hand(stocks)["ore"],
                         {"GALENA": 2})

    def test_malformed(self):
        self.assertFalse(ind.ore_on_hand(None)["available"])
        self.assertFalse(ind.ore_on_hand("nope")["available"])


if __name__ == "__main__":
    unittest.main()
