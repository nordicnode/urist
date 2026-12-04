"""Offline tests for levers.py (lever deep-dive track).

Pure logic over fabricated observe states: no game, no daemon, no
RPC. The state builders below mirror the shapes buildings.lua
emits today plus the trap read-back INTEGRATION.md asks it to add
(see the module docstring for the field contract).
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

_LUA_DIR = (Path(__file__).resolve().parent.parent / "src"
            / "dfagent_harness" / "lua")

from dfagent_harness.levers import (
    LINK_JOB_ROUTE,
    LINK_JOB_TYPE,
    LINK_JOB_TYPE_ID,
    LINKABLE_TARGET_TYPES,
    MECHANISMS_PER_LEVER,
    MECHANISMS_PER_LINK,
    READBACK_SPEC,
    describe_lever,
    describe_lever_for_model,
    lever_snapshot_lines,
    lever_state,
    link_job_spec,
    linked_targets,
    mechanism_needs,
    plan_link,
    plan_pull,
    rec_links_unknown,
    target_behavior,
    verify_link_readback,
)


def _lever(**over):
    rec = {
        "id": 12,
        "type": "Trap",
        "trap_type": "Lever",
        "state": 0,
        "name": "Main Gate",
        "center": [34, 23, 174],
        "jobs": [],
        "linked_mechanisms": [],
    }
    rec.update(over)
    return rec


def _target(**over):
    rec = {"id": 41, "type": "Floodgate"}
    rec.update(over)
    return rec


def _state_with_levers(levers):
    return {"buildings": {"list": levers}}


class TestLeverState(unittest.TestCase):
    def test_off(self):
        self.assertEqual(lever_state(_lever(state=0))["state"], "off")

    def test_on(self):
        self.assertEqual(lever_state(_lever(state=1))["state"], "on")

    def test_unknown_when_absent(self):
        rec = _lever()
        del rec["state"]
        got = lever_state(rec)
        self.assertEqual(got["state"], "unknown")
        self.assertIn("buildings.lua", got["detail"])

    def test_bad_state_raises(self):
        with self.assertRaises(ValueError):
            lever_state(_lever(state=2))

    def test_non_mapping_raises(self):
        for bad in (None, [], "lever", 12):
            with self.assertRaises(ValueError, msg=repr(bad)):
                lever_state(bad)


class TestLinkedTargets(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(linked_targets(_lever()), [])

    def test_absent_means_empty_here(self):
        rec = _lever()
        del rec["linked_mechanisms"]
        self.assertEqual(linked_targets(rec), [])

    def test_entries(self):
        rec = _lever(linked_mechanisms=[
            {"target_id": 41, "target_type": "Floodgate",
             "target_state": "closed"},
            {"target_id": 55, "target_type": "Bridge",
             "target_state": "normal"},
        ])
        got = linked_targets(rec)
        self.assertEqual(len(got), 2)
        self.assertEqual(got[0]["target_id"], 41)
        self.assertEqual(got[1]["target_state"], "normal")

    def test_entry_without_target_id_raises(self):
        rec = _lever(linked_mechanisms=[{"target_type": "Door"}])
        with self.assertRaises(ValueError):
            linked_targets(rec)

    def test_non_list_raises(self):
        with self.assertRaises(ValueError):
            linked_targets(_lever(linked_mechanisms="nope"))


class TestDescribeLever(unittest.TestCase):
    def test_full_record(self):
        rec = _lever(linked_mechanisms=[
            {"target_id": 41, "target_type": "Floodgate",
             "target_state": "closed"},
        ])
        got = describe_lever(rec)
        self.assertEqual(got["id"], 12)
        self.assertEqual(got["name"], "Main Gate")
        self.assertEqual(got["pos"], [34, 23, 174])
        self.assertEqual(got["state"], "off")
        self.assertFalse(got["pending_pull"])
        self.assertEqual(len(got["links"]), 1)
        self.assertEqual(got["unknown"], [])

    def test_pending_pull(self):
        rec = _lever(jobs=[{"type": "PullLever"}])
        self.assertTrue(describe_lever(rec)["pending_pull"])

    def test_jobs_count_is_not_a_pending_pull(self):
        # buildings.lua emits a job COUNT, not job records: a
        # count cannot say whether a PullLever job is among
        # them, so pending_pull stays False and the count is
        # named in unknown instead of raising (the old code
        # raised ValueError on an int jobs field).
        rec = _lever(jobs=2)
        got = describe_lever(rec)
        self.assertFalse(got["pending_pull"])
        self.assertTrue(any("pending_pull" in u
                            for u in got["unknown"]))

    def test_jobs_count_zero_is_clean(self):
        rec = _lever(jobs=0)
        got = describe_lever(rec)
        self.assertFalse(got["pending_pull"])
        self.assertEqual(got["unknown"], [])

    def test_other_jobs_do_not_count(self):
        rec = _lever(jobs=[{"type": "ConstructBuilding"}])
        self.assertFalse(describe_lever(rec)["pending_pull"])

    def test_unknown_fields_named(self):
        rec = _lever()
        del rec["state"]
        del rec["linked_mechanisms"]
        del rec["trap_type"]
        got = describe_lever(rec)
        self.assertEqual(got["state"], "unknown")
        self.assertTrue(any("trap_type" in u for u in got["unknown"]))
        self.assertTrue(any("state" in u for u in got["unknown"]))
        self.assertTrue(any("links" in u for u in got["unknown"]))

    def test_non_trap_raises(self):
        with self.assertRaises(ValueError):
            describe_lever(_lever(type="Door"))

    def test_non_lever_trap_raises(self):
        with self.assertRaises(ValueError):
            describe_lever(_lever(trap_type="WeaponTrap"))

    def test_non_str_name_raises(self):
        with self.assertRaises(ValueError):
            describe_lever(_lever(name=12))

    def test_bad_center_raises(self):
        with self.assertRaises(ValueError):
            describe_lever(_lever(center=[1, 2]))

    def test_model_line(self):
        rec = _lever(linked_mechanisms=[
            {"target_id": 41, "target_type": "Floodgate",
             "target_state": "closed"},
            {"target_id": 55, "target_type": "Bridge",
             "target_state": "normal"},
        ])
        line = describe_lever_for_model(rec)
        self.assertIn("Lever bldg_12", line)
        self.assertIn("'Main Gate'", line)
        self.assertIn("state off", line)
        self.assertIn("Floodgate bldg_41 (closed)", line)
        self.assertIn("Bridge bldg_55 (normal)", line)

    def test_model_line_unknown(self):
        rec = _lever()
        del rec["state"]
        del rec["linked_mechanisms"]
        line = describe_lever_for_model(rec)
        self.assertIn("state unknown", line)
        self.assertIn("links unknown", line)


class TestTargetBehavior(unittest.TestCase):
    def test_every_linkable_type_has_behavior(self):
        for ttype in LINKABLE_TARGET_TYPES:
            if ttype == "Trap":
                continue
            got = target_behavior({"type": ttype})
            self.assertTrue(got["ok"], ttype)
            self.assertIn("delay_steps", got)

    def test_door_instant_reversible(self):
        got = target_behavior({"type": "Door"})
        self.assertEqual(got["delay_steps"], 0)
        self.assertEqual(got["on"], "opens")
        self.assertTrue(got["reversible"])
        self.assertFalse(got["one_shot"])

    def test_floodgate_delay_100(self):
        got = target_behavior({"type": "Floodgate"})
        self.assertEqual(got["delay_steps"], 100)

    def test_bridge_delay_100(self):
        got = target_behavior({"type": "Bridge"})
        self.assertEqual(got["delay_steps"], 100)
        self.assertEqual(got["on"], "raises or retracts")

    def test_gear_assembly_toggles(self):
        got = target_behavior({"type": "GearAssembly"})
        self.assertTrue(got["toggles"])
        self.assertEqual(got["on"], "toggles")
        self.assertEqual(got["off"], "toggles")

    def test_support_one_shot(self):
        got = target_behavior({"type": "Support"})
        self.assertTrue(got["one_shot"])
        self.assertFalse(got["reversible"])

    def test_cage_one_shot(self):
        got = target_behavior({"type": "Cage"})
        self.assertTrue(got["one_shot"])

    def test_unlinkable_type_refused(self):
        got = target_behavior({"type": "Workshop"})
        self.assertFalse(got["ok"])
        self.assertIn("not linkable", got["reason"])

    def test_trap_self_triggered_needs_no_link(self):
        for trap_type in ("StoneFallTrap", "WeaponTrap", "CageTrap"):
            got = target_behavior(
                {"type": "Trap", "trap_type": trap_type})
            self.assertTrue(got["ok"], trap_type)
            self.assertFalse(got["needs_link"])

    def test_trap_without_trap_type_refused(self):
        got = target_behavior({"type": "Trap"})
        self.assertFalse(got["ok"])
        self.assertIn("trap_type", got["reason"])

    def test_trap_unknown_type_refused(self):
        got = target_behavior(
            {"type": "Trap", "trap_type": "SpearTrap"})
        self.assertFalse(got["ok"])
        self.assertIn("UNVERIFIED", got["reason"])

    def test_no_type_raises(self):
        with self.assertRaises(ValueError):
            target_behavior({})

    def test_non_mapping_raises(self):
        with self.assertRaises(ValueError):
            target_behavior("Door")


class TestPlanPull(unittest.TestCase):
    def test_reversible_pull_ok(self):
        lev = _lever(linked_mechanisms=[
            {"target_id": 41, "target_type": "Floodgate",
             "target_state": "closed"},
        ])
        got = plan_pull(lev)
        self.assertTrue(got["ok"])
        self.assertEqual(got["steps"][0]["action"], "pull_lever")
        self.assertEqual(got["steps"][0]["job"], "PullLever")
        self.assertEqual(got["steps"][0]["labor"], "PULL_LEVER")
        self.assertTrue(any("100 steps" in w for w in got["warnings"]))
        # The wiring exists now (pull_lever JOB_SPECS entry +
        # queue_job + act_job.lua do_now): nothing is left to
        # wire, so wiring_needed is empty.
        self.assertEqual(got["wiring_needed"], [])

    def test_door_pull_no_delay_warning(self):
        lev = _lever(linked_mechanisms=[
            {"target_id": 7, "target_type": "Door",
             "target_state": "closed"},
        ])
        got = plan_pull(lev)
        self.assertTrue(got["ok"])
        self.assertFalse(any("steps" in w for w in got["warnings"]))

    def test_gear_toggle_warning(self):
        lev = _lever(linked_mechanisms=[
            {"target_id": 9, "target_type": "GearAssembly",
             "target_state": None},
        ])
        got = plan_pull(lev)
        self.assertTrue(got["ok"])
        self.assertTrue(any("TOGGLES" in w for w in got["warnings"]))

    def test_one_shot_refused_without_confirmation(self):
        lev = _lever(linked_mechanisms=[
            {"target_id": 21, "target_type": "Support",
             "target_state": None},
        ])
        got = plan_pull(lev)
        self.assertFalse(got["ok"])
        self.assertEqual(got["steps"], [])
        self.assertIn("destroys", got["decision"])
        self.assertIn("Support bldg_21", got["decision"])

    def test_one_shot_ok_when_confirmed(self):
        lev = _lever(linked_mechanisms=[
            {"target_id": 21, "target_type": "Support",
             "target_state": None},
        ])
        got = plan_pull(lev, confirmed=True)
        self.assertTrue(got["ok"])

    def test_cage_one_shot_refused(self):
        lev = _lever(linked_mechanisms=[
            {"target_id": 22, "target_type": "Cage",
             "target_state": None},
        ])
        got = plan_pull(lev)
        self.assertFalse(got["ok"])
        self.assertIn("Cage bldg_22", got["decision"])

    def test_pending_pull_refused(self):
        lev = _lever(jobs=[{"type": "PullLever"}],
                     linked_mechanisms=[
                         {"target_id": 41, "target_type": "Floodgate",
                          "target_state": "closed"},
                     ])
        got = plan_pull(lev)
        self.assertFalse(got["ok"])
        self.assertIn("already pending", got["reason"])

    def test_unlinked_without_purpose_refused(self):
        got = plan_pull(_lever())
        self.assertFalse(got["ok"])
        self.assertIn("links to nothing", got["reason"])
        self.assertIn("purpose", got["fix"])

    def test_unlinked_with_purpose_ok_with_warning(self):
        got = plan_pull(_lever(), purpose="move a dwarf to the lever")
        self.assertTrue(got["ok"])
        self.assertTrue(any("links to nothing" in w
                            for w in got["warnings"]))

    def test_links_unknown_warns(self):
        rec = _lever()
        del rec["linked_mechanisms"]
        got = plan_pull(rec, purpose="move a dwarf")
        self.assertTrue(got["ok"])
        self.assertTrue(any("links unknown" in w
                            for w in got["warnings"]))

    def test_lever_identity_unverified(self):
        rec = _lever()
        del rec["trap_type"]
        got = plan_pull(rec)
        self.assertFalse(got["ok"])
        self.assertIn("identity unverified", got["reason"])

    def test_non_lever_raises(self):
        with self.assertRaises(ValueError):
            plan_pull(_lever(trap_type="WeaponTrap"))

    def test_non_trap_raises(self):
        with self.assertRaises(ValueError):
            plan_pull(_lever(type="Door"))

    def test_multi_lever_conflict_warns(self):
        me = _lever(id=12, state=0, linked_mechanisms=[
            {"target_id": 41, "target_type": "Floodgate",
             "target_state": "closed"},
        ])
        other = _lever(id=13, state=1, linked_mechanisms=[
            {"target_id": 41, "target_type": "Floodgate",
             "target_state": "closed"},
        ])
        got = plan_pull(me, state=_state_with_levers([me, other]))
        self.assertTrue(got["ok"])
        self.assertTrue(any("pulled twice" in w
                            for w in got["warnings"]))

    def test_multi_lever_agreeing_no_warning(self):
        me = _lever(id=12, state=0, linked_mechanisms=[
            {"target_id": 41, "target_type": "Floodgate",
             "target_state": "closed"},
        ])
        other = _lever(id=13, state=0, linked_mechanisms=[
            {"target_id": 41, "target_type": "Floodgate",
             "target_state": "closed"},
        ])
        got = plan_pull(me, state=_state_with_levers([me, other]))
        self.assertTrue(got["ok"])
        self.assertFalse(any("pulled twice" in w
                             for w in got["warnings"]))

    def test_trap_link_unknown_warns(self):
        lev = _lever(linked_mechanisms=[
            {"target_id": 30, "target_type": "Trap",
             "target_state": None},
        ])
        got = plan_pull(lev)
        self.assertTrue(got["ok"])
        self.assertTrue(any("no trap_type" in w
                            for w in got["warnings"]))

    def test_non_str_purpose_raises(self):
        with self.assertRaises(ValueError):
            plan_pull(_lever(), purpose=12)

    def test_non_bool_confirmed_raises(self):
        with self.assertRaises(ValueError):
            plan_pull(_lever(), confirmed="yes")


class TestPlanLink(unittest.TestCase):
    def test_valid_plan_creates_job_steps(self):
        # Lever-wiring (probe PASSED 2026-11-30, job 1301): the
        # route is proven, so plan_link returns the job-creation
        # steps — one link_lever action per target, each carrying
        # its link_job_spec — instead of a blocked step.
        # fake_linking is the read-back spec only, never a route.
        got = plan_link(_lever(), [_target()],
                        mechanism_ids=[101, 102])
        self.assertTrue(got["ok"])
        self.assertEqual(len(got["steps"]), 1)
        step = got["steps"][0]
        self.assertFalse(step["blocked"])
        self.assertEqual(step["action"], "link_lever")
        self.assertEqual(step["kwargs"], {
            "lever_id": 12, "target_id": 41,
            "mechanism_ids": [101, 102]})
        self.assertEqual(step["mechanisms_needed"], 2)
        self.assertEqual(step["labor"], "MECHANIC")
        self.assertEqual(step["spec"],
                         link_job_spec(12, 41, [101, 102]))
        self.assertIn("LinkBuildingToTrigger", step["detail"])
        self.assertIn("never a construction route",
                      step["detail"])
        self.assertEqual(got["mechanisms_needed"], 2)
        self.assertEqual(got["route"], LINK_JOB_ROUTE)
        self.assertIn("PROVEN", got["route"]["status"])
        self.assertEqual(got["readback_spec"], READBACK_SPEC)
        self.assertIn("never the construction route",
                      got["readback_spec"]["note"])
        self.assertNotIn("reason", got)
        self.assertNotIn("fix", got)

    def test_no_mechanism_ids_is_refused_not_probe_blocked(self):
        # Without mechanism ids the plan cannot create the jobs
        # — but the refusal is about the missing input, not the
        # probe: "blocked until the probe passes" must not
        # appear anywhere in the plan.
        got = plan_link(_lever(), [_target()])
        self.assertFalse(got["ok"])
        self.assertEqual(len(got["steps"]), 1)
        step = got["steps"][0]
        self.assertTrue(step["blocked"])
        self.assertEqual(step["action"], "link_lever")
        self.assertIsNone(step["kwargs"]["mechanism_ids"])
        self.assertIn("mechanism", got["reason"])
        self.assertIn("mechanism_ids", got["fix"])
        self.assertNotIn("probe", got["reason"])
        self.assertNotIn("probe", got["fix"])
        self.assertNotIn("UNVERIFIED", str(got))

    def test_two_targets_need_four_mechanisms(self):
        got = plan_link(_lever(), [_target(id=41),
                                   _target(id=42, type="Door")],
                        mechanism_ids=[101, 102, 103, 104])
        self.assertTrue(got["ok"])
        self.assertEqual(got["mechanisms_needed"], 4)
        self.assertEqual(len(got["steps"]), 2)
        self.assertEqual(got["steps"][0]["kwargs"]["target_id"], 41)
        self.assertEqual(got["steps"][1]["kwargs"]["target_id"], 42)
        self.assertEqual(
            got["steps"][0]["kwargs"]["mechanism_ids"], [101, 102])
        self.assertEqual(
            got["steps"][1]["kwargs"]["mechanism_ids"], [103, 104])

    def test_wrong_mechanism_count_raises(self):
        with self.assertRaises(ValueError):
            plan_link(_lever(), [_target()], mechanism_ids=[101])
        with self.assertRaises(ValueError):
            plan_link(_lever(), [_target()],
                      mechanism_ids=[101, 102, 103])

    def test_duplicate_mechanism_ids_raise(self):
        with self.assertRaises(ValueError):
            plan_link(_lever(), [_target()],
                      mechanism_ids=[101, 101])
        with self.assertRaises(ValueError):
            plan_link(_lever(), [_target(id=41),
                                 _target(id=42, type="Door")],
                      mechanism_ids=[101, 102, 102, 104])

    def test_non_int_mechanism_ids_raise(self):
        with self.assertRaises(ValueError):
            plan_link(_lever(), [_target()],
                      mechanism_ids=[101, "102"])
        with self.assertRaises(ValueError):
            plan_link(_lever(), [_target()], mechanism_ids="101,102")

    def test_no_targets_refused(self):
        got = plan_link(_lever(), [])
        self.assertFalse(got["ok"])
        self.assertIn("no link targets", got["reason"])

    def test_bad_target_type_refused(self):
        got = plan_link(_lever(), [_target(type="Workshop")])
        self.assertFalse(got["ok"])
        self.assertIn("not linkable", got["reason"])

    def test_self_triggered_trap_noted(self):
        got = plan_link(
            _lever(),
            [_target(type="Trap", trap_type="CageTrap")])
        self.assertFalse(got["ok"])  # no mechanism ids supplied
        self.assertTrue(any("self-triggered" in n
                            for n in got["notes"]))

    def test_trap_without_trap_type_refused(self):
        got = plan_link(_lever(), [_target(type="Trap")])
        self.assertFalse(got["ok"])
        self.assertIn("trap_type", got["reason"])

    def test_lever_identity_unverified(self):
        rec = _lever()
        del rec["trap_type"]
        got = plan_link(rec, [_target()])
        self.assertFalse(got["ok"])
        self.assertIn("identity unverified", got["reason"])

    def test_non_lever_raises(self):
        with self.assertRaises(ValueError):
            plan_link(_lever(trap_type="WeaponTrap"), [_target()])

    def test_non_trap_raises(self):
        with self.assertRaises(ValueError):
            plan_link(_lever(type="Door"), [_target()])

    def test_non_list_targets_raises(self):
        with self.assertRaises(ValueError):
            plan_link(_lever(), _target())

    def test_link_job_route_table(self):
        # One route, not two: fake_linking is the read-back
        # spec, not a route (LEVER-1). The route is PROVEN live
        # 2026-11-30 (job 1301); the id is the LIVE enum id 148
        # — and the re-derived fixture (2026-12-04) now says
        # 148 too (gap VG-19's fixture half, closed by the
        # re-derivation).
        self.assertEqual(LINK_JOB_ROUTE["route"],
                         "LinkBuildingToTrigger job")
        self.assertEqual(LINK_JOB_ROUTE["job_type"],
                         LINK_JOB_TYPE)
        self.assertEqual(LINK_JOB_ROUTE["job_type_id"], 148)
        self.assertEqual(LINK_JOB_TYPE_ID, 148)
        self.assertIn("PROVEN", LINK_JOB_ROUTE["status"])
        self.assertIn("1301", LINK_JOB_ROUTE["status"])
        self.assertEqual(READBACK_SPEC["name"],
                         "fake_linking end state (read-back spec "
                         "only)")
        self.assertEqual(len(READBACK_SPEC["checks"]), 4)


def _linked_state(door_flag=True):
    """A lever + Door pair in the probe_link.lua output shape,
    linked per READBACK_SPEC: mechanism 101 (LinkToTarget) in
    the lever with a BUILDING_TRIGGERTARGET ref to the Door
    (id 41); mechanism 102 (LinkToTrigger) in the Door with a
    BUILDING_TRIGGER ref to the lever (id 12) and in the
    lever's linked_mechanisms."""
    lever = {
        "id": 12,
        "type": "Trap",
        "trap_type": "Lever",
        "linked_mechanisms": [{"item_id": 102,
                               "item_type": "TRAPPARTS"}],
        "contained_items": [{
            "item_id": 101,
            "item_type": "TRAPPARTS",
            "refs": [{"ref_type": "BUILDING_TRIGGERTARGET",
                      "building_id": 41}],
        }],
    }
    target = {
        "id": 41,
        "type": "Door",
        "contained_items": [{
            "item_id": 102,
            "item_type": "TRAPPARTS",
            "refs": [{"ref_type": "BUILDING_TRIGGER",
                      "building_id": 12}],
        }],
        "door_flags_operated_by_mechanisms": door_flag,
    }
    return lever, target


