"""Typed ids (bldg_/job_/item_/unit_/order_) and the lock_door macro.

The rule, pinned here (typed_ids module docstring): the
model-facing surface speaks typed ids only — the snapshot's id
listings, the catalog, the prompt — and the validator requires
them, normalising to bare ints before the Decision is built, so
the rule engine and the model path cannot disagree. A bare int
from the model is rejected; a wrong-domain prefix is rejected
naming the expected prefix AND the id actually given.
"""

import inspect
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.assembler import _buildings, _jobs  # noqa: E402
from dfagent_harness.catalog import describe  # noqa: E402
from dfagent_harness.levers import describe_lever_for_model  # noqa: E402
from dfagent_harness.typed_ids import (  # noqa: E402
    ID_PARAMS,
    coerce_id,
    coerce_kwargs,
    format_id,
    format_id_value,
    parse_typed_id,
    validate_kwargs,
)

from tests.test_decision_llm import (  # noqa: E402
    SNAPSHOT,
    FakeClock,
    FakeJournal,
    FakeTransport,
    _action,
    _decider,
    _reply,
)


# ----------------------------------------------------------------------
# The parser: strict for the model, one error shape.
# ----------------------------------------------------------------------

class TestParseTypedId(unittest.TestCase):
    def test_right_prefix_accepted(self):
        for value, prefix, want in (
                ("bldg_19", "bldg", 19),
                ("job_4717", "job", 4717),
                ("item_8821", "item", 8821),
                ("unit_15196", "unit", 15196),
                ("order_3", "order", 3)):
            parsed, why = parse_typed_id(value, prefix)
            self.assertIsNone(why, value)
            self.assertEqual(parsed, want)

    def test_wrong_domain_names_expected_and_given(self):
        # The brief's exact shape: the error must name the
        # expected prefix AND the domain actually given.
        _, why = parse_typed_id("bldg_19", "item")
        self.assertEqual(why, "Expected item_<id>, got bldg_19")
        _, why = parse_typed_id("job_7", "bldg")
        self.assertEqual(why, "Expected bldg_<id>, got job_7")
        _, why = parse_typed_id("item_101", "job")
        self.assertEqual(why, "Expected job_<id>, got item_101")

    def test_bare_int_rejected_with_typed_fix(self):
        _, why = parse_typed_id(12, "bldg")
        self.assertEqual(
            why,
            "Expected bldg_<id>, got bare 12 — use the typed id "
            "from the snapshot, e.g. bldg_12")

    def test_malformed_rejected(self):
        for bad in ("bldg_abc", "bldg_", "", "bldg_-1", "bldg_1.5",
                    "12", None, True, 1.5, ["bldg_1"]):
            _, why = parse_typed_id(bad, "bldg")
            self.assertIsNotNone(why, repr(bad))
            self.assertIn("Expected bldg_<id>", why)

    def test_unknown_prefix_rejected_as_wrong_domain(self):
        _, why = parse_typed_id("foo_12", "bldg")
        self.assertEqual(why, "Expected bldg_<id>, got foo_12")

    def test_name_passthrough_only_when_allowed(self):
        parsed, why = parse_typed_id("Urist", "unit",
                                     allow_name=True)
        self.assertIsNone(why)
        self.assertEqual(parsed, "Urist")
        _, why = parse_typed_id("Urist", "unit")
        self.assertIsNotNone(why)
        _, why = parse_typed_id("  ", "unit", allow_name=True)
        self.assertIsNotNone(why)


class TestCoerceId(unittest.TestCase):
    def test_int_passes_through(self):
        # Internal callers pass ints; the boundary leaves them.
        self.assertEqual(coerce_id(12, "bldg"), 12)

    def test_typed_string_becomes_int(self):
        self.assertEqual(coerce_id("bldg_12", "bldg"), 12)

    def test_wrong_domain_raises_same_message(self):
        with self.assertRaises(ValueError) as ctx:
            coerce_id("bldg_19", "item")
        self.assertEqual(str(ctx.exception),
                         "Expected item_<id>, got bldg_19")

    def test_bool_is_not_an_id(self):
        with self.assertRaises(ValueError):
            coerce_id(True, "bldg")

    def test_name_passes_through_when_allowed(self):
        self.assertEqual(
            coerce_id("Urist", "unit", allow_name=True), "Urist")


