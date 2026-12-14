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

from dfagent_harness import actions
from dfagent_harness.justice import (
    HAMMERSTRIKES_EXECUTION,
    PRISON_MONTHS_CAPITAL,
    PRISON_MONTHS_SERIOUS,
    assess_jail,
    classify_case,
    crime_mode_name,
    detect_crimes,
    detect_new_crimes,
    jail_inventory,
    justice_event,
    justice_snapshot_lines,
    justice_summary,
    mandate_watch,
    occupied_from_punishments,
    parse_justice_probe,
    plan_jail,
    plan_punishment,
    punishment_options,
    punishment_readiness,
    staffing,
    summarize_case,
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


def _state(citizens=None, buildings=None, justice=None, mandates=None):
    state = {
        "status": {"year_tick": 100, "date": "125-04-01"},
        "units": {"citizens": citizens if citizens is not None else []},
        "buildings": {"list": buildings if buildings is not None else []},
    }
    if justice is not None:
        state["justice"] = justice
    if mandates is not None:
        state["mandates"] = mandates
    return state


def _probe_crime(**over):
    """One probe crime record (lua/probe_justice.lua shape): mode 99
    is an unmapped fortress-crime number on purpose — the live
    map must never name it."""
    crime = {"id": 1, "mode": 99, "criminal": 1, "accused": 1,
             "victim": 2, "flags": {"needs_trial": True,
                                    "sentenced": False,
                                    "discovered": True},
             "incident_id": 5, "event_year": 125, "event_time": 1000,
             "discovered_year": 125, "discovered_time": 1001,
             "witnesses": [{"witness_id": 3, "incident_id": 5,
                            "crime_id": 1}],
             "punishment": {"hammerstrikes": 0, "prison_time": 1,
                            "flags": {}}}
    crime.update(over)
    return crime


def _live_crime(**over):
    """Live crime shape, scratch 2026-12-04: Avuz's tantrum
    assaults — mode 5 (no r8 enum name; the justice screen
    labels it 'Disorderly Conduct'), no accused or victim unit
    id on the crime struct, witness with no type field,
    punishment already carrying 1 month prison."""
    crime = {"id": 0, "mode": 5, "criminal": 2650, "accused": None,
             "victim": None, "victim_hf": 7171,
             "flags": {"needs_trial": True, "sentenced": False,
                       "discovered": True},
             "incident_id": 0, "event_year": 125, "event_time": 138850,
             "discovered_year": 125, "discovered_time": 140495,
             "witnesses": [{"witness_id": 1778, "incident_id": 0,
                            "crime_id": 0, "accused_id": 2650}],
             "punishment": {"hammerstrikes": 0, "prison_time": 1,
                            "flags": {}}}
    crime.update(over)
    return crime


def _live_incident(**over):
    """Live incident shape, scratch 2026-12-04: hf values as the
    probe used to emit them — stringified incident_hfid
    userdata (the probe now reads .hfid instead)."""
    incident = {"id": 0, "type": 1, "type_name": "Crime",
                "witnesses": [1778, 1714, 1700, 5538], "victim": 1714,
                "criminal": 2650,
                "victim_hf": "<incident_hfid: 0x7fff71b14ba0>",
                "criminal_hf": "<incident_hfid: 0x7fff71b14be0>",
                "crime_id": 0, "event_year": 125, "event_time": 138850}
    incident.update(over)
    return incident


def _probe_incident(**over):
    incident = {"id": 5, "type": 1, "type_name": "Crime",
                "witnesses": [3], "victim": 2, "criminal": 1,
                "crime_id": 1, "event_year": 125, "event_time": 1000}
    incident.update(over)
    return incident


def _probe_punishment(**over):
    punishment = {"criminal": 1, "officer": 4, "beating": False,
                  "hammer_strikes": 0, "prison_counter": 1200,
                  "time_to_assign": 0, "chain": None, "victims": [2]}
    punishment.update(over)
    return punishment


def _justice_section(**over):
    section = {"justice_active": False, "crimes": [],
               "incidents": [], "punishments": [], "officers": {},
               "guard": {"squad_count": 0}}
    section.update(over)
    return section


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
        # 47.05: no dungeon zone — build + designate_jail each
        # restraint (r2-16-rest raw-96 civzone never honoured).
        out = plan_jail((90, 90, 175), 5, 5, restraints=2)
        self.assertNotIn("zone", out)
        self.assertEqual(out["designate"]["action"],
                         "designate_jail")
        self.assertTrue(out["designate"]["per_restraint"])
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

    def test_cage_plan(self):
        # Cage build proven live 2026-12-12 (make_cage).
        out = plan_jail((90, 90, 175), 3, 3, restraints=1,
                        restraint_type="cage")
        self.assertNotIn("restraint_unverified", out)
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
        state = _state(citizens=[_citizen()], buildings=[chain],
                       justice=_justice_section())
        out = justice_summary(state, [])
        self.assertIn("no open cases", out["brief"])
        self.assertEqual(justice_snapshot_lines(state), [])

    def test_open_case_brief_and_line(self):
        chain = _building(id=1, type="Chain", x1=90, y1=90, x2=90, y2=90)
        state = _state(citizens=[_citizen()], buildings=[chain],
                       justice=_justice_section(
                           crimes=[_probe_crime()],
                           incidents=[_probe_incident()]))
        cases = [_case(crime="Murder")]
        out = justice_summary(state, cases)
        self.assertIn("1 case(s) open", out["brief"])
        self.assertIn("awaiting conviction", out["brief"])
        lines = justice_snapshot_lines(state)
        self.assertEqual(len(lines), 2)
        self.assertIn("Case 1", lines[0])
        self.assertIn("unknown kind (mode 99)", lines[0])
        self.assertIn("needs the player's conviction", lines[0])
        self.assertIn("no sheriff", lines[1])

    def test_jail_shortfall_line(self):
        citizens = [_citizen(id=i) for i in range(30)]
        state = _state(citizens=citizens,
                       justice=_justice_section(justice_active=True))
        lines = justice_snapshot_lines(state)
        self.assertEqual(len(lines), 1)
        self.assertIn("jail short 3 restraint(s)", lines[0])

    def test_jail_shortfall_quiet_without_active_justice(self):
        # No sheriff, no crimes, no mandates: the shortfall is
        # not an exception yet, so the snapshot stays quiet even
        # with zero restraints (matches attention/planner rule 5).
        citizens = [_citizen(id=i) for i in range(30)]
        state = _state(citizens=citizens,
                       justice=_justice_section())
        self.assertEqual(justice_snapshot_lines(state), [])

    def test_backlog_without_sheriff_line(self):
        state = _state(citizens=[_citizen()],
                       justice=_justice_section(
                           crimes=[_probe_crime()],
                           justice_active=True))
        lines = justice_snapshot_lines(state)
        self.assertEqual(len(lines), 3)
        self.assertIn("no sheriff", lines[2])

    def test_lines_capped(self):
        citizens = [_citizen(id=i) for i in range(30)]
        state = _state(citizens=citizens,
                       justice=_justice_section(
                           crimes=[_probe_crime()]))
        lines = justice_snapshot_lines(state, limit=2)
        self.assertEqual(len(lines), 2)

    def test_no_justice_section_is_quiet(self):
        # A state predating the probe (no justice key at all) is
        # quiet, never a crash.
        chain = _building(id=1, type="Chain", x1=90, y1=90, x2=90, y2=90)
        state = _state(citizens=[_citizen()], buildings=[chain])
        self.assertEqual(justice_snapshot_lines(state), [])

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

    def test_snapshot_bad_limit(self):
        with self.assertRaises(ValueError):
            justice_snapshot_lines(_state(), limit=0)

    def test_summary_state_not_a_dict(self):
        with self.assertRaises(TypeError):
            justice_summary("state", [])

    def test_bool_is_not_an_int(self):
        with self.assertRaises(ValueError):
            classify_case(_case(id=True), [])


class TestCrimeModeName(unittest.TestCase):
    def test_live_crime_mode_names(self):
        # Live crimes only: mode 0 is a production-mandate
        # violation (2026-12-12), NOT the df.crime_type enum's
        # "Bribery"; mode 2 is the guild job-order violation
        # (2026-12-14, screen-labelled); mode 1 (export) and
        # mode 3 stay unmapped until a live crime maps them.
        self.assertEqual(crime_mode_name(-1), "NONE")
        self.assertEqual(crime_mode_name(0),
                         "Violation of Production Order")
        self.assertIsNone(crime_mode_name(1))
        self.assertEqual(crime_mode_name(2),
                         "Violation of Job Order")
        self.assertIsNone(crime_mode_name(3))
        self.assertEqual(crime_mode_name(5), "Disorderly Conduct")

    def test_unmapped_mode_is_none_never_guessed(self):
        # A fortress crime's mode number stays unknown until a live
        # crime dump maps it — never a master-list name.
        self.assertIsNone(crime_mode_name(4))
        self.assertIsNone(crime_mode_name(99))
        self.assertIsNone(crime_mode_name(None))

    def test_non_int_mode_raises(self):
        with self.assertRaises(ValueError):
            crime_mode_name("Bribery")


class TestParseJusticeProbe(unittest.TestCase):
    """Malformed-input table for the Lua consumer (AGENTS.md rule)."""

    def test_full_probe_output(self):
        out = parse_justice_probe(
            {"ok": True, "section": "justice",
             "justice": _justice_section(crimes=[_probe_crime()])})
        self.assertFalse(out["justice_active"])
        self.assertEqual(len(out["crimes"]), 1)
        self.assertEqual(out["crimes"][0]["mode"], 99)

    def test_nested_section_value(self):
        out = parse_justice_probe(_justice_section())
        self.assertEqual(out["crimes"], [])
        self.assertEqual(out["officers"], {})

    def test_json_string(self):
        import json as _json
        out = parse_justice_probe(_json.dumps(
            {"ok": True, "justice": _justice_section()}))
        self.assertEqual(out["punishments"], [])

    def test_empty_crime_lists_are_valid(self):
        out = parse_justice_probe(_justice_section())
        self.assertEqual(out["incidents"], [])

    def test_not_json(self):
        with self.assertRaises(ValueError):
            parse_justice_probe("{not json")

    def test_not_a_dict(self):
        with self.assertRaises(TypeError):
            parse_justice_probe(["justice"])

    def test_probe_failed(self):
        with self.assertRaises(ValueError):
            parse_justice_probe({"ok": False, "error": "boom"})

    def test_section_not_a_dict(self):
        with self.assertRaises(TypeError):
            parse_justice_probe({"ok": True, "justice": "nope"})

    def test_missing_crimes_list(self):
        section = _justice_section()
        del section["crimes"]
        with self.assertRaises(ValueError):
            parse_justice_probe(section)

    def test_crime_without_id(self):
        crime = _probe_crime()
        del crime["id"]
        with self.assertRaises(ValueError):
            parse_justice_probe(_justice_section(crimes=[crime]))

    def test_crime_mode_bool(self):
        with self.assertRaises(ValueError):
            parse_justice_probe(_justice_section(
                crimes=[_probe_crime(mode=True)]))

    def test_crime_witness_not_a_dict(self):
        with self.assertRaises(TypeError):
            parse_justice_probe(_justice_section(
                crimes=[_probe_crime(witnesses=["three"])]))

    def test_incident_witness_not_an_int(self):
        with self.assertRaises(ValueError):
            parse_justice_probe(_justice_section(
                incidents=[_probe_incident(witnesses=["three"])]))

    def test_punishment_victim_not_an_int(self):
        with self.assertRaises(ValueError):
            parse_justice_probe(_justice_section(
                punishments=[_probe_punishment(victims=["two"])]))

    def test_justice_active_bool(self):
        with self.assertRaises(ValueError):
            parse_justice_probe(_justice_section(justice_active=1))

    def test_officers_malformed_entry(self):
        with self.assertRaises(TypeError):
            parse_justice_probe(_justice_section(
                officers={"LAW_ENFORCEMENT": ["sheriff"]}))

    def test_live_crime_section_parses(self):
        # The first real crimes (scratch 2026-12-04) used to
        # fail the whole section: the incident hf strings.
        out = parse_justice_probe(_justice_section(
            justice_active=True,
            crimes=[_live_crime()],
            incidents=[_live_incident()]))
        self.assertTrue(out["justice_active"])
        self.assertEqual(len(out["crimes"]), 1)
        self.assertEqual(out["crimes"][0]["mode"], 5)
        self.assertIsNone(out["crimes"][0]["victim"])
        self.assertEqual(len(out["incidents"]), 1)

    def test_live_incident_hf_string_degrades_to_none(self):
        out = parse_justice_probe(_justice_section(
            incidents=[_live_incident()]))
        self.assertIsNone(out["incidents"][0]["victim_hf"])
        self.assertIsNone(out["incidents"][0]["criminal_hf"])

    def test_live_incident_hf_dict_hfid(self):
        out = parse_justice_probe(_justice_section(
            incidents=[_live_incident(victim_hf={"hfid": 7171},
                                      criminal_hf={"hfid": 6274})]))
        self.assertEqual(out["incidents"][0]["victim_hf"], 7171)
        self.assertEqual(out["incidents"][0]["criminal_hf"], 6274)


class TestDetectNewCrimes(unittest.TestCase):
    def test_new_crime_found_with_raw_mode(self):
        found = detect_new_crimes([], [_probe_crime()])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["mode"], 99)
        self.assertIsNone(found[0]["mode_name"])
        self.assertEqual(found[0]["criminal"], 1)
        self.assertEqual(found[0]["victim"], 2)
        self.assertTrue(found[0]["needs_trial"])
        self.assertEqual(found[0]["witnesses"], 1)

    def test_live_enum_mode_named(self):
        found = detect_new_crimes([], [_probe_crime(mode=0)])
        self.assertEqual(found[0]["mode_name"],
                         "Violation of Production Order")

    def test_baseline_crime_fires_nothing(self):
        crime = _probe_crime()
        self.assertEqual(detect_new_crimes([crime], [crime]), [])

    def test_sentenced_crime_is_not_open(self):
        crime = _probe_crime(flags={"sentenced": True})
        found = detect_new_crimes([], [crime])
        self.assertFalse(found[0]["open"])

    def test_live_mode_5_needs_trial(self):
        found = detect_new_crimes([], [_live_crime()])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["mode"], 5)
        # The justice screen's label for mode 5 (live 2026-12-04),
        # not an r8 enum name — the enum has no 5.
        self.assertEqual(found[0]["mode_name"], "Disorderly Conduct")
        self.assertEqual(found[0]["criminal"], 2650)
        self.assertTrue(found[0]["needs_trial"])
        self.assertTrue(found[0]["open"])

    def test_unknown_flags_count_as_open(self):
        crime = _probe_crime(flags=None)
        found = detect_new_crimes([], [crime])
        self.assertTrue(found[0]["open"])
        self.assertIsNone(found[0]["needs_trial"])

    def test_undiscovered_live_crime_carries_flag(self):
        # Live 2026-12-12 scratch: Olon's tantrum crime (mode 5,
        # victim cat unit 5416 on the linked incident) recorded
        # with discovered False, 0 witnesses, discovered_time -1,
        # still undiscovered ~18k ticks later.
        crime = _live_crime(
            criminal=5409, victim_hf=-1,
            flags={"needs_trial": True, "sentenced": False,
                   "discovered": False},
            event_time=102483, discovered_year=-1,
            discovered_time=-1, witnesses=[], witness_count=0)
        found = detect_new_crimes([], [crime])
        self.assertIs(found[0]["discovered"], False)
        self.assertIs(found[0]["sentenced"], False)
        self.assertTrue(found[0]["needs_trial"])
        self.assertEqual(found[0]["witnesses"], 0)

    def test_malformed_discovered_flag_raises(self):
        crime = _probe_crime(flags={"discovered": "yes"})
        with self.assertRaises(ValueError):
            detect_new_crimes([], [crime])


