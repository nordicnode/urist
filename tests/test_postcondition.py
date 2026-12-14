"""Offline tests for the postcondition verifier (R2-2).

No game needed: every check is a pure function over observe-state
dicts, so the states here are hand-built in the shape observe.py
produces (see lua/buildings.lua, lua/jobs.lua, lua/units.lua,
lua/stocks.lua, lua/designations.lua for the field names).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.actions import JOB_SPECS  # noqa: E402
from dfagent_harness.postcondition import (  # noqa: E402
    FAIL,
    PASS,
    UNVERIFIABLE,
    Verdict,
    _JOB_SPECS,
    job_spec_name,
    verify,
)


# -- state builders (observe.py shapes) ------------------------------------


def _building(id, type, center=None, subtype=None,
              x1=None, y1=None, x2=None, y2=None, z=None):
    entry = {"id": id, "type": type}
    if center is not None:
        entry["center"] = list(center)
    if subtype is not None:
        entry["subtype"] = subtype
    for key, value in (("x1", x1), ("y1", y1), ("x2", x2),
                       ("y2", y2), ("z", z)):
        if value is not None:
            entry[key] = value
    return entry


def _job(id, type="CustomReaction", job_type=211, reaction=None,
         pos=None, job_item_count=None):
    entry = {"id": id, "type": type, "job_type": job_type,
             "pos": list(pos or [0, 0, 0])}
    if reaction is not None:
        entry["reaction"] = reaction
    if job_item_count is not None:
        entry["job_item_count"] = job_item_count
    return entry


def _citizen(id, name, labors):
    return {"id": id, "name": name, "labors": list(labors)}


def _order(job_type_name, amount_left, amount_total, id=None):
    entry = {"job_type_name": job_type_name,
             "amount_left": amount_left,
             "amount_total": amount_total}
    if id is not None:
        entry["id"] = id
    return entry


def _state(buildings=None, jobs=None, stocks=None, units=None,
           items=None, status=None, designations=None,
           manager_orders=None, manager_order_count=None,
           kitchen=None):
    state: dict = {}
    if buildings is not None:
        state["buildings"] = {"list": buildings,
                              "count": len(buildings)}
    if jobs is not None or manager_orders is not None:
        section = {"list": jobs or [],
                   "count": len(jobs or [])}
        if manager_orders is not None:
            section["manager_orders"] = manager_orders
            section["manager_order_count"] = (
                len(manager_orders)
                if manager_order_count is None
                else manager_order_count)
        state["jobs"] = section
    if stocks is not None:
        state["stocks"] = dict(stocks)
    if units is not None:
        state["units"] = {"citizens": units,
                          "citizen_count": len(units)}
    if items is not None:
        state["items"] = {"by_type": items}
    if status is not None:
        state["status"] = dict(status)
    if designations is not None:
        state["designations"] = dict(designations)
    if kitchen is not None:
        state["kitchen"] = dict(kitchen)
    return state


def _still(id=8, center=(95, 106, 175)):
    return _building(id, "Workshop", center=center, subtype="Still",
                     x1=94, y1=105, x2=96, y2=107, z=175)


class TestVerifyMalformed(unittest.TestCase):
    """Malformed input fails loudly, never silently passes."""

    def test_missing_action_name_raises(self):
        with self.assertRaises(ValueError):
            verify("", {}, {}, {})

    def test_non_string_action_raises(self):
        with self.assertRaises(ValueError):
            verify(None, {}, {}, {})  # type: ignore[arg-type]

    def test_kwargs_not_a_dict_raises(self):
        with self.assertRaises(ValueError):
            verify("build_workshop", [], {}, {})  # type: ignore[arg-type]

    def test_missing_state_after_raises(self):
        with self.assertRaises(ValueError):
            verify("build_workshop", {"kind": "still",
                                      "pos": [95, 106, 175]},
                   {}, None)  # type: ignore[arg-type]

    def test_missing_state_before_raises(self):
        with self.assertRaises(ValueError):
            verify("build_workshop", {"kind": "still",
                                      "pos": [95, 106, 175]},
                   "not a state", {})  # type: ignore[arg-type]

    def test_missing_required_kwarg_raises(self):
        # build_workshop without pos: the verifier cannot name what
        # to look for, so it must raise, not pass or guess.
        with self.assertRaises(ValueError):
            verify("build_workshop", {"kind": "still"}, {}, {})

    def test_wrong_type_kwarg_raises(self):
        with self.assertRaises(ValueError):
            verify("build_workshop",
                   {"kind": "still", "pos": ["95", 106, 175]}, {}, {})
        with self.assertRaises(ValueError):
            verify("build_workshop",
                   {"kind": "still", "pos": [95, 106]}, {}, {})
        with self.assertRaises(ValueError):
            verify("deconstruct_building", {"building_id": "8"},
                   {}, {})
        with self.assertRaises(ValueError):
            verify("queue_job",
                   {"building_id": 8, "job": "brew", "count": 0},
                   {}, {})
        with self.assertRaises(ValueError):
            verify("manager_order_create",
                   {"job_type": "brew", "amount": 0}, {}, {})
        with self.assertRaises(ValueError):
            verify("labor_toggle",
                   {"unit": "Mestthos", "labor": "BREWING",
                    "on": "yes"}, {}, {})

    def test_bool_is_not_an_int(self):
        # bool is an int subclass in Python; a True building_id
        # must not slip through as 1.
        with self.assertRaises(ValueError):
            verify("deconstruct_building", {"building_id": True},
                   {}, {})

    def test_non_dict_section_entries_do_not_crash(self):
        # A malformed state with a non-dict buildings entry must
        # not crash a check — the entry is dropped, the real
        # building still verifies.
        before = _state(buildings=[])
        after = _state(buildings=["not a building", _still(id=8)])
        out = verify("build_workshop",
                     {"kind": "still", "pos": [95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, PASS)


class TestUnknownAction(unittest.TestCase):
    def test_unknown_action_is_unverifiable_not_pass(self):
        out = verify("do_a_barrel_roll", {}, {}, {})
        self.assertIsInstance(out, Verdict)
        self.assertEqual(out.outcome, UNVERIFIABLE)
        self.assertNotEqual(out.outcome, PASS)
        self.assertIn("no postcondition defined", out.reason)

    def test_ui_action_is_unverifiable(self):
        out = verify("ui:appoint_noble", {}, {}, {})
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_log_action_is_unverifiable(self):
        out = verify("log", {}, {}, {})
        self.assertEqual(out.outcome, UNVERIFIABLE)


class TestActivateJustice(unittest.TestCase):
    def test_active_after_passes(self):
        out = verify("activate_justice", {}, {},
                     {"justice": {"justice_active": True}})
        self.assertEqual(out.outcome, PASS)

    def test_inactive_after_fails(self):
        out = verify("activate_justice", {}, {},
                     {"justice": {"justice_active": False}})
        self.assertEqual(out.outcome, FAIL)

    def test_missing_section_unverifiable(self):
        out = verify("activate_justice", {}, {}, {})
        self.assertEqual(out.outcome, UNVERIFIABLE)


class TestBuildWorkshop(unittest.TestCase):
    def test_build_that_appears_passes(self):
        before = _state(buildings=[_still(id=7,
                                          center=(90, 100, 175))])
        after = _state(buildings=[_still(id=7, center=(90, 100, 175)),
                                  _still(id=8, center=(95, 106, 175))])
        out = verify("build_workshop",
                     {"kind": "still", "pos": [95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, PASS)
        self.assertIn("Still", out.reason)

    def test_build_that_does_not_appear_fails(self):
        before = _state(buildings=[])
        after = _state(buildings=[])
        out = verify("build_workshop",
                     {"kind": "still", "pos": [95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        # The reason names the missing building (kind + site).
        self.assertIn("Still", out.reason)
        self.assertIn("95", out.reason)

    def test_build_elsewhere_fails(self):
        before = _state(buildings=[])
        after = _state(buildings=[_still(id=8, center=(50, 50, 175))])
        out = verify("build_workshop",
                     {"kind": "still", "pos": [95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("Still", out.reason)

    def test_waited_on_pending_workshop_passes(self):
        # VG-34: the build waited on an already-under-construction
        # workshop instead of placing a second one — no new
        # workshop appears at the requested pos, but the standing
        # one advanced from stage 0 to stage 2 under the same id.
        # That is the guard's claimed effect, and it passes.
        before_b = _still(id=8, center=(95, 106, 175))
        before_b["construction_stage"] = 0
        after_b = _still(id=8, center=(95, 106, 175))
        after_b["construction_stage"] = 2
        out = verify("build_workshop",
                     {"kind": "still", "pos": [80, 80, 175]},
                     _state(buildings=[before_b]),
                     _state(buildings=[after_b]))
        self.assertEqual(out.outcome, PASS)
        self.assertIn("completed construction", out.reason)

    def test_pending_workshop_that_never_advances_fails(self):
        # Stage 0 in both states: the guard waited but nothing
        # completed — still a failure, not a pass.
        before_b = _still(id=8, center=(95, 106, 175))
        before_b["construction_stage"] = 0
        after_b = _still(id=8, center=(95, 106, 175))
        after_b["construction_stage"] = 0
        out = verify("build_workshop",
                     {"kind": "still", "pos": [80, 80, 175]},
                     _state(buildings=[before_b]),
                     _state(buildings=[after_b]))
        self.assertEqual(out.outcome, FAIL)

    def test_pre_existing_building_does_not_count(self):
        # The same Still stood there before the action: the build
        # added nothing, so the check must fail, not pass on the
        # pre-existing building.
        before = _state(buildings=[_still(id=8, center=(95, 106, 175))])
        after = _state(buildings=[_still(id=8, center=(95, 106, 175))])
        out = verify("build_workshop",
                     {"kind": "still", "pos": [95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_kind_case_insensitive(self):
        before = _state(buildings=[])
        after = _state(buildings=[_still(id=8)])
        out = verify("build_workshop",
                     {"kind": "Still", "pos": [95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_unknown_kind_is_unverifiable(self):
        out = verify("build_workshop",
                     {"kind": "smelter", "pos": [95, 106, 175]},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_missing_buildings_section_is_unverifiable(self):
        out = verify("build_workshop",
                     {"kind": "still", "pos": [95, 106, 175]},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)


class TestBuildDepot(unittest.TestCase):
    def test_depot_that_appears_passes(self):
        before = _state(buildings=[])
        after = _state(buildings=[_building(id=8, type="TradeDepot",
                                            center=(97, 108, 175))])
        out = verify("build_depot", {"pos": [95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, PASS)
        self.assertIn("trade depot", out.reason)

    def test_depot_that_does_not_appear_fails(self):
        before = _state(buildings=[])
        after = _state(buildings=[])
        out = verify("build_depot", {"pos": [95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("95", out.reason)

    def test_depot_elsewhere_fails(self):
        before = _state(buildings=[])
        after = _state(buildings=[_building(id=8, type="TradeDepot",
                                            center=(50, 52, 175))])
        out = verify("build_depot", {"pos": [95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_pre_existing_depot_does_not_count(self):
        depot = _building(id=8, type="TradeDepot",
                          center=(97, 108, 175))
        before = _state(buildings=[depot])
        after = _state(buildings=[depot])
        out = verify("build_depot", {"pos": [95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_missing_buildings_section_is_unverifiable(self):
        out = verify("build_depot", {"pos": [95, 106, 175]},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)


class TestBuildTrap(unittest.TestCase):
    def test_trap_that_appears_passes(self):
        before = _state(buildings=[])
        after = _state(buildings=[_building(id=8, type="Trap",
                                            center=(95, 106, 175),
                                            x1=95, y1=106, x2=95,
                                            y2=106, z=175)])
        out = verify("build_trap",
                     {"trap_type": "stonefall", "pos": [95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, PASS)
        self.assertIn("trap", out.reason)

    def test_trap_that_does_not_appear_fails(self):
        before = _state(buildings=[])
        after = _state(buildings=[])
        out = verify("build_trap",
                     {"trap_type": "stonefall", "pos": [95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("95", out.reason)

    def test_trap_elsewhere_fails(self):
        before = _state(buildings=[])
        after = _state(buildings=[_building(id=8, type="Trap",
                                            center=(50, 52, 175),
                                            x1=50, y1=52, x2=50,
                                            y2=52, z=175)])
        out = verify("build_trap",
                     {"trap_type": "stonefall", "pos": [95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_pre_existing_trap_does_not_count(self):
        trap = _building(id=8, type="Trap", center=(95, 106, 175),
                         x1=95, y1=106, x2=95, y2=106, z=175)
        before = _state(buildings=[trap])
        after = _state(buildings=[trap])
        out = verify("build_trap",
                     {"trap_type": "stonefall", "pos": [95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_missing_buildings_section_is_unverifiable(self):
        out = verify("build_trap",
                     {"trap_type": "stonefall", "pos": [95, 106, 175]},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)


def _lever_building(id=12, center=(95, 106, 175)):
    lever = _building(id, "Trap", center=center,
                      x1=center[0], y1=center[1], x2=center[0],
                      y2=center[1], z=center[2])
    lever["trap_type"] = "Lever"
    return lever


class TestBuildLever(unittest.TestCase):
    def test_lever_that_appears_passes(self):
        out = verify("build_lever", {"pos": [95, 106, 175]},
                     _state(buildings=[]),
                     _state(buildings=[_lever_building()]))
        self.assertEqual(out.outcome, PASS)
        self.assertIn("lever", out.reason)

    def test_lever_that_does_not_appear_fails(self):
        out = verify("build_lever", {"pos": [95, 106, 175]},
                     _state(buildings=[]), _state(buildings=[]))
        self.assertEqual(out.outcome, FAIL)

    def test_non_lever_trap_at_site_fails(self):
        # A stonefall trap at the site is not the lever asked
        # for: the check requires trap_type Lever (or absent,
        # for an old snapshot without the read-back).
        trap = _building(8, "Trap", center=(95, 106, 175),
                         x1=95, y1=106, x2=95, y2=106, z=175)
        trap["trap_type"] = "StoneFallTrap"
        out = verify("build_lever", {"pos": [95, 106, 175]},
                     _state(buildings=[]),
                     _state(buildings=[trap]))
        self.assertEqual(out.outcome, FAIL)

    def test_pre_existing_lever_does_not_count(self):
        lever = _lever_building()
        out = verify("build_lever", {"pos": [95, 106, 175]},
                     _state(buildings=[lever]),
                     _state(buildings=[lever]))
        self.assertEqual(out.outcome, FAIL)


class TestPullLever(unittest.TestCase):
    def test_new_pull_lever_job_passes(self):
        out = verify("pull_lever", {"lever_id": 12},
                     _state(jobs=[]),
                     _state(jobs=[_job(5, type="PullLever",
                                       job_type=149)]))
        self.assertEqual(out.outcome, PASS)
        self.assertIn("PullLever", out.reason)

    def test_no_new_pull_lever_job_fails(self):
        out = verify("pull_lever", {"lever_id": 12},
                     _state(jobs=[]), _state(jobs=[]))
        self.assertEqual(out.outcome, FAIL)

    def test_other_job_type_does_not_count(self):
        # The match is by TYPE NAME, not the numeric id — the
        # fixture's ids drift from live (147 vs 149), so a
        # number match would be a second VG-19.
        out = verify("pull_lever", {"lever_id": 12},
                     _state(jobs=[]),
                     _state(jobs=[_job(5, type="CustomReaction",
                                       job_type=149)]))
        self.assertEqual(out.outcome, FAIL)

    def test_missing_jobs_section_is_unverifiable(self):
        out = verify("pull_lever", {"lever_id": 12},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)


class TestLinkLever(unittest.TestCase):
    def test_new_link_job_passes(self):
        out = verify("link_lever",
                     {"lever_id": 12, "target_id": 41},
                     _state(jobs=[]),
                     _state(jobs=[_job(7,
                                       type="LinkBuildingToTrigger",
                                       job_type=148)]))
        self.assertEqual(out.outcome, PASS)
        self.assertIn("LinkBuildingToTrigger", out.reason)

    def test_no_new_link_job_fails(self):
        out = verify("link_lever",
                     {"lever_id": 12, "target_id": 41},
                     _state(jobs=[]), _state(jobs=[]))
        self.assertEqual(out.outcome, FAIL)

    def test_missing_jobs_section_is_unverifiable(self):
        out = verify("link_lever",
                     {"lever_id": 12, "target_id": 41},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)


class TestBuildFarmPlot(unittest.TestCase):
    def test_plot_that_appears_passes(self):
        plot = _building(9, "FarmPlot", center=(100, 100, 175),
                         x1=99, y1=99, x2=101, y2=101, z=175)
        out = verify("build_farm_plot",
                     {"x": 99, "y": 99, "z": 175, "width": 3,
                      "height": 3},
                     _state(buildings=[]), _state(buildings=[plot]))
        self.assertEqual(out.outcome, PASS)

    def test_plot_elsewhere_fails(self):
        plot = _building(9, "FarmPlot", center=(50, 50, 175),
                         x1=49, y1=49, x2=51, y2=51, z=175)
        out = verify("build_farm_plot",
                     {"x": 99, "y": 99, "z": 175, "width": 3,
                      "height": 3},
                     _state(buildings=[]), _state(buildings=[plot]))
        self.assertEqual(out.outcome, FAIL)


class TestSetFarmCrop(unittest.TestCase):
    def test_crop_is_unverifiable_from_state(self):
        # The observe state carries no farm-plot crop field.
        out = verify("set_farm_crop",
                     {"building_id": 9, "plant": "PLUMP_HELMET"},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)
        self.assertIn("crop", out.reason)


class TestSetKitchenExclusion(unittest.TestCase):
    """VG-52: the kitchen section DOES carry the effect."""

    def _kitchen(self, brewable=()):
        return {"count": 110 + len(brewable), "seed_cook_ban": 110,
                "other": 0,
                "brewable": [{"plant": p, "type": t,
                              "item_type": "PLANT", "item_subtype": -1,
                              "mat_type": 0, "mat_index": 172}
                             for p, t in brewable]}

    def test_forbid_listed_passes(self):
        out = verify(
            "set_kitchen_exclusion",
            {"plant": "MUSHROOM_HELMET_PLUMP",
             "exc_type": "cook", "enable": True},
            _state(kitchen=self._kitchen()),
            _state(kitchen=self._kitchen(
                [("MUSHROOM_HELMET_PLUMP", "cook")])))
        self.assertEqual(out.outcome, PASS)

    def test_forbid_absent_fails(self):
        out = verify(
            "set_kitchen_exclusion",
            {"plant": "MUSHROOM_HELMET_PLUMP",
             "exc_type": "cook", "enable": True},
            _state(kitchen=self._kitchen()),
            _state(kitchen=self._kitchen()))
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("MUSHROOM_HELMET_PLUMP", out.reason)

    def test_forbid_wrong_type_fails(self):
        # Brew-forbidden is not cook-forbidden.
        out = verify(
            "set_kitchen_exclusion",
            {"plant": "MUSHROOM_HELMET_PLUMP",
             "exc_type": "cook", "enable": True},
            _state(kitchen=self._kitchen()),
            _state(kitchen=self._kitchen(
                [("MUSHROOM_HELMET_PLUMP", "brew")])))
        self.assertEqual(out.outcome, FAIL)

    def test_clear_absent_passes(self):
        out = verify(
            "set_kitchen_exclusion",
            {"plant": "MUSHROOM_HELMET_PLUMP",
             "exc_type": "cook", "enable": False},
            _state(kitchen=self._kitchen(
                [("MUSHROOM_HELMET_PLUMP", "cook")])),
            _state(kitchen=self._kitchen()))
        self.assertEqual(out.outcome, PASS)

    def test_clear_still_listed_fails(self):
        out = verify(
            "set_kitchen_exclusion",
            {"plant": "MUSHROOM_HELMET_PLUMP",
             "exc_type": "cook", "enable": False},
            _state(kitchen=self._kitchen(
                [("MUSHROOM_HELMET_PLUMP", "cook")])),
            _state(kitchen=self._kitchen(
                [("MUSHROOM_HELMET_PLUMP", "cook")])))
        self.assertEqual(out.outcome, FAIL)

    def test_no_kitchen_section_is_unverifiable(self):
        out = verify(
            "set_kitchen_exclusion",
            {"plant": "MUSHROOM_HELMET_PLUMP",
             "exc_type": "cook", "enable": True},
            _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)
        self.assertIn("no kitchen section", out.reason)

    def test_unknown_exc_type_is_unverifiable(self):
        out = verify(
            "set_kitchen_exclusion",
            {"plant": "MUSHROOM_HELMET_PLUMP",
             "exc_type": "fry", "enable": True},
            _state(kitchen=self._kitchen()),
            _state(kitchen=self._kitchen()))
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_malformed_kwargs_raise(self):
        with self.assertRaises(ValueError):
            verify("set_kitchen_exclusion",
                   {"plant": "MUSHROOM_HELMET_PLUMP",
                    "exc_type": "cook", "enable": "true"},
                   _state(), _state())


class TestSetItemForbidden(unittest.TestCase):
    """VG-35b: the observe state carries no per-item forbid field
    (the items section is aggregate by-type counts), so the flag
    cannot be re-verified from state — unverifiable, never a
    silent pass. The action's own flag read-back is the evidence."""

    def test_unverifiable_either_way(self):
        for enable in (True, False):
            with self.subTest(enable=enable):
                out = verify("set_item_forbidden",
                             {"item_id": 101, "enable": enable},
                             _state(), _state())
                self.assertEqual(out.outcome, UNVERIFIABLE)
                self.assertIn("forbid", out.reason)
                self.assertIn("read-back", out.reason)

    def test_malformed_kwargs_raise(self):
        with self.assertRaises(ValueError):
            verify("set_item_forbidden",
                   {"item_id": "101", "enable": True},
                   _state(), _state())
        with self.assertRaises(ValueError):
            verify("set_item_forbidden",
                   {"item_id": True, "enable": True},
                   _state(), _state())
        with self.assertRaises(ValueError):
            verify("set_item_forbidden",
                   {"item_id": 101, "enable": "yes"},
                   _state(), _state())


