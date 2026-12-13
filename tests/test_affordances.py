"""Offline tests for the snapshot affordance layer
(affordances.py + the assembler's Affordances section). No game
needed: the layer is pure functions over a snapshot state dict.

Each family gets its available case, its blocked case (right
blocker + right unblock step), and its undecidable case (stays
out of the layer). The truth test pins the core guarantee:
AVAILABLE means the action would actually execute — the layer
reuses the execution-time checks (materials.check_job /
check_workshop), so its verdict cannot disagree with them.
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import affordances as aff  # noqa: E402
from dfagent_harness import materials as mat  # noqa: E402
from dfagent_harness.affordances import (  # noqa: E402
    FAMILIES, affordance_items, render_affordances,
    render_affordances_compact)


def _citizen(i, **over):
    c = {"id": 100 + i, "name": f"Dwarf {i}",
         "profession": "Miner", "sex": "male", "age": 40,
         "pos": [97, 97, 175], "idle": False, "job": None,
         "mood": None,
         "stress": {"level": 0, "category": 3},
         "counters": {"hunger": 1000, "thirst": 1000,
                      "sleepiness": 1000},
         "needs": [], "skills": [],
         "labors": ["MINE", "HERBALIST", "CLOTHESMAKER",
                    "FORGE_WEAPON"], "wounds": []}
    c.update(over)
    return c


def _ws(bid, subtype, stage=3, btype="Workshop"):
    return {"id": bid, "type": btype, "subtype": subtype,
            "construction_stage": stage}


def _all_workshops():
    return [
        _ws(1, "Still"), _ws(2, "Kitchen"), _ws(3, "Carpenters"),
        _ws(4, "Craftsdwarfs"), _ws(5, "Loom"), _ws(6, "Clothiers"),
        _ws(7, "Masons"), _ws(8, "Smelter", btype="Furnace"),
        _ws(9, "WoodFurnace", btype="Furnace"),
        _ws(10, "MetalsmithsForge"),
    ]


def _state(**over):
    """A healthy fort: every workshop built, every stock on
    hand, a miner + a herbalist + a clothesmaker + a smith,
    picks in play, ore on hand."""
    s = {
        "meta": {"schema_version": 1, "fps": 50.0},
        "errors": [],
        "status": {"date": "125-06-02", "year": 125,
                   "year_tick": 72000, "paused": True,
                   "focus": "dwarfmode/Default",
                   "population": {"citizens": 10, "animals": 6},
                   "fort_name": "Erushtathtat"},
        "stocks": {"drink_units": 9, "food_units": 25,
                   "wood_units": 211, "stone_units": 500,
                   "seeds_units": 10, "barrels": 5,
                   "empty_barrels": 5, "brewable_stacks": 5,
                   "raw_food_stacks": 10, "fuel_units": 3,
                   "metal_bar_units": 2, "anvil_units": 1,
                   "thread_units": 4, "cloth_units": 6,
                   "by_material": [
                       {"material": "PLANT", "units": 20,
                        "brewable": True},
                       {"type": "BOULDER", "material": "NATIVE_GOLD",
                        "units": 2}]},
        "units": {"citizens": [_citizen(0), _citizen(1)],
                  "hostiles": [], "wildlife": [], "visitors": [],
                  "livestock": [], "total_active_units": 16,
                  "wildlife_by_race": [], "livestock_by_race": [],
                  "reconciled": True},
        "buildings": {"summary": [], "list": _all_workshops()},
        "jobs": {"list": [], "manager_orders": []},
        "reports": {"announcements": [], "combat": []},
        "items": {"by_type": [],
                  "picks": {"in_play": 2, "on_ground": 0,
                            "held_by_citizen": 2, "forbidden": 0}},
    }
    s.update(over)
    return s


def _items(state, **kw):
    """affordance_items on a state with the derived inputs a
    healthy fort has (site, gather box + count, dig site,
    farm plan, manager, depot plan)."""
    kwargs = {
        "sites": {"workshop_sites": [[100, 100, 65]]},
        "gather_box": [90, 90, 65, 100, 100, 65],
        "gather_brewable_unmarked": 12,
        "dig_site": {"box": [95, 95, 64, 95, 95, 64]},
        "farm_plan": {3: {"plant": "MUSHROOM_HELMET_PLUMP",
                          "why": ""}},
        "manager_present": True,
        "trading": {"depot_plan": {"buildable": True,
                                   "site": {"pos": [100, 100, 65]}}},
    }
    kwargs.update(kw)
    return affordance_items(state, **kwargs)


def _by_family(items):
    return {it["family"]: it for it in items}


def _set_stock(state, key, value):
    state["stocks"] = dict(state["stocks"])
    state["stocks"][key] = value


def _drop_workshop(state, subtype):
    state["buildings"] = {"summary": [],
                          "list": [b for b in
                                   state["buildings"]["list"]
                                   if b.get("subtype") != subtype]}


class TestBrew(unittest.TestCase):
    def test_available(self):
        item = _by_family(_items(_state()))["brew"]
        self.assertEqual(item["status"], "available")
        self.assertIsNone(item["blocker"])

    def test_blocked_no_still(self):
        state = _state()
        _drop_workshop(state, "Still")
        item = _by_family(_items(state))["brew"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("no Still built", item["blocker"])
        self.assertIn("build_workshop kind=still at 100, 100, 65",
                      item["unblock"])

    def test_blocked_no_still_no_stone(self):
        # Ghost-mason shape: the build itself needs stone, so
        # the unblock step is dig, not build.
        state = _state()
        _drop_workshop(state, "Still")
        _set_stock(state, "stone_units", 0)
        _set_stock(state, "wood_units", 0)
        item = _by_family(_items(state))["brew"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("dig stone", item["unblock"])

    def test_blocked_no_barrels(self):
        state = _state()
        _set_stock(state, "empty_barrels", 0)
        item = _by_family(_items(state))["brew"]
        self.assertEqual(item["status"], "blocked")
        self.assertEqual(item["blocker"],
                         "need 1 empty barrel, have 0")
        self.assertIn("make_barrel", item["unblock"])
        self.assertIn("carpenter #3", item["unblock"])

    def test_blocked_no_plants(self):
        state = _state()
        _set_stock(state, "brewable_stacks", 0)
        item = _by_family(_items(state))["brew"]
        self.assertEqual(item["status"], "blocked")
        self.assertEqual(
            item["blocker"],
            "need 1 brewable plant stack, have 0")
        self.assertIn("gather plants", item["unblock"])

    def test_blocked_by_held_brews(self):
        # 2 brews held (queued + in progress) hold 2 barrels:
        # 2 on hand is not enough for one more.
        state = _state()
        _set_stock(state, "empty_barrels", 2)
        state["jobs"] = {"list": [
            {"id": 1, "job_type": 211,
             "reaction": "BREW_DRINK_FROM_PLANT"},
            {"id": 2, "job_type": 211,
             "reaction": "BREW_DRINK_FROM_PLANT"}],
            "manager_orders": []}
        item = _by_family(_items(state))["brew"]
        self.assertEqual(item["status"], "blocked")
        self.assertEqual(
            item["blocker"],
            "need 3 in total (1 empty barrel each), have 2")

    def test_omitted_when_stacks_unknown(self):
        state = _state()
        state["stocks"] = {k: v for k, v in
                           state["stocks"].items()
                           if k != "brewable_stacks"}
        self.assertNotIn("brew", _by_family(_items(state)))

    def test_omitted_when_no_stocks(self):
        state = _state()
        del state["stocks"]
        self.assertNotIn("brew", _by_family(_items(state)))


class TestCook(unittest.TestCase):
    def test_available(self):
        item = _by_family(_items(_state()))["cook"]
        self.assertEqual(item["status"], "available")

    def test_blocked_no_kitchen(self):
        state = _state()
        _drop_workshop(state, "Kitchen")
        item = _by_family(_items(state))["cook"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("no Kitchen built", item["blocker"])
        self.assertIn("build_workshop kind=kitchen",
                      item["unblock"])

    def test_blocked_no_raw_food(self):
        state = _state()
        _set_stock(state, "raw_food_stacks", 0)
        item = _by_family(_items(state))["cook"]
        self.assertEqual(item["status"], "blocked")
        self.assertEqual(item["blocker"],
                         "need 1 cookable food stack, have 0")
        self.assertIn("gather edible plants", item["unblock"])

    def test_blocked_no_manager(self):
        state = _state()
        item = _by_family(
            _items(state, manager_present=False))["cook"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("no manager appointed", item["blocker"])
        self.assertIn("ui:appoint_noble", item["unblock"])

    def test_manager_unknown_omits_cook(self):
        # Live 2026-12-05: the HTTP snapshot route passed no
        # manager verdict (it must not probe), the layer said
        # cook ready, and task:cook failed "no manager appointed".
        # Unknown is never a verdict: omit the family.
        state = _state()
        self.assertNotIn(
            "cook", _by_family(
                _items(state, manager_present=None)))

    def test_material_shortage_still_blocks_with_unknown_manager(self):
        # A material shortage is a blocker regardless of who the
        # manager is; only the manager-only verdict is withheld.
        state = _state()
        _set_stock(state, "raw_food_stacks", 0)
        item = _by_family(
            _items(state, manager_present=None))["cook"]
        self.assertEqual(item["status"], "blocked")
        self.assertEqual(item["blocker"],
                         "need 1 cookable food stack, have 0")


class TestCraftAndCarpenter(unittest.TestCase):
    def test_craft_available(self):
        item = _by_family(_items(_state()))["craft"]
        self.assertEqual(item["status"], "available")

    def test_craft_blocked_no_workshop(self):
        state = _state()
        _drop_workshop(state, "Craftsdwarfs")
        item = _by_family(_items(state))["craft"]
        self.assertIn("no craftsdwarf's workshop built",
                      item["blocker"])
        self.assertIn("build_workshop kind=craftsdwarf",
                      item["unblock"])

    def test_craft_blocked_no_material(self):
        # Stone OR wood: short only when both are out.
        state = _state()
        _set_stock(state, "stone_units", 0)
        _set_stock(state, "wood_units", 0)
        item = _by_family(_items(state))["craft"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("have 0", item["blocker"])

    def test_craft_available_on_wood_alone(self):
        state = _state()
        _set_stock(state, "stone_units", 0)
        item = _by_family(_items(state))["craft"]
        self.assertEqual(item["status"], "available")

    def test_carpenter_available(self):
        item = _by_family(_items(_state()))["carpenter"]
        self.assertEqual(item["status"], "available")

    def test_carpenter_blocked_no_wood(self):
        state = _state()
        _set_stock(state, "wood_units", 0)
        item = _by_family(_items(state))["carpenter"]
        self.assertEqual(item["status"], "blocked")
        self.assertEqual(item["blocker"],
                         "need 1 wood (log), have 0")
        self.assertIn("chop trees", item["unblock"])


class TestWeaveGarmentsSlabCharcoal(unittest.TestCase):
    def test_weave_available(self):
        item = _by_family(_items(_state()))["weave"]
        self.assertEqual(item["status"], "available")

    def test_weave_blocked_no_thread(self):
        state = _state()
        _set_stock(state, "thread_units", 0)
        item = _by_family(_items(state))["weave"]
        self.assertEqual(item["status"], "blocked")
        self.assertEqual(item["blocker"],
                         "need 1 thread, have 0")
        self.assertIn("process fiber plants", item["unblock"])

    def test_weave_blocked_no_loom(self):
        state = _state()
        _drop_workshop(state, "Loom")
        item = _by_family(_items(state))["weave"]
        self.assertIn("no loom built", item["blocker"])

    def test_garments_available(self):
        item = _by_family(_items(_state()))["garments"]
        self.assertEqual(item["status"], "available")

    def test_garments_blocked_no_cloth(self):
        state = _state()
        _set_stock(state, "cloth_units", 0)
        item = _by_family(_items(state))["garments"]
        self.assertEqual(item["status"], "blocked")
        self.assertEqual(item["blocker"],
                         "need 1 cloth, have 0")
        self.assertIn("weave_cloth", item["unblock"])

    def test_slab_available(self):
        item = _by_family(_items(_state()))["slab"]
        self.assertEqual(item["status"], "available")

    def test_slab_blocked_no_mason_no_stone(self):
        state = _state()
        _drop_workshop(state, "Masons")
        _set_stock(state, "stone_units", 0)
        _set_stock(state, "wood_units", 0)
        item = _by_family(_items(state))["slab"]
        self.assertIn("no mason's workshop built", item["blocker"])
        # The ghost-mason prereq: the build needs stone, so dig
        # comes before build.
        self.assertIn("dig stone", item["unblock"])

    def test_slab_blocked_no_stone(self):
        state = _state()
        _set_stock(state, "stone_units", 0)
        item = _by_family(_items(state))["slab"]
        self.assertEqual(item["blocker"],
                         "need 1 stone, have 0")
        self.assertIn("dig for stone", item["unblock"])

    def test_charcoal_available(self):
        item = _by_family(_items(_state()))["charcoal"]
        self.assertEqual(item["status"], "available")

    def test_charcoal_blocked_no_furnace(self):
        state = _state()
        _drop_workshop(state, "WoodFurnace")
        item = _by_family(_items(state))["charcoal"]
        self.assertIn("no wood furnace built", item["blocker"])

    def test_charcoal_blocked_no_wood(self):
        state = _state()
        _set_stock(state, "wood_units", 0)
        item = _by_family(_items(state))["charcoal"]
        self.assertEqual(item["blocker"],
                         "need 1 wood (log), have 0")


class TestSmeltForge(unittest.TestCase):
    def test_smelt_available(self):
        item = _by_family(_items(_state()))["smelt"]
        self.assertEqual(item["status"], "available")

    def test_smelt_blocked_no_smelter(self):
        state = _state()
        _drop_workshop(state, "Smelter")
        item = _by_family(_items(state))["smelt"]
        self.assertIn("no smelter built", item["blocker"])
        self.assertIn("build_workshop kind=smelter",
                      item["unblock"])

    def test_smelt_blocked_no_fuel(self):
        state = _state()
        _set_stock(state, "fuel_units", 0)
        item = _by_family(_items(state))["smelt"]
        self.assertEqual(item["blocker"],
                         "no fuel (charcoal/coke) in stock")
        self.assertIn("make charcoal", item["unblock"])

    def test_smelt_blocked_no_fuel_no_furnace(self):
        state = _state()
        _set_stock(state, "fuel_units", 0)
        _drop_workshop(state, "WoodFurnace")
        item = _by_family(_items(state))["smelt"]
        self.assertIn("wood furnace", item["unblock"])

    def test_smelt_blocked_no_ore(self):
        state = _state()
        state["stocks"] = dict(state["stocks"])
        state["stocks"]["by_material"] = [
            {"material": "PLANT", "units": 20, "brewable": True},
            {"type": "BOULDER", "material": "GRANITE", "units": 5}]
        item = _by_family(_items(state))["smelt"]
        self.assertEqual(item["status"], "blocked")
        self.assertEqual(item["blocker"], "no ore boulders in stock")
        self.assertIn("mine ore", item["unblock"])

    def test_smelt_omitted_when_ore_unknown(self):
        # No BOULDER rows at all: no ore rows is unknown, not
        # zero (industries.ore_on_hand's contract).
        state = _state()
        state["stocks"] = dict(state["stocks"])
        state["stocks"]["by_material"] = [
            {"material": "PLANT", "units": 20, "brewable": True}]
        self.assertNotIn("smelt", _by_family(_items(state)))

    def test_smelt_omitted_when_fuel_unknown(self):
        state = _state()
        state["stocks"] = {k: v for k, v in
                           state["stocks"].items()
                           if k != "fuel_units"}
        self.assertNotIn("smelt", _by_family(_items(state)))

    def test_forge_available(self):
        item = _by_family(_items(_state()))["forge"]
        self.assertEqual(item["status"], "available")

    def test_forge_blocked_no_forge(self):
        state = _state()
        _drop_workshop(state, "MetalsmithsForge")
        item = _by_family(_items(state))["forge"]
        self.assertIn("no metalsmith's forge built", item["blocker"])
        self.assertIn("build_workshop kind=forge", item["unblock"])

    def test_forge_blocked_no_forge_no_anvil(self):
        state = _state()
        _drop_workshop(state, "MetalsmithsForge")
        _set_stock(state, "anvil_units", 0)
        item = _by_family(_items(state))["forge"]
        self.assertIn("trade for one at the depot", item["unblock"])

    def test_forge_blocked_no_bars(self):
        state = _state()
        _set_stock(state, "metal_bar_units", 0)
        item = _by_family(_items(state))["forge"]
        self.assertEqual(item["blocker"], "no metal bars in stock")
        self.assertIn("smelt ore first", item["unblock"])

    def test_forge_blocked_no_fuel(self):
        state = _state()
        _set_stock(state, "fuel_units", 0)
        item = _by_family(_items(state))["forge"]
        self.assertEqual(item["blocker"],
                         "no fuel (charcoal/coke) in stock")


class TestBuild(unittest.TestCase):
    def test_all_kinds_ready(self):
        # Every mapped labor held, so no own-labor gate fires
        # and the ready list is the full material-ready set.
        state = _state()
        state["units"]["citizens"] = [
            _citizen(0, labors=["MINE", "HERBALIST", "CARPENTER",
                                "COOK", "WOOD_CRAFT", "WEAVER",
                                "BOWYER", "TANNER", "LEATHER",
                                "CUT_GEM", "MASON", "MECHANIC",
                                "CLOTHESMAKER", "FORGE_WEAPON"]),
            _citizen(1, labors=["MINE", "BREWER"])]
        item = _by_family(_items(state))["build"]
        self.assertEqual(item["status"], "available")
        self.assertIn("ready: still, kitchen, carpenter, mason, "
                      "craftsdwarf, loom, clothier, smelter, forge",
                      item["detail"])
        # Holder present: the gate says nothing new.
        self.assertNotIn("CLOTHESMAKER", item["detail"])
        self.assertNotIn("FORGE_WEAPON", item["detail"])

    def test_clothier_labor_blocked(self):
        # No CLOTHESMAKER holder (forge labor present, so the
        # forge stays ready): the clothier leaves the ready
        # list and the detail names the gate + the unblock step.
        state = _state()
        state["units"]["citizens"] = [
            _citizen(0, labors=["MINE", "HERBALIST",
                                "CARPENTER", "COOK", "WOOD_CRAFT",
                                "WEAVER", "BOWYER", "TANNER",
                                "LEATHER", "CUT_GEM", "MASON",
                                "MECHANIC", "FORGE_WEAPON"]),
            _citizen(1, labors=["MINE", "BREWER"])]
        item = _by_family(_items(state))["build"]
        self.assertEqual(item["status"], "available")
        self.assertIn("ready: still, kitchen, carpenter, mason, "
                      "craftsdwarf, loom, smelter, forge",
                      item["detail"])
        self.assertIn("clothier blocked (no citizen holds "
                      "CLOTHESMAKER — enable CLOTHESMAKER on a "
                      "citizen first (labor_toggle))",
                      item["detail"])

    def test_forge_labor_blocked(self):
        # No forge-labor holder (clothesmaker present, so the
        # clothier stays ready): the forge clause names all
        # four labors and enables the first.
        state = _state()
        state["units"]["citizens"] = [
            _citizen(0, labors=["MINE", "HERBALIST",
                                "CARPENTER", "COOK", "WOOD_CRAFT",
                                "WEAVER", "BOWYER", "TANNER",
                                "LEATHER", "CUT_GEM", "MASON",
                                "MECHANIC", "CLOTHESMAKER"]),
            _citizen(1, labors=["MINE", "BREWER"])]
        item = _by_family(_items(state))["build"]
        self.assertEqual(item["status"], "available")
        self.assertIn("ready: still, kitchen, carpenter, mason, "
                      "craftsdwarf, loom, clothier, smelter",
                      item["detail"])
        self.assertIn("forge blocked (no citizen holds "
                      "FORGE_WEAPON / FORGE_ARMOR / "
                      "FORGE_FURNITURE / METAL_CRAFT — enable "
                      "FORGE_WEAPON on a citizen first "
                      "(labor_toggle))",
                      item["detail"])

    def test_insane_holder_does_not_count(self):
        # The sole CLOTHESMAKER holder is Raving (mood 6):
        # the gate refuses the build, so the line says so too.
        state = _state()
        state["units"]["citizens"] = [
            _citizen(0, labors=["MINE", "HERBALIST",
                                "CLOTHESMAKER"], mood=6),
            _citizen(1, labors=["MINE", "BREWER",
                                "FORGE_WEAPON"])]
        item = _by_family(_items(state))["build"]
        self.assertIn("clothier blocked (no citizen holds "
                      "CLOTHESMAKER", item["detail"])
        self.assertIn("forge", item["detail"].split("ready: ")[1]
                      .split(";")[0])

    def test_unknown_pool_fails_open(self):
        # No units section at all: the pool is unknown, so
        # the gate is not claimed — clothier stays ready.
        state = _state()
        del state["units"]
        item = _by_family(_items(state))["build"]
        self.assertEqual(item["status"], "available")
        self.assertIn("clothier, smelter, forge",
                      item["detail"])
        self.assertNotIn("CLOTHESMAKER", item["detail"])

    def test_only_labor_blocked_is_blocked(self):
        # Wiring only: the gate's verdict is stubbed (no labor
        # mapping is asserted here — the map lives in actions),
        # so every material-ready kind reads as labor-blocked
        # and the family is BLOCKED with the labor unblock.
        from unittest import mock
        with mock.patch.object(
                aff, "_own_labor_block",
                return_value=("no citizen holds X",
                              "enable X on a citizen first "
                              "(labor_toggle)")):
            item = _by_family(_items(_state()))["build"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("still blocked", item["blocker"])
        self.assertIn("enable X on a citizen first (labor_toggle)",
                      item["unblock"])

    def test_stone_kinds_blocked(self):
        # Stone 0, wood on hand: mason / smelter / forge are
        # blocked, the wood-buildable kinds stay ready. Their
        # own-labor gates are held, so the split is purely
        # material.
        state = _state()
        state["units"]["citizens"] = [
            _citizen(0, labors=["MINE", "HERBALIST", "CARPENTER",
                                "COOK", "WOOD_CRAFT", "WEAVER",
                                "BOWYER", "TANNER", "LEATHER",
                                "CUT_GEM", "MASON", "MECHANIC",
                                "CLOTHESMAKER", "FORGE_WEAPON"]),
            _citizen(1, labors=["MINE", "BREWER"])]
        _set_stock(state, "stone_units", 0)
        item = _by_family(_items(state))["build"]
        self.assertEqual(item["status"], "available")
        self.assertIn("ready: still, kitchen, carpenter, "
                      "craftsdwarf, loom, clothier", item["detail"])
        self.assertIn("mason blocked", item["detail"])
        self.assertIn("smelter, forge blocked", item["detail"])
        self.assertIn("dig stone", item["detail"])

    def test_nothing_ready(self):
        state = _state()
        _set_stock(state, "stone_units", 0)
        _set_stock(state, "wood_units", 0)
        item = _by_family(_items(state))["build"]
        self.assertEqual(item["status"], "blocked")
        # Every kind is grouped by its shortage: mason rides
        # the stone group, carpenter the wood group.
        self.assertIn("mason", item["blocker"])
        self.assertIn("carpenter blocked", item["blocker"])
        self.assertIn("dig stone", item["unblock"])

    def test_no_verified_site_named(self):
        item = _by_family(
            _items(_state(), sites={"workshop_sites": []}))["build"]
        self.assertIn("no verified free site on hand",
                      item["detail"])

    def test_omitted_when_stocks_unknown(self):
        state = _state()
        del state["stocks"]
        self.assertNotIn("build", _by_family(_items(state)))


class TestOwnLabor(unittest.TestCase):
    def test_unmapped_kind_has_no_gate(self):
        # VG-55 kinds stay unmapped: a labor-less dwarf built
        # them live, so no gate fires for them.
        self.assertIsNone(aff._own_labor_block(_state(), "still"))
        self.assertIsNone(aff._own_labor_block(_state(), "farmers"))
        self.assertIsNone(aff._own_labor_block(_state(), "butcher"))
        self.assertIsNone(aff._own_labor_block(_state(), "ashery"))

    def test_holder_present(self):
        self.assertIsNone(aff._own_labor_block(_state(), "clothier"))
        self.assertIsNone(aff._own_labor_block(_state(), "forge"))

    def test_no_holder(self):
        state = _state()
        state["units"]["citizens"] = [
            _citizen(0, labors=["MINE"]),
            _citizen(1, labors=["BREWER"])]
        self.assertEqual(
            aff._own_labor_block(state, "clothier"),
            ("no citizen holds CLOTHESMAKER",
             "enable CLOTHESMAKER on a citizen first "
             "(labor_toggle)"))
        self.assertEqual(
            aff._own_labor_block(state, "forge"),
            ("no citizen holds FORGE_WEAPON / FORGE_ARMOR / "
             "FORGE_FURNITURE / METAL_CRAFT",
             "enable FORGE_WEAPON on a citizen first "
             "(labor_toggle)"))

    def test_insane_only_holder_does_not_count(self):
        # Moods 5/6/7 (Melancholy/Raving/Berserk) each on their
        # own: a sole holder in any insane mood is no holder.
        for mood in (5, 6, 7):
            state = _state()
            state["units"]["citizens"] = [
                _citizen(0, labors=["CLOTHESMAKER"], mood=mood)]
            self.assertIsNotNone(
                aff._own_labor_block(state, "clothier"),
                f"mood {mood}")

    def test_missing_mood_reads_as_sane(self):
        # The gate reads a missing mood as sane (fail open);
        # the line does the same.
        state = _state()
        state["units"]["citizens"] = [
            _citizen(0, labors=["CLOTHESMAKER"], mood=None)]
        self.assertIsNone(aff._own_labor_block(state, "clothier"))

    def test_unknown_pool_fails_open(self):
        state = _state()
        del state["units"]
        self.assertIsNone(aff._own_labor_block(state, "clothier"))
        state = _state()
        state["units"] = {"citizens": "nope"}
        self.assertIsNone(aff._own_labor_block(state, "clothier"))


class TestDig(unittest.TestCase):
    def test_available(self):
        item = _by_family(_items(_state()))["dig"]
        self.assertEqual(item["status"], "available")

    def test_blocked_no_site(self):
        item = _by_family(_items(_state(), dig_site=None))["dig"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("no derived dig site", item["blocker"])

    def test_blocked_no_miner(self):
        state = _state()
        state["units"]["citizens"] = [
            _citizen(0, labors=["HERBALIST"]),
            _citizen(1, labors=["BREWER"])]
        item = _by_family(_items(state))["dig"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("no miner able to dig", item["blocker"])

    def test_blocked_breaking_miner(self):
        # Every MINE holder highly stressed (category 1): no
        # able miner, so the dig holds.
        state = _state()
        state["units"]["citizens"] = [
            _citizen(0, stress={"level": 90, "category": 1}),
            _citizen(1, labors=["HERBALIST"])]
        item = _by_family(_items(state))["dig"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("no miner able to dig", item["blocker"])

    def test_blocked_no_pick(self):
        state = _state()
        state["items"] = {"by_type": [],
                          "picks": {"in_play": 0, "on_ground": 0,
                                    "held_by_citizen": 0,
                                    "forbidden": 0}}
        item = _by_family(_items(state))["dig"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("no pick in the fort", item["blocker"])
        self.assertIn("trade for one at the depot", item["blocker"])


class TestGather(unittest.TestCase):
    def test_available(self):
        item = _by_family(_items(_state()))["gather"]
        self.assertEqual(item["status"], "available")

    def test_edible_only_box_available(self):
        # A derived box with 0 brewable shrubs is an edible-only
        # box (cabbage/leek, food-chain 2026-12-12): gathering
        # it is the food route, not a picked-out area.
        item = _by_family(
            _items(_state(), gather_brewable_unmarked=0))["gather"]
        self.assertEqual(item["status"], "available")

    def test_blocked_no_herbalist(self):
        state = _state()
        state["units"]["citizens"] = [
            _citizen(0, labors=["MINE"]),
            _citizen(1, labors=["BREWER"])]
        item = _by_family(_items(state))["gather"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("no dwarf with the HERBALIST labor",
                      item["blocker"])
        self.assertIn("labor_toggle", item["unblock"])

    def test_omitted_when_no_box(self):
        item = _by_family(_items(_state(), gather_box=None))
        self.assertNotIn("gather", item)

    def test_omitted_when_count_unknown(self):
        item = _by_family(
            _items(_state(), gather_brewable_unmarked=None))
        self.assertNotIn("gather", item)


class TestFarm(unittest.TestCase):
    def test_available_names_crop(self):
        item = _by_family(_items(_state()))["farm"]
        self.assertEqual(item["status"], "available")
        self.assertEqual(
            item["detail"],
            "plant MUSHROOM_HELMET_PLUMP on plot #3")

    def test_blocked_all_fallow(self):
        plan = {3: {"plant": None,
                    "why": "no seeds in stock for any crop"}}
        item = _by_family(_items(_state(), farm_plan=plan))["farm"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("plot #3 fallow: no seeds in stock",
                      item["blocker"])

    def test_blocked_no_plots(self):
        state = _state()
        state["buildings"] = {"summary": [], "list": []}
        item = _by_family(
            _items(state, farm_plan={}))["farm"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("no farm plot built", item["blocker"])
        self.assertIn("build_farm_plot", item["unblock"])

    def test_none_plan_without_plots_names_the_build_step(self):
        # No plan is not "nothing to say" when the building
        # list is readable: a fort with no plot gets the build
        # step (the paused-loop snapshot still answers).
        state = _state()
        state["buildings"] = {"summary": [], "list": []}
        item = _by_family(_items(state, farm_plan=None))["farm"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("no farm plot built", item["blocker"])

    def test_none_plan_with_unreadable_buildings_stays_out(self):
        # A missing building section is a failed read, never
        # "no farm plot".
        state = _state()
        state.pop("buildings", None)
        self.assertNotIn(
            "farm", _by_family(_items(state, farm_plan=None)))

    def test_omitted_when_plots_need_nothing(self):
        # Empty plan + plots exist: nothing needs planting —
        # the action is unnecessary, not futile, so the family
        # stays out rather than claiming anything.
        state = _state()
        state["buildings"] = {
            "summary": [],
            "list": [{"id": 3, "type": "FarmPlot",
                      "construction_stage": 3}]}
        self.assertNotIn(
            "farm", _by_family(_items(state, farm_plan={})))


class TestFarmLight(unittest.TestCase):
    """The farm family without a season plan (the planner loop
    paused / the HTTP route): plot z against surface_z decides
    the light rule. Found by the fixed-baseline A/B (2026-12-05):
    the model proposed MUSHROOM_HELMET_PLUMP on sunlit plots
    twice while the snapshot carried no farm line at all.

    Biome follow-up (affordance A/B re-run, 2026-12-05): the
    same A/B showed plot #3 is BIOME_MOUNTAIN while plots
    #8/#14 take prickle berries — plots in one fort sit in
    different biomes, so the no-plan line also names the
    biome constraint and points at the farm task instead of
    letting the model guess a crop."""

    def _plots(self, *entries):
        state = _state()
        state["buildings"] = {"summary": [], "list": [
            {"id": i + 3, "type": "FarmPlot",
             "construction_stage": 3, **e}
            for i, e in enumerate(entries)]}
        return state

    def test_all_above_ground_names_the_underground_block(self):
        state = self._plots({"z": 175, "crop_index": -1},
                            {"z": 175, "crop_index": -1})
        item = _by_family(_items(
            state, farm_plan=None, surface_z=175))["farm"]
        self.assertEqual(item["status"], "available")
        self.assertIn("2 fallow plot(s) are above ground",
                      item["detail"])
        self.assertIn("underground crops", item["detail"])
        self.assertIn("below the surface", item["detail"])
        self.assertIn("biome", item["detail"])
        self.assertIn("different biomes", item["detail"])
        self.assertIn("POST /v1/tasks/farm", item["detail"])

    def test_below_surface_plots_take_underground_crops(self):
        state = self._plots({"z": 174, "crop_index": -1})
        item = _by_family(_items(
            state, farm_plan=None, surface_z=175))["farm"]
        self.assertEqual(item["status"], "available")
        self.assertIn("1 fallow plot(s) below the surface",
                      item["detail"])
        self.assertIn("underground crops", item["detail"])
        # Underground crops skip the biome check (their biome is
        # the underground, not the tile's surface biome), so the
        # below-only line names no biome constraint.
        self.assertNotIn("biome", item["detail"])

    def test_mixed_split_names_both(self):
        state = self._plots({"z": 174, "crop_index": -1},
                            {"z": 175, "crop_index": -1})
        item = _by_family(_items(
            state, farm_plan=None, surface_z=175))["farm"]
        self.assertIn("1 fallow plot(s) below the surface",
                      item["detail"])
        self.assertIn("1 above ground", item["detail"])
        self.assertIn("biome", item["detail"])
        self.assertIn("different biomes", item["detail"])
        self.assertIn("POST /v1/tasks/farm", item["detail"])

    def test_planted_plots_are_not_counted(self):
        # crop_index >= 0 is planted this season; no fallow plot
        # means nothing to say (the action is unnecessary).
        state = self._plots({"z": 175, "crop_index": 3})
        self.assertNotIn("farm", _by_family(_items(
            state, farm_plan=None, surface_z=175)))

    def test_missing_surface_z_is_not_guessed(self):
        state = self._plots({"z": 175, "crop_index": -1})
        self.assertNotIn("farm", _by_family(_items(
            state, farm_plan=None)))

    def test_missing_crop_index_is_a_failed_read(self):
        # A missing crop_index is never "fallow" (buildings.lua
        # contract): the family stays out rather than guess.
        state = self._plots({"z": 175})
        self.assertNotIn("farm", _by_family(_items(
            state, farm_plan=None, surface_z=175)))

    def test_malformed_z_is_not_guessed(self):
        state = self._plots({"z": "175", "crop_index": -1})
        self.assertNotIn("farm", _by_family(_items(
            state, farm_plan=None, surface_z=175)))

    def test_empty_plan_still_names_the_light_split(self):
        # The daemon's route passes an empty plan (the planner
        # found nothing to plant); the fallow plots' light is
        # still the answer to "why can no crop go here".
        state = self._plots({"z": 175, "crop_index": -1})
        item = _by_family(_items(
            state, farm_plan={}, surface_z=175))["farm"]
        self.assertEqual(item["status"], "available")
        self.assertIn("above ground", item["detail"])

    def test_plan_still_wins_when_present(self):
        state = self._plots({"z": 175, "crop_index": -1})
        item = _by_family(_items(
            state, farm_plan={3: {"plant": "CAVE_WHEAT"}},
            surface_z=175))["farm"]
        self.assertEqual(item["detail"],
                         "plant CAVE_WHEAT on plot #3")


class TestManagerOrderDepot(unittest.TestCase):
    def test_manager_order_available(self):
        item = _by_family(_items(_state()))["manager-order"]
        self.assertEqual(item["status"], "available")

    def test_manager_order_blocked(self):
        item = _by_family(
            _items(_state(), manager_present=False))["manager-order"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("no manager appointed", item["blocker"])
        self.assertIn("ui:appoint_noble", item["unblock"])

    def test_manager_order_omitted_when_unknown(self):
        self.assertNotIn(
            "manager-order",
            _by_family(_items(_state(), manager_present=None)))

    def test_depot_available(self):
        item = _by_family(_items(_state()))["depot"]
        self.assertEqual(item["status"], "available")
        self.assertEqual(item["detail"],
                         "buildable at (100, 100, 65)")

    def test_depot_blocked_already_built(self):
        state = _state()
        state["buildings"]["list"] = (
            list(state["buildings"]["list"])
            + [{"id": 99, "type": "TradeDepot",
                "construction_stage": 3}])
        item = _by_family(_items(state))["depot"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("already exists", item["blocker"])

    def test_depot_blocked_plan_refused(self):
        item = _by_family(_items(_state(), trading={
            "depot_plan": {"buildable": False,
                           "summary": "no legal site"}}))["depot"]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("depot plan refused: no legal site",
                      item["blocker"])

    def test_depot_omitted_when_no_trading_cache(self):
        self.assertNotIn(
            "depot", _by_family(_items(_state(), trading=None)))


class TestLayerShape(unittest.TestCase):
    def test_only_known_families(self):
        # The undecidable families never appear: labor_toggle
        # (stale names), set_kitchen_exclusion (per-plant),
        # suspend/resume (stale ids), chop (no live tree count).
        items = _items(_state())
        self.assertEqual([it["family"] for it in items],
                         list(FAMILIES))
        for name in ("labor_toggle", "set_kitchen_exclusion",
                     "suspend_job", "resume_job", "designate_chop",
                     "create_burrow", "build_trap",
                     "ensure_manager_office"):
            self.assertNotIn(name, [it["family"] for it in items])

    def test_empty_state(self):
        # A non-dict state reads as no items, never a raise.
        self.assertEqual(affordance_items(None), [])
        self.assertEqual(affordance_items("nope"), [])
        # An empty dict still decides the dig family: with no
        # derived site the dig is blocked, and that verdict
        # needs no other state — it is true, not a guess.
        items = affordance_items({})
        self.assertEqual([it["family"] for it in items], ["dig"])
        self.assertEqual(items[0]["status"], "blocked")
        self.assertIn("no derived dig site", items[0]["blocker"])

    def test_blocked_items_always_name_blocker(self):
        state = _state()
        _set_stock(state, "stone_units", 0)
        _set_stock(state, "wood_units", 0)
        _set_stock(state, "empty_barrels", 0)
        _set_stock(state, "brewable_stacks", 0)
        _set_stock(state, "raw_food_stacks", 0)
        _set_stock(state, "fuel_units", 0)
        _set_stock(state, "metal_bar_units", 0)
        _set_stock(state, "thread_units", 0)
        _set_stock(state, "cloth_units", 0)
        for it in _items(state, gather_brewable_unmarked=0,
                         dig_site=None, farm_plan={},
                         manager_present=False,
                         trading={"depot_plan": {
                             "buildable": False,
                             "summary": "no legal site"}}):
            if it["status"] == "blocked":
                self.assertIsInstance(it["blocker"], str)
                self.assertTrue(it["blocker"])

    def test_truth_matches_execution_gate(self):
        """AVAILABLE ⟺ the execution-time gate passes: for
        every queue_job family, the layer's verdict equals
        (built workshop present AND materials.check_job empty)
        over a grid of stock/workshop states. A wrong
        affordance is worse than no affordance, so this pins
        the two to each other."""
        cases = [
            # (job, workshop subtype, stock key, workshop built)
            ("brew", "Still", "brewable_stacks", True),
            ("brew", "Still", "brewable_stacks", False),
            ("cook", "Kitchen", "raw_food_stacks", True),
            ("cook", "Kitchen", "raw_food_stacks", False),
            ("make_craft", "Craftsdwarfs", "stone_units", True),
            ("make_barrel", "Carpenters", "wood_units", True),
            ("make_barrel", "Carpenters", "wood_units", False),
            ("weave_cloth", "Loom", "thread_units", True),
            ("make_shoes", "Clothiers", "cloth_units", True),
            ("make_slab", "Masons", "stone_units", True),
            ("make_charcoal", "WoodFurnace", "wood_units", True),
        ]
        family_of = {"brew": "brew", "cook": "cook",
                     "make_craft": "craft", "make_barrel": "carpenter",
                     "weave_cloth": "weave", "make_shoes": "garments",
                     "make_slab": "slab",
                     "make_charcoal": "charcoal"}
        for job, subtype, key, built in cases:
            for have in (0, 3):
                state = _state()
                if not built:
                    _drop_workshop(state, subtype)
                _set_stock(state, key, have)
                # Craft needs both alternatives known; keep wood
                # on hand so the stone variation is the decider.
                if job == "make_craft":
                    _set_stock(state, "wood_units", 0)
                stocks = state["stocks"]
                buildings = state["buildings"]
                gate = (
                    aff._has_built(state, subtype)
                    and not mat.check_job(job, stocks, count=1,
                                          buildings=buildings,
                                          already_queued=(
                                              mat.brews_held(state)
                                              if job == "brew"
                                              else 0)))
                item = _by_family(_items(state))[family_of[job]]
                # Cook also gates on the manager; the grid runs
                # with a manager present, so the gate above is
                # the whole story.
                self.assertEqual(
                    item["status"] == "available", bool(gate),
                    f"{job} built={built} {key}={have}: "
                    f"layer says {item['status']}, gate says "
                    f"{'pass' if gate else 'fail'}")


class TestRender(unittest.TestCase):
    def test_render_ready_and_blocked(self):
        state = _state()
        _set_stock(state, "empty_barrels", 0)
        text, short = render_affordances(_items(state))
        self.assertIn("Affordances — read before proposing",
                      text)
        self.assertIn("ready: cook, craft", text)
        self.assertIn("BLOCKED brew: need 1 empty barrel, have 0",
                      text)
        self.assertIn("make_barrel", text)
        self.assertIn("blocked", short)

    def test_render_empty(self):
        text, short = render_affordances([])
        self.assertIn("nothing decidable", text)
        self.assertEqual(short, "none decidable")

    def test_compact(self):
        state = _state()
        _set_stock(state, "empty_barrels", 0)
        compact = render_affordances_compact(_items(state))
        self.assertTrue(compact.startswith("Affordances: ready: "))
        self.assertIn("blocked: brew (need 1 empty barrel, have 0)",
                      compact)
        self.assertEqual(render_affordances_compact([]),
                         "Affordances: nothing decidable.")


class TestAssembleIntegration(unittest.TestCase):
    def setUp(self):
        from dfagent_harness.assembler import assemble  # noqa: F401
        from dfagent_harness.store import Store
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_section_present(self):
        from dfagent_harness.assembler import assemble
        snap = assemble(_state(), store=self.store,
                        sites={"workshop_sites": [[100, 100, 65]]},
                        gather_box=[90, 90, 65, 100, 100, 65],
                        gather_brewable_unmarked=12,
                        dig_site={"box": [95, 95, 64, 95, 95, 64]},
                        farm_plan={3: {"plant":
                                       "MUSHROOM_HELMET_PLUMP",
                                       "why": ""}},
                        manager_present=True,
                        trading={"depot_plan": {
                            "buildable": True,
                            "site": {"pos": [100, 100, 65]}}})
        self.assertIn("affordances", snap["sections"])
        text = snap["sections"]["affordances"]
        self.assertIn("Affordances — read before proposing", text)
        self.assertIn("ready: brew, cook", text)
        self.assertIn("farm: plant MUSHROOM_HELMET_PLUMP on plot #3",
                      text)
        # After Attention, before Opportunities (positions in
        # the full snapshot text).
        full = snap["text"]
        self.assertLess(full.index("Affordances"),
                        full.index("Opportunities"))
        self.assertGreater(full.index("Affordances"),
                           full.index("Attention"))

    def test_section_names_blocked_brew(self):
        from dfagent_harness.assembler import assemble
        state = _state()
        _set_stock(state, "empty_barrels", 0)
        snap = assemble(state, store=self.store,
                        sites={"workshop_sites": [[100, 100, 65]]},
                        manager_present=True)
        text = snap["sections"]["affordances"]
        self.assertIn("BLOCKED brew: need 1 empty barrel, have 0",
                      text)
        self.assertIn("make_barrel", text)

    def test_section_diffs_when_unchanged(self):
        from dfagent_harness.assembler import assemble
        kwargs = {"sites": {"workshop_sites": [[100, 100, 65]]},
                  "manager_present": True}
        first = assemble(_state(), store=self.store, **kwargs)
        self.assertIn("ready: brew", first["sections"]["affordances"])
        second = assemble(_state(), store=self.store, **kwargs)
        self.assertIn("affordances: unchanged",
                      second["sections"]["affordances"])

    def test_section_compacts_under_pressure(self):
        from dfagent_harness.assembler import (
            TokenAccountant, _affordances_compact, assemble)
        state = _state()
        _set_stock(state, "empty_barrels", 0)
        snap = assemble(state, store=self.store,
                        sites={"workshop_sites": [[100, 100, 65]]},
                        manager_present=True,
                        accountant=TokenAccountant(target=100))
        text = snap["sections"]["affordances"]
        # Cut to the one-liner: verdicts survive, prose does not.
        self.assertTrue(text.startswith("Affordances: ready: "))
        self.assertIn("blocked: brew (need 1 empty barrel, have 0)",
                      text)
        self.assertEqual(
            _affordances_compact(
                state, sites={"workshop_sites": [[100, 100, 65]]},
                manager_present=True),
            text)


if __name__ == "__main__":
    unittest.main()