class TestSummarizeCase(unittest.TestCase):
    def test_plain_words_with_names(self):
        citizens = [_citizen(id=1, name="Urist McTest"),
                    _citizen(id=2, name="Doren McVictim"),
                    _citizen(id=3, name="Meb McWitness")]
        out = summarize_case(_probe_crime(), [_probe_incident()],
                             citizens)
        self.assertEqual(out["accused_name"], "Urist McTest")
        self.assertEqual(out["victim_name"], "Doren McVictim")
        self.assertEqual(out["witness_names"], ["Meb McWitness"])
        self.assertTrue(out["needs_trial"])
        self.assertEqual(out["linked_incident_type"], 1)
        self.assertEqual(out["punishment"]["prison_time"], 1)
        self.assertIn("unknown kind (mode 99)", out["summary"])
        self.assertIn("needs the player's conviction", out["summary"])

    def test_unknown_suspect_never_matched(self):
        out = summarize_case(_probe_crime(criminal=999), [], [])
        self.assertIsNone(out["accused_name"])
        self.assertIn("unit 999", out["summary"])

    def test_no_incident_link(self):
        out = summarize_case(_probe_crime(incident_id=77), [], [])
        self.assertIsNone(out["linked_incident_type"])

    def test_live_crime_what_is_screen_label(self):
        out = summarize_case(_live_crime(),
                             [_live_incident()], [])
        self.assertEqual(out["what"], "Disorderly Conduct")
        self.assertIn("Disorderly Conduct", out["summary"])

    def test_victim_from_linked_incident(self):
        # The r8 crime struct has no victim unit id; the case
        # record is the linked incident (live 2026-12-04, case 0).
        citizens = [_citizen(id=2650, name="Avuz Vucaroshur"),
                    _citizen(id=1714, name="Zasit Bistoklòr"),
                    _citizen(id=1778, name="Cog Letmossazir")]
        out = summarize_case(_live_crime(),
                             [_live_incident()], citizens)
        self.assertEqual(out["victim_id"], 1714)
        self.assertEqual(out["victim_name"], "Zasit Bistoklòr")
        self.assertIn("Zasit Bistoklòr", out["summary"])

    def test_undiscovered_case_is_not_awaiting_conviction(self):
        # Live shape above: summary must not claim a player
        # conviction is owed or a sentence imposed for a crime
        # nobody reported.
        crime = _live_crime(
            criminal=5409, victim_hf=-1,
            flags={"needs_trial": True, "sentenced": False,
                   "discovered": False},
            event_time=102483, discovered_year=-1,
            discovered_time=-1, witnesses=[], witness_count=0)
        incident = _live_incident(victim=5416, criminal=5409,
                                  witnesses=[], witness_count=0)
        out = summarize_case(crime, [incident], [])
        self.assertIs(out["discovered"], False)
        self.assertIs(out["sentenced"], False)
        self.assertEqual(out["victim_id"], 5416)
        self.assertIn("not yet discovered/reported", out["summary"])
        self.assertNotIn("needs the player's conviction",
                         out["summary"])
        self.assertNotIn("sentenced to", out["summary"])
        self.assertIn("prospective sentence: 1 month(s) in prison",
                      out["summary"])

    def test_discovered_unsentenced_prospective_sentence(self):
        out = summarize_case(_live_crime(), [_live_incident()], [])
        self.assertIs(out["discovered"], True)
        self.assertIn("needs the player's conviction",
                      out["summary"])
        self.assertNotIn("sentenced to", out["summary"])
        self.assertIn("prospective sentence:", out["summary"])

    def test_sentenced_case_says_sentenced(self):
        crime = _live_crime(flags={"needs_trial": True,
                                   "sentenced": True,
                                   "discovered": True})
        out = summarize_case(crime, [_live_incident()], [])
        self.assertIn("sentenced to 1 month(s) in prison",
                      out["summary"])
        self.assertNotIn("needs the player's conviction",
                         out["summary"])

    def test_victim_from_victim_hf(self):
        # No linked incident victim: resolve victim_hf against
        # the citizens' histfig ids.
        citizens = [_citizen(id=2650, name="Avuz Vucaroshur"),
                    _citizen(id=1714, name="Zasit Bistoklòr",
                             histfig_id=7171)]
        out = summarize_case(
            _live_crime(incident_id=77),
            [_live_incident(victim=None, crime_id=99)], citizens)
        self.assertEqual(out["victim_id"], 1714)
        self.assertEqual(out["victim_name"], "Zasit Bistoklòr")


