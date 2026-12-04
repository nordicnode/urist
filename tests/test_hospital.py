"""Offline tests for the hospital/healthcare module (R2-11).

Pure logic over the observe state — no game, no RPC. Fixtures are
shaped exactly like the observe state: citizen records from
units.lua (``id``, ``name``, ``wounds`` as ``[{"id","parts"}]``,
``labors`` as a sorted list of labor names, ``skills`` as
``[{"skill","rating","rating_num"}]``), buildings entries from
buildings.lua (``type``, ``center``), and the stocks/items sections
from stocks.lua.
"""

import pytest

from dfagent_harness.hospital import (
    HEALTHCARE_ROLES,
    assess_hospital,
    hospital_summary,
    plan_hospital,
    propose_treatment,
    severity_for,
    staffing,
    supply_status,
    triage_all,
    triage_patient,
)


def _citizen(uid, name, wounds=None, labors=None, skills=None):
    return {
        "id": uid,
        "name": name,
        "wounds": wounds or [],
        "wound_count": len(wounds or []),
        "labors": labors or [],
        "skills": skills or [],
        "job": "",
    }


def _skill(skill, rating, num):
    return {"skill": skill, "rating": rating, "rating_num": num}


# ---------------------------------------------------------------- triage

def test_healthy_dwarf_is_not_a_patient():
    p = triage_patient(_citizen(1, "Urist"))
    assert p["is_patient"] is False
    assert p["wound_count"] == 0


def test_single_small_wound_is_minor_and_needs_diagnosis():
    p = triage_patient(_citizen(2, "Mebzuth", wounds=[{"id": 7, "parts": 1}]))
    assert p["is_patient"] is True
    assert p["severity"] == "minor"
    assert p["next_step"] == "diagnose"
    assert p["needs_diagnosis"] is True
    assert p["possible_treatments"] == ["dressing"]
    assert p["may_need_immobilization"] is False


def test_two_wounds_is_serious():
    p = triage_patient(_citizen(3, "Olon", wounds=[{"id": 1, "parts": 1},
                                                    {"id": 2, "parts": 1}]))
    assert p["severity"] == "serious"
    assert p["may_need_immobilization"] is True
    assert "bone_setting" in p["possible_treatments"]


def test_many_parts_is_critical():
    p = triage_patient(_citizen(4, "Rakust", wounds=[{"id": 9, "parts": 6}]))
    assert p["severity"] == "critical"
    assert "surgery" in p["possible_treatments"]


def test_three_wounds_is_critical():
    p = triage_patient(_citizen(5, "Zas", wounds=[{"id": 1, "parts": 1},
                                                   {"id": 2, "parts": 1},
                                                   {"id": 3, "parts": 1}]))
    assert p["severity"] == "critical"


def test_severity_thresholds():
    assert severity_for(0, 0) == "minor"
    assert severity_for(1, 2) == "minor"
    assert severity_for(1, 3) == "serious"
    assert severity_for(2, 1) == "serious"
    assert severity_for(1, 5) == "critical"
    assert severity_for(3, 1) == "critical"


def test_triage_all_sorts_worst_first_and_counts():
    citizens = [
        _citizen(1, "Minor", wounds=[{"id": 1, "parts": 1}]),
        _citizen(2, "Critical", wounds=[{"id": 2, "parts": 6}]),
        _citizen(3, "Healthy"),
        _citizen(4, "Serious", wounds=[{"id": 3, "parts": 1},
                                       {"id": 4, "parts": 1}]),
    ]
    out = triage_all(citizens)
    assert out["total"] == 3
    assert out["counts"] == {"critical": 1, "serious": 1, "minor": 1}
    assert [p["name"] for p in out["patients"]] == [
        "Critical", "Serious", "Minor"]
    assert out["needs_hospital"] is True
    assert out["undiagnosed"] == 3


def test_triage_all_empty_fort():
    out = triage_all([])
    assert out["total"] == 0
    assert out["needs_hospital"] is False


def test_wound_count_fallback_when_no_wounds_list():
    c = _citizen(6, "NoList")
    del c["wounds"]
    c["wound_count"] = 2
    p = triage_patient(c)
    assert p["wound_count"] == 2
    assert p["severity"] == "serious"


# ------------------------------------------------------------- staffing