class TestLinkJobSpec(unittest.TestCase):
    def test_valid_spec(self):
        spec = link_job_spec(12, 41, [101, 102])
        self.assertEqual(spec["job_type"],
                         "LinkBuildingToTrigger")
        # 148 is the LIVE id (verified 2026-11-30); the fixture
        # agrees since the 2026-12-04 re-derivation (gap VG-19's
        # fixture half).
        self.assertEqual(spec["job_type_id"], 148)
        self.assertEqual(spec["building_id"], 12)
        self.assertEqual(spec["triggertarget_id"], 41)
        self.assertEqual(spec["labor"], "MECHANIC")
        self.assertEqual(spec["general_refs"], [
            {"ref": "BUILDING_HOLDER", "building_id": 12},
            {"ref": "BUILDING_TRIGGERTARGET",
             "building_id": 41},
        ])

    def test_role_mapping_is_advforts_not_the_intuitive_one(self):
        # The mapping looks backwards and is NOT a bug: the
        # LinkToTarget item ends up IN THE LEVER (its
        # TRIGGERTARGET ref points at the target); the
        # LinkToTrigger item ends up IN THE TARGET (its TRIGGER
        # ref points at the lever). See link_job_spec.
        spec = link_job_spec(12, 41, [101, 102])
        target_item, trigger_item = spec["job_items"]
        self.assertEqual(target_item["role"], "LinkToTarget")
        self.assertEqual(target_item["mechanism_id"], 101)
        self.assertEqual(target_item["ends_up"], "lever")
        self.assertEqual(target_item["ref"],
                         "BUILDING_TRIGGERTARGET")
        self.assertEqual(target_item["job_item_idx"], 0)
        self.assertEqual(trigger_item["role"], "LinkToTrigger")
        self.assertEqual(trigger_item["mechanism_id"], 102)
        self.assertEqual(trigger_item["ends_up"], "target")
        self.assertEqual(trigger_item["ref"], "BUILDING_TRIGGER")
        self.assertEqual(trigger_item["job_item_idx"], 1)
        for item in spec["job_items"]:
            self.assertEqual(item["item_type"], "TRAPPARTS")
            self.assertEqual(item["quantity"], 1)

    def test_malformed_raises(self):
        # (lever_id, target_id, mechanism_ids) — each bad
        # value must raise, loudly, at the call.
        bad = [
            ("12", 41, [101, 102]),
            (12.0, 41, [101, 102]),
            (True, 41, [101, 102]),
            (None, 41, [101, 102]),
            (12, "41", [101, 102]),
            (12, 12, [101, 102]),
            (12, 41, [101]),
            (12, 41, [101, 102, 103]),
            (12, 41, [101, 101]),
            (12, 41, [101, "102"]),
            (12, 41, [True, 102]),
            (12, 41, "101,102"),
            (12, 41, None),
        ]
        for lever_id, target_id, mechs in bad:
            with self.assertRaises(ValueError,
                                   msg=repr((lever_id,
                                             target_id, mechs))):
                link_job_spec(lever_id, target_id, mechs)


