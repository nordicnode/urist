"""Safety-net remainder4 (RR3-5, last slice): production
workshops 4, clothing 4c, beds 4b, industries 4d, expansion
digging (section-5 stairwell) + farm scaling (P5 builds),
trade depot.

These lived in decide() only (the farm P5 half was filtered
out of the net): on model ticks they waited for a rule tick
or the model. The blocks are shared helpers now; decide()
runs them whole (full-output parity vs origin/main scripted
over 13 staged states, proof/rr3-5-remainder4), the net
carries them in decide() order after stone supply. Held
logs (forge) stay rule-tick only; farm held/fallow logs
likewise.

Fixtures: the live observe dump with targeted mutations,
healthy by default, mirroring test_safety_net_remainder3.
Clothing wardrobe values are the live clean-base shapes
from test_clothing; industry stock shapes mirror
test_planner.TestPlannerIndustries; the stairwell state
mirrors test_clothing's stranded-thread planner state.
"""

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness.planner import (  # noqa: E402
    Decision,
    _merge_safety_net,
    _safety_net_decisions,
    decide,
)
from test_safety_net_remainder3 import (  # noqa: E402
    BOX,
    DIG_SITE,
    SITES,
    staged,
)

WARDROBE = [{"type": t, "subtype": s, "wear": 0}
            for t, s in (("ARMOR", 10), ("ARMOR", 3),
                         ("PANTS", 0), ("SHOES", 5),
                         ("SHOES", 0), ("SHOES", 5),
                         ("SHOES", 0), ("GLOVES", 1),
                         ("GLOVES", 1), ("HELM", 1))]
DEPOT_PLAN = {"buildable": True,
              "site": {"pos": [80, 80, 175],
                       "wagon_path_length": 12},
              "material": {"stock": "granite"}}


def net(state, model=(), **kw):
    kw.setdefault("manager", True)
    kw.setdefault("gather_box", BOX)
    kw.setdefault("dig_site", DIG_SITE)
    return _safety_net_decisions(state, None, SITES,
                                 list(model), **kw)


def by_key(rows, key):
    return [d for d in rows if d.goal_key == key]


def add_shop(state, subtype, bid=30, type_="Workshop"):
    state["buildings"]["list"].append({
        "id": bid, "type": type_, "subtype": subtype,
        "x1": 88, "y1": 85, "x2": 90, "y2": 87, "z": 175,
        "center": [89, 86, 175], "construction_stage": 3,
        "jobs": 0, "contained_items": 0})


def industry_state():
    state = staged(shops=("Still", "Carpenters", "Kitchen",
                          "Loom", "Clothiers"))
    state["stocks"].update(wood_units=118, stone_units=26,
                           fuel_units=0, ash_units=1,
                           anvil_units=1)
    state["stocks"]["by_material"] = [
        {"type": "BOULDER", "material": "LIMESTONE",
         "units": 6}]
    return state


def forge_state():
    state = industry_state()
    add_shop(state, "WoodFurnace", bid=13, type_="Furnace")
    add_shop(state, "Smelter", bid=14, type_="Furnace")
    state["stocks"]["fuel_units"] = 2
    state["stocks"]["by_material"].append(
        {"type": "BOULDER", "material": "GALENA", "units": 3})
    return state