class TestValidateKwargs(unittest.TestCase):
    def test_audit_table_covers_every_id_param(self):
        # The audit: every action the catalog gives an id to is
        # in ID_PARAMS, with the domain the brief's examples use.
        self.assertEqual(ID_PARAMS["queue_job"],
                         {"building_id": "bldg"})
        self.assertEqual(ID_PARAMS["set_farm_crop"],
                         {"building_id": "bldg"})
        self.assertEqual(ID_PARAMS["deconstruct_building"],
                         {"building_id": "bldg"})
        self.assertEqual(ID_PARAMS["lock_door"],
                         {"building_id": "bldg"})
        self.assertEqual(ID_PARAMS["pull_lever"],
                         {"lever_id": "bldg"})
        self.assertEqual(ID_PARAMS["link_lever"], {
            "lever_id": "bldg", "target_id": "bldg",
            "mechanism_ids": "item"})
        self.assertEqual(ID_PARAMS["suspend_job"],
                         {"job_id": "job", "unit": "unit"})
        self.assertEqual(ID_PARAMS["resume_job"],
                         {"job_id": "job", "unit": "unit"})
        self.assertEqual(ID_PARAMS["labor_toggle"],
                         {"unit": "unit"})
        self.assertEqual(ID_PARAMS["set_item_forbidden"],
                         {"item_id": "item"})
        self.assertEqual(ID_PARAMS["manager_order_remove"],
                         {"order_id": "order"})
        self.assertEqual(ID_PARAMS["create_burrow"],
                         {"citizen_ids": "unit"})

    def test_audit_table_derived_from_actions(self):
        # Derived, not remembered: the set of id-bearing
        # parameters comes from the registered actions
        # themselves (any parameter named *_id / *_ids, or
        # `unit`), so a new id parameter cannot silently
        # escape the audit the way create_burrow's
        # citizen_ids did — it shipped in the catalog with
        # no ID_PARAMS entry, so a typed unit_<n> list
        # failed inside the action ("want a list of unit
        # ids") while bare ints passed straight through.
        by_name = {
            "building_id": "bldg", "lever_id": "bldg",
            "depot_id": "bldg",
            "target_id": "bldg", "job_id": "job",
            "item_id": "item", "mechanism_ids": "item",
            "unit": "unit", "unit_id": "unit",
            "citizen_ids": "unit",
            "trainer_id": "unit", "owner_id": "unit",
            "order_id": "order",
        }
        expected: dict[str, dict[str, str]] = {}
        for name, fn in actions.ACTIONS.items():
            for param in inspect.signature(fn).parameters:
                if param == "client":
                    continue
                if param.endswith(("_id", "_ids")) \
                        or param == "unit":
                    self.assertIn(
                        param, by_name,
                        f"{name}.{param} is an id parameter "
                        "with no prefix rule")
                    expected.setdefault(name, {})[param] = \
                        by_name[param]
        self.assertEqual(ID_PARAMS, expected)

    def test_typed_kwargs_normalise_to_ints(self):
        out, why = validate_kwargs(
            "link_lever",
            {"lever_id": "bldg_12", "target_id": "bldg_41",
             "mechanism_ids": ["item_101", "item_102"]})
        self.assertIsNone(why)
        self.assertEqual(out, {"lever_id": 12, "target_id": 41,
                               "mechanism_ids": [101, 102]})

    def test_bare_int_rejected(self):
        _, why = validate_kwargs(
            "queue_job", {"building_id": 12, "job": "brew"})
        self.assertIn("building_id: Expected bldg_<id>, got bare 12",
                      why)

    def test_wrong_domain_rejected(self):
        _, why = validate_kwargs(
            "set_item_forbidden", {"item_id": "bldg_19"})
        self.assertEqual(
            why, "item_id: Expected item_<id>, got bldg_19")

    def test_bad_list_element_rejected(self):
        _, why = validate_kwargs(
            "link_lever",
            {"lever_id": "bldg_12", "target_id": "bldg_41",
             "mechanism_ids": ["item_101", "bldg_102"]})
        self.assertIn("mechanism_ids", why)
        self.assertIn("Expected item_<id>, got bldg_102", why)

    def test_non_list_mechanism_ids_rejected(self):
        _, why = validate_kwargs(
            "link_lever",
            {"lever_id": "bldg_12", "target_id": "bldg_41",
             "mechanism_ids": "item_101"})
        self.assertIn("must be a list", why)

    def test_create_burrow_citizen_ids_typed(self):
        out, why = validate_kwargs(
            "create_burrow",
            {"burrow_name": "Shelter",
             "rect": [90, 88, 175, 100, 98, 175],
             "citizen_ids": ["unit_15196", "unit_15197"]})
        self.assertIsNone(why)
        self.assertEqual(out["citizen_ids"], [15196, 15197])

    def test_create_burrow_citizen_ids_bare_int_rejected(self):
        _, why = validate_kwargs(
            "create_burrow",
            {"burrow_name": "Shelter",
             "rect": [90, 88, 175, 100, 98, 175],
             "citizen_ids": [15196]})
        self.assertIn("citizen_ids", why)
        self.assertIn("Expected unit_<id>, got bare 15196", why)

    def test_create_burrow_citizen_ids_wrong_domain_rejected(self):
        _, why = validate_kwargs(
            "create_burrow",
            {"burrow_name": "Shelter",
             "rect": [90, 88, 175, 100, 98, 175],
             "citizen_ids": ["unit_15196", "item_101"]})
        self.assertIn("citizen_ids", why)
        self.assertIn("Expected unit_<id>, got item_101", why)

    def test_create_burrow_citizen_ids_non_list_rejected(self):
        _, why = validate_kwargs(
            "create_burrow",
            {"burrow_name": "Shelter",
             "rect": [90, 88, 175, 100, 98, 175],
             "citizen_ids": "unit_15196"})
        self.assertIn("citizen_ids", why)
        self.assertIn("must be a list", why)

    def test_coerce_kwargs_create_burrow_citizen_ids(self):
        out = coerce_kwargs(
            "create_burrow",
            {"burrow_name": "Shelter",
             "citizen_ids": ["unit_15196"]})
        self.assertEqual(out["citizen_ids"], [15196])
        # act() passes ints through unchanged (internal callers).
        out = coerce_kwargs(
            "create_burrow",
            {"burrow_name": "Shelter",
             "citizen_ids": [15196]})
        self.assertEqual(out["citizen_ids"], [15196])

    def test_unit_name_passes_through(self):
        out, why = validate_kwargs(
            "labor_toggle", {"unit": "Urist", "labor": "BREWER"})
        self.assertIsNone(why)
        self.assertEqual(out["unit"], "Urist")

    def test_action_without_ids_passes_through(self):
        kwargs = {"box": [1, 2, 3, 4, 5, 6], "mode": "dig"}
        out, why = validate_kwargs("designate_dig", kwargs)
        self.assertIsNone(why)
        self.assertEqual(out, kwargs)

    def test_missing_id_param_is_not_this_check(self):
        # Missing-required is the validator's job, not this
        # function's — a missing id passes through untouched.
        out, why = validate_kwargs("queue_job", {"job": "brew"})
        self.assertIsNone(why)
        self.assertEqual(out, {"job": "brew"})

    def test_coerce_kwargs_normalises_for_act(self):
        out = coerce_kwargs(
            "suspend_job",
            {"job_id": "job_5754", "unit": "unit_15196"})
        self.assertEqual(out, {"job_id": 5754, "unit": 15196})
        out = coerce_kwargs("queue_job",
                            {"building_id": 12, "job": "brew"})
        self.assertEqual(out["building_id"], 12)

    def test_format_id_value_renders_typed(self):
        self.assertEqual(
            format_id_value("queue_job", "building_id", 10),
            "bldg_10")
        self.assertEqual(
            format_id_value("link_lever", "mechanism_ids",
                            [101, 102]),
            "[item_101, item_102]")
        self.assertEqual(
            format_id_value("queue_job", "job", "brew"), "brew")
        self.assertEqual(format_id("job", 5754), "job_5754")