class TestPunishmentReadiness(unittest.TestCase):
    def test_imprisonment_with_free_cell(self):
        jail = jail_inventory([_building(type="Chain", id=7)],
                              citizens=[_citizen()],
                              occupied={7: None})
        out = punishment_readiness([_probe_punishment()], jail)
        self.assertEqual(out["active"], 1)
        self.assertEqual(out["downgrades"], 0)
        self.assertEqual(out["punishments"][0]["sentence"],
                         "imprisonment")
        self.assertIsNone(out["punishments"][0]["downgrades_to"])

    def test_imprisonment_no_free_cell_downgrades(self):
        jail = jail_inventory([_building(type="Chain", id=7)],
                              citizens=[_citizen()],
                              occupied={7: 9})
        out = punishment_readiness([_probe_punishment()], jail)
        self.assertEqual(out["downgrades"], 1)
        self.assertEqual(out["punishments"][0]["downgrades_to"],
                         "beating")
        self.assertEqual(out["punishments"][0]["missing"], "jail cells")

    def test_hammering_no_free_chain_downgrades(self):
        # A cage does not count for hammering (Bug:5172): only a
        # free CHAIN keeps the sentence.
        jail = jail_inventory([_building(type="Cage", id=7)],
                              citizens=[_citizen()],
                              occupied={7: None})
        out = punishment_readiness(
            [_probe_punishment(hammer_strikes=50, prison_counter=0)],
            jail)
        self.assertEqual(out["downgrades"], 1)
        self.assertEqual(out["punishments"][0]["missing"],
                         "a free chain")

    def test_unknown_jail_never_downgrades(self):
        out = punishment_readiness([_probe_punishment()], None)
        self.assertEqual(out["downgrades"], 0)
        self.assertIsNotNone(out["punishments"][0]["reason"])

    def test_chain_id_carried(self):
        out = punishment_readiness(
            [_probe_punishment(chain=7)], None)
        self.assertEqual(out["punishments"][0]["chain"], 7)

    def test_occupied_from_punishment_chain(self):
        # A punishment naming a chain occupies it — the derived
        # occupancy the attention/planner path uses.
        jail = jail_inventory(
            [_building(type="Chain", id=7)], citizens=[_citizen()],
            occupied=occupied_from_punishments(
                [_probe_punishment(chain=7, criminal=1)]))
        self.assertEqual(jail["free_restraints"], 0)
        self.assertEqual(
            occupied_from_punishments(
                [_probe_punishment(chain=None)]), {})


