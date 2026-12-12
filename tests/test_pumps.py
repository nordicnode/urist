"""Offline tests for the pump/reservoir route (R2-12 breadth).

Enum pins are live values re-probed 2026-12-12 on scratch
(ScrewPump 33, MakePipeSection 195, MakeTrapComponent 142,
OperatePump 196, PIPE_SECTION 76, TRAPCOMP 67; corkscrew
subtype def name "corkscrew"). Live proof:
proof/r2-12-pumps/PROOF.md.
"""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import actions, catalog, planner  # noqa: E402
from dfagent_harness.postcondition import verify as check_pc  # noqa: E402
from dfagent_harness.pumps import (  # noqa: E402
    next_pump_step,
    pump_counts,
    pump_snapshot_line,
    reservoir_state,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SITE = {"pos": [98, 109, 175], "direction": "east",
        "intake_depth": 7, "reservoir_depth": 0}
SHOPS = {"mason": 11, "carpenter": 12}


def _summary(**kw):
    s = {"has_buildings": True, "has_stocks": True,
         "citizens": 7, "drink": 100, "stone": 5, "wood": 5,
         "blocks_units": 1, "pipe_units": 1,
         "corkscrew_units": 1, "buildings": [], "jobs": [],
         "citizen_list": []}
    s.update(kw)
    return s


def _step(s, **kw):
    kw.setdefault("pump_site", SITE)
    kw.setdefault("workshops", SHOPS)
    return next_pump_step(s, **kw)


class TestPins(unittest.TestCase):
    def test_fixture_pins(self):
        d = json.loads((FIXTURES
                        / "runtime-enums-0.47.05-r8.json")
                       .read_text())
        self.assertEqual(d["building_types"][33], "ScrewPump")
        for idx, name in ((195, "MakePipeSection"),
                          (142, "MakeTrapComponent"),
                          (196, "OperatePump")):
            self.assertEqual(d["job_types"][idx], name)
        self.assertEqual(d["item_types"][76], "PIPE_SECTION")
        self.assertEqual(d["item_types"][67], "TRAPCOMP")
        self.assertIn("build_pump", actions.ACTIONS)
        self.assertIn("operate_pump", actions.ACTIONS)
        self.assertEqual(actions.JOB_SPECS["make_pipe_section"]
                         ["job_type"], 195)
        spec = actions.JOB_SPECS["make_corkscrew"]
        self.assertEqual(spec["job_type"], 142)
        # The product pair is the abort guard: def name is
        # "corkscrew" (adjective "enormous"), live 2026-12-12.
        self.assertEqual(spec["product_item"],
                         {"item_type": "TRAPCOMP",
                          "subtype": "corkscrew"})
        self.assertIn("build_pump",
                      catalog.describe("build_pump")["name"])
        self.assertIn("operate_pump",
                      catalog.describe("operate_pump")["name"])

    def test_repair_scan_never_rewrites_trapcomp(self):
        # A bare MakeTrapComponent job meant an unknown
        # product; the repair scan must not rewrite it into
        # a corkscrew just because make_corkscrew exists.
        client = mock.Mock()
        with mock.patch.object(
                actions, "_helper_or_fail",
                return_value={"repaired": [],
                              "removed_orders": [],
                              "unrepairable": [],
                              "scanned_jobs": 0,
                              "scanned_orders": 0}) as helper:
            actions.repair_itemdef_jobs(client)
        params = helper.call_args[0][2]
        self.assertNotIn(
            142, [p["job_type"] for p in params["products"]])
        self.assertIn(
            142, [p["job_type"]
                  for p in params["remove_order_types"]])


class TestCountsAndTrigger(unittest.TestCase):
    def test_existing_pump_or_well_goes_quiet(self):
        for kind in ("ScrewPump", "Well"):
            s = _summary(drink=0, buildings=[
                {"id": 1, "type": kind}])
            self.assertFalse(pump_counts(s)["needed"], kind)
            self.assertIsNone(_step(s), kind)

    def test_urgent_drink_and_wounded(self):
        self.assertTrue(pump_counts(
            _summary(drink=20))["urgent"])
        self.assertFalse(pump_counts(
            _summary(drink=21))["urgent"])
        wounded = _summary(
            drink=500,
            citizen_list=[{"id": 1, "wound_count": 2}])
        self.assertTrue(pump_counts(wounded)["urgent"])
        self.assertIn("no pump-fed reservoir",
                      pump_snapshot_line(wounded))

    def test_proactive_without_site_waits(self):
        self.assertIsNone(next_pump_step(
            _summary(), pump_site=None, workshops=SHOPS))

    def test_urgent_without_site_held_named(self):
        step = next_pump_step(_summary(drink=0), pump_site=None)
        self.assertEqual(step["action"], "log")
        self.assertEqual(step["goal_key"], "pump:site:held")
        self.assertEqual(step["priority"], 2)

    def test_malformed_site_is_no_site(self):
        for site in ({"pos": [1, 2], "direction": "east"},
                     {"pos": [1, 2, 3], "direction": "up"},
                     {"pos": [1, 2, True], "direction": "east"},
                     "x", 42):
            self.assertIsNone(_step(_summary(),
                                    pump_site=site), site)


class TestComponentRoute(unittest.TestCase):
    def test_all_components_builds(self):
        step = _step(_summary())
        self.assertEqual(step["action"], "build_pump")
        self.assertEqual(step["kwargs"],
                         {"pos": [98, 109, 175],
                          "direction": "east"})
        self.assertEqual(step["priority"], 4)  # proactive

    def test_missing_order_block_pipe_corkscrew(self):
        s = _summary(blocks_units=0, pipe_units=0,
                     corkscrew_units=0)
        step = _step(s)
        self.assertEqual(step["kwargs"]["job"],
                         "construct_blocks")
        self.assertEqual(step["kwargs"]["building_id"], 11)
        s["blocks_units"] = 1
        step = _step(s)
        self.assertEqual(step["kwargs"]["job"],
                         "make_pipe_section")
        self.assertEqual(step["kwargs"]["building_id"], 12)
        s["pipe_units"] = 1
        self.assertEqual(_step(s)["kwargs"]["job"],
                         "make_corkscrew")

    def test_in_flight_waits_no_duplicate(self):
        s = _summary(corkscrew_units=0,
                     jobs=[{"type": "MakeTrapComponent"}])
        self.assertIsNone(_step(s))

    def test_unknown_counts_held(self):
        step = _step(_summary(pipe_units=None))
        self.assertEqual(step["action"], "log")
        self.assertIn("pipe_section", step["decision"])

    def test_no_workshop_builds_it_first(self):
        step = _step(_summary(blocks_units=0), workshops={},
                     workshop_site=(90, 90, 175))
        self.assertEqual(step["action"], "build_workshop")
        self.assertEqual(step["kwargs"]["kind"], "mason")

    def test_no_raw_held_named(self):
        step = _step(_summary(pipe_units=0, wood=0))
        self.assertEqual(step["action"], "log")
        self.assertIn("no raw material", step["decision"])


class TestReservoirState(unittest.TestCase):
    def test_fill_fraction_and_well_usable(self):
        self.assertEqual(reservoir_state(0)["fill_fraction"], 0)
        self.assertFalse(reservoir_state(2)["well_usable"])
        self.assertTrue(reservoir_state(3)["well_usable"])
        self.assertTrue(reservoir_state(7)["full"])

    def test_malformed_is_unknown_never_empty(self):
        for depth in (None, True, -1, 8, "3"):
            state = reservoir_state(depth)
            self.assertFalse(state["known"], depth)
            self.assertIsNone(state["depth"], depth)


class TestBuildPumpAction(unittest.TestCase):
    def _run(self, site=None, accessible=None):
        calls = []

        def fake_helper(client, name, params, timeout=30.0):
            calls.append((name, params))
            if name == "probe_pump_site.lua":
                return site or {
                    "ok": True, "free": True, "problems": [],
                    "intake": [97, 109, 174], "intake_depth": 7,
                    "output": [99, 109, 175],
                    "discharge": [100, 109, 175],
                    "reservoir_depth": 0}
            have = (accessible or {}).get(params["item_type"], 1)
            return {"ok": True, "accessible": have,
                    "mat_type": 0, "mat_index": 3}

        placed = {"id": 42, "type": "ScrewPump",
                  "x1": 98, "y1": 109, "x2": 99, "y2": 109,
                  "z": 175}
        with mock.patch.object(actions, "_run_helper",
                               fake_helper), \
                mock.patch.object(
                    actions, "_helper_or_fail",
                    return_value={"ok": True, "id": 42,
                                  "direction": "FromWest"}), \
                mock.patch.object(
                    actions, "_read_section",
                    return_value={"count": 1, "list": [placed]}), \
                mock.patch.object(
                    actions, "_wait_construction",
                    return_value={"building": placed}):
            try:
                result = actions.build_pump(
                    None, (98, 109, 175), "east")
            except actions._Fail as exc:
                result = actions.ActionResult(
                    ok=False, action="build_pump", before={},
                    after={}, reason=exc.reason,
                    error_kind=exc.kind, took_ms=0, detail={})
        return result, calls

    def test_build_pump_ok_probes_corkscrew_subtype(self):
        result, calls = self._run()
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.detail["intake_depth"], 7)
        probed = [(c[1]["item_type"], c[1].get("subtype_name"))
                  for c in calls
                  if c[0] == "probe_material.lua"]
        self.assertEqual(probed, [("BLOCKS", None),
                                  ("PIPE_SECTION", None),
                                  ("TRAPCOMP", "corkscrew")])

    def test_bad_site_refused_named(self):
        result, _ = self._run(site={
            "ok": True, "free": False,
            "problems": ["intake is only 1/7 deep"]})
        self.assertFalse(result.ok)
        self.assertIn("1/7", result.reason)

    def test_missing_corkscrew_names_fix(self):
        result, _ = self._run(accessible={"TRAPCOMP": 0})
        self.assertFalse(result.ok)
        self.assertIn("make_corkscrew", result.reason)

    def test_malformed_args_refused(self):
        for pos, direction in (([1, 2], "east"),
                               ([1, 2, True], "east"),
                               ((1, 2, 3), "up"),
                               ((1, 2, 3), None)):
            with self.assertRaises(actions._Fail):
                actions.build_pump(None, pos, direction)

    def test_operate_pump_flag_readback(self):
        with mock.patch.object(
                actions, "_helper_or_fail",
                return_value={"ok": True, "id": 42,
                              "pump_manually": True,
                              "direction": "FromWest"}):
            result = actions.operate_pump(None, 42, True)
        self.assertTrue(result.ok, result.reason)
        with mock.patch.object(
                actions, "_helper_or_fail",
                return_value={"ok": True, "id": 42,
                              "pump_manually": False,
                              "direction": "FromWest"}):
            with self.assertRaises(actions._Fail):
                actions.operate_pump(None, 42, True)
        with self.assertRaises(actions._Fail):
            actions.operate_pump(None, 42, "yes")