# ----------------------------------------------------------------------
# The validator: typed in, ints out, self-correcting errors.
# ----------------------------------------------------------------------

class TestValidatorTypedIds(unittest.TestCase):
    S1_BUILDINGS = {
        "list": [
            {"id": 1, "type": "Stockpile",
             "center": [90, 90, 175]},
            {"id": 6, "type": "Workshop", "subtype": "Carpenters",
             "center": [95, 100, 175]},
            {"id": 9, "type": "Workshop", "subtype": "Kitchen",
             "center": [96, 101, 175]},
            {"id": 10, "type": "FarmPlot",
             "x1": 82, "y1": 82, "x2": 84, "y2": 84, "z": 49},
            {"id": 41, "type": "Door", "center": [90, 95, 175]},
        ],
        "summary": [{"type": "Workshop", "count": 2},
                    {"type": "Stockpile", "count": 1},
                    {"type": "FarmPlot", "count": 1},
                    {"type": "Door", "count": 1}],
    }
    JOBS = {"list": [{"id": 5754, "type": "CustomReaction"},
                    {"id": 5756, "type": "GatherPlants"}]}

    _UNSET = object()

    def _decide(self, reply, jobs=_UNSET):
        journal = FakeJournal()
        decider = _decider(journal, FakeTransport(reply),
                           FakeClock())
        attempt = decider.decide(
            SNAPSHOT, tick=1000, buildings=self.S1_BUILDINGS,
            jobs=self.JOBS if jobs is self._UNSET else jobs)
        return attempt, journal

    def test_typed_set_farm_crop_accepted_and_normalised(self):
        attempt, _j = self._decide(_reply(_action(
            "set_farm_crop",
            kwargs={"building_id": "bldg_10",
                    "plant": "MUSHROOM_HELMET_PLUMP"},
            priority=2, domain="needs", goal_key="farm:crop")))
        self.assertEqual(len(attempt.decisions), 1)
        # Normalised: downstream sees the bare int, exactly as
        # the rule engine passes it.
        self.assertEqual(attempt.decisions[0].kwargs["building_id"],
                         10)

    def test_bare_int_rejected_with_typed_fix(self):
        attempt, journal = self._decide(_reply(_action(
            "set_farm_crop",
            kwargs={"building_id": 10,
                    "plant": "MUSHROOM_HELMET_PLUMP"},
            priority=2, domain="needs", goal_key="farm:crop")))
        self.assertIsNone(attempt.decisions)
        detail = journal.kinds("model_action_rejected")[0]["detail"]
        self.assertIn("Expected bldg_<id>, got bare 10", detail)

    def test_wrong_domain_rejected(self):
        attempt, journal = self._decide(_reply(_action(
            "queue_job",
            kwargs={"building_id": "job_10", "job": "brew"},
            priority=2, domain="needs", goal_key="drink:brew")))
        self.assertIsNone(attempt.decisions)
        detail = journal.kinds("model_action_rejected")[0]["detail"]
        self.assertIn("Expected bldg_<id>, got job_10", detail)

    def test_wrong_type_names_typed_id(self):
        # The S1 shape, typed: a Stockpile id on set_farm_crop.
        attempt, journal = self._decide(_reply(_action(
            "set_farm_crop",
            kwargs={"building_id": "bldg_1",
                    "plant": "MUSHROOM_HELMET_PLUMP"},
            priority=2, domain="needs", goal_key="farm:crop")))
        self.assertIsNone(attempt.decisions)
        detail = journal.kinds("model_action_rejected")[0]["detail"]
        self.assertIn("building bldg_1 is a Stockpile", detail)
        self.assertIn("not a FarmPlot", detail)

    def test_lock_door_on_door_accepted(self):
        attempt, _j = self._decide(_reply(_action(
            "lock_door", kwargs={"building_id": "bldg_41"},
            priority=1, domain="threat", goal_key="door:lock")))
        self.assertEqual(len(attempt.decisions), 1)
        self.assertEqual(attempt.decisions[0].kwargs["building_id"],
                         41)

    def test_lock_door_on_workshop_rejected(self):
        attempt, journal = self._decide(_reply(_action(
            "lock_door", kwargs={"building_id": "bldg_6"},
            priority=1, domain="threat", goal_key="door:lock")))
        self.assertIsNone(attempt.decisions)
        detail = journal.kinds("model_action_rejected")[0]["detail"]
        self.assertIn("building bldg_6 is a Workshop", detail)
        self.assertIn("not a Door", detail)

    def test_lock_door_bare_int_rejected(self):
        attempt, journal = self._decide(_reply(_action(
            "lock_door", kwargs={"building_id": 41},
            priority=1, domain="threat", goal_key="door:lock")))
        self.assertIsNone(attempt.decisions)
        detail = journal.kinds("model_action_rejected")[0]["detail"]
        self.assertIn("Expected bldg_<id>, got bare 41", detail)

    def test_unlock_door_on_door_accepted(self):
        attempt, _j = self._decide(_reply(_action(
            "unlock_door", kwargs={"building_id": "bldg_41"},
            priority=3, domain="threat", goal_key="door:unlock")))
        self.assertEqual(len(attempt.decisions), 1)
        self.assertEqual(attempt.decisions[0].kwargs["building_id"],
                         41)

    def test_unlock_door_on_workshop_rejected(self):
        attempt, journal = self._decide(_reply(_action(
            "unlock_door", kwargs={"building_id": "bldg_6"},
            priority=3, domain="threat", goal_key="door:unlock")))
        self.assertIsNone(attempt.decisions)
        detail = journal.kinds("model_action_rejected")[0]["detail"]
        self.assertIn("building bldg_6 is a Workshop", detail)
        self.assertIn("not a Door", detail)

    def test_suspend_job_existence_checked(self):
        attempt, _j = self._decide(_reply(_action(
            "suspend_job",
            kwargs={"job_id": "job_5754", "unit": "unit_15196"},
            priority=2, domain="production", goal_key="job:susp")))
        self.assertEqual(len(attempt.decisions), 1)
        self.assertEqual(attempt.decisions[0].kwargs["job_id"],
                         5754)
        attempt, journal = self._decide(_reply(_action(
            "suspend_job",
            kwargs={"job_id": "job_9999"},
            priority=2, domain="production", goal_key="job:susp")))
        self.assertIsNone(attempt.decisions)
        detail = journal.kinds("model_action_rejected")[0]["detail"]
        self.assertIn("no job job_9999 exists", detail)

    def test_suspend_job_without_jobs_state_skips_check(self):
        attempt, _j = self._decide(_reply(_action(
            "suspend_job", kwargs={"job_id": "job_5754"},
            priority=2, domain="production", goal_key="job:susp")),
            jobs=None)
        self.assertEqual(len(attempt.decisions), 1)

    def test_labor_toggle_unit_name_and_typed_id(self):
        for unit in ("unit_15196", "Urist McDwarf"):
            attempt, _j = self._decide(_reply(_action(
                "labor_toggle",
                kwargs={"unit": unit, "labor": "BREWER",
                        "on": True},
                priority=3, domain="production",
                goal_key="labor:brewer")))
            self.assertEqual(len(attempt.decisions), 1, unit)
        attempt, journal = self._decide(_reply(_action(
            "labor_toggle",
            kwargs={"unit": 15196, "labor": "BREWER", "on": True},
            priority=3, domain="production",
            goal_key="labor:brewer")))
        self.assertIsNone(attempt.decisions)
        detail = journal.kinds("model_action_rejected")[0]["detail"]
        self.assertIn("Expected unit_<id>, got bare 15196", detail)

    def test_link_lever_mechanism_ids_typed(self):
        attempt, journal = self._decide(_reply(_action(
            "link_lever",
            kwargs={"lever_id": "bldg_12", "target_id": "bldg_41",
                    "mechanism_ids": ["item_101", "item_102"]},
            priority=3, domain="production", goal_key="lever:link")))
        # Lever 12 does not exist in the fixture, so the
        # building check rejects — but the prefix check passed
        # first, so the reason is the missing building, not the
        # prefix.
        self.assertIsNone(attempt.decisions)
        detail = journal.kinds("model_action_rejected")[0]["detail"]
        self.assertIn("no building bldg_12 exists", detail)

    def test_manager_order_remove_typed(self):
        attempt, _j = self._decide(_reply(_action(
            "manager_order_remove",
            kwargs={"order_id": "order_3"},
            priority=3, domain="production",
            goal_key="order:remove")))
        self.assertEqual(len(attempt.decisions), 1)
        self.assertEqual(attempt.decisions[0].kwargs["order_id"], 3)


    def test_create_burrow_typed_citizen_ids_accepted(self):
        attempt, _j = self._decide(_reply(_action(
            "create_burrow",
            kwargs={"burrow_name": "Shelter",
                    "rect": [90, 88, 175, 100, 98, 175],
                    "citizen_ids": ["unit_15196"]},
            priority=3, domain="threat",
            goal_key="burrow:shelter")))
        self.assertEqual(len(attempt.decisions), 1)
        self.assertEqual(
            attempt.decisions[0].kwargs["citizen_ids"], [15196])

    def test_create_burrow_bare_citizen_ids_rejected(self):
        attempt, journal = self._decide(_reply(_action(
            "create_burrow",
            kwargs={"burrow_name": "Shelter",
                    "rect": [90, 88, 175, 100, 98, 175],
                    "citizen_ids": [15196]},
            priority=3, domain="threat",
            goal_key="burrow:shelter")))
        self.assertIsNone(attempt.decisions)
        detail = journal.kinds("model_action_rejected")[0]["detail"]
        self.assertIn("Expected unit_<id>, got bare 15196", detail)


