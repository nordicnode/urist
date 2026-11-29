"""Offline tests for justice.py (R2-16).

Pure logic over fabricated observe states: no game, no daemon, no
RPC. The state builders below mirror the shapes units.lua and
buildings.lua emit (see the module docstring for the field
contract). Case records are the caller's shape, mirroring the
justice screen's tabs.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.justice import (
    HAMMERSTRIKES_EXECUTION,
    PRISON_MONTHS_CAPITAL,
    PRISON_MONTHS_SERIOUS,
    assess_jail,
    classify_case,
    detect_crimes,
    justice_snapshot_lines,
    justice_summary,
    plan_jail,
    plan_punishment,
    punishment_options,
    staffing,
)


def _citizen(**over):
    citizen = {"id": 1, "name": "Urist McTest", "profession": "Miner",
               "idle": True, "job": None, "labors": [],
               "skills": [], "mood": -1, "wounds": []}
    citizen.update(over)
    return citizen


def _building(**over):
    building = {"id": 1, "type": "Workshop", "subtype": "Still",
                "x1": 95, "y1": 95, "x2": 99, "y2": 108, "z": 175}
    building.update(over)
    return building


def _case(**over):
    case = {"id": 1, "crime": "Theft", "suspect_id": 1,
            "suspect_name": "Urist McTest", "status": "open",
            "witnesses": [2, 3], "tick_reported": 1000}
    case.update(over)
    return case


def _state(citizens=None, buildings=None):
    return {
        "status": {"year_tick": 100, "date": "125-04-01"},
        "units": {"citizens": citizens if citizens is not None else []},
        "buildings": {"list": buildings if buildings is not None else []},
    }


class TestClassifyCase(unittest.TestCase):
    def test_murder_needs_conviction(self):
        out = classify_case(_case(crime="Murder"), [_citizen()])
        self.assertTrue(out["requires_conviction"])
        self.assertFalse(out["auto_convicted"])
        self.assertEqual(out["suspect_kind"], "citizen")

    def test_mandate_violation_auto_convicted(self):
        out = classify_case(
            _case(crime="Violation of Production Order"), [_citizen()])
        self.assertTrue(out["auto_convicted"])
        self.assertFalse(out["requires_conviction"])

    def test_suspect_not_in_fort(self):
        out = classify_case(_case(suspect_id=99, suspect_name="Ghost"),
                            [_citizen()])
        self.assertEqual(out["suspect_kind"], "not_in_fort")
        self.assertEqual(out["suspect_name"], "Ghost")

    def test_suspect_by_name_only(self):
        out = classify_case(
            _case(suspect_id=None, suspect_name="Urist McTest"),
            [_citizen()])
        self.assertEqual(out["suspect_kind"], "citizen")

    def test_single_witness_flags_false_report_risk(self):
        out = classify_case(_case(witnesses=[2]), [_citizen()])
        self.assertEqual(out["false_report_risk"], "possible")

    def test_two_witnesses_low_risk(self):
        out = classify_case(_case(witnesses=[2, 3]), [_citizen()])
        self.assertEqual(out["false_report_risk"], "low")

    def test_blood_drinking_always_possible_false_report(self):
        out = classify_case(_case(crime="Blood-drinking", witnesses=[2, 3]),
                            [_citizen()])
        self.assertEqual(out["false_report_risk"], "possible")

    def test_unknown_crime_flagged_never_tiered(self):
        out = classify_case(
            _case(crime="Jaywalking", tier="capital"), [_citizen()])
        self.assertFalse(out["crime_known"])
        self.assertIsNone(out["tier"])

    def test_victim_known(self):
        out = classify_case(
            _case(victim_id=1), [_citizen()])
        self.assertTrue(out["victim_known"])

    def test_victim_unknown(self):
        out = classify_case(_case(victim_id=42), [_citizen()])
        self.assertFalse(out["victim_known"])


class TestDetectCrimes(unittest.TestCase):
    def test_empty_means_no_cases_supplied(self):
        out = detect_crimes([], [_citizen()])
        self.assertEqual(out["open"], 0)
        self.assertEqual(out["backlog"], 0)

    def test_counts_by_status(self):
        cases = [
            _case(id=1, status="open"),
            _case(id=2, crime="Murder", status="open"),
            _case(id=3, status="convicted"),
            _case(id=4, status="cold"),
            _case(id=5, status="closed"),
        ]
        out = detect_crimes(cases, [_citizen()])
        self.assertEqual(out["open"], 2)
        self.assertEqual(out["convicted_awaiting_sentence"], 1)
        self.assertEqual(out["cold"], 1)
        self.assertEqual(out["awaiting_conviction"], 1)
        self.assertEqual(out["backlog"], 3)


class TestPunishmentOptions(unittest.TestCase):
    def test_serious_with_free_cell(self):
        jail = assess_jail(
            [_building(id=1, type="Chain", x1=90, y1=90, x2=90, y2=90)],
            citizens=[_citizen()], occupied={})
        out = punishment_options("serious", jail)
        kinds = [o["punishment"] for o in out["options"]]
        self.assertEqual(kinds, ["beating", "imprisonment"])
        imp = out["options"][1]
        self.assertEqual(imp["months"], PRISON_MONTHS_SERIOUS)
        self.assertFalse(imp["requires_model_decision"])
        self.assertTrue(out["options"][0]["requires_model_decision"])

    def test_serious_no_free_cell_downgrades(self):
        jail = assess_jail(
            [_building(id=1, type="Chain", x1=90, y1=90, x2=90, y2=90)],
            citizens=[_citizen()], occupied={1: 7})
        out = punishment_options("serious", jail)
        imp = out["options"][1]
        self.assertEqual(imp["downgraded_to"], "beating")

    def test_capital_with_free_cell(self):
        jail = assess_jail(
            [_building(id=1, type="Chain", x1=90, y1=90, x2=90, y2=90)],
            citizens=[_citizen()], occupied={})
        out = punishment_options("capital", jail)
        kinds = [o["punishment"] for o in out["options"]]
        self.assertEqual(kinds, ["imprisonment", "hammering"])
        ham = out["options"][1]
        self.assertEqual(ham["strikes"], HAMMERSTRIKES_EXECUTION)
        self.assertTrue(ham["execution"])
        self.assertTrue(ham["requires_model_decision"])
        imp = out["options"][0]
        self.assertEqual(imp["months"], PRISON_MONTHS_CAPITAL)

    def test_capital_no_free_cell_downgrades_both(self):
        jail = assess_jail(
            [_building(id=1, type="Chain", x1=90, y1=90, x2=90, y2=90)],
            citizens=[_citizen()], occupied={1: 7})
        out = punishment_options("capital", jail)
        for o in out["options"]:
            self.assertEqual(o["downgraded_to"], "beating")

    def test_unknown_jail_never_downgrades(self):
        out = punishment_options("capital", None)
        kinds = [o["punishment"] for o in out["options"]]
        self.assertEqual(kinds, ["imprisonment", "hammering"])
        for o in out["options"]:
            self.assertIn("conditional", o)
            self.assertNotIn("downgraded_to", o)

    def test_unknown_tier_names_nothing(self):
        out = punishment_options(None, None)
        self.assertEqual(out["options"], [])
        self.assertIn("not known", out["reason"])

    def test_bad_tier_raises(self):
        with self.assertRaises(ValueError):
            punishment_options("mild", None)


class TestPlanPunishment(unittest.TestCase):
    def test_exile_refused(self):
        out = plan_punishment(_case(punishment="exile"))
        self.assertTrue(out["refused"])
        self.assertIn("not a justice punishment", out["reason"])

    def test_open_case_notes_sentence_not_issued(self):
        case = _case(tier="serious")
        out = plan_punishment(case, None)
        self.assertEqual(out["tier"], "serious")
        self.assertIn("not yet issued", out["note"])

    def test_convicted_case_no_note(self):
        case = _case(tier="serious", status="convicted")
        out = plan_punishment(case, None)
        self.assertNotIn("note", out)

    def test_classified_case_passed_through(self):
        classified = classify_case(_case(tier="capital"), [_citizen()])
        out = plan_punishment(classified, None)
        self.assertEqual(out["tier"], "capital")
        self.assertEqual(out["case_id"], 1)


class TestAssessJail(unittest.TestCase):
    def test_counts_restraints_by_type(self):
        buildings = [
            _building(id=1, type="Chain", x1=90, y1=90, x2=90, y2=90),
            _building(id=2, type="Chain", x1=92, y1=90, x2=92, y2=90),
            _building(id=3, type="Cage", x1=94, y1=90, x2=94, y2=90),
        ]
        out = assess_jail(buildings, citizens=[_citizen()] * 20)
        self.assertEqual(out["restraints"], 3)
        self.assertEqual(out["chains"], 2)
        self.assertEqual(out["cages"], 1)
        # ~1/10 of 20 citizens requested, 3 present: 0 missing.
        self.assertEqual(out["requested"], 2)
        self.assertEqual(out["missing"], 0)
        # Occupancy unknown without an occupied map.
        self.assertIsNone(out["free_restraints"])

    def test_requested_is_tenth_of_population(self):
        out = assess_jail([], citizens=[_citizen(id=i) for i in range(9)])
        self.assertEqual(out["requested"], 1)
        self.assertEqual(out["missing"], 1)

    def test_dungeon_unknown_without_zones(self):
        out = assess_jail([], citizens=[_citizen()])
        self.assertIsNone(out["dungeon_present"])

    def test_dungeon_found_with_zones(self):
        zones = [{"kind": "dungeon", "x1": 90, "y1": 90,
                  "x2": 95, "y2": 95, "z": 175}]
        out = assess_jail([], zones=zones, citizens=[_citizen()])
        self.assertTrue(out["dungeon_present"])
        self.assertEqual(out["dungeon_rect"], zones[0])

    def test_dungeon_absent_with_zones(self):
        zones = [{"kind": "hospital", "x1": 90, "y1": 90,
                  "x2": 95, "y2": 95, "z": 175}]
        out = assess_jail([], zones=zones, citizens=[_citizen()])
        self.assertFalse(out["dungeon_present"])

    def test_occupancy_from_map(self):
        buildings = [
            _building(id=1, type="Chain", x1=90, y1=90, x2=90, y2=90),
            _building(id=2, type="Chain", x1=92, y1=90, x2=92, y2=90),
        ]
        out = assess_jail(buildings, citizens=[_citizen()], occupied={1: 7})
        self.assertEqual(out["free_restraints"], 1)
        self.assertEqual(out["cells"][0]["occupied_by"], 7)
        self.assertIsNone(out["cells"][1]["occupied_by"])

    def test_chain_amenities_in_3x3(self):
        buildings = [
            _building(id=1, type="Chain", x1=90, y1=90, x2=90, y2=90),
            _building(id=2, type="Bed", x1=91, y1=90, x2=91, y2=90),
            _building(id=3, type="Table", x1=89, y1=91, x2=89, y2=91),
        ]
        out = assess_jail(buildings, citizens=[_citizen()], occupied={})
        amenities = out["cells"][0]["amenities"]
        self.assertTrue(amenities["bed"])
        self.assertTrue(amenities["table"])
        self.assertFalse(amenities["chair"])

    def test_amenity_two_tiles_away_does_not_count(self):
        buildings = [
            _building(id=1, type="Chain", x1=90, y1=90, x2=90, y2=90),
            _building(id=2, type="Bed", x1=92, y1=90, x2=92, y2=90),
        ]
        out = assess_jail(buildings, citizens=[_citizen()], occupied={})
        self.assertFalse(out["cells"][0]["amenities"]["bed"])

    def test_cage_has_no_amenities_but_a_feeding_note(self):
        buildings = [
            _building(id=1, type="Cage", x1=90, y1=90, x2=90, y2=90),
        ]
        out = assess_jail(buildings, citizens=[_citizen()], occupied={})
        self.assertIsNone(out["cells"][0]["amenities"])
        self.assertIn("fed and watered", out["cells"][0]["note"])


class TestPlanJail(unittest.TestCase):
    def test_chain_plan(self):
        out = plan_jail((90, 90, 175), 5, 5, restraints=2)
        self.assertEqual(out["zone"]["zone_type"], "dungeon")
        self.assertEqual(out["zone"]["action"], "create_zone")
        self.assertTrue(out["zone_unverified"])
        build = out["restraints"][0]
        self.assertEqual(build["building"], "Chain")
        self.assertEqual(build["count"], 2)
        self.assertEqual(build["material"], "metal bar")
        self.assertEqual(build["workshop"], "Metalsmith's forge")
        self.assertIn("amenities", out)

    def test_rope_plan(self):
        out = plan_jail((90, 90, 175), 3, 3, restraints=1,
                        restraint_type="rope")
        self.assertEqual(out["restraints"][0]["material"], "cloth")

    def test_cage_plan_flagged_unverified(self):
        out = plan_jail((90, 90, 175), 3, 3, restraints=1,
                        restraint_type="cage")
        self.assertTrue(out["restraint_unverified"])
        self.assertEqual(out["restraints"][0]["building"], "Cage")

    def test_zero_restraints_refused(self):
        with self.assertRaises(ValueError):
            plan_jail((90, 90, 175), 5, 5, restraints=0)

    def test_bad_restraint_type_refused(self):
        with self.assertRaises(ValueError):
            plan_jail((90, 90, 175), 5, 5, restraints=1,
                      restraint_type="pillory")


class TestStaffing(unittest.TestCase):
    def test_unknown_without_officials_map(self):
        out = staffing([_citizen()])
        self.assertIsNone(out["sheriff"])
        self.assertIsNone(out["hammerer"])
        self.assertFalse(out["sheriff_filled"])
        self.assertFalse(out["officials_known"])
        self.assertIn("not read", out["officials_reason"])

    def test_holders_from_officials_map(self):
        citizens = [_citizen(id=1, name="Urist"),
                    _citizen(id=2, name="Moldath")]
        out = staffing(citizens, officials={1: "sheriff", 2: "hammerer"})
        self.assertEqual(out["sheriff"]["name"], "Urist")
        self.assertEqual(out["hammerer"]["name"], "Moldath")
        self.assertTrue(out["sheriff_filled"])

    def test_captain_covers_sheriff(self):
        citizens = [_citizen(id=1, name="Urist")]
        out = staffing(citizens, officials={1: "captain_of_the_guard"})
        self.assertTrue(out["sheriff_filled"])
        self.assertIsNone(out["sheriff"])

    def test_guards_listed_separately(self):
        citizens = [_citizen(id=1), _citizen(id=2), _citizen(id=3)]
        out = staffing(citizens, officials={1: "guard", 2: "guard"})
        self.assertEqual(len(out["guards"]), 2)

    def test_recommendation_is_best_combat_skill(self):
        citizens = [
            _citizen(id=1, name="Weak",
                     skills=[{"skill": "FIGHTING", "rating": "Novice",
                              "rating_num": 1, "experience": 0}]),
            _citizen(id=2, name="Strong",
                     skills=[{"skill": "AXE", "rating": "Adept",
                              "rating_num": 4, "experience": 0}]),
        ]
        out = staffing(citizens)
        self.assertEqual(out["recommended_sheriff"]["name"], "Strong")
        self.assertIn("heuristic", out["recommended_sheriff"])

    def test_no_recommendation_without_combat_skill(self):
        out = staffing([_citizen()])
        self.assertIsNone(out["recommended_sheriff"])

    def test_bad_post_raises(self):
        with self.assertRaises(ValueError):
            staffing([_citizen()], officials={1: "king"})


class TestSummaryAndSnapshot(unittest.TestCase):
    def test_quiet_fort_brief_and_no_lines(self):
        chain = _building(id=1, type="Chain", x1=90, y1=90, x2=90, y2=90)
        state = _state(citizens=[_citizen()], buildings=[chain])
        out = justice_summary(state, [])
        self.assertIn("no open cases", out["brief"])
        self.assertEqual(justice_snapshot_lines(state, []), [])

    def test_open_case_brief_and_line(self):
        chain = _building(id=1, type="Chain", x1=90, y1=90, x2=90, y2=90)
        state = _state(citizens=[_citizen()], buildings=[chain])
        cases = [_case(crime="Murder")]
        out = justice_summary(state, cases)
        self.assertIn("1 case(s) open", out["brief"])
        self.assertIn("awaiting conviction", out["brief"])
        lines = justice_snapshot_lines(state, cases)
        self.assertEqual(len(lines), 2)
        self.assertIn("open case(s)", lines[0])
        self.assertIn("awaiting conviction", lines[0])
        self.assertIn("no sheriff", lines[1])

    def test_jail_shortfall_line(self):
        citizens = [_citizen(id=i) for i in range(30)]
        state = _state(citizens=citizens)
        lines = justice_snapshot_lines(state, [])
        self.assertEqual(len(lines), 1)
        self.assertIn("jail short 3 restraint(s)", lines[0])

    def test_backlog_without_sheriff_line(self):
        state = _state(citizens=[_citizen()])
        lines = justice_snapshot_lines(state, [_case()])
        self.assertEqual(len(lines), 3)
        self.assertIn("no sheriff", lines[2])

    def test_lines_capped(self):
        citizens = [_citizen(id=i) for i in range(30)]
        state = _state(citizens=citizens)
        lines = justice_snapshot_lines(state, [_case()], max_lines=2)
        self.assertEqual(len(lines), 2)

    def test_summary_carries_jail_and_staffing(self):
        state = _state(citizens=[_citizen()])
        out = justice_summary(state, [_case()])
        self.assertIn("jail", out)
        self.assertIn("staffing", out)
        self.assertIn("cases", out)


class TestMalformedInput(unittest.TestCase):
    """Malformed-input table (AGENTS.md standing rule): every public
    function taking untrusted input fails loudly, never silently."""

    def test_case_not_a_dict(self):
        with self.assertRaises(TypeError):
            classify_case("theft", [])

    def test_case_missing_id(self):
        with self.assertRaises(ValueError):
            classify_case({"crime": "Theft", "status": "open",
                           "suspect_id": 1}, [])

    def test_case_id_not_int(self):
        with self.assertRaises(ValueError):
            classify_case(_case(id="one"), [])

    def test_case_missing_crime(self):
        with self.assertRaises(ValueError):
            classify_case({"id": 1, "status": "open", "suspect_id": 1}, [])

    def test_case_bad_status(self):
        with self.assertRaises(ValueError):
            classify_case(_case(status="pending"), [])

    def test_case_no_suspect(self):
        with self.assertRaises(ValueError):
            classify_case(_case(suspect_id=None, suspect_name=None), [])

    def test_case_bad_tier(self):
        with self.assertRaises(ValueError):
            classify_case(_case(tier="mild"), [])

    def test_case_bad_witness(self):
        with self.assertRaises(ValueError):
            classify_case(_case(witnesses=["two"]), [])

    def test_case_bad_tick(self):
        with self.assertRaises(ValueError):
            classify_case(_case(tick_reported="soon"), [])

    def test_cases_not_a_list(self):
        with self.assertRaises(TypeError):
            detect_crimes({"id": 1}, [])

    def test_citizens_not_a_list(self):
        with self.assertRaises(TypeError):
            detect_crimes([], {"id": 1})

    def test_plan_punishment_case_not_a_dict(self):
        with self.assertRaises(TypeError):
            plan_punishment("case")

    def test_assess_jail_buildings_not_a_list(self):
        with self.assertRaises(TypeError):
            assess_jail({"id": 1})

    def test_assess_jail_zone_not_a_dict(self):
        with self.assertRaises(TypeError):
            assess_jail([], zones=["dungeon"])

    def test_assess_jail_bad_restraint_rect(self):
        with self.assertRaises(ValueError):
            assess_jail([_building(type="Chain", x1=None)])

    def test_assess_jail_bad_cage_rect(self):
        with self.assertRaises(ValueError):
            assess_jail([_building(type="Cage", z=None)])

    def test_plan_jail_bad_pos(self):
        with self.assertRaises(ValueError):
            plan_jail((90, 90), 5, 5, restraints=1)

    def test_plan_jail_bad_width(self):
        with self.assertRaises(ValueError):
            plan_jail((90, 90, 175), 0, 5, restraints=1)

    def test_staffing_bad_officials_key(self):
        with self.assertRaises(ValueError):
            staffing([_citizen()], officials={"one": "sheriff"})

    def test_snapshot_bad_max_lines(self):
        with self.assertRaises(ValueError):
            justice_snapshot_lines(_state(), [], max_lines=0)

    def test_summary_state_not_a_dict(self):
        with self.assertRaises(TypeError):
            justice_summary("state", [])

    def test_bool_is_not_an_int(self):
        with self.assertRaises(ValueError):
            classify_case(_case(id=True), [])


if __name__ == "__main__":
    unittest.main()