def _staffed_fort():
    return [
        _citizen(1, "Doc", labors=["DIAGNOSE", "SURGERY"],
                 skills=[_skill("DIAGNOSE", "Competent", 3),
                         _skill("SURGERY", "Adequate", 2)]),
        _citizen(2, "Bones", labors=["BONE_SETTING"],
                 skills=[_skill("SET_BONE", "Skilled", 4)]),
        _citizen(3, "Stitch", labors=["SUTURING", "DRESSING_WOUNDS"],
                 skills=[_skill("SUTURE", "Novice", 1)]),
        _citizen(4, "Hauler", labors=["RECOVER_WOUNDED"]),
    ]


def test_staffing_fully_covered():
    out = staffing(_staffed_fort())
    assert out["staffed"] is True
    assert out["gaps"] == []
    assert out["roles"]["diagnostician"]["assigned"] == ["Doc"]
    assert out["roles"]["diagnostician"]["best"]["name"] == "Doc"
    assert out["roles"]["diagnostician"]["best"]["rating_num"] == 3
    assert out["roles"]["bone_doctor"]["best"]["name"] == "Bones"
    assert out["roles"]["recoverer"]["assigned"] == ["Hauler"]
    # Orderly roles carry the skill but it does not gate coverage.
    assert out["roles"]["suturer"]["covered"] is True


def test_staffing_gap_names_best_candidate():
    citizens = [
        _citizen(1, "Skilled", skills=[_skill("DIAGNOSE", "Expert", 8)]),
        _citizen(2, "Nobody"),
    ]
    out = staffing(citizens)
    assert "diagnostician" in out["gaps"]
    assert out["staffed"] is False
    assert any("Skilled" in r and "diagnostician" in r
               for r in out["recommendations"])


def test_staffing_gap_with_no_candidate_says_so():
    out = staffing([_citizen(1, "Nobody")])
    assert set(out["gaps"]) == set(HEALTHCARE_ROLES)
    assert all("No dwarf has any" in r for r in out["recommendations"])


def test_staffing_best_is_highest_rating():
    citizens = [
        _citizen(1, "Low", labors=["SURGERY"],
                 skills=[_skill("SURGERY", "Novice", 1)]),
        _citizen(2, "High", labors=["SURGERY"],
                 skills=[_skill("SURGERY", "Master", 12)]),
    ]
    out = staffing(citizens)
    assert out["roles"]["surgeon"]["best"]["name"] == "High"
    assert out["roles"]["surgeon"]["assigned"] == ["High", "Low"]


# -------------------------------------------------------------- planning

def test_plan_hospital_empty_fort_needs_one_bed():
    plan = plan_hospital((10, 20, 100))
    assert plan["zone"] == {"zone_type": "hospital", "pos": [10, 20, 100],
                            "width": 5, "height": 5}
    assert plan["furniture"]["bed"]["need"] == 1
    assert plan["furniture"]["table"]["need"] == 1
    assert plan["furniture"]["traction_bench"]["need"] == 1
    assert plan["furniture"]["chest"]["need"] == 2
    assert plan["supplies"]["thread"]["need"] == 0
    assert plan["supplies"]["bucket"]["need"] == 1


def test_plan_hospital_scales_with_patients():
    plan = plan_hospital((0, 0, 100), 7, 6, patients=4, serious=2,
                         critical=1)
    assert plan["furniture"]["bed"]["need"] == 4
    # 1 base bench + 1 per 3 severe patients (3 severe -> +1).
    assert plan["furniture"]["traction_bench"]["need"] == 2
    assert plan["supplies"]["thread"]["need"] == 4
    assert plan["supplies"]["splint"]["need"] == 3
    assert plan["supplies"]["plaster_powder"]["need"] == 3
    assert plan["supplies"]["crutch"]["need"] is None


def test_plan_hospital_rejects_bad_pos_and_size():
    with pytest.raises(ValueError):
        plan_hospital((1, 2))
    with pytest.raises(ValueError):
        plan_hospital((1, 2, 3, 4))
    with pytest.raises(ValueError):
        plan_hospital(("x", 2, 3))
    with pytest.raises(ValueError):
        plan_hospital((1, 2, 3), 0, 5)
    with pytest.raises(ValueError):
        plan_hospital((1, 2, 3), 5, 32)
    with pytest.raises(ValueError):
        plan_hospital((1, 2, 3), patients=-1)


# ------------------------------------------------------------ assessment