# ----------------------------------------------------------------------
# The catalog describes typed ids; the snapshot renders them.
# ----------------------------------------------------------------------

class TestCatalogTypedIds(unittest.TestCase):
    def test_lock_door_described(self):
        d = describe("lock_door")
        self.assertIsNotNone(d)
        self.assertEqual(d["example"], {"building_id": "bldg_41"})
        self.assertIn("bldg_", d["params"]["building_id"]["about"])

    def test_unlock_door_described(self):
        d = describe("unlock_door")
        self.assertIsNotNone(d)
        self.assertEqual(d["example"], {"building_id": "bldg_41"})
        self.assertIn("bldg_", d["params"]["building_id"]["about"])

    def test_create_burrow_citizen_ids_typed(self):
        d = describe("create_burrow")
        self.assertEqual(
            d["example"]["citizen_ids"], ["unit_15196"])
        self.assertIn(
            "unit_<n>", d["params"]["citizen_ids"]["about"])

    def test_examples_are_typed(self):
        self.assertEqual(
            describe("queue_job")["example"],
            {"building_id": "bldg_12", "job": "make_barrel"})
        self.assertEqual(
            describe("link_lever")["example"],
            {"lever_id": "bldg_12", "target_id": "bldg_41",
             "mechanism_ids": ["item_101", "item_102"]})
        self.assertEqual(
            describe("suspend_job")["example"],
            {"job_id": "job_5754", "unit": "unit_15196"})
        self.assertEqual(
            describe("set_item_forbidden")["example"],
            {"item_id": "item_101", "enable": True})
        self.assertEqual(
            describe("manager_order_remove")["example"],
            {"order_id": "order_3"})