class TestJailInventory(unittest.TestCase):
    def test_counts_and_request(self):
        out = jail_inventory(
            [_building(type="Chain", id=1),
             _building(type="Cage", id=2)],
            citizens=[_citizen(id=i) for i in range(20)])
        self.assertEqual(out["restraints"], 2)
        self.assertEqual(out["chains"], 1)
        self.assertEqual(out["cages"], 1)
        self.assertEqual(out["requested"], 2)
        self.assertEqual(out["missing"], 0)

    def test_inside_dungeon_unknown_on_old_collect(self):
        # No is_room field (old buildings probe): unknown, never
        # guessed.
        out = jail_inventory([_building(type="Chain", id=1)])
        self.assertIsNone(out["inside_dungeon"])
        self.assertIn("is_room", out["inside_dungeon_reason"])
        self.assertIn("wiki rule", out["requested_rule"])

    def test_designated_cells_count_undesignated_do_not(self):
        out = jail_inventory(
            # Live shape (r2-16-dungeon): designated rope Chain
            # reads is_room+justice True, is_metal False;
            # undesignated iron Cage reads both False.
            [_building(type="Chain", id=1, is_room=True,
                       justice=True, is_metal=False),
             _building(type="Cage", id=2, is_room=False,
                       justice=False, is_metal=True)],
            citizens=[_citizen(id=i) for i in range(20)],
            occupied={})
        self.assertEqual(out["designated_cells"], 1)
        self.assertEqual(out["undesignated"], [2])
        self.assertEqual(out["inside_dungeon"], 1)
        self.assertTrue(out["dungeon_present"])
        # Only the designated cell is free / meets the request.
        self.assertEqual(out["free_restraints"], 1)
        self.assertEqual(out["requested"], 2)
        self.assertEqual(out["missing"], 1)
        self.assertIsNone(out["cells"][0]["room_desc"])

    def test_no_restraints_inside_dungeon_zero(self):
        out = jail_inventory([])
        self.assertEqual(out["inside_dungeon"], 0)

    def test_malformed_is_room_raises(self):
        with self.assertRaises(ValueError):
            jail_inventory(
                [_building(type="Chain", id=1, is_room="yes")])

    def test_room_without_justice_flag_not_designated(self):
        # Live negative (r2-16-remainder x10): is_room alone
        # downgraded; the justice flag is the missing bit.
        out = jail_inventory(
            [_building(type="Chain", id=1, is_room=True,
                       justice=False, is_metal=False)],
            citizens=[_citizen()], occupied={})
        self.assertEqual(out["designated_cells"], 0)
        self.assertEqual(out["undesignated"], [1])
        self.assertEqual(out["free_restraints"], 0)
        self.assertEqual(out["missing"], 1)

    def test_wooden_cage_ineligible_iron_cage_counts(self):
        # Live (r2-16-dungeon C/E): ash cage both bits
        # downgraded; iron cage both bits jailed.
        out = jail_inventory(
            [_building(type="Cage", id=8, is_room=True,
                       justice=True, is_metal=False),
             _building(type="Cage", id=9, is_room=True,
                       justice=True, is_metal=True)],
            citizens=[_citizen(id=i) for i in range(20)],
            occupied={})
        self.assertEqual(out["designated_cells"], 1)
        self.assertEqual(out["ineligible"], [8])
        self.assertEqual(out["undesignated"], [])
        self.assertEqual(out["free_restraints"], 1)
        self.assertEqual(out["missing"], 1)

    def test_malformed_justice_flag_raises(self):
        with self.assertRaises(ValueError):
            jail_inventory(
                [_building(type="Chain", id=1, is_room=True,
                           justice="yes")])

    def test_undesignated_chain_hammering_downgrades(self):
        jail = jail_inventory(
            [_building(type="Chain", id=7, is_room=False,
                       justice=False, is_metal=False)],
            citizens=[_citizen()], occupied={})
        out = punishment_readiness(
            [_probe_punishment(hammer_strikes=5,
                               prison_counter=0)], jail)
        self.assertEqual(out["downgrades"], 1)
        self.assertEqual(out["punishments"][0]["missing"],
                         "a free chain")


