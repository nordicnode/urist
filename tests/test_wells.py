"""Offline tests for the well route (R2-12).

No game needed; live proof is owed (see
proof/wells-water-security/PROOF.md). Enum pins are fixture
values (live-derived 2026-12-04), re-probed at live proof.
"""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import actions, catalog, planner  # noqa: E402
from dfagent_harness.postcondition import verify as check_pc  # noqa: E402
from dfagent_harness.wells import (  # noqa: E402
    next_well_step,
    well_attention_item,
    well_counts,
    well_snapshot_line,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SITE = (95, 95, 175)
SHOPS = {"mason": 11, "carpenter": 12, "mechanic": 13}


def _summary(**kw):
    s = {"has_buildings": True, "has_stocks": True,
         "citizens": 7, "drink": 100, "stone": 5, "wood": 5,
         "blocks_units": 1, "bucket_units": 1, "chain_units": 1,
         "mechanism_units": 1, "buildings": [], "jobs": [],
         "manager_orders": [], "citizen_list": [],
         # Live by_material shape (2026-12-12): iron bars for
         # the chain order, charcoal fuel beside them.
         "by_material": [
             {"material": "INORGANIC:IRON", "units": 2,
              "type": "BAR"},
             {"material": "COAL:CHARCOAL", "units": 2,
              "type": "BAR"}]}
    s.update(kw)
    return s


def _step(s, **kw):
    kw.setdefault("well_site", SITE)
    kw.setdefault("workshops", SHOPS)
    return next_well_step(s, **kw)


class TestPins(unittest.TestCase):
    def test_fixture_pins(self):
        d = json.loads((FIXTURES
                        / "runtime-enums-0.47.05-r8.json")
                       .read_text())
        self.assertEqual(d["building_types"][18], "Well")
        for idx, name in ((81, "ConstructBlocks"),
                          (121, "MakeChain"),
                          (128, "MakeBucket"),
                          (141, "ConstructMechanisms")):
            self.assertEqual(d["job_types"][idx], name)
        self.assertIn("build_well", actions.ACTIONS)
        self.assertEqual(actions.JOB_SPECS["construct_blocks"]
                         ["job_type"], 81)
        self.assertEqual(actions.JOB_SPECS["make_chain"]
                         ["manager_order_only"], "MakeChain")
        self.assertIn("build_well",
                      catalog.describe("build_well")["name"])


class TestCountsAndTrigger(unittest.TestCase):
    def test_existing_well_goes_quiet(self):
        s = _summary(drink=0,
                     buildings=[{"id": 1, "type": "Well"}])
        self.assertFalse(well_counts(s)["needed"])
        self.assertIsNone(_step(s))

    def test_urgent_drink_and_wounded(self):
        self.assertTrue(well_counts(
            _summary(drink=20))["urgent"])
        self.assertFalse(well_counts(
            _summary(drink=21))["urgent"])
        wounded = _summary(
            drink=500,
            citizen_list=[{"id": 1, "wound_count": 2}])
        self.assertTrue(well_counts(wounded)["urgent"])
        self.assertIsNotNone(well_attention_item(wounded))
        self.assertIn("no well", well_snapshot_line(wounded))

    def test_proactive_without_site_waits(self):
        self.assertIsNone(next_well_step(
            _summary(), well_site=None, workshops=SHOPS))

    def test_urgent_without_site_held_named(self):
        step = next_well_step(_summary(drink=0), well_site=None)
        self.assertEqual(step["action"], "log")
        self.assertEqual(step["goal_key"], "well:site:held")
        self.assertEqual(step["priority"], 2)


class TestComponentRoute(unittest.TestCase):
    def test_all_components_builds(self):
        step = _step(_summary())
        self.assertEqual(step["action"], "build_well")
        self.assertEqual(step["kwargs"], {"pos": list(SITE)})
        self.assertEqual(step["priority"], 4)  # proactive

    def test_missing_order_block_bucket_mechanism_chain(self):
        s = _summary(blocks_units=0, bucket_units=0,
                     mechanism_units=0, chain_units=0)
        step = _step(s)
        self.assertEqual(step["kwargs"]["job"],
                         "construct_blocks")
        self.assertEqual(step["kwargs"]["building_id"], 11)
        s["blocks_units"] = 1
        self.assertEqual(_step(s)["kwargs"]["job"],
                         "make_bucket")
        s["bucket_units"] = 1
        self.assertEqual(_step(s)["kwargs"]["job"],
                         "construct_mechanisms")
        s["mechanism_units"] = 1
        step = _step(s)
        self.assertEqual(step["action"],
                         "manager_order_create")
        # The metal must be named: a bare MakeChain order
        # completes vacuously ("unknown material Chain", live
        # 2026-12-12); the iron-named order forged a real chain.
        self.assertEqual(step["kwargs"],
                         {"job_type": "MakeChain", "amount": 1,
                          "ore_token": "IRON"})

    def test_chain_no_metal_bar_held(self):
        s = _summary(chain_units=0, by_material=[
            {"material": "COAL:CHARCOAL", "units": 2,
             "type": "BAR"}])
        step = _step(s)
        self.assertEqual(step["action"], "log")
        self.assertIn("no metal bar", step["decision"])

    def test_bare_makechain_order_refused(self):
        with self.assertRaises(actions._Fail) as ctx:
            actions.manager_order_create(
                None, "MakeChain", amount=1)
        self.assertIn("unknown material Chain",
                      ctx.exception.reason)

    def test_chain_no_manager_held(self):
        step = _step(_summary(chain_units=0), manager=False)
        self.assertEqual(step["action"], "log")
        self.assertIn("no manager", step["decision"])

    def test_in_flight_waits_no_duplicate(self):
        s = _summary(chain_units=0, manager_orders=[
            {"job_type_name": "MakeChain", "amount_left": 1}])
        self.assertIsNone(_step(s))
        s = _summary(blocks_units=0,
                     jobs=[{"type": "ConstructBlocks"}])
        self.assertIsNone(_step(s))

    def test_missing_workshop_builds_or_holds(self):
        s = _summary(blocks_units=0)
        step = _step(s, workshops={}, workshop_site=(90, 90, 175))
        self.assertEqual(step["action"], "build_workshop")
        self.assertEqual(step["kwargs"]["kind"], "mason")
        step = _step(s, workshops={}, workshop_site=None)
        self.assertEqual(step["action"], "log")

    def test_no_raw_material_held(self):
        step = _step(_summary(blocks_units=0, stone=0))
        self.assertEqual(step["action"], "log")
        self.assertIn("no raw material", step["decision"])


class TestMalformed(unittest.TestCase):
    def test_malformed_summaries_never_raise(self):
        bad = [None, [], "x", 3, {"citizens": "7"},
               {"citizens": True, "drink": "0"},
               {"citizens": 7, "drink": -1,
                "blocks_units": True, "bucket_units": -2,
                "chain_units": "1", "mechanism_units": 1.5,
                "buildings": "x", "jobs": [None, 3, {}],
                "manager_orders": [None, {"job_type_name": 3}],
                "citizen_list": [None, {"wound_count": "2"},
                                 {"wound_count": True}]}]
        for s in bad:
            counts = well_counts(s)  # never raises
            self.assertIsInstance(counts, dict)
            step = next_well_step(s, well_site=SITE,
                                  workshops=SHOPS)
            self.assertTrue(step is None
                            or isinstance(step, dict), s)
            well_attention_item(s)
            well_snapshot_line(s)

    def test_unknown_counts_held_not_blind(self):
        s = _summary()
        del s["chain_units"]
        step = _step(s)
        self.assertEqual(step["action"], "log")
        self.assertIn("unknown", step["decision"])

    def test_malformed_site_and_shops(self):
        for site in ([1, 2], [1, 2, True], "95,95,175", 7):
            step = next_well_step(_summary(drink=0),
                                  well_site=site)
            self.assertEqual(step["goal_key"], "well:site:held")
        step = _step(_summary(blocks_units=0),
                     workshops={"mason": "11"},
                     workshop_site="bad")
        self.assertEqual(step["action"], "log")

    def test_missing_sections_abstain(self):
        self.assertIsNone(_step(_summary(has_buildings=False)))
        self.assertIsNone(_step(_summary(has_stocks=False)))


class TestBuildWellAction(unittest.TestCase):
    def _run(self, site=None, accessible=None):
        site = site or {"ok": True, "free": True,
                        "water_z": 170, "water_depth": 5}
        accessible = accessible or {}
        calls = []

        def fake_helper(client, name, params, timeout=None):
            calls.append((name, params))
            if name == "probe_well_site.lua":
                return site
            have = accessible.get(params["item_type"], 1)
            return {"ok": True, "accessible": have,
                    "mat_type": 0, "mat_index": 3}

        placed = {"id": 42, "type": "Well",
                  "center": list(SITE)}
        with mock.patch.object(actions, "_run_helper",
                               fake_helper), \
                mock.patch.object(
                    actions, "_helper_or_fail",
                    return_value={"ok": True, "id": 42}), \
                mock.patch.object(
                    actions, "_read_section",
                    return_value={"count": 1, "list": [placed]}), \
                mock.patch.object(
                    actions, "_wait_construction",
                    return_value={"building": placed}):
            try:
                result = actions.build_well(None, tuple(SITE))
            except actions._Fail as exc:
                result = actions.ActionResult(
                    ok=False, action="build_well", before={},
                    after={}, reason=exc.reason,
                    error_kind=exc.kind, took_ms=0, detail={})
        return result, calls

    def test_build_well_ok(self):
        result, calls = self._run()
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.detail["water_depth"], 5)
        probed = [c[1]["item_type"] for c in calls
                  if c[0] == "probe_material.lua"]
        self.assertEqual(probed, ["BLOCKS", "BUCKET", "CHAIN",
                                  "TRAPPARTS"])

    def test_bad_site_refused_named(self):
        result, _ = self._run(site={
            "ok": True, "free": False,
            "problems": ["column blocked at z=174 (FLOOR)"]})
        self.assertFalse(result.ok)
        self.assertIn("column blocked", result.reason)

    def test_missing_component_names_fix(self):
        result, _ = self._run(accessible={"CHAIN": 0})
        self.assertFalse(result.ok)
        self.assertIn("MakeChain", result.reason)

    def test_malformed_pos_refused(self):
        for pos in ([1, 2], [1, 2, True], "x", None):
            with self.assertRaises(actions._Fail):
                actions.build_well(None, pos)