class TestSnapshotTypedIds(unittest.TestCase):
    def test_buildings_render_typed_ids(self):
        state = {"buildings": {
            "list": [
                {"id": 6, "type": "Workshop",
                 "subtype": "Carpenters", "center": [95, 100, 175],
                 "construction_stage": 3},
                {"id": 10, "type": "FarmPlot",
                 "x1": 82, "y1": 82, "x2": 84, "y2": 84, "z": 49,
                 "construction_stage": 3, "crop": None},
                {"id": 41, "type": "Door", "center": [90, 95, 175],
                 "construction_stage": 3},
            ],
            "summary": [{"type": "Workshop", "count": 1},
                        {"type": "FarmPlot", "count": 1},
                        {"type": "Door", "count": 1}]}}
        text, short = _buildings(state)
        self.assertIn("Carpenters bldg_6", text)
        self.assertIn("FarmPlot bldg_10", text)
        self.assertIn("Door bldg_41", text)
        self.assertNotIn("#6", text)
        self.assertNotIn("#10", text)
        self.assertIn("Carpenters bldg_6", short)
        self.assertIn("FarmPlot bldg_10", short)

    def test_jobs_blocked_render_typed_job_id(self):
        state = {"jobs": {"list": [
            {"id": 5754, "type": "CustomReaction",
             "suspend": True, "reason": "no path"}]}}
        text, _short = _jobs(state)
        self.assertIn("(job_5754)", text)
        self.assertNotIn("(id 5754)", text)

    def test_lever_line_renders_typed_ids(self):
        record = {"id": 12, "type": "Trap", "trap_type": "Lever",
                  "center": [34, 23, 54], "state": 0, "jobs": [],
                  "linked_mechanisms": [
                      {"target_id": 41, "target_type": "Floodgate",
                       "target_state": "closed"}]}
        line = describe_lever_for_model(record)
        self.assertIn("Lever bldg_12", line)
        self.assertIn("Floodgate bldg_41", line)
        self.assertNotIn("#12", line)
        self.assertNotIn("#41", line)