def _building(bid, btype, center=(50, 50, 100)):
    return {"id": bid, "type": btype, "type_id": 0,
            "x1": center[0], "y1": center[1],
            "x2": center[0], "y2": center[1], "z": center[2],
            "center": list(center), "jobs": 0, "contained_items": 0}


def test_assess_hospital_unknown_without_zones_list():
    buildings = {"list": [_building(1, "Civzone"),
                          _building(2, "Bed")],
                 "summary": []}
    out = assess_hospital(buildings)
    # No zone-kind field in the buildings list: never a false no.
    assert out["hospital_present"] is None
    assert out["civzones"] == 1
    assert out["furniture"]["bed"] == 1
    assert out["scope"].startswith("fort-wide")
    assert out["ready"] is False


def test_assess_hospital_present_with_zones_list():
    buildings = {"list": [
        _building(1, "Civzone", (10, 10, 100)),
        _building(2, "Bed", (11, 10, 100)),
        _building(3, "Table", (12, 10, 100)),
        _building(4, "TractionBench", (13, 10, 100)),
        _building(5, "Chest", (14, 10, 100)),
        _building(6, "Chest", (15, 10, 100)),
        # A bed far outside the hospital rect must not count.
        _building(7, "Bed", (90, 90, 100)),
    ], "summary": []}
    zones = [{"id": 1, "kind": "hospital", "x1": 10, "y1": 10,
              "z": 100, "x2": 20, "y2": 20}]
    out = assess_hospital(buildings, zones, patients=1)
    assert out["hospital_present"] is True
    assert out["furniture"] == {"bed": 1, "table": 1,
                                "traction_bench": 1, "chest": 2}
    assert out["missing"] == []
    assert out["ready"] is True
    assert out["scope"] == "hospital zone"


def test_assess_hospital_absent_with_zones_list():
    buildings = {"list": [_building(1, "Civzone")], "summary": []}
    zones = [{"id": 1, "kind": "meeting_area", "x1": 10, "y1": 10,
              "z": 100, "x2": 20, "y2": 20}]
    out = assess_hospital(buildings, zones)
    assert out["hospital_present"] is False
    assert out["missing"] == ["bed", "table", "traction_bench", "chest"]


# -------------------------------------------------------------- supplies

def _stocks(thread=10, cloth=5, buckets=3, by_material=None):
    if by_material is None:
        by_material = [{"type": "BAR", "material": "SOAP", "units": 5}]
    return {"thread_units": thread, "cloth_units": cloth,
            "buckets": buckets, "by_material": by_material}


def _items(splint=2, crutch=1):
    return {"by_type": [{"type": "SPLINT", "stacks": splint,
                         "units": splint},
                        {"type": "CRUTCH", "stacks": crutch,
                         "units": crutch}]}


def test_supply_status_covered():
    out = supply_status(_stocks(), _items(), patients=2, serious=1)
    s = out["supplies"]
    assert s["thread"] == {"have": 10, "need": 2, "shortfall": 0,
                           "why": s["thread"]["why"]}
    assert s["cloth"]["shortfall"] == 0
    assert s["splint"]["have"] == 2
    assert s["splint"]["shortfall"] == 0
    assert s["bucket"]["shortfall"] == 0
    assert out["short"] is False


def test_supply_status_shortfalls():
    out = supply_status(_stocks(thread=0, cloth=0, buckets=0,
                                by_material=[]),
                        _items(0, 0),
                        patients=3, serious=2)
    s = out["supplies"]
    assert s["thread"]["shortfall"] == 3
    assert s["cloth"]["shortfall"] == 3
    assert s["soap"]["shortfall"] == 3
    assert s["splint"]["shortfall"] == 2
    assert s["bucket"]["shortfall"] == 3
    assert set(out["shortfalls"]) == {"thread", "cloth", "soap",
                                      "splint", "bucket"}
    assert out["short"] is True


def test_supply_status_unknowns_stay_none():
    # No stocks at all: have is None (unknown), never an invented 0.
    out = supply_status({}, None, patients=1)
    s = out["supplies"]
    assert s["thread"]["have"] is None
    assert s["thread"]["shortfall"] is None
    assert s["soap"]["have"] is None
    # Water and plaster are unknown even with stocks present.
    out2 = supply_status(_stocks(), _items(), patients=1)
    assert out2["supplies"]["water"]["have"] is None
    assert out2["supplies"]["water"]["need"] == 1
    assert out2["supplies"]["plaster_powder"]["have"] is None
    assert out2["supplies"]["crutch"]["need"] is None