class TestMandateWatch(unittest.TestCase):
    def _mandate(self, **over):
        mandate = {"id": 3, "mode": "Make", "item_type": "CHAIR",
                   "item_subtype": None, "amount_total": 2,
                   "amount_remaining": 1, "timeout_counter": 750,
                   "timeout_limit": 1000,
                   "punishment": {"hammerstrikes": 0,
                                  "prison_time": 1}}
        mandate.update(over)
        return mandate

    def test_expiring_in_final_quarter(self):
        out = mandate_watch([self._mandate()])
        self.assertTrue(out[0]["expiring"])
        self.assertEqual(out[0]["fraction_left"], 0.25)
        self.assertEqual(out[0]["ticks_left"], 2500)
        self.assertIn("10 frames", out[0]["ticks_left_rule"])
        self.assertEqual(out[0]["punishment"]["prison_time"], 1)

    def test_not_yet_expiring(self):
        out = mandate_watch([self._mandate(timeout_counter=100)])
        self.assertFalse(out[0]["expiring"])
        self.assertEqual(out[0]["fraction_left"], 0.9)

    def test_no_timeout_limit_is_unknown(self):
        out = mandate_watch([self._mandate(timeout_limit=None)])
        self.assertIsNone(out[0]["fraction_left"])
        self.assertIsNone(out[0]["ticks_left"])
        self.assertFalse(out[0]["expiring"])

    def test_int_mode_live_mapped(self):
        # Modes 0/1 Export/Make live 2026-12-12; mode 2 Guild
        # live 2026-12-14 (expiry created the mode-2 job-order
        # crime). An unmapped mode stays raw, never guessed.
        out = mandate_watch([self._mandate(mode=2)])
        self.assertEqual(out[0]["mode"], 2)
        self.assertEqual(out[0]["mode_name"], "Guild")
        out = mandate_watch([self._mandate(mode=1)])
        self.assertEqual(out[0]["mode_name"], "Make")
        out = mandate_watch([self._mandate(mode=7)])
        self.assertEqual(out[0]["mode"], 7)
        self.assertIsNone(out[0]["mode_name"])

    def test_live_export_ban_shape(self):
        # Live 2026-12-12 (r2-16-rest): mayor Lòr's export ban —
        # mode 0, item_type 27 (SHIELD) subtype 0, no id, beating
        # punishment, limit 19837. Names ride mandates.lua's
        # item_type_name / item_subtype_id / unit_id reads.
        live = {"unit_id": 5410, "mode": 0, "item_type": 27,
                "item_subtype": 0, "item_type_name": "SHIELD",
                "item_subtype_id": "ITEM_SHIELD_SHIELD",
                "mat_type": -1, "mat_index": -1,
                "amount_total": 1, "amount_remaining": 1,
                "timeout_counter": 28, "timeout_limit": 19837,
                "punish_multiple": 0, "unk4": 0,
                "punishment": {"hammerstrikes": 0,
                               "prison_time": 0,
                               "give_beating": 1}}
        out = mandate_watch([live])[0]
        self.assertEqual(out["mode_name"], "Export")
        self.assertEqual(out["unit_id"], 5410)
        self.assertEqual(out["item"], "SHIELD (ITEM_SHIELD_SHIELD)")
        self.assertEqual(out["punishment"]["give_beating"], 1)
        self.assertFalse(out["expiring"])
        # Key is stable as the counter ticks / amount drops —
        # the old whole-record key re-fired events every poll.
        later = dict(live, timeout_counter=19000,
                     amount_remaining=0)
        self.assertEqual(out["key"],
                         mandate_watch([later])[0]["key"])
        self.assertTrue(mandate_watch([later])[0]["expiring"])

    def test_bad_fraction_raises(self):
        with self.assertRaises(ValueError):
            mandate_watch([], expiring_fraction=1.5)


