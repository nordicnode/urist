"""Offline tests for the corpse-burial route (G1/VG-37).

No game needed; live proof is owed (see
proof/corpse-burial-route/PROOF.md). Enum pins are fixture
values (live-derived 2026-12-04), re-probed at live proof.
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import actions, planner  # noqa: E402
from dfagent_harness.burial import (  # noqa: E402
    BURIAL_LABOR,
    CONSTRUCT_COFFIN_JOB_TYPE,
    burial_attention_item,
    burial_counts,
    burial_snapshot_line,
    next_burial_step,
)
from dfagent_harness.postcondition import verify as check_postcondition  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
CITIZEN = {"id": 10, "name": "Urist", "profession": "Farmer",
           "labors": ["BREWER"]}


def _summary(**kw):
    s = {"has_units": True, "has_buildings": True,
         "dead_count": 2, "corpse_units": 2, "coffin_units": 0,
         "stone": 5, "wood": 5, "buildings": [], "jobs": [],
         "manager_orders": [], "citizen_list": [dict(CITIZEN)]}
    s.update(kw)
    return s


class TestPins(unittest.TestCase):
    def test_fixture_pins(self):
        d = json.loads((FIXTURES
                        / "runtime-enums-0.47.05-r8.json")
                       .read_text())
        self.assertEqual(d["job_types"][CONSTRUCT_COFFIN_JOB_TYPE],
                         "ConstructCoffin")
        self.assertEqual(d["job_types"][36], "PlaceItemInTomb")
        self.assertIn(BURIAL_LABOR, d["unit_labors"])
        # Direct workshop jobs (manager orders complete
        # vacuously, live 2026-12-12).
        self.assertEqual(actions.JOB_SPECS["make_coffin"]
                         ["job_items"][0]["item_type"], "BOULDER")
        self.assertEqual(actions.JOB_SPECS["make_casket"]
                         ["job_items"][0]["item_type"], "WOOD")
        self.assertIn("set_coffin_burial", actions.ACTIONS)


class TestCounts(unittest.TestCase):
    def test_need_is_min_dead_corpses(self):
        c = burial_counts(_summary(dead_count=16, corpse_units=3))
        self.assertEqual(c["need"], 3)
        # Animal corpses cannot inflate past dead citizens.
        c = burial_counts(_summary(dead_count=1, corpse_units=9))
        self.assertEqual(c["need"], 1)

    def test_buried_goes_quiet(self):
        # Dead unit persists after burial; loose corpses fall.
        c = burial_counts(_summary(dead_count=16, corpse_units=0))
        self.assertEqual(c["need"], 0)
        self.assertIsNone(next_burial_step(
            _summary(dead_count=16, corpse_units=0)))

    def test_supply_caps_shortfall(self):
        c = burial_counts(_summary(
            coffin_units=1,
            buildings=[{"id": 1, "type": "Coffin",
                        "burial_citizens": True}],
            jobs=[{"type": "ConstructCoffin"}],
            manager_orders=[{"job_type_name": "ConstructCoffin",
                             "amount_left": 1}]))
        self.assertEqual(c["supply"], 4)
        self.assertEqual(c["shortfall"], 0)


class TestSteps(unittest.TestCase):
    def test_makes_shortfall_at_mason(self):
        s = _summary(buildings=[{"id": 7, "type": "Workshop",
                                 "subtype": "Masons"}])
        step = next_burial_step(s)
        self.assertEqual(step["action"], "queue_job")
        self.assertEqual(step["kwargs"],
                         {"building_id": 7, "job": "make_coffin",
                          "count": 2})
        self.assertEqual(step["goal_key"], "burial:order")

    def test_casket_at_carpenter_when_no_stone(self):
        s = _summary(stone=0, buildings=[
            {"id": 7, "type": "Workshop", "subtype": "Masons"},
            {"id": 9, "type": "Workshop",
             "subtype": "Carpenters"}])
        step = next_burial_step(s)
        self.assertEqual(step["kwargs"],
                         {"building_id": 9, "job": "make_casket",
                          "count": 2})

    def test_order_capped(self):
        s = _summary(dead_count=99, corpse_units=99, stone=99,
                     buildings=[{"id": 7, "type": "Workshop",
                                 "subtype": "Masons"}])
        step = next_burial_step(s)
        self.assertEqual(step["kwargs"]["count"], 10)

    def test_no_workshop_named_hold(self):
        step = next_burial_step(_summary())
        self.assertEqual(step["action"], "log")
        self.assertIn("no coffin route", step["decision"])
        self.assertIn("workshop", step["decision"])

    def test_no_material_named_hold(self):
        s = _summary(stone=0, wood=0, buildings=[
            {"id": 9, "type": "Workshop",
             "subtype": "Carpenters"}])
        step = next_burial_step(s)
        self.assertEqual(step["action"], "log")
        self.assertIn("no coffin route", step["decision"])

    def test_place_loose_coffin(self):
        s = _summary(coffin_units=1, dead_count=1, corpse_units=1)
        # Labor first when supply exists and nobody holds it.
        step = next_burial_step(s, place_site=(1, 2, 3))
        self.assertEqual(step["action"], "labor_toggle")
        self.assertEqual(step["kwargs"]["labor"], "HAUL_BODY")
        s["citizen_list"] = [{"id": 10, "name": "Urist",
                              "profession": "Farmer",
                              "labors": ["HAUL_BODY"]}]
        step = next_burial_step(s, place_site=(1, 2, 3))
        self.assertEqual(step["action"], "build_furniture")
        self.assertEqual(step["kwargs"],
                         {"kind": "Coffin", "pos": [1, 2, 3]})

    def test_place_without_site_named_hold(self):
        s = _summary(coffin_units=1, dead_count=1, corpse_units=1,
                     citizen_list=[{"id": 10, "labors":
                                    ["HAUL_BODY"]}])
        step = next_burial_step(s, place_site=None)
        self.assertEqual(step["action"], "log")
        self.assertIn("no verified coffin site", step["decision"])

    def test_enable_built_coffin_first(self):
        s = _summary(buildings=[{"id": 41, "type": "Coffin"}])
        step = next_burial_step(s)
        self.assertEqual(step["action"], "set_coffin_burial")
        self.assertEqual(step["kwargs"]["building_id"], 41)

    def test_enabled_and_labor_held_is_quiet(self):
        s = _summary(
            dead_count=1, corpse_units=1,
            buildings=[{"id": 41, "type": "Coffin",
                        "burial_citizens": True}],
            citizen_list=[{"id": 10, "labors": ["HAUL_BODY"]}])
        self.assertIsNone(next_burial_step(s))

    def test_insane_sole_citizen_decides_nothing(self):
        # VG-15 1d2: an insane dwarf takes no jobs; queueing
        # caskets there is futile (full-suite catch 2026-12-12).
        s = _summary(citizen_list=[
            {"id": 10, "name": "Logem", "profession": "Miner",
             "labors": [], "mood_name": "Melancholy"}],
            buildings=[{"id": 9, "type": "Workshop",
                        "subtype": "Carpenters"}])
        self.assertIsNone(next_burial_step(s))

    def test_child_never_takes_burial_labor(self):
        s = _summary(coffin_units=2, citizen_list=[
            {"id": 1, "name": "Kid",
             "profession": "Dwarven Child", "labors": []}])
        step = next_burial_step(
            s, place_site=(1, 2, 3),
            exclude_professions=("Dwarven Child", "Dwarven Baby"))
        self.assertNotEqual(step["action"], "labor_toggle")


class TestMalformed(unittest.TestCase):
    def test_malformed_summaries_never_raise(self):
        for bad in (None, [], "x", 42, {},
                    {"dead_count": "2", "corpse_units": -1},
                    {"dead_count": True, "corpse_units": True},
                    {"dead_count": 2, "corpse_units": "2",
                     "buildings": "x", "jobs": [None, 1],
                     "manager_orders": [{"amount_left": "x"}],
                     "citizen_list": [None, {"id": "a"}],
                     "stone": "5", "wood": None,
                     "coffin_units": -3}):
            counts = burial_counts(bad)
            self.assertIsInstance(counts, dict)
            step = next_burial_step(bad, place_site="bad",
                                    manager="yes")
            self.assertTrue(step is None
                            or isinstance(step, dict))
            self.assertTrue(burial_attention_item(bad) is None
                            or isinstance(
                                burial_attention_item(bad), dict))
            self.assertIsInstance(burial_snapshot_line(bad), str)

    def test_unknown_sections_abstain(self):
        self.assertIsNone(next_burial_step(
            _summary(has_units=False)))
        self.assertIsNone(next_burial_step(
            _summary(has_buildings=False)))

    def test_malformed_site_held_not_blind(self):
        s = _summary(coffin_units=1, dead_count=1, corpse_units=1,
                     citizen_list=[{"id": 10, "labors":
                                    ["HAUL_BODY"]}])
        for site in ("x", [1, 2], [1, 2, True], [1.5, 2, 3]):
            step = next_burial_step(s, place_site=site)
            self.assertEqual(step["action"], "log")


class TestSurfacing(unittest.TestCase):
    def test_attention_and_snapshot(self):
        item = burial_attention_item(_summary())
        self.assertEqual(item["kind"], "unburied_dead")
        self.assertIn("2 dead citizen(s)", item["text"])
        line = burial_snapshot_line(_summary())
        self.assertIn("Burial: 2 dead", line)
        self.assertEqual(burial_snapshot_line(
            _summary(dead_count=0, corpse_units=0)), "")

    def test_planner_summary_fields(self):
        state = {"stocks": {"coffin_units": 3, "corpse_units": 2},
                 "units": {"citizens": [], "dead": [{}, {}]},
                 "buildings": {"list": []}, "jobs": {"list": []},
                 "items": {"by_type": []}, "status": {}}
        s = planner.state_summary(state)
        self.assertEqual(s["coffin_units"], 3)
        self.assertEqual(s["corpse_units"], 2)
        state["stocks"] = {"coffin_units": True,
                           "corpse_units": -1}
        s = planner.state_summary(state)
        self.assertIsNone(s["coffin_units"])
        self.assertIsNone(s["corpse_units"])

    def test_postcondition(self):
        after = {"buildings": {"list": [
            {"id": 41, "type": "Coffin",
             "burial_citizens": True}]}}
        v = check_postcondition("set_coffin_burial",
                                {"building_id": 41}, {}, after)
        self.assertEqual(v.outcome, "pass")
        after["buildings"]["list"][0].pop("burial_citizens")
        v = check_postcondition("set_coffin_burial",
                                {"building_id": 41}, {}, after)
        self.assertNotEqual(v.outcome, "pass")


class TestPlannerWiring(unittest.TestCase):
    def test_decide_and_safety_net_order_coffin(self):
        state = json.loads((FIXTURES / "observe-athelunol.json")
                           .read_text())
        state["units"]["dead"] = [{"id": 900, "name": "Dead One"}]
        state["stocks"]["corpse_units"] = 1
        state["stocks"]["coffin_units"] = 0
        state["stocks"]["stone_units"] = 10
        state["buildings"]["list"].append(
            {"id": 777, "type": "Workshop",
             "subtype": "Carpenters", "x1": 0, "y1": 0,
             "x2": 2, "y2": 2, "z": 175})
        decisions = planner.decide(state, manager=True)
        burial = [d for d in decisions
                  if d.goal_key.startswith("burial:")]
        self.assertEqual(len(burial), 1)
        self.assertEqual(burial[0].action, "queue_job")
        self.assertEqual(burial[0].kwargs["job"], "make_casket")
        net = planner._safety_net_decisions(
            state, None, {}, [], manager=True)
        self.assertIn("burial:order",
                      [d.goal_key for d in net])


class TestStocksLuaCorpseCount(unittest.TestCase):
    """Live-grounded 2026-12-12 (burial live proof): 0.47.05
    item_flags has no in_container field — reading it errors,
    and stocks.lua evaluated it for every CORPSE item, so the
    stocks collect crashed on any fort holding a corpse.
    Containment is dfhack.items.getContainer."""

    def test_no_invented_in_container_flag(self):
        lua = (Path(__file__).resolve().parent.parent / "src"
               / "dfagent_harness" / "lua" / "stocks.lua")
        text = lua.read_text()
        self.assertNotIn("flags.in_container", text)
        self.assertIn("dfhack.items.getContainer(it)", text)

    def test_coffin_lua_live_field_shape(self):
        # Live dump 2026-12-12: burial_mode is allow_burial /
        # no_citizens / no_pets; no building unit_id occupant.
        lua_dir = (Path(__file__).resolve().parent.parent
                   / "src" / "dfagent_harness" / "lua")
        act = (lua_dir / "act_coffin.lua").read_text()
        self.assertIn("mode.allow_burial", act)
        self.assertIn("mode.no_citizens", act)
        self.assertNotIn("mode.allow_citizens", act)
        bld = (lua_dir / "buildings.lua").read_text()
        self.assertIn("b.burial_mode.allow_burial", bld)
        self.assertNotIn("b.burial_mode.allow_citizens", bld)
        self.assertIn("ci.item.unit_id", bld)


if __name__ == "__main__":
    unittest.main()