class ProductionNetTests(unittest.TestCase):
    def test_carpenter_and_kitchen_builds_ride_net(self):
        rows = net(staged(shops=("Still",)))
        for key, kind in (("production:carpenter", "carpenter"),
                          ("production:kitchen", "kitchen")):
            found = by_key(rows, key)
            self.assertEqual(len(found), 1, key)
            self.assertEqual(found[0].action, "build_workshop")
            self.assertEqual(found[0].kwargs["kind"], kind)
            self.assertEqual(found[0].priority, 4)
            self.assertEqual(found[0].decider, "rule")
            self.assertEqual(found[0].fallback_reason,
                             "safety_net")

    def test_blocked_production_stays_out(self):
        rows = net(staged(shops=("Still",)),
                   blocked=frozenset({"production:carpenter",
                                      "production:kitchen"}))
        self.assertFalse(by_key(rows, "production:carpenter"))
        self.assertFalse(by_key(rows, "production:kitchen"))

    def test_model_carpenter_suppresses_net_copy(self):
        model = [Decision(4, "production", "build carpenter",
                          "model", "build_workshop",
                          {"kind": "carpenter",
                           "pos": [70, 70, 175]},
                          goal_key="model:carpenter")]
        rows = net(staged(shops=("Still",)), model)
        self.assertFalse(by_key(rows, "production:carpenter"))
        merged = _merge_safety_net(model, rows, None, None)
        self.assertEqual(len([d for d in merged
                              if d.action == "build_workshop"
                              and d.kwargs.get("kind")
                              == "carpenter"]), 1)

    def test_model_build_on_carpenter_site_waits_a_tick(self):
        # The carpenter build uses the fixed workshop_sites[1];
        # a model build already on that tile suppresses the
        # net copy this tick instead of colliding with it.
        model = [Decision(4, "production", "build mason",
                          "model", "build_workshop",
                          {"kind": "mason",
                           "pos": list(SITES["workshop_sites"][1])},
                          goal_key="model:mason")]
        rows = net(staged(shops=("Still",)), model)
        self.assertFalse(by_key(rows, "production:carpenter"))


class ClothingNetTests(unittest.TestCase):
    def _state(self):
        state = staged(shops=("Still", "Carpenters", "Kitchen",
                              "Loom", "Clothiers"))
        for c in state["units"]["citizens"]:
            c["clothing"] = copy.deepcopy(WARDROBE)
            c["labors"] = [lab for lab in c.get("labors", [])
                           if lab not in ("WEAVER",
                                          "CLOTHESMAKER")]
        state["units"]["citizens"][0]["clothing"] = [
            w for w in WARDROBE if w["type"] != "SHOES"]
        state["stocks"]["cloth_units"] = 12
        state["stocks"]["garments"] = {
            "upper_clothes": 14, "upper_armor": 0, "lower": 7,
            "footwear": 24, "hand": 14, "head": 7}
        return state

    def test_weave_shoes_and_weaver_toggle_ride_net(self):
        rows = net(self._state())
        weave = by_key(rows, "production:weave_cloth")
        self.assertEqual(len(weave), 1)
        self.assertEqual(weave[0].kwargs["job"], "weave_cloth")
        shoes = by_key(rows, "production:make_shoes")
        self.assertEqual(len(shoes), 1)
        self.assertEqual(shoes[0].kwargs["job"], "make_shoes")
        toggles = [d for d in rows
                   if d.action == "labor_toggle"
                   and d.kwargs.get("labor") == "WEAVER"]
        self.assertEqual(len(toggles), 1)

    def test_loom_build_rides_net(self):
        rows = net(staged())
        loom = by_key(rows, "production:loom")
        self.assertEqual(len(loom), 1)
        self.assertEqual(loom[0].kwargs["kind"], "loom")

    def test_model_weave_suppresses_net_copy(self):
        model = [Decision(4, "production", "weave", "model",
                          "queue_job",
                          {"building_id": 13,
                           "job": "weave_cloth", "count": 1},
                          goal_key="model:weave")]
        rows = net(self._state(), model)
        self.assertFalse(by_key(rows, "production:weave_cloth"))


class BedNetTests(unittest.TestCase):
    def test_make_bed_rides_net(self):
        rows = net(staged())
        found = by_key(rows, "production:make_bed")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].kwargs["job"], "make_bed")

    def test_place_bed_rides_net(self):
        state = staged()
        state["stocks"]["bed_units"] = 2
        rows = net(state)
        found = by_key(rows, "production:bed")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].action, "build_furniture")
        self.assertEqual(found[0].kwargs["kind"], "Bed")
        self.assertEqual(found[0].kwargs["pos"],
                         list(SITES["bed_sites"][0]))

    def test_model_bed_suppresses_net_copy(self):
        state = staged()
        state["stocks"]["bed_units"] = 2
        model = [Decision(4, "production", "place bed",
                          "model", "build_furniture",
                          {"kind": "Bed", "pos": [70, 70, 175]},
                          goal_key="model:bed")]
        rows = net(state, model)
        self.assertFalse(by_key(rows, "production:bed"))