class TestJusticeEvent(unittest.TestCase):
    def _states(self, crimes=(), punishments=(), mandates=()):
        prev = _state(justice=_justice_section())
        curr = _state(justice=_justice_section(
            crimes=list(crimes), punishments=list(punishments)),
            mandates=list(mandates))
        return prev, curr

    def test_new_crime_event(self):
        prev, curr = self._states(crimes=[_probe_crime()])
        events = justice_event(prev, curr, tick=200)
        self.assertEqual([e["kind"] for e in events], ["crime"])
        self.assertEqual(events[0]["id"], 1)
        self.assertEqual(events[0]["tick"], 200)

    def test_baseline_crime_fires_nothing(self):
        crime = _probe_crime()
        prev = _state(justice=_justice_section(crimes=[crime]))
        curr = _state(justice=_justice_section(crimes=[crime]))
        self.assertEqual(justice_event(prev, curr), [])

    def test_persists_no_refire(self):
        prev, curr = self._states(crimes=[_probe_crime()])
        justice_event(prev, curr)
        self.assertEqual(justice_event(curr, curr), [])

    def test_new_punishment_event(self):
        prev, curr = self._states(punishments=[_probe_punishment()])
        events = justice_event(prev, curr)
        self.assertEqual([e["kind"] for e in events], ["punishment"])
        self.assertEqual(events[0]["criminal"], 1)

    def test_punishment_event_live_int_beating(self):
        # Live 2026-12-12: p.beating is an int counter (0 at
        # sentencing, 10 in the beating phase). The strict bool
        # validator raised on it, dropping the whole section and
        # the punishment event. Non-negative int normalises to
        # bool; negative still raises (malformed table).
        pun = _probe_punishment(beating=10)
        prev, curr = self._states(punishments=[pun])
        events = justice_event(prev, curr)
        self.assertEqual([e["kind"] for e in events], ["punishment"])
        self.assertIs(events[0]["beating"], True)
        with self.assertRaises(ValueError):
            parse_justice_probe(_justice_section(
                punishments=[_probe_punishment(beating=-1)]))
        # prison_counter progressing mid-sentence is the SAME
        # punishment, not a new event (live 3360 -> 0).
        prev, curr = self._states(
            punishments=[_probe_punishment(prison_counter=0)])
        prev["justice"]["punishments"] = [
            _probe_punishment(prison_counter=3360)]
        self.assertEqual(justice_event(prev, curr), [])

    def test_mandate_crossing_into_expiry(self):
        mandate = {"id": 3, "mode": "Make", "item_type": "CHAIR",
                   "amount_total": 2, "amount_remaining": 1,
                   "timeout_counter": 100, "timeout_limit": 1000}
        prev = _state(mandates=[mandate])
        curr = _state(mandates=[dict(mandate, timeout_counter=800)])
        events = justice_event(prev, curr)
        self.assertEqual([e["kind"] for e in events],
                         ["mandate_expiring"])
        self.assertEqual(events[0]["id"], 3)

    def test_already_expiring_mandate_fires_nothing(self):
        mandate = {"id": 3, "mode": "Make", "item_type": "CHAIR",
                   "amount_total": 2, "amount_remaining": 1,
                   "timeout_counter": 800, "timeout_limit": 1000}
        prev = _state(mandates=[mandate])
        curr = _state(mandates=[mandate])
        self.assertEqual(justice_event(prev, curr), [])

    def test_malformed_sections_degrade_to_no_events(self):
        prev = _state(justice={"crimes": "nope"})
        curr = _state(justice={"crimes": "nope"},
                      mandates="nope")
        self.assertEqual(justice_event(prev, curr), [])


