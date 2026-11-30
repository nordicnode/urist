"""Offline tests for traps.py (R2-13).

Pure logic over fabricated observe states and placement sites: no
game, no daemon, no RPC. The state builders below mirror the shapes
buildings.lua, stocks.lua and placement.score_site emit (see the
module docstring for the field contract).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.traps import (
    DF_TRAP_TYPE_NAMES,
    MECHANISM_QUALITY_SKILL,
    PLACEMENT_SUBTYPES,
    TRAP_TYPES,
    arming_state,
    build_params,
    design_trap,
    diagnose_trap,
    have_need,
    maintenance_sweep,
    plan_construction,
    plan_link,
    plan_trap_line,
)


def _state(stocks=None):
    return {"stocks": stocks if stocks is not None else {}}


def _site(x, y, z=175, score=80.0):
    return {"pos": [x, y, z], "score": score, "why": "test site"}


def _building(**over):
    building = {"id": 1, "type": "Trap", "x1": 97, "y1": 97,
                "x2": 97, "y2": 97, "z": 175, "center": [97, 97, 175],
                "jobs": 0}
    building.update(over)
    return building


def _trap_record(**over):
    record = {"id": 5, "type": "Trap", "trap_type": "StoneFallTrap",
              "loaded": True, "jammed": False, "contents": [],
              "prisoner": None, "center": [97, 97, 175]}
    record.update(over)
    return record


class TestDesignTrap(unittest.TestCase):
    def test_stonefall(self):
        design = design_trap("stonefall", [97, 97, 175])
        self.assertEqual(design["df_trap_type"], "StoneFallTrap")
        self.assertEqual(design["build_key"], "b-t-t")
        self.assertEqual(design["mechanisms"], 1)
        self.assertEqual(design["components"],
                         [{"kind": "stone", "count": 1,
                           "detail": "1 ordinary stone (never clay; "
                                     "respects economic stone "
                                     "restrictions)"}])
        self.assertEqual(design["labor"], "MECHANIC")
        self.assertTrue(design["self_trigger"])
        self.assertTrue(design["discriminates"])
        self.assertFalse(design["alerts_ambush"])
        self.assertIn("every use", design["rearm"])
        self.assertEqual(design["unverified"], [])

    def test_weapon_default_and_count(self):
        design = design_trap("weapon", [97, 97, 175])
        self.assertEqual(design["df_trap_type"], "WeaponTrap")
        self.assertEqual(design["components"][0]["count"], 1)
        design = design_trap("weapon", [97, 97, 175], weapons=10)
        self.assertEqual(design["components"][0]["count"], 10)
        self.assertIn("50%", design["jam"])
        self.assertIn("unknown", design["rearm"])

    def test_weapon_count_bounds(self):
        for bad in (0, 11, True, "3", 2.5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                design_trap("weapon", [97, 97, 175], weapons=bad)

    def test_cage(self):
        design = design_trap("cage", [97, 97, 175])
        self.assertEqual(design["df_trap_type"], "CageTrap")
        self.assertTrue(design["alerts_ambush"])
        self.assertEqual(design["components"][0]["count"], 1)
        self.assertEqual(len(design["unverified"]), 1)
        self.assertIn("DFHack", design["unverified"][0])
        self.assertIn("Trap Rearming", design["rearm"])

    def test_upright_spear(self):
        design = design_trap("upright_spear", [97, 97, 175],
                             spears=5)
        self.assertIsNone(design["df_trap_type"])
        self.assertEqual(design["mechanisms"], 0)
        self.assertFalse(design["self_trigger"])
        self.assertFalse(design["discriminates"])
        self.assertEqual(design["components"][0]["count"], 5)
        self.assertEqual(len(design["unverified"]), 1)
        self.assertIn("df.trap_type", design["unverified"][0])

    def test_unknown_type_raises(self):
        with self.assertRaises(ValueError):
            design_trap("pit", [97, 97, 175])

    def test_bad_pos_raises(self):
        for bad in ([97, 97], [97, 97, 175, 1], [97.5, 97, 175],
                    ["97", 97, 175], "97,97,175", None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                design_trap("stonefall", bad)

    def test_wrong_count_kwarg_raises(self):
        with self.assertRaises(ValueError):
            design_trap("stonefall", [97, 97, 175], weapons=3)
        with self.assertRaises(ValueError):
            design_trap("weapon", [97, 97, 175], spears=3)
        with self.assertRaises(ValueError):
            design_trap("cage", [97, 97, 175], spears=2)


class TestPlanTrapLine(unittest.TestCase):
    def test_picks_top_n_by_score(self):
        sites = [_site(90, 90, score=10.0),
                 _site(91, 91, score=90.0),
                 _site(92, 92, score=50.0)]
        plan = plan_trap_line(sites, trap_type="cage", count=2,
                              entrance=[80, 80, 175],
                              centre=[100, 100, 175],
                              wagon_route=False)
        self.assertTrue(plan["ok"])
        self.assertEqual(len(plan["traps"]), 2)
        self.assertEqual(plan["traps"][0]["pos"], [91, 91, 175])
        self.assertEqual(plan["traps"][1]["pos"], [92, 92, 175])

    def test_entrance_tile_refused(self):
        sites = [_site(80, 80, score=99.0), _site(90, 90, score=10.0)]
        plan = plan_trap_line(sites, trap_type="stonefall", count=1,
                              entrance=[80, 80, 175],
                              centre=[100, 100, 175])
        self.assertFalse(plan["ok"])
        self.assertEqual(len(plan["refused"]), 1)
        self.assertIn("entrance tile", plan["refused"][0]["reason"])
        # The next site is taken instead.
        self.assertEqual(plan["traps"][0]["pos"], [90, 90, 175])

    def test_wagon_route_warning(self):
        # (90, 90) lies on the entrance (80,80) -> centre (100,100)
        # segment; (90, 95) does not.
        sites = [_site(90, 90, score=90.0), _site(90, 95, score=80.0)]
        plan = plan_trap_line(sites, trap_type="weapon", count=2,
                              entrance=[80, 80, 175],
                              centre=[100, 100, 175])
        self.assertTrue(plan["traps"][0]["blocks_wagons"])
        self.assertFalse(plan["traps"][1]["blocks_wagons"])
        self.assertEqual(len(plan["warnings"]), 1)
        self.assertIn("caravan wagons", plan["warnings"][0])

    def test_wagon_route_off_skips_the_flag(self):
        plan = plan_trap_line([_site(90, 90)], trap_type="weapon",
                              count=1, entrance=[80, 80, 175],
                              centre=[100, 100, 175],
                              wagon_route=False)
        self.assertNotIn("blocks_wagons", plan["traps"][0])
        self.assertEqual(plan["warnings"], [])

    def test_empty_sites(self):
        plan = plan_trap_line([], trap_type="cage", count=2,
                              entrance=[80, 80, 175],
                              centre=[100, 100, 175])
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["traps"], [])

    def test_malformed_sites_raise(self):
        with self.assertRaises(ValueError):
            plan_trap_line("not a list", trap_type="cage", count=1,
                           entrance=[80, 80, 175],
                           centre=[100, 100, 175])
        with self.assertRaises(ValueError):
            plan_trap_line([{"score": 1.0}], trap_type="cage",
                           count=1, entrance=[80, 80, 175],
                           centre=[100, 100, 175])
        with self.assertRaises(ValueError):
            plan_trap_line([{"pos": [1, 2, 3], "score": "high"}],
                           trap_type="cage", count=1,
                           entrance=[80, 80, 175],
                           centre=[100, 100, 175])
        with self.assertRaises(ValueError):
            plan_trap_line([_site(90, 90)], trap_type="cage",
                           count=0, entrance=[80, 80, 175],
                           centre=[100, 100, 175])
        with self.assertRaises(ValueError):
            plan_trap_line([_site(90, 90)], trap_type="pit",
                           count=1, entrance=[80, 80, 175],
                           centre=[100, 100, 175])


class TestHaveNeed(unittest.TestCase):
    def test_stone_present(self):
        design = design_trap("stonefall", [97, 97, 175])
        hn = have_need(design, _state({"stone_units": 5}))
        self.assertTrue(hn["ok"])
        self.assertEqual(hn["have"]["stone"], 5)
        self.assertEqual(hn["need"]["stone"], 1)
        self.assertEqual(hn["missing"], [])
        kinds = [u["kind"] for u in hn["unknown"]]
        self.assertIn("mechanism", kinds)

    def test_stone_short_fails_fast(self):
        design = design_trap("stonefall", [97, 97, 175])
        hn = have_need(design, _state({"stone_units": 0}))
        self.assertFalse(hn["ok"])
        self.assertEqual(hn["missing"][0]["kind"], "stone")
        self.assertIn("designate_dig", hn["missing"][0]["fix"])

    def test_stone_key_absent_is_unknown_not_zero(self):
        design = design_trap("stonefall", [97, 97, 175])
        hn = have_need(design, _state({}))
        self.assertTrue(hn["ok"])
        kinds = [u["kind"] for u in hn["unknown"]]
        self.assertIn("stone", kinds)
        self.assertIsNone(hn["have"]["stone"])

    def test_malformed_raises(self):
        design = design_trap("cage", [97, 97, 175])
        with self.assertRaises(ValueError):
            have_need(design, "not a dict")
        with self.assertRaises(ValueError):
            have_need({"type": "cage"}, _state())
        with self.assertRaises(ValueError):
            have_need(design, {"stocks": "not a dict"})


class TestPlanConstruction(unittest.TestCase):
    def test_stonefall_plan_shape(self):
        design = design_trap("stonefall", [97, 97, 175])
        plan = plan_construction([design],
                                 _state({"stone_units": 5}))
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["missing"], [])
        kinds = [(s.get("action") or s.get("verify"))
                 for s in plan["steps"]]
        self.assertIn("make_mechanism", kinds)
        self.assertIn("build_trap", kinds)
        self.assertIn("trap_exists", kinds)
        build = [s for s in plan["steps"]
                 if s.get("action") == "build_trap"][0]
        self.assertEqual(build["kwargs"],
                         {"trap_type": "stonefall",
                          "x": 97, "y": 97, "z": 175})
        mech = [s for s in plan["steps"]
                if s.get("action") == "make_mechanism"][0]
        self.assertTrue(mech["unverified"])
        self.assertIn("Mechanic", mech["note"])
        self.assertTrue(any("mechanism production" in u
                            for u in plan["unverified"]))

    def test_missing_stone_fails_the_plan(self):
        design = design_trap("stonefall", [97, 97, 175])
        plan = plan_construction([design],
                                 _state({"stone_units": 0}))
        self.assertFalse(plan["ok"])
        self.assertEqual(plan["steps"], [])
        self.assertIn("designate_dig", plan["fix"])

    def test_upright_spear_build_step_unverified(self):
        design = design_trap("upright_spear", [97, 97, 175], spears=3)
        plan = plan_construction([design], _state({}))
        self.assertTrue(plan["ok"])
        build = [s for s in plan["steps"]
                 if s.get("action") == "build_trap"][0]
        self.assertTrue(build["unverified"])
        self.assertIn("df.trap_type", build["note"])

    def test_cage_carries_the_discrepancy(self):
        design = design_trap("cage", [97, 97, 175])
        plan = plan_construction([design], _state({}))
        self.assertTrue(any("DFHack" in u
                            for u in plan["unverified"]))

    def test_empty_designs(self):
        plan = plan_construction([], _state({}))
        self.assertFalse(plan["ok"])
        self.assertIn("no trap designs", plan["reason"])

    def test_malformed_design_raises(self):
        with self.assertRaises(ValueError):
            plan_construction([{"type": "pit"}], _state({}))
        with self.assertRaises(ValueError):
            plan_construction("not a list", _state({}))


class TestBuildParams(unittest.TestCase):
    def test_stonefall_params(self):
        design = design_trap("stonefall", [97, 97, 175])
        params = build_params(design)
        self.assertEqual(params["kind"], "Trap")
        self.assertEqual(params["subtype"], "StoneFallTrap")
        self.assertEqual((params["x"], params["y"], params["z"]),
                         (97, 97, 175))
        self.assertIn("df.trap_type", params["lua_fix"])

    def test_upright_spear_refuses(self):
        design = design_trap("upright_spear", [97, 97, 175])
        with self.assertRaises(ValueError):
            build_params(design)


class TestArmingState(unittest.TestCase):
    def test_no_readback_is_unknown(self):
        state = arming_state(_building())
        self.assertEqual(state["status"], "unknown")
        self.assertIn("trap_type", state["detail"])
        self.assertIsNone(state["action"])

    def test_armed(self):
        state = arming_state(_trap_record())
        self.assertEqual(state["status"], "armed")

    def test_triggered_empty_stonefall(self):
        state = arming_state(_trap_record(loaded=False))
        self.assertEqual(state["status"], "triggered_empty")
        self.assertIn("re-arm", state["action"])

    def test_out_of_ammo_weapon(self):
        state = arming_state(_trap_record(trap_type="WeaponTrap",
                                          loaded=False))
        self.assertEqual(state["status"], "out_of_ammo")
        self.assertIn("bolts", state["detail"])

    def test_jammed(self):
        state = arming_state(_trap_record(jammed=True))
        self.assertEqual(state["status"], "jammed")
        self.assertIn("clean", state["action"])

    def test_prisoner_held(self):
        state = arming_state(_trap_record(trap_type="CageTrap",
                                          prisoner=42))
        self.assertEqual(state["status"], "prisoner_held")
        self.assertIn("42", state["detail"])

    def test_unknown_trap_type_raises(self):
        with self.assertRaises(ValueError):
            arming_state(_trap_record(trap_type="SpikeTrap"))


class TestPlanLink(unittest.TestCase):
    def test_lever_without_trap_type_is_unverified(self):
        plan = plan_link(_building(), [_building(id=2, type="Door")])
        self.assertFalse(plan["ok"])
        self.assertIn("trap_type", plan["reason"])
        self.assertIn("buildings.lua", plan["fix"])

    def test_link_job_route_proven_with_mechanisms(self):
        # LEVER-1 (Mikey, 2026-11-29): ONE route — the real
        # LinkBuildingToTrigger job, PROVEN live 2026-11-30
        # (job 1301). fake_linking is named only as the
        # read-back spec, never as a route or a fallback.
        lever = _building(trap_type="Lever")
        target = _building(id=2, type="Floodgate")
        plan = plan_link(lever, [target],
                         mechanism_ids=[101, 102])
        self.assertTrue(plan["ok"])
        self.assertEqual(len(plan["steps"]), 1)
        self.assertFalse(plan["steps"][0]["blocked"])
        self.assertEqual(plan["steps"][0]["action"], "link_lever")
        self.assertEqual(plan["steps"][0]["kwargs"],
                         {"lever_id": 1, "target_id": 2,
                          "mechanism_ids": [101, 102]})
        self.assertIn("LinkBuildingToTrigger",
                      plan["steps"][0]["detail"])
        self.assertIn("never a construction route",
                      plan["steps"][0]["detail"])

    def test_link_without_mechanism_ids_refused(self):
        # The route is proven; what is missing is the caller's
        # input — two free mechanism ids. The refusal names
        # the missing input, never the probe.
        lever = _building(trap_type="Lever")
        target = _building(id=2, type="Floodgate")
        plan = plan_link(lever, [target])
        self.assertFalse(plan["ok"])
        self.assertTrue(plan["steps"][0]["blocked"])
        self.assertIn("mechanism", plan["reason"])
        self.assertNotIn("probe", plan["reason"])
        self.assertNotIn("UNVERIFIED", str(plan))

    def test_self_triggered_target_needs_no_link(self):
        lever = _building(trap_type="Lever")
        target = _building(id=2, trap_type="WeaponTrap")
        plan = plan_link(lever, [target])
        self.assertEqual(len(plan["notes"]), 1)
        self.assertIn("needs no lever link", plan["notes"][0])

    def test_target_trap_without_trap_type_refused(self):
        lever = _building(trap_type="Lever")
        target = _building(id=2)  # a Trap with no trap_type
        plan = plan_link(lever, [target])
        self.assertEqual(len(plan["refused"]), 1)
        self.assertIn("trap_type", plan["refused"][0]["reason"])

    def test_malformed_raises(self):
        lever = _building(trap_type="Lever")
        with self.assertRaises(ValueError):
            plan_link(_building(type="Workshop"), [lever])
        with self.assertRaises(ValueError):
            plan_link(_building(trap_type="CageTrap"), [lever])
        with self.assertRaises(ValueError):
            plan_link(lever, "not a list")
        with self.assertRaises(ValueError):
            plan_link("not a dict", [lever])

    def test_empty_targets(self):
        plan = plan_link(_building(trap_type="Lever"), [])
        self.assertFalse(plan["ok"])
        self.assertIn("no link targets", plan["reason"])

    def test_unlinkable_target(self):
        lever = _building(trap_type="Lever")
        plan = plan_link(lever, [_building(id=2, type="Workshop")])
        self.assertFalse(plan["ok"])
        self.assertIn("not linkable", plan["reason"])


class TestDiagnoseAndSweep(unittest.TestCase):
    def test_jammed(self):
        diag = diagnose_trap(_trap_record(jammed=True), _state())
        self.assertEqual(diag["status"], "jammed")
        self.assertIn("clean", diag["action"])
        self.assertFalse(diag["urgent"])

    def test_rearm_urgent_when_hostiles_near(self):
        rec = _trap_record(loaded=False, center=[97, 97, 175])
        diag = diagnose_trap(rec, _state(),
                             threats=[[100, 100, 175]])
        self.assertEqual(diag["status"], "triggered_empty")
        self.assertTrue(diag["urgent"])
        self.assertIn("do NOT send the mechanic", diag["detail"])

    def test_rearm_not_urgent_when_hostiles_far(self):
        rec = _trap_record(loaded=False, center=[97, 97, 175])
        diag = diagnose_trap(rec, _state(),
                             threats=[[200, 200, 175]])
        self.assertFalse(diag["urgent"])

    def test_unknown_record(self):
        diag = diagnose_trap(_building(), _state())
        self.assertEqual(diag["status"], "unknown")
        self.assertIsNone(diag["action"])

    def test_sweep_ordering(self):
        records = [
            _trap_record(id=1),  # armed
            _trap_record(id=2, jammed=True),
            _trap_record(id=3, loaded=False),
            _building(id=4),  # unknown
            _trap_record(id=5, trap_type="CageTrap", prisoner=7),
        ]
        sweep = maintenance_sweep(records, _state())
        order = [d["trap_id"] for d in sweep["diagnoses"]]
        self.assertEqual(order, [2, 3, 5, 1, 4])
        self.assertEqual(
            [d["trap_id"] for d in sweep["needs_attention"]],
            [2, 3, 5])
        self.assertEqual([d["trap_id"] for d in sweep["ok"]], [1])
        self.assertEqual([d["trap_id"] for d in sweep["unknown"]],
                         [4])

    def test_sweep_malformed_raises(self):
        with self.assertRaises(ValueError):
            maintenance_sweep("not a list", _state())
        with self.assertRaises(ValueError):
            diagnose_trap(_trap_record(), "not a dict")
        with self.assertRaises(ValueError):
            diagnose_trap(_trap_record(), _state(),
                          threats=[[1, 2]])


class TestDriftGuards(unittest.TestCase):
    def test_trap_types_cover_placement_subtypes(self):
        for subtype in PLACEMENT_SUBTYPES:
            self.assertIn(subtype, TRAP_TYPES)

    def test_df_trap_type_names_attested(self):
        for spec in TRAP_TYPES.values():
            name = spec["df_trap_type"]
            if name is not None:
                self.assertIn(name, DF_TRAP_TYPE_NAMES)

    def test_mechanism_quality_endpoints(self):
        self.assertEqual(MECHANISM_QUALITY_SKILL["Basic"], 0)
        self.assertEqual(MECHANISM_QUALITY_SKILL["Masterwork"], 15)
        # Only the endpoints are attested — the intermediates
        # must not be invented.
        self.assertEqual(len(MECHANISM_QUALITY_SKILL), 2)


class TestMalformedInputTable(unittest.TestCase):
    def test_non_dict_state_everywhere(self):
        design = design_trap("stonefall", [97, 97, 175])
        for fn in (have_need, plan_construction):
            with self.assertRaises(ValueError, msg=fn.__name__):
                if fn is have_need:
                    fn(design, "not a dict")
                else:
                    fn([design], "not a dict")

    def test_non_dict_records(self):
        with self.assertRaises(ValueError):
            arming_state("not a dict")
        with self.assertRaises(ValueError):
            diagnose_trap("not a dict", _state())


if __name__ == "__main__":
    unittest.main()