# ----------------------------------------------------------------------
# lock_door through act(): typed in, int to the helper, verified.
# ----------------------------------------------------------------------

class _PausedBool:
    def __init__(self, value):
        self.Value = value


class _StubClient:
    """A paused game with one door (41, shut, unlocked) and one
    workshop (6); the helper contract is mirrored, not the Lua
    (the Lua itself is proven live, below the unit line)."""

    def __init__(self, lying=False):
        self.paused = True
        self.lying = lying
        self.doors = {41: {"forbidden": False, "closed": True}}

    def call(self, method, msg, output_cls=None, **kwargs):
        if method == "GetPauseState":
            return _PausedBool(self.paused), ""
        if method == "SetPauseState":
            self.paused = bool(msg.Value)
            return _PausedBool(self.paused), ""
        raise AssertionError(f"unexpected call {method}")

    def run_lua_json(self, code, timeout=None):
        m = re.search(r"building_id = (\d+)", code)
        bid = int(m.group(1)) if m else -1
        if bid not in self.doors:
            return {"ok": False, "kind": "precondition",
                    "error": f"building #{bid} is a Workshop, "
                             "not a Door"}
        door = self.doors[bid]
        already = door["forbidden"] is True
        if not already:
            door["forbidden"] = True
        after = door["forbidden"]
        if self.lying:
            after = False
        return {"ok": True, "action": "door-lock",
                "building_id": bid, "forbidden": after,
                "was_forbidden": False, "was_closed": True,
                "already": already,
                "operated_by_mechanisms": False,
                "pos": [90, 95, 175]}