class TestVerifyLinkReadback(unittest.TestCase):
    def test_fully_linked_door(self):
        lever, target = _linked_state()
        got = verify_link_readback(lever, target, [101, 102])
        self.assertTrue(got["linked"])
        self.assertEqual(got["unknown"], [])
        self.assertTrue(all(c["ok"] for c in got["checks"]))
        self.assertEqual(len(got["checks"]), 4)

    def test_non_door_target_skips_door_flag(self):
        lever, target = _linked_state()
        target["type"] = "Floodgate"
        del target["door_flags_operated_by_mechanisms"]
        got = verify_link_readback(lever, target, [101, 102])
        self.assertTrue(got["linked"])
        door = [c for c in got["checks"]
                if "operated_by_mechanisms" in c["name"]][0]
        self.assertIsNone(door["ok"])
        self.assertFalse(door["applicable"])
        self.assertTrue(all(c["applicable"] for c in got["checks"]
                            if c is not door))

    def test_missing_trigger_ref_fails(self):
        lever, target = _linked_state()
        target["contained_items"][0]["refs"] = []
        got = verify_link_readback(lever, target, [101, 102])
        self.assertFalse(got["linked"])
        failed = [c for c in got["checks"]
                  if c["ok"] is False]
        self.assertEqual(len(failed), 1)
        self.assertIn("BUILDING_TRIGGER", failed[0]["name"])

    def test_ref_to_wrong_building_fails(self):
        lever, target = _linked_state()
        target["contained_items"][0]["refs"] = [
            {"ref_type": "BUILDING_TRIGGER", "building_id": 99}]
        got = verify_link_readback(lever, target, [101, 102])
        self.assertFalse(got["linked"])

    def test_mechanism_not_in_linked_mechanisms_fails(self):
        lever, target = _linked_state()
        lever["linked_mechanisms"] = []
        got = verify_link_readback(lever, target, [101, 102])
        self.assertFalse(got["linked"])

    def test_door_flag_clear_fails(self):
        lever, target = _linked_state(door_flag=False)
        got = verify_link_readback(lever, target, [101, 102])
        self.assertFalse(got["linked"])
        failed = [c for c in got["checks"]
                  if c["ok"] is False]
        self.assertEqual(len(failed), 1)
        self.assertIn("operated_by_mechanisms",
                      failed[0]["name"])

    def test_missing_fields_are_unknown_not_failed(self):
        # A read-back that has not landed must not read as
        # "unlinked": every missing field is unknown, and
        # linked is False only because nothing is proven.
        lever = {"id": 12, "type": "Trap"}
        target = {"id": 41, "type": "Door"}
        got = verify_link_readback(lever, target, [101, 102])
        self.assertFalse(got["linked"])
        self.assertTrue(all(c["ok"] is None
                            for c in got["checks"]))
        self.assertIn("linked_mechanisms", got["unknown"])
        self.assertIn("lever contained_items", got["unknown"])
        self.assertIn("target contained_items", got["unknown"])
        self.assertIn("door_flags_operated_by_mechanisms",
                      got["unknown"])

    def test_refs_unread_is_unknown_with_full_detail(self):
        # Regression (self-review, LEVER-1): when the mechanism
        # is present but its refs list is absent, the check is
        # unknown — and the detail must still name the mechanism
        # (the old nested ternary dropped the prefix).
        lever, target = _linked_state()
        del lever["contained_items"][0]["refs"]
        del target["contained_items"][0]["refs"]
        got = verify_link_readback(lever, target, [101, 102])
        self.assertFalse(got["linked"])
        self.assertIn("lever mechanism refs", got["unknown"])
        self.assertIn("target mechanism refs", got["unknown"])
        for check in got["checks"]:
            if check["ok"] is None and "ref" in check["name"]:
                self.assertIn("101" if "TRIGGERTARGET" in check["name"]
                              else "102", check["detail"])

    def test_malformed_raises(self):
        lever, target = _linked_state()
        bad = [
            ("not a dict", target, [101, 102]),
            (lever, "not a dict", [101, 102]),
            (lever, target, [101]),
            (lever, target, [101, 101]),
            (lever, target, [101, "102"]),
            (lever, target, None),
            ({"type": "Trap"}, target, [101, 102]),
        ]
        for lev, tgt, mechs in bad:
            with self.assertRaises(ValueError,
                                   msg=repr((lev, tgt, mechs))):
                verify_link_readback(lev, tgt, mechs)

    def test_non_bool_door_flag_raises(self):
        lever, target = _linked_state()
        target["door_flags_operated_by_mechanisms"] = "yes"
        with self.assertRaises(ValueError):
            verify_link_readback(lever, target, [101, 102])