class TestLockDoor(unittest.TestCase):
    """lock_door is verified from the buildings section:
    buildings.lua carries the door's forbidden flag, so a
    locked door reads locked in fresh state."""

    def _door(self, bid=41, forbidden=None):
        entry = _building(bid, "Door", center=(90, 95, 175))
        if forbidden is not None:
            entry["forbidden"] = forbidden
        return entry

    def test_locked_door_passes(self):
        out = verify("lock_door", {"building_id": 41},
                     _state(), _state(buildings=[self._door(41, True)]))
        self.assertEqual(out.outcome, PASS)
        self.assertIn("locked", out.reason)

    def test_unlocked_door_fails(self):
        out = verify("lock_door", {"building_id": 41},
                     _state(), _state(buildings=[self._door(41, False)]))
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("not locked", out.reason)

    def test_missing_door_fails(self):
        out = verify("lock_door", {"building_id": 41},
                     _state(), _state(buildings=[self._door(42, True)]))
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("absent", out.reason)

    def test_non_door_fails(self):
        out = verify("lock_door", {"building_id": 41},
                     _state(),
                     _state(buildings=[_building(
                         41, "Workshop", center=(90, 95, 175),
                         subtype="Carpenters")]))
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("not a Door", out.reason)

    def test_no_forbidden_field_is_unverifiable(self):
        out = verify("lock_door", {"building_id": 41},
                     _state(), _state(buildings=[self._door(41)]))
        self.assertEqual(out.outcome, UNVERIFIABLE)
        self.assertIn("forbidden", out.reason)

    def test_no_buildings_section_is_unverifiable(self):
        out = verify("lock_door", {"building_id": 41},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_malformed_kwargs_raise(self):
        with self.assertRaises(ValueError):
            verify("lock_door", {"building_id": "bldg_41"},
                   _state(), _state())
        with self.assertRaises(ValueError):
            verify("lock_door", {"building_id": True},
                   _state(), _state())


class TestUnlockDoor(unittest.TestCase):
    """unlock_door is verified from the buildings section the
    same way as the lock: the door must read not-forbidden in
    fresh state. Unlike the lock, the door need not read
    closed — an open door unlocks fine."""

    def _door(self, bid=41, forbidden=None):
        entry = _building(bid, "Door", center=(90, 95, 175))
        if forbidden is not None:
            entry["forbidden"] = forbidden
        return entry

    def test_unlocked_door_passes(self):
        out = verify("unlock_door", {"building_id": 41},
                     _state(), _state(buildings=[self._door(41, False)]))
        self.assertEqual(out.outcome, PASS)
        self.assertIn("unlocked", out.reason)

    def test_locked_door_fails(self):
        out = verify("unlock_door", {"building_id": 41},
                     _state(), _state(buildings=[self._door(41, True)]))
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("still locked", out.reason)

    def test_missing_door_fails(self):
        out = verify("unlock_door", {"building_id": 41},
                     _state(), _state(buildings=[self._door(42, False)]))
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("absent", out.reason)

    def test_non_door_fails(self):
        out = verify("unlock_door", {"building_id": 41},
                     _state(),
                     _state(buildings=[_building(
                         41, "Workshop", center=(90, 95, 175),
                         subtype="Carpenters")]))
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("not a Door", out.reason)

    def test_no_forbidden_field_is_unverifiable(self):
        out = verify("unlock_door", {"building_id": 41},
                     _state(), _state(buildings=[self._door(41)]))
        self.assertEqual(out.outcome, UNVERIFIABLE)
        self.assertIn("forbidden", out.reason)

    def test_no_buildings_section_is_unverifiable(self):
        out = verify("unlock_door", {"building_id": 41},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_malformed_kwargs_raise(self):
        with self.assertRaises(ValueError):
            verify("unlock_door", {"building_id": "bldg_41"},
                   _state(), _state())
        with self.assertRaises(ValueError):
            verify("unlock_door", {"building_id": True},
                   _state(), _state())


class TestBuildFurniture(unittest.TestCase):
    def test_bed_that_appears_passes(self):
        bed = _building(12, "Bed", center=(100, 100, 175))
        out = verify("build_furniture",
                     {"kind": "Bed", "pos": [100, 100, 175]},
                     _state(buildings=[]), _state(buildings=[bed]))
        self.assertEqual(out.outcome, PASS)

    def test_wrong_kind_fails(self):
        table = _building(12, "Table", center=(100, 100, 175))
        out = verify("build_furniture",
                     {"kind": "Bed", "pos": [100, 100, 175]},
                     _state(buildings=[]),
                     _state(buildings=[table]))
        self.assertEqual(out.outcome, FAIL)

    def test_unknown_furniture_kind_is_unverifiable(self):
        out = verify("build_furniture",
                     {"kind": "Throne", "pos": [100, 100, 175]},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_slab_that_appears_passes(self):
        # LP-26 (c): the memorial placement is verifiable — Slab
        # was missing from _FURNITURE_KINDS, so it read
        # unverifiable.
        slab = _building(13, "Slab", center=(100, 100, 175))
        out = verify("build_furniture",
                     {"kind": "Slab", "pos": [100, 100, 175]},
                     _state(buildings=[]), _state(buildings=[slab]))
        self.assertEqual(out.outcome, PASS)


class TestCreateStockpile(unittest.TestCase):
    def test_stockpile_that_appears_passes(self):
        pile = _building(20, "Stockpile", center=(100, 100, 175),
                         x1=98, y1=98, x2=102, y2=102, z=175)
        out = verify("create_stockpile",
                     {"category": "food", "pos": [98, 98, 175],
                      "width": 5, "height": 5},
                     _state(buildings=[]), _state(buildings=[pile]))
        self.assertEqual(out.outcome, PASS)
        # The reason is honest about the category limit.
        self.assertIn("category", out.reason)

    def test_no_stockpile_fails(self):
        out = verify("create_stockpile",
                     {"category": "food", "pos": [98, 98, 175],
                      "width": 5, "height": 5},
                     _state(buildings=[]), _state(buildings=[]))
        self.assertEqual(out.outcome, FAIL)


class TestCreateZone(unittest.TestCase):
    def test_zone_that_appears_passes(self):
        zone = _building(21, "Civzone", center=(100, 100, 175),
                         x1=98, y1=98, x2=102, y2=102, z=175)
        zone["zone_kind"] = "meeting_area"
        out = verify("create_zone",
                     {"zone_type": "meeting", "pos": [98, 98, 175],
                      "width": 5, "height": 5},
                     _state(buildings=[]), _state(buildings=[zone]))
        self.assertEqual(out.outcome, PASS)

    def test_zone_with_live_kind_passes(self):
        zone = _building(31, "Civzone", center=(83, 83, 49),
                         x1=82, y1=82, x2=84, y2=84, z=49)
        zone["zone_kind"] = "hospital"
        out = verify("create_zone",
                     {"zone_type": "hospital", "pos": [82, 82, 49],
                      "width": 3, "height": 3},
                     _state(buildings=[]), _state(buildings=[zone]))
        self.assertEqual(out.outcome, PASS)

    def test_wrong_kind_fails(self):
        zone = _building(31, "Civzone", center=(83, 83, 49),
                         x1=82, y1=82, x2=84, y2=84, z=49)
        zone["zone_kind"] = "hospital"
        out = verify("create_zone",
                     {"zone_type": "meeting_area",
                      "pos": [82, 82, 49],
                      "width": 3, "height": 3},
                     _state(buildings=[]), _state(buildings=[zone]))
        self.assertEqual(out.outcome, FAIL)

    def test_kindless_zone_passes_on_type_and_rect(self):
        # A collect from before the zone_kind field (or an
        # unreadable kind) cannot verify the kind; type + rect
        # is the check, never a rejection for a missing field.
        zone = _building(21, "Civzone", center=(100, 100, 175),
                         x1=98, y1=98, x2=102, y2=102, z=175)
        out = verify("create_zone",
                     {"zone_type": "meeting", "pos": [98, 98, 175],
                      "width": 5, "height": 5},
                     _state(buildings=[]), _state(buildings=[zone]))
        self.assertEqual(out.outcome, PASS)

    def test_activity_zone_type_is_not_a_zone(self):
        # Regression (R2-11 live proof 2026-12-04): the old
        # predicate matched type "ActivityZone", which is the
        # df.civzone_type value, not the building type — the
        # game emits "Civzone", so every zone postcondition
        # failed even though the zone existed.
        zone = _building(21, "ActivityZone", center=(100, 100, 175),
                         x1=98, y1=98, x2=102, y2=102, z=175)
        out = verify("create_zone",
                     {"zone_type": "meeting", "pos": [98, 98, 175],
                      "width": 5, "height": 5},
                     _state(buildings=[]), _state(buildings=[zone]))
        self.assertEqual(out.outcome, FAIL)

    def test_no_zone_fails(self):
        out = verify("create_zone",
                     {"zone_type": "meeting", "pos": [98, 98, 175],
                      "width": 5, "height": 5},
                     _state(buildings=[]), _state(buildings=[]))
        self.assertEqual(out.outcome, FAIL)


class TestDeconstructBuilding(unittest.TestCase):
    def test_gone_after_passes(self):
        before = _state(buildings=[_still(id=8)])
        after = _state(buildings=[])
        out = verify("deconstruct_building", {"building_id": 8},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_still_present_fails(self):
        before = _state(buildings=[_still(id=8)])
        after = _state(buildings=[_still(id=8)])
        out = verify("deconstruct_building", {"building_id": 8},
                     before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_absent_before_fails(self):
        # Nothing was there to deconstruct: the action's claim is
        # false even though the end state (gone) holds.
        out = verify("deconstruct_building", {"building_id": 8},
                     _state(buildings=[]), _state(buildings=[]))
        self.assertEqual(out.outcome, FAIL)


class TestDesignateDig(unittest.TestCase):
    def test_designations_increase_passes(self):
        before = _state(designations={"dig_total": 0})
        after = _state(designations={"dig_total": 25})
        out = verify("designate_dig",
                     {"box": [95, 106, 175, 95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_no_increase_fails(self):
        before = _state(designations={"dig_total": 10})
        after = _state(designations={"dig_total": 10})
        out = verify("designate_dig",
                     {"box": [95, 106, 175, 95, 106, 175]},
                     before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_clear_decrease_passes(self):
        before = _state(designations={"dig_total": 25})
        after = _state(designations={"dig_total": 0})
        out = verify("designate_dig",
                     {"box": [95, 106, 175, 95, 106, 175],
                      "mode": "clear"},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_missing_designations_section_is_unverifiable(self):
        out = verify("designate_dig",
                     {"box": [95, 106, 175, 95, 106, 175]},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)


class TestDesignateSmooth(unittest.TestCase):
    def _des(self, total, smooth=0, engrave=0):
        return {"smooth_total": total,
                "smooth_by_value": [{"value": 1, "count": smooth},
                                    {"value": 2, "count": engrave}]}

    def test_smooth_increase_passes(self):
        before = _state(designations=self._des(0))
        after = _state(designations=self._des(9, smooth=9))
        out = verify("designate_smooth",
                     {"box": [94, 100, 175, 94, 100, 175]},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_smooth_increase_must_be_value_1(self):
        # An engrave increase (value 2) must NOT pass a smooth
        # check: the by-value split is the distinction.
        before = _state(designations=self._des(0))
        after = _state(designations=self._des(1, engrave=1))
        out = verify("designate_smooth",
                     {"box": [94, 100, 175, 94, 100, 175]},
                     before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_no_increase_fails(self):
        before = _state(designations=self._des(0))
        after = _state(designations=self._des(0))
        out = verify("designate_smooth",
                     {"box": [94, 100, 175, 94, 100, 175]},
                     before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_clear_decrease_passes(self):
        before = _state(designations=self._des(9, smooth=9))
        after = _state(designations=self._des(0))
        out = verify("designate_smooth",
                     {"box": [94, 100, 175, 94, 100, 175],
                      "mode": "clear"},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_missing_by_value_split_is_unverifiable(self):
        # Without the split, a smooth_total increase cannot be
        # told from an engrave — never fall back to the total.
        before = _state(designations={"smooth_total": 0})
        after = _state(designations={"smooth_total": 9})
        out = verify("designate_smooth",
                     {"box": [94, 100, 175, 94, 100, 175]},
                     before, after)
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_missing_designations_section_is_unverifiable(self):
        out = verify("designate_smooth",
                     {"box": [94, 100, 175, 94, 100, 175]},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)


class TestDesignateEngrave(unittest.TestCase):
    def _des(self, total, smooth=0, engrave=0):
        return {"smooth_total": total,
                "smooth_by_value": [{"value": 1, "count": smooth},
                                    {"value": 2, "count": engrave}]}

    def test_engrave_increase_passes(self):
        before = _state(designations=self._des(0))
        after = _state(designations=self._des(1, engrave=1))
        out = verify("designate_engrave",
                     {"box": [99, 96, 175, 99, 96, 175]},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_engrave_increase_must_be_value_2(self):
        # A smooth increase (value 1) must NOT pass an engrave
        # check: the by-value split is the distinction.
        before = _state(designations=self._des(0))
        after = _state(designations=self._des(1, smooth=1))
        out = verify("designate_engrave",
                     {"box": [99, 96, 175, 99, 96, 175]},
                     before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_no_increase_fails(self):
        before = _state(designations=self._des(0))
        after = _state(designations=self._des(0))
        out = verify("designate_engrave",
                     {"box": [99, 96, 175, 99, 96, 175]},
                     before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_clear_decrease_passes(self):
        before = _state(designations=self._des(1, engrave=1))
        after = _state(designations=self._des(0))
        out = verify("designate_engrave",
                     {"box": [99, 96, 175, 99, 96, 175],
                      "mode": "clear"},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_missing_by_value_split_is_unverifiable(self):
        # Without the split, a smooth_total increase cannot be
        # told from an engrave — never fall back to the total.
        before = _state(designations={"smooth_total": 0})
        after = _state(designations={"smooth_total": 1})
        out = verify("designate_engrave",
                     {"box": [99, 96, 175, 99, 96, 175]},
                     before, after)
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_missing_designations_section_is_unverifiable(self):
        out = verify("designate_engrave",
                     {"box": [99, 96, 175, 99, 96, 175]},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)


class TestDigToCompletion(unittest.TestCase):
    def test_dig_completion_is_unverifiable_from_state(self):
        # Tile terrain is not carried in the observe state; the
        # authoritative check is digging.verify_dig.
        out = verify("dig_to_completion",
                     {"box": [95, 106, 175, 95, 106, 174],
                      "mode": "down-stair"},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)
        self.assertIn("verify_dig", out.reason)


class TestPlantDesignations(unittest.TestCase):
    def test_chop_jobs_appear_passes(self):
        before = _state(jobs=[])
        after = _state(jobs=[_job(1, type="FellTree",
                                  job_type=36)])
        out = verify("designate_chop",
                     {"box": [90, 90, 175, 100, 100, 175]},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_chop_no_jobs_fails(self):
        out = verify("designate_chop",
                     {"box": [90, 90, 175, 100, 100, 175]},
                     _state(jobs=[]), _state(jobs=[]))
        self.assertEqual(out.outcome, FAIL)

    def test_gather_jobs_appear_passes(self):
        before = _state(jobs=[])
        after = _state(jobs=[_job(2, type="GatherPlants",
                                  job_type=57)])
        out = verify("designate_gather",
                     {"box": [90, 90, 175, 100, 100, 175]},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_unmark_clears_jobs(self):
        before = _state(jobs=[_job(2, type="GatherPlants",
                                   job_type=57)])
        after = _state(jobs=[])
        out = verify("designate_gather",
                     {"box": [90, 90, 175, 100, 100, 175],
                      "mark": False},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_missing_jobs_section_is_unverifiable(self):
        out = verify("designate_chop",
                     {"box": [90, 90, 175, 100, 100, 175]},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)


class TestManagerOrders(unittest.TestCase):
    def test_new_order_passes(self):
        before = _state(manager_orders=[])
        after = _state(manager_orders=[
            _order("CustomReaction", 2, 2)])
        out = verify("manager_order_create",
                     {"job_type": "brew", "amount": 2},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_order_growth_passes(self):
        before = _state(manager_orders=[
            _order("CustomReaction", 1, 1)])
        after = _state(manager_orders=[
            _order("CustomReaction", 3, 3)])
        out = verify("manager_order_create",
                     {"job_type": "brew", "amount": 2},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_no_order_fails(self):
        out = verify("manager_order_create",
                     {"job_type": "brew", "amount": 2},
                     _state(manager_orders=[]),
                     _state(manager_orders=[]))
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("brew", out.reason)

    def test_remove_by_id_passes(self):
        before = _state(manager_orders=[
            _order("CustomReaction", 2, 2, id=5)])
        after = _state(manager_orders=[])
        out = verify("manager_order_remove", {"order_id": 5},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_remove_still_present_fails(self):
        orders = [_order("CustomReaction", 2, 2, id=5)]
        out = verify("manager_order_remove", {"order_id": 5},
                     _state(manager_orders=orders),
                     _state(manager_orders=orders))
        self.assertEqual(out.outcome, FAIL)

    def test_remove_never_existed_fails(self):
        out = verify("manager_order_remove", {"order_id": 5},
                     _state(manager_orders=[]),
                     _state(manager_orders=[]))
        self.assertEqual(out.outcome, FAIL)

    def test_remove_count_fallback_passes(self):
        # Orders with no id field: the count falling is the signal.
        before = _state(
            manager_orders=[_order("CustomReaction", 2, 2)],
            manager_order_count=2)
        after = _state(
            manager_orders=[_order("CustomReaction", 2, 2)],
            manager_order_count=1)
        out = verify("manager_order_remove", {"order_id": 5},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_missing_orders_is_unverifiable(self):
        out = verify("manager_order_create",
                     {"job_type": "brew", "amount": 1},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)


class TestLaborToggle(unittest.TestCase):
    def test_turning_on_passes(self):
        citizen = _citizen(3, "Mestthos", ["BREWING"])
        out = verify("labor_toggle",
                     {"unit": "Mestthos", "labor": "BREWING",
                      "on": True},
                     _state(units=[_citizen(3, "Mestthos", [])]),
                     _state(units=[citizen]))
        self.assertEqual(out.outcome, PASS)

    def test_turning_off_passes(self):
        out = verify("labor_toggle",
                     {"unit": 3, "labor": "BREWING", "on": False},
                     _state(units=[_citizen(3, "Mestthos",
                                            ["BREWING"])]),
                     _state(units=[_citizen(3, "Mestthos", [])]))
        self.assertEqual(out.outcome, PASS)

    def test_wrong_state_fails(self):
        out = verify("labor_toggle",
                     {"unit": "Mestthos", "labor": "BREWING",
                      "on": True},
                     _state(units=[_citizen(3, "Mestthos", [])]),
                     _state(units=[_citizen(3, "Mestthos", [])]))
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("BREWING", out.reason)

    def test_missing_citizen_fails(self):
        out = verify("labor_toggle",
                     {"unit": "Nobody", "labor": "BREWING",
                      "on": True},
                     _state(units=[]), _state(units=[]))
        self.assertEqual(out.outcome, FAIL)

    def test_missing_units_section_is_unverifiable(self):
        out = verify("labor_toggle",
                     {"unit": "Mestthos", "labor": "BREWING",
                      "on": True},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)


class TestQueueJob(unittest.TestCase):
    def _brew_job(self, id):
        return _job(id, type="CustomReaction", job_type=211,
                    reaction="BREW_DRINK_FROM_PLANT")

    def test_queued_job_passes(self):
        before = _state(jobs=[])
        after = _state(jobs=[self._brew_job(101)])
        out = verify("queue_job",
                     {"building_id": 8, "job": "brew", "count": 1},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_no_new_job_fails(self):
        before = _state(jobs=[self._brew_job(101)])
        after = _state(jobs=[self._brew_job(101)])
        out = verify("queue_job",
                     {"building_id": 8, "job": "brew", "count": 1},
                     before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_wrong_reaction_does_not_count(self):
        # A MAKE WOODEN BED reaction is not a brew, even though
        # both are CustomReaction jobs.
        before = _state(jobs=[])
        after = _state(jobs=[_job(101, type="CustomReaction",
                                  job_type=211,
                                  reaction="MAKE WOODEN BED")])
        out = verify("queue_job",
                     {"building_id": 8, "job": "brew", "count": 1},
                     before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_unknown_job_is_unverifiable(self):
        out = verify("queue_job",
                     {"building_id": 8, "job": "smelt", "count": 1},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_make_slab_passes_by_name(self):
        # LP-13 / GLM T2f: the action-level spec these lacked.
        before = _state(jobs=[])
        after = _state(jobs=[_job(201, type="ConstructSlab",
                                  job_type=212)])
        out = verify("queue_job",
                     {"building_id": 9, "job": "make_slab",
                      "count": 1},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_engrave_slab_passes_by_name(self):
        before = _state(jobs=[])
        after = _state(jobs=[_job(202, type="EngraveSlab",
                                  job_type=213)])
        out = verify("queue_job",
                     {"building_id": 9, "job": "engrave_slab",
                      "count": 1},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_make_craft_passes_by_name(self):
        # LP-26: the craft relief's queue step.
        before = _state(jobs=[])
        after = _state(jobs=[_job(203, type="MakeCrafts",
                                  job_type=83)])
        out = verify("queue_job",
                     {"building_id": 21, "job": "make_craft",
                      "count": 1},
                     before, after)
        self.assertEqual(out.outcome, PASS)

    def test_plain_job_wrong_name_fails_despite_number(self):
        # The drift detector: a job carrying the fixture number
        # (83) but the WRONG live name (MintCoins — what fixture
        # 84 would be if the list shifted) is NOT a craft. A
        # number-only match would pass this and hide the drift.
        before = _state(jobs=[])
        after = _state(jobs=[_job(203, type="MintCoins",
                                  job_type=83)])
        out = verify("queue_job",
                     {"building_id": 21, "job": "make_craft",
                      "count": 1},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("MakeCrafts", out.reason)

    def test_cook_passes_by_name_despite_number(self):
        # PrepareMeal was fixture 114 but live 115 before the
        # 2026-12-04 re-derivation: a queued cook reading 115
        # must pass, and one reading the stale fixture number
        # must pass too — the name is the match, tolerant of a
        # drifted number in either direction.
        for number in (114, 115):
            with self.subTest(number=number):
                before = _state(jobs=[])
                after = _state(jobs=[_job(204, type="PrepareMeal",
                                          job_type=number)])
                out = verify(
                    "queue_job",
                    {"building_id": 12, "job": "cook", "count": 1},
                    before, after)
                self.assertEqual(out.outcome, PASS)

    def test_manager_order_names_plain_job(self):
        # make_slab orders as ConstructSlab, not CustomReaction.
        before = _state(manager_orders=[])
        after = _state(manager_orders=[
            _order("ConstructSlab", 1, 1)])
        out = verify("manager_order_create",
                     {"job_type": "make_slab", "amount": 1},
                     before, after)
        self.assertEqual(out.outcome, PASS)


class TestQueueJobLimitingFactor(unittest.TestCase):
    """M6: a queue_job shortfall names its limiting factor (or says
    the stocks do not explain it), from the batch-collect stocks.

    Replays the live shortfall shapes in the S2 journal copy
    (read-only): decision 437 (brew x5, 0 -> 1 — the action
    reported 5 job ids, so the jobs left the queue between the
    action's re-read and the batch collect) and decision 579
    (cook x2, 1 -> 2). The design's barrel example (brew x10,
    0 -> 8 with 8 empty barrels) is the first test. The stocks
    here are constructed — the journal carries no stock snapshot
    at verification time — so each test states the stocks it
    assumes."""

    def _brew_jobs(self, n, start=101):
        return [_job(start + i, type="CustomReaction", job_type=211,
                     reaction="BREW_DRINK_FROM_PLANT")
                for i in range(n)]

    def _brew_stocks(self, barrels, plants, stacks=None):
        # stacks=None builds an old collect without the key (the
        # units row still governs); pass stacks explicitly for a
        # new-collect shape.
        stocks = {"empty_barrels": barrels,
                  "by_material": [
                      {"type": "PLANT",
                       "material": "PLANT:PLUMP_HELMET:DRINK",
                       "units": plants, "brewable": True}]}
        if stacks is not None:
            stocks["brewable_stacks"] = stacks
        return stocks

    def test_brew_shortfall_names_barrels(self):
        # The design's example: 10 wanted, 8 landed, 8 barrels.
        before = _state(jobs=[])
        after = _state(jobs=self._brew_jobs(8),
                       stocks=self._brew_stocks(8, 57))
        out = verify("queue_job",
                     {"building_id": 5, "job": "brew", "count": 10},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("0 -> 8 (delta 8)", out.reason)
        self.assertIn("2 short — only 8 empty barrels in stock",
                      out.reason)

    def test_brew_shortfall_names_plants(self):
        # Old-collect shape (no brewable_stacks key): the units
        # row still governs, exactly as before the field existed.
        before = _state(jobs=[])
        after = _state(
            jobs=self._brew_jobs(8),
            stocks={"empty_barrels": 20,
                    "by_material": [
                        {"type": "PLANT",
                         "material": "PLANT:PLUMP_HELMET:DRINK",
                         "units": 8, "brewable": True},
                        # Non-brewable plants do not count.
                        {"type": "PLANT",
                         "material": "PLANT:DIMPLE_CUP:DRINK",
                         "units": 50, "brewable": False}]})
        out = verify("queue_job",
                     {"building_id": 5, "job": "brew", "count": 10},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("2 short — only 8 brewable plants in stock",
                      out.reason)

    def test_brew_shortfall_names_stacks(self):
        # The binding shape: 57 units in 3 stacks, 20 barrels,
        # brew x5, 3 landed (one per stack) — the units and the
        # barrels both cover the ask, the stacks do not. The clause
        # names the stacks with the units as the secondary number,
        # not the plants the old clause would have blamed (or the
        # "stocks do not explain it" the units alone would land
        # in — the exact hole this field closes).
        before = _state(jobs=[])
        after = _state(
            jobs=self._brew_jobs(3),
            stocks=self._brew_stocks(20, 57, stacks=3))
        out = verify("queue_job",
                     {"building_id": 5, "job": "brew", "count": 5},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn(
            "2 short — only 3 brewable stacks in stock "
            "(57 brewable plant units)", out.reason)
        self.assertNotIn("only 57 brewable plants", out.reason)

    def test_brew_shortfall_stacks_cover_says_so_with_both_numbers(self):
        # Decision 437's shape with the new field: brew x5,
        # 0 -> 1, with stocks that cover the whole ask — the
        # limiter is not a material, and the reason says so with
        # both numbers (units first, stacks second).
        before = _state(jobs=[])
        after = _state(jobs=self._brew_jobs(1),
                       stocks=self._brew_stocks(8, 57, stacks=57))
        out = verify("queue_job",
                     {"building_id": 1, "job": "brew", "count": 5},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn(
            "stocks do not explain it (57 brewable plants, "
            "57 brewable stacks, 8 empty barrels in stock)",
            out.reason)
        self.assertNotIn("short — only", out.reason)

    def test_brew_shortfall_barrels_still_bind_over_stacks(self):
        # Barrels tighter than stacks (2 barrels, 3 stacks, x5):
        # the tightest row wins, so barrels are named, not stacks.
        before = _state(jobs=[])
        after = _state(
            jobs=self._brew_jobs(2),
            stocks=self._brew_stocks(2, 57, stacks=3))
        out = verify("queue_job",
                     {"building_id": 5, "job": "brew", "count": 5},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("3 short — only 2 empty barrels in stock",
                      out.reason)
        self.assertNotIn("brewable stacks", out.reason)

    def test_brew_shortfall_malformed_stacks_degrades_to_units(self):
        # A malformed stacks value skips just that row — the
        # units row still governs, never a raise, never a guess.
        before = _state(jobs=[])
        after = _state(
            jobs=self._brew_jobs(8),
            stocks={"empty_barrels": 20,
                    "brewable_stacks": "three",
                    "by_material": [
                        {"type": "PLANT",
                         "material": "PLANT:PLUMP_HELMET:DRINK",
                         "units": 8, "brewable": True}]})
        out = verify("queue_job",
                     {"building_id": 5, "job": "brew", "count": 10},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("2 short — only 8 brewable plants in stock",
                      out.reason)

    def test_brew_shortfall_stocks_cover_says_so(self):
        # Decision 437's shape: brew x5, 0 -> 1, with stocks that
        # cover the whole ask — the limiter is not a material, and
        # the reason says so with the numbers instead of blaming
        # barrels or plants.
        before = _state(jobs=[])
        after = _state(jobs=self._brew_jobs(1),
                       stocks=self._brew_stocks(8, 57))
        out = verify("queue_job",
                     {"building_id": 1, "job": "brew", "count": 5},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn(
            "stocks do not explain it (57 brewable plants, "
            "8 empty barrels in stock)", out.reason)
        self.assertNotIn("short — only", out.reason)

    def test_cook_shortfall_names_cookable_food_stacks(self):
        # Decision 579's shape: cook x2, 0 -> 1, with 1 edible
        # raw stack — a meal needs 1 stack each (live 2026-12-04),
        # so 1 stack covers one meal, not two.
        before = _state(jobs=[_job(4165, type="PrepareMeal",
                                   job_type=115)])
        after = _state(jobs=[_job(4165, type="PrepareMeal",
                                  job_type=115),
                             _job(4166, type="PrepareMeal",
                                  job_type=115)],
                       stocks={"raw_food_stacks": 1})
        out = verify("queue_job",
                     {"building_id": 2, "job": "cook", "count": 2},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn(
            "1 short — only 1 cookable food stacks in stock",
            out.reason)

    def test_make_barrel_shortfall_names_wood(self):
        before = _state(jobs=[])
        after = _state(
            jobs=[_job(301, type="CustomReaction", job_type=211,
                       reaction="MAKE WOODEN BARREL")],
            stocks={"wood_units": 2})
        out = verify(
            "queue_job",
            {"building_id": 7, "job": "make_barrel", "count": 3},
            before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("2 short — only 2 wood in stock", out.reason)

    def test_make_craft_uses_best_alternative(self):
        # LP-26: a craft is stone OR wood. Stone 0, wood 1, three
        # wanted, one landed — wood is the better chance and still
        # short, so it is named; with wood 5 the stocks cover the
        # ask and the reason says so.
        for wood, wanted in ((1, "2 short — only 1 wood in stock"),
                             (5, "stocks do not explain it "
                                  "(5 wood in stock)")):
            with self.subTest(wood=wood):
                before = _state(jobs=[])
                after = _state(
                    jobs=[_job(203, type="MakeCrafts", job_type=83)],
                    stocks={"stone_units": 0, "wood_units": wood})
                out = verify(
                    "queue_job",
                    {"building_id": 21, "job": "make_craft",
                     "count": 3},
                    before, after)
                self.assertEqual(out.outcome, FAIL)
                self.assertIn(wanted, out.reason)

    def test_no_stocks_section_adds_nothing(self):
        before = _state(jobs=[])
        after = _state(jobs=self._brew_jobs(1))
        out = verify("queue_job",
                     {"building_id": 1, "job": "brew", "count": 5},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("0 -> 1 (delta 1)", out.reason)
        self.assertNotIn("short —", out.reason)
        self.assertNotIn("stocks do not explain", out.reason)

    def test_unknown_row_adds_nothing(self):
        # Barrels alone cover the ask, but the plant stock is
        # unknown (no by_material table) — the alternative cannot
        # be proven to cover, and no row can be named, so the
        # reason stays delta-only rather than guessing.
        before = _state(jobs=[])
        after = _state(jobs=self._brew_jobs(1),
                       stocks={"empty_barrels": 8})
        out = verify("queue_job",
                     {"building_id": 1, "job": "brew", "count": 5},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertNotIn("short —", out.reason)
        self.assertNotIn("stocks do not explain", out.reason)

    def test_brewable_flag_fallback_counts_unflagged_plants(self):
        # An old collect carries no brewable flag: PLANT entries
        # count (same fallback as materials.is_brewable_entry).
        before = _state(jobs=[])
        after = _state(
            jobs=self._brew_jobs(8),
            stocks={"empty_barrels": 20,
                    "by_material": [
                        {"type": "PLANT",
                         "material": "PLANT:PLUMP_HELMET:DRINK",
                         "units": 4}]})
        out = verify("queue_job",
                     {"building_id": 5, "job": "brew", "count": 10},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("only 4 brewable plants in stock", out.reason)

    def test_malformed_stocks_degrade_to_delta_only(self):
        # A bool barrel count, a string units value, a non-dict
        # by_material entry: unknown, never a raise, never a
        # guessed limiter.
        before = _state(jobs=[])
        after = _state(
            jobs=self._brew_jobs(1),
            stocks={"empty_barrels": True,
                    "by_material": [
                        "not-a-dict",
                        {"type": "PLANT", "brewable": True,
                         "units": "many"}]})
        out = verify("queue_job",
                     {"building_id": 1, "job": "brew", "count": 5},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("0 -> 1 (delta 1)", out.reason)
        self.assertNotIn("short —", out.reason)
        self.assertNotIn("stocks do not explain", out.reason)

    def test_pass_carries_no_clause(self):
        before = _state(jobs=[])
        after = _state(jobs=self._brew_jobs(1),
                       stocks=self._brew_stocks(8, 57))
        out = verify("queue_job",
                     {"building_id": 8, "job": "brew", "count": 1},
                     before, after)
        self.assertEqual(out.outcome, PASS)
        self.assertNotIn("short", out.reason)


class TestQueueJobMaterialsDrift(unittest.TestCase):
    """M6: _QUEUE_JOB_MATERIALS is a copy of the materials tables
    (postcondition.py) — this test keeps the two in step. A job
    added to materials.JOB_MATERIALS (or an alternative in
    JOB_MATERIAL_ALTERNATIVES) without a matching row here would
    silently lose its limiting-factor clause (an unknown job
    returns ""), so the tables must agree on (stock, per_job)
    per alternative, and the key sets must match."""

    def test_materials_tables_agree(self):
        from dfagent_harness.materials import (
            JOB_MATERIAL_ALTERNATIVES, JOB_MATERIALS)
        from dfagent_harness.postcondition import (
            _QUEUE_JOB_MATERIALS)

        def _rows(rows):
            return tuple(sorted(
                (r["stock"], r["per_job"]) for r in rows))

        def _alts(job):
            if job in JOB_MATERIAL_ALTERNATIVES:
                return sorted(
                    _rows(alt) for alt in
                    JOB_MATERIAL_ALTERNATIVES[job])
            rows = JOB_MATERIALS[job]
            return [_rows(rows)] if rows else []

        self.assertEqual(sorted(_QUEUE_JOB_MATERIALS),
                         sorted(JOB_MATERIALS),
                         "M6 table keys drifted from JOB_MATERIALS")
        for job, alternatives in sorted(_QUEUE_JOB_MATERIALS.items()):
            got = sorted(tuple(sorted(
                (key, per_job) for key, per_job, _label in rows))
                for rows in alternatives)
            self.assertEqual(got, _alts(job),
                             f"M6 table drifted from materials for {job}")


class TestTasks(unittest.TestCase):
    def test_brew_drink_increase_passes(self):
        before = _state(stocks={"drink_units": 64})
        after = _state(stocks={"drink_units": 69})
        out = verify("task:brew", {}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_brew_job_queued_passes(self):
        before = _state(stocks={"drink_units": 64},
                        jobs=[])
        after = _state(stocks={"drink_units": 64},
                       jobs=[_job(101, type="CustomReaction",
                                  job_type=211,
                                  reaction="BREW_DRINK_FROM_PLANT")])
        out = verify("task:brew", {}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_brew_no_job_no_drink_fails(self):
        # The required case: a brew with no job and no drink
        # change fails, with a reason naming both.
        before = _state(stocks={"drink_units": 64}, jobs=[])
        after = _state(stocks={"drink_units": 64}, jobs=[])
        out = verify("task:brew", {}, before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("64", out.reason)
        self.assertIn("brew", out.reason.lower())

    def test_cook_meals_in_stock_pass(self):
        # Live 2026-12-04: a manager-order meal replaces one raw
        # stack with one FOOD stack, so completion is FOOD stacks
        # up — food_units never moves across real cooking.
        before = _state(items=[{"type": "FOOD", "stacks": 0,
                                "units": 0}])
        after = _state(items=[{"type": "FOOD", "stacks": 1,
                               "units": 5}])
        out = verify("task:cook", {"count": 1}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_cook_food_units_rise_alone_does_not_pass(self):
        # The old rule ("food must increase") is gone: a
        # food_units rise proves nothing about cooking (fishing
        # raises it too) and a real cook never raises it.
        before = _state(stocks={"food_units": 90},
                        items=[{"type": "FOOD", "stacks": 0,
                                "units": 0}])
        after = _state(stocks={"food_units": 95},
                       items=[{"type": "FOOD", "stacks": 0,
                              "units": 0}], jobs=[])
        out = verify("task:cook", {}, before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_cook_no_change_fails(self):
        before = _state(items=[{"type": "FOOD", "stacks": 2,
                                "units": 10}], jobs=[])
        after = _state(items=[{"type": "FOOD", "stacks": 2,
                               "units": 10}], jobs=[])
        out = verify("task:cook", {}, before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_cook_order_pending_passes(self):
        # A pending PrepareMeal manager order is a cook in
        # progress: the meals have not landed yet, but the order
        # is being worked.
        before = _state(items=[{"type": "FOOD", "stacks": 2,
                                "units": 10}], jobs=[])
        after = _state(items=[{"type": "FOOD", "stacks": 2,
                               "units": 10}],
                       manager_orders=[_order(
                           "PrepareMeal", 1, 2, id=7)])
        out = verify("task:cook", {}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_cook_stale_pending_order_does_not_pass(self):
        # Gate fix-up 2026-12-04: a timed-out task:cook leaves
        # its order pending. The next task's verification names
        # its own order_id, so a stale pending order from the
        # earlier task must not pass this one when no meal landed.
        before = _state(items=[{"type": "FOOD", "stacks": 2,
                                "units": 10}], jobs=[])
        after = _state(items=[{"type": "FOOD", "stacks": 2,
                               "units": 10}],
                       manager_orders=[_order(
                           "PrepareMeal", 1, 2, id=7)])
        out = verify("task:cook", {"count": 1, "order_id": 9},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("FOOD stacks went 2 -> 2", out.reason)

    def test_cook_own_pending_order_passes(self):
        # The scoped twin of the unscoped pass: the pending order
        # IS this task's order, so it is still a cook in progress.
        before = _state(items=[{"type": "FOOD", "stacks": 2,
                                "units": 10}], jobs=[])
        after = _state(items=[{"type": "FOOD", "stacks": 2,
                               "units": 10}],
                       manager_orders=[_order(
                           "PrepareMeal", 1, 2, id=7)])
        out = verify("task:cook", {"count": 1, "order_id": 7},
                     before, after)
        self.assertEqual(out.outcome, PASS)
        self.assertIn("#7", out.reason)

    def test_cook_queued_with_items_passes(self):
        # A queued cook carrying an item is work in progress:
        # the product has not landed yet, but the job can
        # complete. (A manager-created cook job carries one item
        # and cooks; the harness's own direct jobs never carry
        # one — see the cook spec comment — so in practice this
        # branch covers manager-created jobs, not queue_job's.)
        before = _state(items=[{"type": "FOOD", "stacks": 0,
                                "units": 0}], jobs=[])
        after = _state(items=[{"type": "FOOD", "stacks": 0,
                               "units": 0}],
                       jobs=[_job(204, type="PrepareMeal",
                                  job_type=115, job_item_count=1)])
        out = verify("task:cook", {}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_cook_bare_queued_fails(self):
        # 2026-12-04: a bare PrepareMeal (0 job_items) is claimed
        # and "worked" and vanishes with no food transformed — so
        # a queued job with 0 items is a failure, not a pass.
        before = _state(items=[{"type": "FOOD", "stacks": 0,
                                "units": 0}], jobs=[])
        after = _state(items=[{"type": "FOOD", "stacks": 0,
                               "units": 0}],
                       jobs=[_job(204, type="PrepareMeal",
                                  job_type=115, job_item_count=0)])
        out = verify("task:cook", {}, before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("bare", out.reason)

    def test_cook_queued_without_count_is_unverifiable(self):
        # A collect predating job_item_count cannot tell a bare
        # cook from a real one: unverifiable, never a pass.
        before = _state(items=[{"type": "FOOD", "stacks": 0,
                                "units": 0}], jobs=[])
        after = _state(items=[{"type": "FOOD", "stacks": 0,
                               "units": 0}],
                       jobs=[_job(204, type="PrepareMeal",
                                  job_type=115)])
        out = verify("task:cook", {}, before, after)
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_cook_no_items_section_is_unverifiable(self):
        # Without the items section there is no FOOD count to
        # compare: unverifiable, never a pass or a fail.
        before = _state(stocks={"food_units": 90}, jobs=[])
        after = _state(stocks={"food_units": 90}, jobs=[])
        out = verify("task:cook", {}, before, after)
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def _bars(self, units):
        return {"by_material": [{"type": "BAR",
                                 "material": "INORGANIC:GOLD",
                                 "units": units}]}

    def test_smelt_bars_in_stock_pass(self):
        # Live 2026-12-04 (job #1271): 1 native-gold boulder +
        # 1 charcoal -> 4 gold bars. Completion is BAR units up
        # by 4 per smelt.
        before = _state(stocks=self._bars(0), jobs=[])
        after = _state(stocks=self._bars(4), jobs=[])
        out = verify("task:smelt_ore",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_smelt_two_smelts_pass(self):
        before = _state(stocks=self._bars(0), jobs=[])
        after = _state(stocks=self._bars(8), jobs=[])
        out = verify("task:smelt_ore",
                     {"count": 2, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_smelt_partial_bars_fail(self):
        # 2 bars is not a smelt: one boulder yields four.
        before = _state(stocks=self._bars(0), jobs=[])
        after = _state(stocks=self._bars(2), jobs=[])
        out = verify("task:smelt_ore",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("4 GOLD bar", out.reason)

    def test_smelt_no_change_fails(self):
        before = _state(stocks=self._bars(0), jobs=[])
        after = _state(stocks=self._bars(0), jobs=[])
        out = verify("task:smelt_ore",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_smelt_order_pending_passes(self):
        # A pending SmeltOre manager order is a smelt in
        # progress: the bars have not landed yet, but the order
        # is being worked.
        before = _state(stocks=self._bars(0), jobs=[])
        after = _state(stocks=self._bars(0),
                       manager_orders=[_order(
                           "SmeltOre", 1, 2, id=3)])
        out = verify("task:smelt_ore",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_smelt_stale_pending_order_does_not_pass(self):
        # The cook gate fix-up, same shape: a timed-out
        # task:smelt_ore leaves its order pending, and a stale
        # pending order from the earlier task must not pass
        # this one when no bar landed.
        before = _state(stocks=self._bars(0), jobs=[])
        after = _state(stocks=self._bars(0),
                       manager_orders=[_order(
                           "SmeltOre", 1, 2, id=3)])
        out = verify("task:smelt_ore",
                     {"count": 1, "product": "GOLD", "order_id": 9},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("BAR went 0 -> 0", out.reason)

    def test_smelt_own_pending_order_passes(self):
        before = _state(stocks=self._bars(0), jobs=[])
        after = _state(stocks=self._bars(0),
                       manager_orders=[_order(
                           "SmeltOre", 1, 2, id=3)])
        out = verify("task:smelt_ore",
                     {"count": 1, "product": "GOLD", "order_id": 3},
                     before, after)
        self.assertEqual(out.outcome, PASS)
        self.assertIn("#3", out.reason)

    def test_smelt_queued_with_two_items_passes(self):
        # A queued smelt carrying two items is work in progress:
        # the manager-created job carries [BOULDER ore] + [BAR
        # fuel] (job #1271, live 2026-12-04).
        before = _state(stocks=self._bars(0), jobs=[])
        after = _state(stocks=self._bars(0),
                       jobs=[_job(1271, type="SmeltOre",
                                  job_type=90, job_item_count=2)])
        out = verify("task:smelt_ore",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_smelt_queued_with_one_item_fails(self):
        # One item is not the working shape: the live job
        # carries an ore boulder AND a fuel bar.
        before = _state(stocks=self._bars(0), jobs=[])
        after = _state(stocks=self._bars(0),
                       jobs=[_job(1271, type="SmeltOre",
                                  job_type=90, job_item_count=1)])
        out = verify("task:smelt_ore",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("fewer than 2", out.reason)

    def test_smelt_bare_queued_fails(self):
        # A bare SmeltOre (0 job_items) runs its timer and
        # vanishes producing nothing (r2-20) — a failure, not
        # a pass.
        before = _state(stocks=self._bars(0), jobs=[])
        after = _state(stocks=self._bars(0),
                       jobs=[_job(1271, type="SmeltOre",
                                  job_type=90, job_item_count=0)])
        out = verify("task:smelt_ore",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_smelt_queued_without_count_is_unverifiable(self):
        # A collect predating job_item_count cannot tell a bare
        # smelt from a real one: unverifiable, never a pass.
        before = _state(stocks=self._bars(0), jobs=[])
        after = _state(stocks=self._bars(0),
                       jobs=[_job(1271, type="SmeltOre",
                                  job_type=90)])
        out = verify("task:smelt_ore",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_smelt_no_stocks_section_is_unverifiable(self):
        # Without the stocks section there is no bar count to
        # compare: unverifiable, never a pass or a fail.
        before = _state(jobs=[])
        after = _state(jobs=[])
        out = verify("task:smelt_ore",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_smelt_missing_product_raises(self):
        # Without the metal named no bar row can be read, and
        # this module never guesses a product from the ore.
        before = _state(stocks=self._bars(0), jobs=[])
        after = _state(stocks=self._bars(4), jobs=[])
        with self.assertRaises(ValueError):
            verify("task:smelt_ore", {"count": 1}, before, after)

    def _weapons(self, units):
        return {"by_material": [{"type": "WEAPON",
                                 "material": "INORGANIC:GOLD",
                                 "units": units}]}

    def test_weapon_in_stock_pass(self):
        # Live 2026-12-04 (job #266): 1 gold bar + 1 charcoal ->
        # 1 gold short sword. Completion is WEAPON units up by 1
        # per weapon.
        before = _state(stocks=self._weapons(0), jobs=[])
        after = _state(stocks=self._weapons(1), jobs=[])
        out = verify("task:make_weapon",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_weapon_two_weapons_pass(self):
        before = _state(stocks=self._weapons(0), jobs=[])
        after = _state(stocks=self._weapons(2), jobs=[])
        out = verify("task:make_weapon",
                     {"count": 2, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_weapon_no_change_fails(self):
        before = _state(stocks=self._weapons(0), jobs=[])
        after = _state(stocks=self._weapons(0), jobs=[])
        out = verify("task:make_weapon",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_weapon_order_pending_passes(self):
        # A pending MakeWeapon manager order is a weapon in
        # progress: the weapon has not landed yet, but the order
        # is being worked.
        before = _state(stocks=self._weapons(0), jobs=[])
        after = _state(stocks=self._weapons(0),
                       manager_orders=[_order(
                           "MakeWeapon", 1, 1, id=3)])
        out = verify("task:make_weapon",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_weapon_stale_pending_order_does_not_pass(self):
        # The cook gate fix-up, same shape: a timed-out
        # task:make_weapon leaves its order pending, and a stale
        # pending order from the earlier task must not pass
        # this one when no weapon landed.
        before = _state(stocks=self._weapons(0), jobs=[])
        after = _state(stocks=self._weapons(0),
                       manager_orders=[_order(
                           "MakeWeapon", 1, 1, id=3)])
        out = verify("task:make_weapon",
                     {"count": 1, "product": "GOLD", "order_id": 9},
                     before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("WEAPON went 0 -> 0", out.reason)

    def test_weapon_own_pending_order_passes(self):
        before = _state(stocks=self._weapons(0), jobs=[])
        after = _state(stocks=self._weapons(0),
                       manager_orders=[_order(
                           "MakeWeapon", 1, 1, id=3)])
        out = verify("task:make_weapon",
                     {"count": 1, "product": "GOLD", "order_id": 3},
                     before, after)
        self.assertEqual(out.outcome, PASS)
        self.assertIn("#3", out.reason)

    def test_weapon_queued_with_two_items_passes(self):
        # A queued weapon job carrying two items is work in
        # progress: the manager-created job carries [BAR metal] +
        # [BAR fuel] (job #266, live 2026-12-04).
        before = _state(stocks=self._weapons(0), jobs=[])
        after = _state(stocks=self._weapons(0),
                       jobs=[_job(266, type="MakeWeapon",
                                  job_type=97, job_item_count=2)])
        out = verify("task:make_weapon",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_weapon_queued_with_one_item_fails(self):
        # One item is not the working shape: the live job
        # carries a metal bar AND a fuel bar.
        before = _state(stocks=self._weapons(0), jobs=[])
        after = _state(stocks=self._weapons(0),
                       jobs=[_job(266, type="MakeWeapon",
                                  job_type=97, job_item_count=1)])
        out = verify("task:make_weapon",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("fewer than 2", out.reason)

    def test_weapon_bare_queued_fails(self):
        # A bare MakeWeapon (0 job_items) produces nothing — a
        # failure, not a pass.
        before = _state(stocks=self._weapons(0), jobs=[])
        after = _state(stocks=self._weapons(0),
                       jobs=[_job(266, type="MakeWeapon",
                                  job_type=97, job_item_count=0)])
        out = verify("task:make_weapon",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_weapon_queued_without_count_is_unverifiable(self):
        # A collect predating job_item_count cannot tell a bare
        # weapon job from a real one: unverifiable, never a pass.
        before = _state(stocks=self._weapons(0), jobs=[])
        after = _state(stocks=self._weapons(0),
                       jobs=[_job(266, type="MakeWeapon",
                                  job_type=97)])
        out = verify("task:make_weapon",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_weapon_no_stocks_section_is_unverifiable(self):
        # Without the stocks section there is no weapon count to
        # compare: unverifiable, never a pass or a fail.
        before = _state(jobs=[])
        after = _state(jobs=[])
        out = verify("task:make_weapon",
                     {"count": 1, "product": "GOLD"}, before, after)
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_weapon_missing_product_raises(self):
        # Without the metal named no weapon row can be read, and
        # this module never guesses a product from the bar.
        before = _state(stocks=self._weapons(0), jobs=[])
        after = _state(stocks=self._weapons(1), jobs=[])
        with self.assertRaises(ValueError):
            verify("task:make_weapon", {"count": 1}, before, after)

    def test_ensure_manager_office_is_unverifiable(self):
        # Deliberate: the office lives in the rooms read, not in
        # any observe section, so no observe state can show it.
        # The action verifies itself by a rooms re-read; this
        # check never claims an office it cannot see.
        out = verify("ensure_manager_office", {}, _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)
        self.assertIn("not visible", out.reason)

    def test_make_slab_product_passes(self):
        before = _state(items=[{"type": "SLAB", "units": 0}],
                        jobs=[])
        after = _state(items=[{"type": "SLAB", "units": 1}],
                       jobs=[])
        out = verify("task:make_slab", {}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_make_slab_queued_with_items_passes(self):
        # A slab carrying its stone is work in progress.
        before = _state(items=[{"type": "SLAB", "units": 0}],
                        jobs=[])
        after = _state(items=[{"type": "SLAB", "units": 0}],
                       jobs=[_job(201, type="ConstructSlab",
                                  job_type=212, job_item_count=1)])
        out = verify("task:make_slab", {}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_make_slab_bare_queued_fails(self):
        # 2026-12-03: the old check passed on "job queued" and
        # masked 8 bare slabs producing nothing. A queued
        # ConstructSlab with 0 job_items fails.
        before = _state(items=[{"type": "SLAB", "units": 0}],
                        jobs=[])
        after = _state(items=[{"type": "SLAB", "units": 0}],
                       jobs=[_job(201, type="ConstructSlab",
                                  job_type=212, job_item_count=0)])
        out = verify("task:make_slab", {}, before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("bare", out.reason)

    def test_make_slab_queued_without_count_is_unverifiable(self):
        before = _state(items=[{"type": "SLAB", "units": 0}],
                        jobs=[])
        after = _state(items=[{"type": "SLAB", "units": 0}],
                       jobs=[_job(201, type="ConstructSlab",
                                  job_type=212)])
        out = verify("task:make_slab", {}, before, after)
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_engrave_slab_queued_with_items_passes(self):
        before = _state(jobs=[])
        after = _state(jobs=[_job(202, type="EngraveSlab",
                                  job_type=213, job_item_count=1)])
        out = verify("task:engrave_slab", {}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_engrave_slab_bare_queued_fails(self):
        # 2026-12-04: a bare EngraveSlab vanishes in under 20 s
        # with the slab still blank.
        before = _state(jobs=[])
        after = _state(jobs=[_job(202, type="EngraveSlab",
                                  job_type=213, job_item_count=0)])
        out = verify("task:engrave_slab", {}, before, after)
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("bare", out.reason)

    def test_engrave_slab_queued_without_count_is_unverifiable(self):
        before = _state(jobs=[])
        after = _state(jobs=[_job(202, type="EngraveSlab",
                                  job_type=213)])
        out = verify("task:engrave_slab", {}, before, after)
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_engrave_slab_no_job_is_unverifiable(self):
        # The items section cannot tell blank from engraved, so a
        # finished engraving with no queued job stays
        # unverifiable (unchanged from before this track).
        before = _state(jobs=[])
        after = _state(jobs=[])
        out = verify("task:engrave_slab", {}, before, after)
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_make_barrel_stock_increase_passes(self):
        before = _state(stocks={"barrels": 15}, jobs=[])
        after = _state(stocks={"barrels": 16}, jobs=[])
        out = verify("task:make_barrel", {}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_make_bed_item_increase_passes(self):
        before = _state(items=[{"type": "BED", "units": 2}],
                        jobs=[])
        after = _state(items=[{"type": "BED", "units": 3}],
                       jobs=[])
        out = verify("task:make_bed", {}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_gather_job_present_passes(self):
        before = _state(jobs=[], stocks={"food_units": 90})
        after = _state(
            jobs=[_job(3, type="GatherPlants", job_type=57)],
            stocks={"food_units": 90})
        out = verify("task:gather", {}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_gather_nothing_fails(self):
        before = _state(jobs=[], stocks={"food_units": 90})
        after = _state(jobs=[], stocks={"food_units": 90})
        out = verify("task:gather", {}, before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_farm_seeds_decrease_passes(self):
        before = _state(jobs=[], stocks={"seeds_units": 10})
        after = _state(jobs=[], stocks={"seeds_units": 7})
        out = verify("task:farm", {}, before, after)
        self.assertEqual(out.outcome, PASS)

    def test_stock_drink_is_drink_check(self):
        before = _state(stocks={"drink_units": 64}, jobs=[])
        after = _state(stocks={"drink_units": 64}, jobs=[])
        out = verify("task:stock_drink", {}, before, after)
        self.assertEqual(out.outcome, FAIL)

    def test_unknown_task_is_unverifiable(self):
        out = verify("task:smelt", {}, _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)


class TestPause(unittest.TestCase):
    def test_pause_state_matches(self):
        out = verify("pause", {"paused": True},
                     _state(status={"paused": False}),
                     _state(status={"paused": True}))
        self.assertEqual(out.outcome, PASS)

    def test_pause_state_mismatch_fails(self):
        out = verify("pause", {"paused": True},
                     _state(status={"paused": False}),
                     _state(status={"paused": False}))
        self.assertEqual(out.outcome, FAIL)


class TestSuspendResume(unittest.TestCase):
    """VG-23: the suspend/resume postcondition reads the job's
    suspend flag in state_after."""

    def test_suspend_passes_when_flag_set(self):
        out = verify("suspend_job", {"job_id": 5754},
                     _state(jobs=[{"id": 5754,
                                   "type": "PickupEquipment",
                                   "suspend": False}]),
                     _state(jobs=[{"id": 5754,
                                   "type": "PickupEquipment",
                                   "suspend": True}]))
        self.assertEqual(out.outcome, PASS)

    def test_suspend_fails_when_flag_clear(self):
        out = verify("suspend_job", {"job_id": 5754},
                     _state(jobs=[{"id": 5754,
                                   "type": "PickupEquipment",
                                   "suspend": False}]),
                     _state(jobs=[{"id": 5754,
                                   "type": "PickupEquipment",
                                   "suspend": False}]))
        self.assertEqual(out.outcome, FAIL)

    def test_resume_passes_when_flag_clear(self):
        out = verify("resume_job", {"job_id": 5754},
                     _state(jobs=[{"id": 5754,
                                   "type": "PickupEquipment",
                                   "suspend": True}]),
                     _state(jobs=[{"id": 5754,
                                   "type": "PickupEquipment",
                                   "suspend": False}]))
        self.assertEqual(out.outcome, PASS)

    def test_resume_fails_when_flag_set(self):
        out = verify("resume_job", {"job_id": 5754},
                     _state(jobs=[{"id": 5754,
                                   "type": "PickupEquipment",
                                   "suspend": True}]),
                     _state(jobs=[{"id": 5754,
                                   "type": "PickupEquipment",
                                   "suspend": True}]))
        self.assertEqual(out.outcome, FAIL)

    def test_job_gone_is_unverifiable(self):
        out = verify("suspend_job", {"job_id": 5754},
                     _state(jobs=[{"id": 5754,
                                   "type": "PickupEquipment",
                                   "suspend": False}]),
                     _state(jobs=[]))
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_no_jobs_section_is_unverifiable(self):
        out = verify("suspend_job", {"job_id": 5754},
                     _state(), _state())
        self.assertEqual(out.outcome, UNVERIFIABLE)

    def test_malformed_job_id_raises(self):
        with self.assertRaises(ValueError):
            verify("suspend_job", {"job_id": "5754"},
                   _state(), _state())
        with self.assertRaises(ValueError):
            verify("resume_job", {"job_id": True},
                   _state(), _state())


class TestJobSpecName(unittest.TestCase):
    """job_spec_name(): the JOB_SPECS name for a queued job's
    (job_type, reaction) — the assembler names queued jobs with
    this, so the snapshot speaks the catalog's vocabulary.
    Values are the live ones (actions.JOB_SPECS)."""

    def test_reaction_jobs_need_both_fields(self):
        self.assertEqual(
            job_spec_name(211, "BREW_DRINK_FROM_PLANT"), "brew")
        self.assertEqual(
            job_spec_name(211, "BREW_DRINK_FROM_PLANT_GROWTH"),
            "brew_fruit")
        self.assertEqual(
            job_spec_name(211, "MAKE WOODEN BED"), "make_bed")
        # CustomReaction alone cannot tell a brew from a bed.
        self.assertIsNone(job_spec_name(211, None))
        self.assertIsNone(
            job_spec_name(211, "MAKE UNKNOWN THING"))

    def test_plain_jobs_match_on_job_type(self):
        self.assertEqual(job_spec_name(115, None), "cook")
        self.assertEqual(job_spec_name(212, None), "make_slab")
        self.assertEqual(job_spec_name(83, None), "make_craft")
        self.assertIsNone(job_spec_name(999, None))

    def test_malformed_inputs_return_none(self):
        self.assertIsNone(job_spec_name(True, None))
        self.assertIsNone(job_spec_name("211", "BREW_DRINK_FROM_PLANT"))
        self.assertIsNone(job_spec_name(211, 7))
        self.assertIsNone(job_spec_name(None, None))


class TestCoverage(unittest.TestCase):
    """Every action the harness can run has a postcondition check.

    A new action added to actions.ACTIONS (or a new task added to
    daemon.TASK_DEFS) must land here too — this test fails until
    the verifier covers it, so a new action cannot silently go
    unverified.
    """

    # Minimal valid kwargs per action, so the check runs instead of
    # raising on a missing kwarg.
    ACTION_KWARGS = {
        "designate_dig": {"box": [0, 0, 175, 1, 1, 175]},
        "designate_smooth": {"box": [0, 0, 175, 1, 1, 175]},
        "designate_engrave": {"box": [0, 0, 175, 1, 1, 175]},
        "dig_to_completion": {"box": [0, 0, 175, 1, 1, 175]},
        "designate_chop": {"box": [0, 0, 175, 1, 1, 175]},
        "designate_gather": {"box": [0, 0, 175, 1, 1, 175]},
        "manager_order_create": {"job_type": "brew", "amount": 1},
        "manager_order_remove": {"order_id": 1},
        "build_workshop": {"kind": "still", "pos": [95, 106, 175]},
        "build_depot": {"pos": [95, 106, 175],
                        "material": "stone_units"},
        "build_trap": {"trap_type": "stonefall",
                       "pos": [95, 106, 175]},
        "build_lever": {"pos": [95, 106, 175]},
        "build_wall": {"pos": [97, 95, 174]},
        "remove_wall": {"pos": [97, 95, 174]},
        "retarget_burrow": {"burrow_name": "Shelter",
                            "rect": [97, 94, 174, 99, 96, 174]},
        "pull_lever": {"lever_id": 12},
        "link_lever": {"lever_id": 12, "target_id": 41},
        "labor_toggle": {"unit": "Mestthos", "labor": "BREWING",
                         "on": True},
        "queue_job": {"building_id": 8, "job": "brew", "count": 1},
        "suspend_job": {"job_id": 1},
        "resume_job": {"job_id": 1},
        "build_farm_plot": {"x": 99, "y": 99, "z": 175},
        "set_farm_crop": {"building_id": 9,
                          "plant": "PLUMP_HELMET"},
        "set_kitchen_exclusion": {"plant": "MUSHROOM_HELMET_PLUMP",
                                  "exc_type": "cook", "enable": True},
        "set_item_forbidden": {"item_id": 101, "enable": True},
        "lock_door": {"building_id": 41},
        "unlock_door": {"building_id": 41},
        "build_furniture": {"kind": "Bed", "pos": [100, 100, 175]},
        "ensure_manager_office": {},
        "deconstruct_building": {"building_id": 8},
        "create_stockpile": {"category": "food",
                             "pos": [98, 98, 175]},
        "create_zone": {"zone_type": "meeting",
                        "pos": [98, 98, 175]},
        "create_burrow": {"burrow_name": "Shelter",
                          "rect": [90, 88, 175, 95, 93, 175]},
        "set_civilian_alert": {"burrow_name": "Shelter"},
        "set_coffin_burial": {"building_id": 41},
        "designate_jail": {"building_id": 9},
        "assign_pasture": {"unit_id": 5418, "building_id": 8},
        "unassign_pasture": {"unit_id": 5418},
        "assign_training": {"unit_id": 10130, "mode": "war"},
        "assign_cage": {"unit_id": 10206, "building_id": 23},
        "unassign_cage": {"unit_id": 10206},
        "assign_restraint": {"unit_id": 10294,
                             "building_id": 22},
        "unassign_restraint": {"unit_id": 10294},
        "assign_work_animal": {"unit_id": 10295,
                               "owner_id": 10122},
        "forbid_clutch": {"building_id": 24, "enable": True},
        "mark_slaughter": {"unit_id": 5414, "enable": True},
        "mark_gelding": {"unit_id": 10235, "enable": True},
        "set_fertilize": {"building_id": 5, "enable": True},
        "irrigate": {"x": 87, "y": 94, "z": 53,
                     "width": 3, "height": 3},
        "build_well": {"pos": [95, 95, 175]},
        "build_pump": {"pos": [98, 109, 175],
                       "direction": "east"},
        "operate_pump": {"building_id": 41, "manual": True},
        # Caravan-leg trade: no state carries these effects, so every
        # check is the shared unverifiable-with-reason factory; the
        # kwargs just have to be the actions' own shapes.
        "trade_request_trader": {},
        "trade_move_goods": {"items": [{"item_id": 101}]},
        "trade_enter": {},
        "trade_leave": {},
        "trade_sell": {"items": [{"item_id": 101}]},
        "trade_buy": {"items": [{"item_id": 101}]},
        "trade_confirm": {"sell": [{"item_id": 101}],
                          "offer_approved": True},
        "appoint_noble": {"noble": "manager", "unit": 15196},
        "activate_justice": {},
        "interrogate": {"unit": 5409},
        "task:brew": {},
        "task:cook": {},
        "task:smelt_ore": {"ore_token": "NATIVE_GOLD",
                           "product": "GOLD"},
        "task:make_weapon": {"mat_token": "GOLD", "product": "GOLD",
                             "item_subtype": 3},
        "task:make_bed": {},
        "task:make_barrel": {},
        "task:make_slab": {},
        "task:engrave_slab": {},
        "task:gather": {},
        "task:farm": {},
        "task:stock_drink": {},
        "task:drain_flood": {},
        "task:weave_cloth": {},
        "task:make_shoes": {},
        "task:make_shirt": {},
        "task:make_trousers": {},
        "task:make_gloves": {},
        "task:make_helm": {},
        "task:make_shoes_from_thread": {},
        "task:construct_quern": {},
        "task:construct_millstone": {},
        "task:construct_mechanisms": {},
        "task:make_charcoal": {},
        "task:make_ash": {},
    }

    def test_every_action_has_a_check(self):
        from dfagent_harness.actions import ACTIONS
        from dfagent_harness.daemon import TASK_DEFS
        names = sorted(ACTIONS) + sorted(
            f"task:{name}" for name in TASK_DEFS)
        missing_kwargs = [n for n in names
                          if n not in self.ACTION_KWARGS]
        self.assertEqual(missing_kwargs, [],
                         "test needs minimal kwargs for these actions")
        uncovered = []
        for name in names:
            out = verify(name, self.ACTION_KWARGS[name],
                         _state(), _state())
            if "no postcondition defined" in out.reason:
                uncovered.append(name)
        self.assertEqual(uncovered, [])

    def test_verdict_is_a_dataclass_dict(self):
        out = verify("task:brew", {}, _state(), _state())
        self.assertEqual(out.to_dict()["outcome"], out.outcome)
        self.assertIn("reason", out.to_dict())



class TestJobSpecsDrift(unittest.TestCase):
    """GLM Tier 2: postcondition._JOB_SPECS is a copy of
    actions.JOB_SPECS rows (job_type + reaction_name) — the copy
    drifted before (make_slab/engrave_slab missing, so the
    verifier queued BringCrutch jobs instead of slabs; the
    fixture said 209/210 against live 212/213). This pins the
    copy against the source so any drift fails loudly."""

    # JOB_SPECS names with deliberately NO _JOB_SPECS row: all
    # plain jobs (reaction None, distinct numeric job_type).
    # Their manager-order naming falls through to the raw
    # job_type string (_expected_order_type) and job_spec_name
    # returns None for them — the assembler cannot name their
    # queued jobs. smelt_ore / make_weapon are additionally
    # manager-order routed (direct queue_job disproved for
    # SmeltOre, unproven for MakeWeapon — see the JOB_SPECS
    # comments). A new JOB_SPECS entry MUST land here with its
    # reason, or gain a _JOB_SPECS row — never silently join
    # the gap.
    EXPECTED_GAP = frozenset({
        "construct_mechanisms", "construct_millstone",
        "construct_quern", "make_ash", "make_charcoal",
        "make_gloves", "make_helm", "make_shirt", "make_shoes",
        "make_trousers", "make_weapon", "pull_lever",
        "smelt_ore", "weave_cloth",
        # R2-21 animal jobs: plain job_types 109/214/185.
        "milk_creature", "shear_creature", "slaughter_animal",
        # Fishery (fishery-route): plain job_type 106.
        "prepare_raw_fish",
        # R2-21 remainder: plain job_types 81 (wood variant
        # of construct_blocks), 218, 231, 191.
        "construct_blocks_wood", "make_nest_box",
        "geld_animal", "make_potash_from_ash",
        # R2-21 remainder3: plain job_type 188.
        "make_lye",
    })

    def test_job_specs_match_actions_job_specs(self):
        for name, (job_type, reaction) in _JOB_SPECS.items():
            self.assertIn(name, JOB_SPECS,
                          f"_JOB_SPECS row {name!r} has no "
                          "actions.JOB_SPECS entry")
            spec = JOB_SPECS[name]
            self.assertEqual(
                (spec["job_type"], spec["reaction_name"]),
                (job_type, reaction),
                f"_JOB_SPECS[{name!r}] drifted from "
                "actions.JOB_SPECS")

    def test_job_specs_gap_is_exactly_the_known_plain_jobs(self):
        gap = set(JOB_SPECS) - set(_JOB_SPECS)
        self.assertEqual(gap, set(self.EXPECTED_GAP),
                         "JOB_SPECS gained a name with no "
                         "_JOB_SPECS row (or a row was removed): "
                         "add the row, or add the name to "
                         "EXPECTED_GAP with its reason")
        for name in gap:
            self.assertIsNone(JOB_SPECS[name]["reaction_name"],
                              f"gap member {name!r} grew a reaction "
                              "— it belongs in _JOB_SPECS now")

    def test_slab_rows_are_the_live_values(self):
        # The drift that bit: fixture 209/210 vs live 212/213.
        self.assertEqual(_JOB_SPECS["make_slab"], (212, None))
        self.assertEqual(_JOB_SPECS["engrave_slab"], (213, None))



class TestConcurrentCompletionLP7(unittest.TestCase):
    """LP-7: a pre-existing matching job completing concurrently
    cancels the new job out of the count delta; identity (new
    matching ids) is the verdict evidence, not the net count."""

    def _brew(self, job_id):
        return _job(job_id, type="CustomReaction", job_type=211,
                    reaction="BREW_DRINK_FROM_PLANT")

    def test_queue_passes_when_sibling_completes_concurrently(self):
        # 2 -> 2 (delta 0): brew 101 completed, brew 103 landed.
        out = verify(
            "queue_job",
            {"building_id": 8, "job": "brew", "count": 1},
            _state(jobs=[self._brew(101), self._brew(102)]),
            _state(jobs=[self._brew(102), self._brew(103)]))
        self.assertEqual(out.outcome, PASS)
        self.assertIn("2 -> 2 (delta 0)", out.reason)
        self.assertIn("new matching job id(s) 103", out.reason)
        self.assertIn("gone", out.reason)

    def test_queue_passes_when_count_falls_but_new_job_landed(self):
        out = verify(
            "queue_job",
            {"building_id": 8, "job": "brew", "count": 1},
            _state(jobs=[self._brew(101), self._brew(102),
                         self._brew(103)]),
            _state(jobs=[self._brew(103), self._brew(104)]))
        self.assertEqual(out.outcome, PASS)

    def test_plain_queue_passes_on_concurrent_completion(self):
        def craft(job_id):
            return _job(job_id, type="MakeCrafts", job_type=83)
        out = verify(
            "queue_job",
            {"building_id": 21, "job": "make_craft", "count": 1},
            _state(jobs=[craft(201), craft(202)]),
            _state(jobs=[craft(202), craft(203)]))
        self.assertEqual(out.outcome, PASS)
        self.assertIn("new matching job id(s) 203", out.reason)

    def test_partial_landing_still_fails_with_true_shortfall(self):
        # Asked x3, 2 landed, 2 old completed: delta 0, but the
        # shortfall is 1, not 3.
        out = verify(
            "queue_job",
            {"building_id": 8, "job": "brew", "count": 3},
            _state(jobs=[self._brew(101), self._brew(102)]),
            _state(jobs=[self._brew(103), self._brew(104)],
                   stocks={"empty_barrels": 0,
                           "brewable_stacks": 9,
                           "by_material": [
                               {"type": "PLANT",
                                "material":
                                    "PLANT:PLUMP_HELMET:DRINK",
                                "units": 9, "brewable": True}]}))
        self.assertEqual(out.outcome, FAIL)
        self.assertIn("1 short", out.reason)

    def test_no_new_id_still_fails(self):
        out = verify(
            "queue_job",
            {"building_id": 8, "job": "brew", "count": 1},
            _state(jobs=[self._brew(101), self._brew(102)]),
            _state(jobs=[self._brew(102)]))
        self.assertEqual(out.outcome, FAIL)

    def test_lever_passes_on_concurrent_completion(self):
        def pull(job_id):
            return _job(job_id, type="PullLever", job_type=149)
        out = verify("pull_lever", {"lever_id": 12},
                     _state(jobs=[pull(5)]),
                     _state(jobs=[pull(6)]))
        self.assertEqual(out.outcome, PASS)
        self.assertIn("new matching job id(s) 6", out.reason)

    def test_chop_passes_on_concurrent_completion(self):
        def fell(job_id):
            return _job(job_id, type="FellTree", job_type=36)
        out = verify(
            "designate_chop",
            {"box": [90, 90, 175, 100, 100, 175]},
            _state(jobs=[fell(1), fell(2)]),
            _state(jobs=[fell(2), fell(3)]))
        self.assertEqual(out.outcome, PASS)

    def test_unmark_passes_when_new_job_spawns_concurrently(self):
        def gather(job_id):
            return _job(job_id, type="GatherPlants", job_type=57)
        out = verify(
            "designate_gather",
            {"box": [90, 90, 175, 100, 100, 175], "mark": False},
            _state(jobs=[gather(1), gather(2)]),
            _state(jobs=[gather(2), gather(3)]))
        self.assertEqual(out.outcome, PASS)
        self.assertIn("gone", out.reason)

    def test_malformed_job_ids_degrade_to_delta(self):
        # Missing/bool/string ids: identity unknowable, the
        # count delta governs exactly as before; never a raise,
        # never a manufactured pass from a duplicate entry.
        no_id = {"type": "CustomReaction", "job_type": 211,
                 "reaction": "BREW_DRINK_FROM_PLANT",
                 "pos": [0, 0, 0]}
        cases = [
            # (before, after, count, outcome)
            ([], [dict(no_id)], 1, PASS),
            ([dict(no_id)], [dict(no_id)], 1, FAIL),
            ([], [self._brew(True)], 1, PASS),
            ([], [self._brew("103")], 1, PASS),
            # Duplicate entry of one new job is one job, not two.
            ([], [self._brew(103), self._brew(103)], 2, FAIL),
            ([], [self._brew(103), self._brew(103)], 1, PASS),
            # Non-dict entries are dropped, not crashed on.
            ([], ["junk", None, self._brew(103)], 1, PASS),
        ]
        for before, after, count, want in cases:
            with self.subTest(before=before, after=after,
                              count=count):
                out = verify(
                    "queue_job",
                    {"building_id": 8, "job": "brew",
                     "count": count},
                    _state(jobs=before), _state(jobs=after))
                self.assertEqual(out.outcome, want)


if __name__ == "__main__":
    unittest.main()