class IndustryNetTests(unittest.TestCase):
    def test_wood_furnace_build_rides_net(self):
        rows = net(industry_state())
        found = by_key(rows, "production:woodfurnace")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].kwargs["kind"], "woodfurnace")

    def test_charcoal_rides_net(self):
        state = industry_state()
        add_shop(state, "WoodFurnace", bid=13, type_="Furnace")
        rows = net(state)
        found = by_key(rows, "production:make_charcoal")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].kwargs["job"],
                         "make_charcoal")

    def test_smelter_build_rides_net(self):
        state = industry_state()
        add_shop(state, "WoodFurnace", bid=13, type_="Furnace")
        state["stocks"]["fuel_units"] = 2
        state["stocks"]["by_material"].append(
            {"type": "BOULDER", "material": "GALENA",
             "units": 3})
        rows = net(state)
        self.assertEqual(
            len(by_key(rows, "production:smelter")), 1)

    def test_forge_toggle_and_smelt_ride_net(self):
        rows = net(forge_state())
        toggles = [d for d in rows
                   if d.action == "labor_toggle"
                   and d.kwargs.get("labor") == "FORGE_WEAPON"]
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].priority, 2)
        smelt = by_key(rows, "production:smelt_ore")
        self.assertEqual(len(smelt), 1)
        self.assertEqual(smelt[0].action,
                         "manager_order_create")
        self.assertEqual(smelt[0].kwargs["ore_token"],
                         "GALENA")

    def test_forge_build_rides_net_with_labor(self):
        state = forge_state()
        state["units"]["citizens"][0]["labors"].append(
            "FORGE_WEAPON")
        rows = net(state)
        found = by_key(rows, "production:forge")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].kwargs["kind"], "forge")

    def test_forge_held_log_filtered_from_net(self):
        # No candidate can take the forge labor: decide()
        # journals the held log; the net must not repeat it
        # every model tick (held-log precedent).
        state = forge_state()
        for c in state["units"]["citizens"]:
            c.pop("labors", None)
        rows = net(state)
        self.assertFalse(
            by_key(rows, "production:forge:held"))
        self.assertFalse(by_key(rows, "production:forge"))
        decided = decide(state, sites=SITES, manager=True,
                         gather_box=BOX, dig_site=DIG_SITE)
        self.assertEqual(
            len(by_key(decided, "production:forge:held")), 1)

    def test_make_lye_rides_net(self):
        state = staged(shops=("Still", "Carpenters", "Kitchen",
                              "Loom", "Clothiers", "Ashery"))
        state["stocks"].update(ash_units=3, lye_units=0,
                               bucket_units=2)
        rows = net(state)
        found = by_key(rows, "production:make_lye")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].kwargs["job"], "make_lye")

    def test_model_smelt_suppresses_net_copy(self):
        model = [Decision(4, "production", "smelt", "model",
                          "manager_order_create",
                          {"job_type": "SmeltOre", "amount": 1,
                           "ore_token": "GALENA"},
                          goal_key="model:smelt")]
        rows = net(forge_state(), model)
        self.assertFalse(by_key(rows, "production:smelt_ore"))