class TestPostconditionAndPlanner(unittest.TestCase):
    def test_postcondition_new_pump(self):
        before = {"buildings": {"list": []}}
        after = {"buildings": {"list": [
            {"id": 42, "type": "ScrewPump", "x1": 98,
             "y1": 109, "x2": 99, "y2": 109, "z": 175}]}}
        v = check_pc("build_pump",
                     {"pos": [98, 109, 175],
                      "direction": "east"}, before, after)
        self.assertEqual(v.outcome, "pass", v)
        v = check_pc("build_pump",
                     {"pos": [1, 2, 3], "direction": "east"},
                     before, after)
        self.assertNotEqual(v.outcome, "pass")

    def test_decide_malformed_pump_sites_never_raises(self):
        # Regression: the malformed-container guard once put
        # the isinstance check inside the generator, so a
        # missing pump_sites key crashed decide() for every
        # fort (250 suite failures). Missing/malformed is
        # "no sites", never a crash.
        import json as _json
        state = _json.loads(
            (FIXTURES / "observe-athelunol.json").read_text())
        for sites in ({}, {"pump_sites": None},
                      {"pump_sites": "x"},
                      {"pump_sites": [42, {"pos": [1]}]}):
            decisions = planner.decide(state, sites=sites)
            self.assertIsInstance(decisions, list)

    def test_summary_keys_unknown_discipline(self):
        state = {"stocks": {"pipe_units": 2,
                            "corkscrew_units": True},
                 "buildings": {"list": []}, "units": {},
                 "jobs": {}, "items": {}, "status": {}}
        s = planner.state_summary(state)
        self.assertEqual(s["pipe_units"], 2)
        self.assertIsNone(s["corkscrew_units"])


if __name__ == "__main__":
    unittest.main()