if __name__ == "__main__":
    unittest.main()


class TestDesignateJailAction(unittest.TestCase):
    """designate_jail over a fake client: helper write + buildings
    re-read must agree is_room+justice True (live shape
    r2-16-dungeon); malformed id refused."""

    def _run(self, building):
        orig_helper = actions._helper_or_fail
        orig_read = actions._read_section
        actions._helper_or_fail = lambda c, name, params, timeout=30.0: {
            "ok": True, "was_room": False, "was_justice": False,
            "room_desc": ""}
        actions._read_section = lambda c, section, timeout=30.0: {
            "list": [building], "count": 1}
        try:
            return actions.designate_jail(object(), building["id"])
        finally:
            actions._helper_or_fail = orig_helper
            actions._read_section = orig_read

    def test_designated_chain_verified(self):
        out = self._run({"id": 9, "type": "Chain",
                         "is_room": True, "justice": True,
                         "is_metal": False})
        self.assertTrue(out.ok)
        self.assertIn("jail cell", out.reason)
        self.assertIn("designate_jail", actions.ACTIONS)

    def test_undesignated_readback_fails(self):
        out = self._run({"id": 9, "type": "Chain",
                         "is_room": True, "justice": False})
        self.assertFalse(out.ok)
        self.assertEqual(out.error_kind, "verification")

    def test_malformed_building_id_refused(self):
        for bad in (True, -1, "9", None):
            with self.assertRaises(Exception):
                actions.designate_jail(object(), bad)