def test_supply_status_soap_from_by_material():
    stocks = _stocks(by_material=[
        {"type": "BAR", "material": "SOAP", "units": 4},
        {"type": "BAR", "material": "STEEL", "units": 20},
        {"type": "CLOTH", "material": "PLANT", "units": 5},
    ])
    out = supply_status(stocks, _items(), patients=2)
    assert out["supplies"]["soap"]["have"] == 4
    assert out["supplies"]["soap"]["shortfall"] == 0


def test_supply_status_explicit_plaster():
    out = supply_status(_stocks(), _items(), patients=1, serious=1,
                        plaster_powder_units=1)
    assert out["supplies"]["plaster_powder"]["have"] == 1
    assert out["supplies"]["plaster_powder"]["shortfall"] == 0


# ------------------------------------------------------------- proposals

def test_propose_treatment_undiagnosed_is_diagnose_only():
    p = triage_patient(_citizen(1, "Hurt",
                                wounds=[{"id": 1, "parts": 4}]))
    out = propose_treatment(p)
    assert out["procedure"] == "diagnose"
    assert out["requires_model_decision"] is False


def test_propose_treatment_surgery_needs_model_decision():
    p = triage_patient(_citizen(1, "Hurt",
                                wounds=[{"id": 1, "parts": 6}]))
    p["needs_diagnosis"] = False
    p["diagnosed_treatments"] = ["surgery"]
    out = propose_treatment(p)
    assert out["procedure"] == "surgery"
    assert out["requires_model_decision"] is True


def test_propose_treatment_routine_once_diagnosed():
    p = triage_patient(_citizen(1, "Hurt",
                                wounds=[{"id": 1, "parts": 1}]))
    p["needs_diagnosis"] = False
    p["diagnosed_treatments"] = ["dressing", "suturing"]
    out = propose_treatment(p)
    assert out["procedure"] == "dressing"
    assert out["requires_model_decision"] is False


def test_propose_treatment_rejects_non_patient_and_bad_input():
    with pytest.raises(ValueError):
        propose_treatment({"is_patient": False})
    p = triage_patient(_citizen(1, "Hurt",
                                wounds=[{"id": 1, "parts": 1}]))
    p["needs_diagnosis"] = False
    p["diagnosed_treatments"] = []
    with pytest.raises(ValueError):
        propose_treatment(p)
    p["diagnosed_treatments"] = ["amputation"]
    with pytest.raises(ValueError):
        propose_treatment(p)


# -------------------------------------------------------------- summary

def test_hospital_summary_full_state():
    state = {
        "units": {"citizens": [
            _citizen(1, "Hurt", wounds=[{"id": 1, "parts": 3}],
                     labors=["DIAGNOSE"],
                     skills=[_skill("DIAGNOSE", "Adequate", 2)]),
            _citizen(2, "Fine"),
        ]},
        "buildings": {"list": [_building(1, "Civzone")], "summary": []},
        "stocks": _stocks(),
        "items": _items(),
    }
    out = hospital_summary(state)
    assert out["triage"]["total"] == 1
    assert out["triage"]["counts"]["serious"] == 1
    assert out["hospital"]["hospital_present"] is None
    assert out["staffing"]["gaps"]  # surgeon etc. uncovered
    assert "patients: 1" in out["brief"]
    assert "Hospital: unknown" in out["brief"]


def test_hospital_summary_missing_sections_is_not_zero_patients():
    out = hospital_summary({})
    assert out["triage"]["total"] == 0
    assert out["hospital"]["hospital_present"] is None
    assert out["supplies"]["supplies"]["thread"]["have"] is None


# ------------------------------------------- zone_kind derivation (R2-11 wiring)
#
# buildings.lua emits zone_kind on Civzone entries; hospital_summary
# derives the zones list from the buildings list when the caller
# passes none. A kind-less Civzone keeps presence unknown (it could
# BE the hospital); a buildings list with no Civzone at all reads
# absent; an empty/missing buildings list stays unknown.

def _state_with_buildings(entries):
    return {
        "units": {"citizens": [_citizen(1, "Fine")]},
        "buildings": {"list": entries, "summary": []},
        "stocks": {},
        "items": {},
    }


def test_hospital_summary_zone_kind_hospital_is_present():
    entry = _building(1, "Civzone")
    entry["zone_kind"] = "hospital"
    out = hospital_summary(_state_with_buildings(
        [entry, _building(2, "Bed")]))
    assert out["hospital"]["hospital_present"] is True
    assert out["hospital"]["scope"] == "hospital zone"
    assert "Hospital: present" in out["brief"]