class TestLinkLuaHelpers(unittest.TestCase):
    """Source guards on the real Lua helpers: the job route
    must stay a job route. If a future edit reintroduces
    moveToBuilding / fake_linking into act_link_lever.lua,
    this fails — the construction route is the job, and the
    read-back is only ever read."""

    def test_act_link_lever_shape(self):
        src = (_LUA_DIR / "act_link_lever.lua").read_text()
        self.assertIn("df.job_type.LinkBuildingToTrigger", src)
        self.assertIn("df.job_item_ref.T_role.LinkToTarget", src)
        self.assertIn("df.job_item_ref.T_role.LinkToTrigger",
                      src)
        self.assertIn("general_ref_building_holderst", src)
        self.assertIn("general_ref_building_triggertargetst",
                      src)
        self.assertIn("dfhack.job.linkIntoWorld(job, true)", src)
        self.assertIn("dfhack.job.getHolder(job)", src)
        self.assertIn("has no BUILDING_HOLDER ref", src)
        self.assertIn("TRAPPARTS", src)
        self.assertNotIn("moveToBuilding", src)
        self.assertNotIn("fake_linking", src)

    def test_probe_link_shape(self):
        src = (_LUA_DIR / "probe_link.lua").read_text()
        self.assertIn("linked_mechanisms", src)
        self.assertIn("contained_items", src)
        self.assertIn("door_flags.operated_by_mechanisms", src)
        self.assertNotIn("moveToBuilding", src)
        self.assertNotIn("LinkBuildingToTrigger", src)

    def test_act_link_lever_uses_getType_not_rtti(self):
        # Regression (live probe, 2026-11-30): DFHack
        # 0.47.05-r8 does NOT expose _rtti_classname on
        # building_trapst — the link call failed live with
        # "Cannot read field building_trapst._rtti_classname:
        # not found". The guard must use getType(), which
        # reads Trap/Lever live (lever building 10). The old
        # form fails this test; the new form passes it.
        src = (_LUA_DIR / "act_link_lever.lua").read_text()
        self.assertNotIn("_rtti_classname", src)
        self.assertIn("lever:getType() ~= df.building_type.Trap",
                      src)
        self.assertIn("is not a trap building", src)
        self.assertIn("lever:getSubtype() ~= df.trap_type.Lever",
                      src)

    def test_probe_link_uses_general_ref_type_not_rtti(self):
        # Same live failure, latent in the read-back: refs_of
        # would fail the same way once refs exist. Live, item
        # #6939 (the mechanism built into lever 10) has 1 ref
        # reading BUILDING_HOLDER via
        # df.general_ref_type[ref:getType()].
        src = (_LUA_DIR / "probe_link.lua").read_text()
        self.assertNotIn("_rtti_classname", src)
        self.assertIn("df.general_ref_type[ref:getType()]", src)
        self.assertIn(
            "dfh_try(function() return ref.building_id end, nil)",
            src)

    def test_no_lua_helper_uses_rtti_classname(self):
        # The same latent failure could hide in any helper:
        # live DFHack 0.47.05-r8 does not expose
        # _rtti_classname, so no helper may read it.
        for path in sorted(_LUA_DIR.glob("*.lua")):
            self.assertNotIn("_rtti_classname",
                             path.read_text(), path.name)