class MetalCageRouteTests(unittest.TestCase):
    """RR4-2: make_metal_cage spec, MakeCage guard, bar pick."""

    def test_spec_is_manager_order_only(self):
        spec = actions.JOB_SPECS["make_metal_cage"]
        self.assertEqual(spec["job_type"], 120)  # MakeCage, live
        self.assertEqual(spec["manager_order_only"], "MakeCage")
        self.assertEqual(spec["skill"], "BLACKSMITH")
        # queue_job refuses it before touching the game.
        with self.assertRaises(Exception) as ctx:
            actions.queue_job(object(), 1, "make_metal_cage")
        self.assertIn("manager order", str(ctx.exception))

    def test_bare_makecage_order_refused_named_steered(self):
        with self.assertRaises(Exception) as ctx:
            actions.manager_order_create(
                object(), "MakeCage", amount=1)
        msg = str(ctx.exception)
        self.assertIn("needs its metal named", msg)
        self.assertIn("make_cage", msg)  # wooden route named
        with self.assertRaises(Exception) as ctx:
            actions.manager_order_create(
                object(), "MakeCage", amount=1, mat_index=-1)
        self.assertIn("needs its metal named", str(ctx.exception))

    def test_metal_bars_and_pick(self):
        from dfagent_harness import industries
        stocks = {"by_material": [
            {"type": "BAR", "material": "INORGANIC:GOLD",
             "units": 9},
            {"type": "BAR", "material": "INORGANIC:IRON",
             "units": 3},
            {"type": "BAR", "material": "COAL:CHARCOAL",
             "units": 9},
            {"type": "BAR", "material": "ASH", "units": 9},
            {"type": "BAR", "material": "INORGANIC:COPPER",
             "units": "x"},
            "junk"]}
        self.assertEqual(industries.metal_bars_on_hand(stocks),
                         {"GOLD": 9, "IRON": 3})
        # Iron spent before gold on a cage.
        self.assertEqual(industries.pick_cage_metal(stocks),
                         "IRON")
        self.assertIsNone(industries.pick_cage_metal(
            {"by_material": []}))
        self.assertEqual(industries.metal_bars_on_hand(None), {})
        self.assertEqual(industries.metal_bars_on_hand(
            {"by_material": "nope"}), {})