def test_hospital_summary_zone_kind_other_is_absent():
    entry = _building(1, "Civzone")
    entry["zone_kind"] = "meeting_area"
    out = hospital_summary(_state_with_buildings(
        [entry, _building(2, "Bed")]))
    assert out["hospital"]["hospital_present"] is False
    assert "Hospital: absent" in out["brief"]


def test_hospital_summary_kindless_civzone_stays_unknown():
    out = hospital_summary(_state_with_buildings(
        [_building(1, "Civzone"), _building(2, "Bed")]))
    assert out["hospital"]["hospital_present"] is None
    assert "Hospital: unknown" in out["brief"]


def test_hospital_summary_no_civzone_is_absent():
    out = hospital_summary(_state_with_buildings(
        [_building(2, "Bed")]))
    assert out["hospital"]["hospital_present"] is False


def test_hospital_summary_explicit_zones_win_over_buildings():
    entry = _building(1, "Civzone")
    entry["zone_kind"] = "meeting_area"
    state = _state_with_buildings([entry, _building(2, "Bed")])
    state["zones"] = [{"id": 9, "kind": "hospital",
                       "x1": 50, "y1": 50, "z": 100,
                       "x2": 54, "y2": 54}]
    out = hospital_summary(state)
    assert out["hospital"]["hospital_present"] is True


# ------------------------------------------------------- malformed input

@pytest.mark.parametrize("bad", [None, 42, "x", 3.5])
def test_malformed_top_level_inputs(bad):
    # An empty list is a valid input for the list-taking functions
    # (an empty fort), so it is not in this table.
    with pytest.raises(ValueError):
        triage_patient(bad)
    with pytest.raises(ValueError):
        triage_all(bad)
    with pytest.raises(ValueError):
        staffing(bad)
    with pytest.raises(ValueError):
        assess_hospital(bad)
    with pytest.raises(ValueError):
        hospital_summary(bad)
    with pytest.raises(ValueError):
        propose_treatment(bad)
    # supply_status tolerates None (a missing section) but not
    # other non-dict input.
    if bad is not None:
        with pytest.raises(ValueError):
            supply_status(bad)


def test_malformed_summary_sections_raise_like_units():
    # A non-dict buildings/stocks section is a malformed collect,
    # not an empty one: raise ValueError like the units check,
    # never read it as "no hospital" / "no supplies".
    base = {"units": {"citizens": []}, "buildings": {"list": []},
            "stocks": {}, "items": []}
    for section in ("buildings", "stocks"):
        bad = dict(base)
        bad[section] = "not-a-dict"
        with pytest.raises(ValueError):
            hospital_summary(bad)


def test_malformed_buildings_list_raises():
    # A non-list buildings list is a malformed collect:
    # assess_hospital raises ValueError for it (its own
    # contract), so hospital_summary raises too — never a
    # silent "no hospital" false negative.
    with pytest.raises(ValueError):
        hospital_summary({
            "units": {"citizens": []},
            "buildings": {"list": "not-a-list"},
            "stocks": {}, "items": []})


def test_supply_status_tolerates_missing_section():
    # None stocks is a missing section: every have is unknown,
    # never an invented shortage — so it does NOT raise.
    out = supply_status(None, None, patients=1)
    assert out["supplies"]["thread"]["have"] is None
    assert out["supplies"]["thread"]["shortfall"] is None


@pytest.mark.parametrize("bad", [None, "x", 42, {}, [1, 2]])
def test_malformed_citizen_records(bad):
    with pytest.raises(ValueError):
        triage_patient(bad)
    with pytest.raises(ValueError):
        staffing([bad])


def test_malformed_zone_entries():
    buildings = {"list": [], "summary": []}
    with pytest.raises(ValueError):
        assess_hospital(buildings, zones=["hospital"])
    with pytest.raises(ValueError):
        assess_hospital(buildings, zones=[{"kind": 7}])
    with pytest.raises(ValueError):
        assess_hospital({"list": "nope"}, None)


def test_malformed_supply_args():
    with pytest.raises(ValueError):
        supply_status({}, None, patients=-1)
    with pytest.raises(ValueError):
        supply_status({}, None, plaster_powder_units=-2)
    with pytest.raises(ValueError):
        supply_status({}, "not-a-dict")