class TestMechanismNeeds(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(mechanism_needs(1, 1),
                         {"build": 1, "link": 2, "total": 3})
        self.assertEqual(mechanism_needs(2, 3),
                         {"build": 2, "link": 6, "total": 8})
        self.assertEqual(mechanism_needs(0, 0),
                         {"build": 0, "link": 0, "total": 0})

    def test_constants(self):
        self.assertEqual(MECHANISMS_PER_LEVER, 1)
        self.assertEqual(MECHANISMS_PER_LINK, 2)

    def test_negative_raises(self):
        with self.assertRaises(ValueError):
            mechanism_needs(-1, 0)
        with self.assertRaises(ValueError):
            mechanism_needs(0, -1)

    def test_non_int_raises(self):
        for bad in ("1", 1.5, True, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                mechanism_needs(bad, 0)


class TestSnapshotLines(unittest.TestCase):
    def test_no_levers(self):
        self.assertEqual(lever_snapshot_lines({"buildings": {"list": []}}), [])
        self.assertEqual(lever_snapshot_lines({}), [])
        self.assertEqual(lever_snapshot_lines({"buildings": {}}), [])

    def test_one_lever(self):
        lines = lever_snapshot_lines(_state_with_levers([_lever()]))
        self.assertEqual(len(lines), 1)
        self.assertIn("Lever bldg_12", lines[0])

    def test_cap(self):
        levers = [_lever(id=i) for i in range(7)]
        lines = lever_snapshot_lines(_state_with_levers(levers))
        self.assertEqual(len(lines), 6)
        self.assertIn("2 more levers", lines[-1])

    def test_non_lever_traps_excluded(self):
        levers = [_lever(), _lever(id=99, trap_type="WeaponTrap")]
        lines = lever_snapshot_lines(_state_with_levers(levers))
        self.assertEqual(len(lines), 1)

    def test_non_mapping_state_raises(self):
        with self.assertRaises(ValueError):
            lever_snapshot_lines([])


class TestMalformedInput(unittest.TestCase):
    def test_all_public_functions_reject_non_mappings(self):
        bad_inputs = [None, [], "x", 12, True]
        for bad in bad_inputs:
            with self.assertRaises(ValueError, msg=repr(bad)):
                lever_state(bad)
            with self.assertRaises(ValueError, msg=repr(bad)):
                describe_lever(bad)
            with self.assertRaises(ValueError, msg=repr(bad)):
                linked_targets(bad)
            with self.assertRaises(ValueError, msg=repr(bad)):
                target_behavior(bad)
            with self.assertRaises(ValueError, msg=repr(bad)):
                plan_pull(bad)
            with self.assertRaises(ValueError, msg=repr(bad)):
                plan_link(bad, [])
            with self.assertRaises(ValueError, msg=repr(bad)):
                lever_snapshot_lines(bad)
            with self.assertRaises(ValueError, msg=repr(bad)):
                rec_links_unknown(bad)

    def test_plan_link_rejects_non_list_targets(self):
        for bad in (None, {}, "x", 12):
            with self.assertRaises(ValueError, msg=repr(bad)):
                plan_link(_lever(), bad)


class TestBuildingsLuaTrapFields(unittest.TestCase):
    """buildings.lua must emit the Trap read-back §6 item 1:
    trap_type, state, linked_mechanisms — best-effort, so a
    missing field is omitted, never a crash. No Lua runtime
    exists offline, so these are source assertions on the
    established seam (as the rtti track does for act_job.lua).
    """

    def setUp(self):
        self.src = (_LUA_DIR / "buildings.lua").read_text()

    def test_trap_subtype_through_df_trap_type(self):
        self.assertIn("getSubtype", self.src)
        self.assertIn("df.trap_type", self.src)

    def test_trap_state_emitted(self):
        self.assertIn("entry.state = trap_state", self.src)
        self.assertIn("b.state", self.src)

    def test_linked_mechanisms_follow_holder_refs(self):
        # lever.rb lever_descr: a mechanism's BUILDING_HOLDER
        # general ref names the target building.
        self.assertIn("linked_mechanisms", self.src)
        self.assertIn("BUILDING_HOLDER", self.src)

    def test_gate_state_is_best_effort(self):
        self.assertIn("gate_flags", self.src)
        self.assertIn("dfh_try", self.src)
        # A target that does not respond to gate_flags is
        # skipped silently, never read blind.
        self.assertIn("pcall", self.src)

    def test_door_target_state_reads_door_flags(self):
        # VG-24: a Door has no gate_flags, so the gate path
        # read nothing for it and lever 8's link to door 9
        # came back with no target_state (live 2026-11-30).
        # door_flags.closed tracks the door (door_state.lua
        # probe, same day: True closed, False open).
        self.assertIn("tgt.door_flags", self.src)
        self.assertIn("door.closed and 'closed'", self.src)
        self.assertIn("entry.target_type == 'Door'", self.src)

    def test_gate_flags_kept_for_non_door_gate_types(self):
        # The gate_flags path stays for floodgate / hatch /
        # grate / bars / bridge, with the closing/opening
        # timer suffix — it just no longer runs for doors.
        self.assertIn("tgt.gate_flags", self.src)
        self.assertIn("gate.closing", self.src)
        self.assertIn("gate.opening", self.src)
        self.assertIn("tgt.timer", self.src)

    def test_no_timer_invented_for_doors(self):
        # Doors carry no closing/opening timer: the timer
        # read must live only in the gate branch, after the
        # Door branch's else.
        door_at = self.src.index("entry.target_type == 'Door'")
        else_at = self.src.index("else", door_at)
        self.assertNotIn("timer", self.src[door_at:else_at])

    def test_comment_no_longer_lists_door_under_gate_flags(self):
        # The old comment wrongly named "door" as a
        # gate_flags target; the fix corrects it.
        self.assertNotIn("(door / floodgate", self.src)

    def test_unreadable_state_omits_target_state(self):
        # Best-effort throughout: target_state is assigned
        # only inside a nil-guarded branch, so a target
        # whose state field is unreadable gets NO
        # target_state, never a guessed one.
        self.assertIn("if door ~= nil", self.src)
        self.assertIn("if gate ~= nil", self.src)
        self.assertEqual(self.src.count("entry.target_state ="), 2)

    def test_no_rtti_classname_for_trap_type(self):
        # The _rtti_classname fix (95d6dfb): type names come
        # from the enum tables, never from _rtti_classname.
        self.assertNotIn("_rtti_classname", self.src)

    def test_entries_without_holder_ref_are_omitted(self):
        # levers.linked_targets raises ValueError on an entry
        # with no target_id, so buildings.lua must not emit
        # a linked_mechanisms entry it cannot resolve.
        self.assertIn("ref.building_id", self.src)
        self.assertIn("the entry is omitted", self.src)


class TestFixtureTrapType(unittest.TestCase):
    """The runtime-enums fixture carries trap_type with
    Lever = 0 (live-verified 2026-11-30: the probe read lever
    8 as Trap/Lever via getSubtype()). The full live enum was
    re-derived 2026-12-04 (scripts/derive_runtime_enums.lua):
    Lever 0, PressurePlate 1, CageTrap 2, StoneFallTrap 3,
    WeaponTrap 4, TrackStop 5 — the old fixture carried only
    ["Lever"], which was truncation, not a live fact. There is
    no upright spear/spike entry in the live df.trap_type enum."""

    def test_lever_is_trap_type_zero(self):
        fixture = json.loads(
            (Path(__file__).resolve().parent / "fixtures"
             / "runtime-enums-0.47.05-r8.json").read_text())
        self.assertEqual(fixture["trap_type"][0], "Lever")

    def test_full_trap_type_enum(self):
        fixture = json.loads(
            (Path(__file__).resolve().parent / "fixtures"
             / "runtime-enums-0.47.05-r8.json").read_text())
        self.assertEqual(fixture["trap_type"], [
            "Lever", "PressurePlate", "CageTrap", "StoneFallTrap",
            "WeaponTrap", "TrackStop"])
        self.assertEqual(len(fixture["trap_type"]), 6)


if __name__ == "__main__":
    unittest.main()