class TestLockDoorAction(unittest.TestCase):
    def test_typed_id_reaches_helper_as_int(self):
        r = actions.act(_StubClient(), "lock_door",
                        building_id="bldg_41")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.detail["building_id"], 41)
        self.assertIn("door bldg_41", r.reason)
        self.assertIn("locked", r.reason)

    def test_bare_int_also_works_through_act(self):
        # Internal callers pass ints; act() passes them through.
        r = actions.act(_StubClient(), "lock_door", building_id=41)
        self.assertTrue(r.ok, r.reason)

    def test_wrong_domain_is_precondition_not_transport(self):
        r = actions.act(_StubClient(), "lock_door",
                        building_id="job_41")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("Expected bldg_<id>, got job_41", r.reason)

    def test_lock_is_idempotent(self):
        client = _StubClient()
        client.doors[41]["forbidden"] = True
        r = actions.act(client, "lock_door", building_id="bldg_41")
        self.assertTrue(r.ok, r.reason)
        self.assertTrue(r.detail["already"])
        self.assertIn("already locked", r.reason)

    def test_lying_helper_is_verification_failure(self):
        r = actions.act(_StubClient(lying=True), "lock_door",
                        building_id="bldg_41")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "verification")
        self.assertIn("not verified", r.reason)

    def test_non_door_is_precondition(self):
        r = actions.act(_StubClient(), "lock_door",
                        building_id="bldg_6")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("not a Door", r.reason)


if __name__ == "__main__":
    unittest.main()