class ExpansionNetTests(unittest.TestCase):
    def _stairwell_state(self):
        from test_clothing import _planner_state
        from test_planner import _add_building
        state = _planner_state()
        _add_building(state, "Workshop", subtype="Loom")
        state["stocks"].update(
            cloth_units=7, thread_units=2320,
            thread_reachable_units=0,
            thread_reachable_known=True)
        state["stairwell"] = {
            "column": [85, 85], "surface_z": 50,
            "bottom_z": 49, "bottom_shape": "STAIR_DOWN",
            "next": {"mode": "up-stair", "x": 85, "y": 85,
                     "z": 48},
            "pending": False, "reason": None}
        return state

    def test_stairwell_dig_rides_net(self):
        from test_planner import _sites
        rows = _safety_net_decisions(
            self._stairwell_state(), None, _sites(), [],
            manager=True,
            dig_site={"stairs": [85, 85, 50],
                      "surface_z": 50, "stage": "stairs"})
        found = by_key(rows, "expansion:stairwell")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].action, "dig_to_completion")
        self.assertEqual(found[0].priority, 5)
        self.assertEqual(found[0].kwargs["mode"], "up-stair")

    def test_malformed_stairwell_step_is_silence(self):
        from test_planner import _sites
        state = self._stairwell_state()
        state["stairwell"]["next"] = {"mode": "up-stair",
                                     "x": "bad"}
        rows = _safety_net_decisions(
            state, None, _sites(), [], manager=True,
            dig_site={"stairs": [85, 85, 50],
                      "surface_z": 50, "stage": "stairs"})
        self.assertFalse(by_key(rows, "expansion:stairwell"))

    def test_model_dig_suppresses_stairwell(self):
        from test_planner import _sites
        model = [Decision(5, "expansion", "dig", "model",
                          "dig_to_completion",
                          {"box": [1, 1, 1, 1, 1, 1],
                           "mode": "down-stair"},
                          goal_key="model:dig")]
        rows = _safety_net_decisions(
            self._stairwell_state(), None, _sites(), model,
            manager=True,
            dig_site={"stairs": [85, 85, 50],
                      "surface_z": 50, "stage": "stairs"})
        self.assertFalse(by_key(rows, "expansion:stairwell"))

    def test_farm_scaling_build_rides_net(self):
        # Healthy staged fort, no plot: the P5 surface build
        # to target rides the net at decide() priority.
        rows = net(staged())
        found = by_key(rows, "expansion:farm")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].action, "build_farm_plot")
        self.assertEqual(found[0].priority, 5)
        self.assertEqual(found[0].domain, "expansion")


class DepotNetTests(unittest.TestCase):
    def test_depot_build_rides_net(self):
        rows = net(staged(), depot_plan=DEPOT_PLAN)
        found = by_key(rows, "trade:depot")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].action, "build_depot")
        self.assertEqual(found[0].priority, 5)
        self.assertEqual(found[0].kwargs["pos"], [80, 80, 175])
        self.assertEqual(found[0].kwargs["material"],
                         "granite")

    def test_no_plan_no_depot(self):
        self.assertFalse(by_key(net(staged()), "trade:depot"))

    def test_malformed_plan_is_silence(self):
        for plan in ("nope", 42, {"buildable": True},
                     {"buildable": True,
                      "site": {"pos": "bad"},
                      "material": {"stock": "granite"}}):
            rows = net(staged(), depot_plan=plan)
            self.assertFalse(by_key(rows, "trade:depot"), plan)

    def test_model_depot_suppresses_net_copy(self):
        model = [Decision(5, "needs", "build depot", "model",
                          "build_depot",
                          {"pos": [70, 70, 175],
                           "material": "granite"},
                          goal_key="model:depot")]
        rows = net(staged(), model, depot_plan=DEPOT_PLAN)
        self.assertFalse(by_key(rows, "trade:depot"))


class ParityTests(unittest.TestCase):
    def test_decide_net_row_parity_healthy(self):
        # Every remainder4 row decide() emits on the healthy
        # staged fort also rides the net (same goal keys).
        state = staged()
        decided = decide(state, sites=SITES, manager=True,
                         gather_box=BOX, dig_site=DIG_SITE,
                         depot_plan=DEPOT_PLAN)
        rows = net(state, depot_plan=DEPOT_PLAN)
        net_keys = {d.goal_key for d in rows}
        for key in ("production:loom", "production:make_bed",
                    "expansion:farm", "trade:depot"):
            self.assertIn(key, [d.goal_key for d in decided])
            self.assertIn(key, net_keys)


if __name__ == "__main__":
    unittest.main()