class TestPostconditionAndPlanner(unittest.TestCase):
    def test_postcondition_new_well(self):
        before = {"buildings": {"list": []}}
        after = {"buildings": {"list": [
            {"id": 42, "type": "Well", "center": list(SITE)}]}}
        v = check_pc("build_well", {"pos": list(SITE)},
                     before, after)
        self.assertEqual(v.outcome, "pass", v)
        v = check_pc("build_well", {"pos": [1, 2, 3]},
                     before, after)
        self.assertNotEqual(v.outcome, "pass")

    def test_summary_keys_unknown_discipline(self):
        state = {"stocks": {"blocks_units": 2,
                            "bucket_units": True,
                            "chain_units": -1},
                 "buildings": {"list": []}, "units": {},
                 "jobs": {}, "items": {}, "status": {}}
        s = planner.state_summary(state)
        self.assertEqual(s["blocks_units"], 2)
        self.assertIsNone(s["bucket_units"])
        self.assertIsNone(s["chain_units"])
        self.assertIsNone(s["mechanism_units"])


class TestWellLuaLiveFixes(unittest.TestCase):
    """Static pins for the 2026-12-12 live-proof fixes (no Lua
    interpreter offline; execution proof is the scratch run in
    proof/wells-water-security/PROOF.md)."""

    def _lua(self, name):
        return (Path(__file__).resolve().parent.parent / "src"
                / "dfagent_harness" / "lua" / name).read_text()

    def test_probe_material_excludes_forbidden_and_full_bucket(
            self):
        lua = self._lua("probe_material.lua")
        # Both loose chains forbidden read accessible=2 live and
        # build_well placed an unbuildable well; a lye bucket
        # read accessible=1 while stocks bucket_units read 0.
        self.assertIn("it.flags.forbid", lua)
        self.assertIn("df.item_type.BUCKET", lua)
        self.assertIn("getContainedItems", lua)

    def test_stocks_well_counts_exclude_forbidden(self):
        lua = self._lua("stocks.lua")
        # Since stocks-forbidden-audit the forbid exclusion
        # is the shared usable() guard around both counts.
        self.assertIn("local function usable(it, perishable)", lua)
        self.assertIn("if t == df.item_type.BLOCKS then", lua)
        self.assertIn("if not it.flags.in_job then", lua)

    def test_probe_well_site_names_shallow_water(self):
        lua = self._lua("probe_well_site.lua")
        # A 2/7 pit refused only as "column blocked WALL"
        # before the fix, hiding the shallow-water cause.
        self.assertIn("water below is only", lua)
        self.assertIn("shallow_note()", lua)


if __name__ == "__main__":
    unittest.main()
