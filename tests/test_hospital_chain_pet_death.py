"""Hospital chain + diary pet-death owner naming.

Fixtures grounded live 2026-12-14 (r2-21 relations leg):
cat 10206 "Stukos Uzolluslem" owned by 10205 "Sigun
Osoderush"; work dog 10295 owned by 10122 "Kubuk
Ildomdumat". A pet's relationship_ids.Pet slot holds its
owner's unit id; units.lua now carries it as ``owner`` on
the livestock record, the poller resolves owner_name
against the previous snapshot, day_events lands the death
in pet_deaths (not the wildlife count), and the diary
renders + validates the owner naming.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import day_events, diary, events


def _death_record(uid=10206):
    return {"kind": "UNIT_DEATH", "unit_id": uid,
            "tick": 500, "year": 1052}


def test_watcher_carries_pet_owner():
    ev = events.watcher_record_to_event(
        _death_record(),
        resolve_unit=lambda uid: {
            "name": "Stukos Uzolluslem", "citizen": False,
            "race": "cat", "pos": [100, 96, 55],
            "owner_id": 10205,
            "owner_name": "Sigun Osoderush"})
    assert ev["data"]["owner_id"] == 10205
    assert ev["data"]["owner_name"] == "Sigun Osoderush"
    assert ev["data"]["citizen"] is False


def test_watcher_drops_malformed_owner():
    for bad in ({"owner_id": "10205",
                 "owner_name": "Sigun Osoderush"},
                {"owner_id": True,
                 "owner_name": "Sigun Osoderush"},
                {"owner_id": 10205, "owner_name": "  "},
                {"owner_id": 10205, "owner_name": None},
                {"owner_name": "Sigun Osoderush"}):
        ev = events.watcher_record_to_event(
            _death_record(),
            resolve_unit=lambda uid, b=bad: {
                "name": "Stukos Uzolluslem",
                "citizen": False, "race": "cat",
                "pos": [100, 96, 55], **b})
        assert "owner_id" not in ev["data"], bad
        assert "owner_name" not in ev["data"], bad


def _bus(tmp_path, rows):
    path = tmp_path / "events.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows))
    return path


def test_day_events_pet_death_named_not_wildlife(tmp_path):
    path = _bus(tmp_path, [{
        "type": "unit_death", "year": 1052, "tick": 500,
        "data": {"unit_id": 10206,
                 "name": "Stukos Uzolluslem",
                 "citizen": False, "race": "cat",
                 "owner_id": 10205,
                 "owner_name": "Sigun Osoderush"}}])
    out = day_events.read_day_events(path, 1052, 0)
    assert out["pet_deaths"] == [{
        "name": "Stukos Uzolluslem", "race": "cat",
        "owner": "Sigun Osoderush", "owner_id": 10205,
        "unit_id": 10206}]
    assert out["deaths"] == []
    assert out["wildlife_deaths"] == 0
    assert out["has_events"] is True


def test_day_events_unnamed_pet_and_malformed_owner(tmp_path):
    path = _bus(tmp_path, [
        {"type": "unit_death", "year": 1052, "tick": 500,
         "data": {"unit_id": 10295, "name": "",
                  "citizen": False, "race": "dog",
                  "owner_id": 10122,
                  "owner_name": "Kubuk Ildomdumat"}},
        {"type": "unit_death", "year": 1052, "tick": 501,
         "data": {"unit_id": 99999, "name": "Stray",
                  "owner_id": "10205",
                  "owner_name": "Sigun Osoderush"}},
    ])
    out = day_events.read_day_events(path, 1052, 0)
    assert out["pet_deaths"][0]["name"] is None
    assert out["pet_deaths"][0]["race"] == "dog"
    assert out["pet_deaths"][0]["owner"] == "Kubuk Ildomdumat"
    # Malformed owner: no guessed owner, wildlife count as before.
    assert len(out["pet_deaths"]) == 1
    assert out["wildlife_deaths"] == 1


def _feed():
    return {
        "dwarves": [
            {"name": "Sigun Osoderush", "relations": []},
            {"name": "Kubuk Ildomdumat", "relations": []},
        ],
        "events": {"pet_deaths": [{
            "name": "Stukos Uzolluslem", "race": "cat",
            "owner": "Sigun Osoderush", "owner_id": 10205,
            "unit_id": 10206}]},
    }


def test_validator_accepts_true_owner_rejects_wrong():
    feed = _feed()
    diary._check_pet_owners(
        "Stukos Uzolluslem, Sigun Osoderush's pet, died "
        "today and the fort is quieter for it.", feed)
    diary._check_pet_owners(
        "Sigun's pet Stukos Uzolluslem died today.", feed)
    try:
        diary._check_pet_owners(
            "Stukos Uzolluslem, Kubuk Ildomdumat's pet, "
            "died today.", feed)
    except ValueError as exc:
        assert "Sigun Osoderush" in str(exc)
    else:
        raise AssertionError("wrong owner accepted")


def test_validator_no_signal_no_guess():
    # Unknown pet / pronoun owner: uncheckable, not a fail.
    diary._check_pet_owners(
        "Whiskers, Kubuk's pet, died today.", _feed())
    diary._check_pet_owners(
        "Stukos Uzolluslem, his pet, died today.", _feed())
    diary._check_pet_owners("Nothing happened.", {})
    diary._check_pet_owners(None, _feed())  # type: ignore[arg-type]


def test_diary_prompt_names_pet_owner():
    feed = {"summary": {"fort_name": "Zokunthob",
                        "date": "1052-05-09",
                        "date_words": "9th of Felsite",
                        "season": "late spring"},
            "dwarves": [],
            "events": {"has_events": True,
                       "pet_deaths": [{
                           "name": "Stukos Uzolluslem",
                           "race": "cat",
                           "owner": "Sigun Osoderush",
                           "owner_id": 10205,
                           "unit_id": 10206}]}}
    user = diary.diary_prompt(feed)[1]["content"]
    assert ("Pet death: Stukos Uzolluslem the cat, "
            "Sigun Osoderush's pet, died today") in user


# --- hospital chain (live-grounded r2212-zok 2026-12-14) ---
# Kubuk 10122 / Zasit 10127: syndrome wounds, every rq_*
# health flag false. Rakust 10164: DRESS_WOUNDS 3, SURGERY 1,
# no DIAGNOSE/SUTURE skill in the fort. Hospital zone #26
# 3x3 at (91,105,55); BED items 3 usable, BOX 11, no TABLE
# item in usable stock read, TRACTION_BENCH none.

def test_triage_syndrome_wound_not_patient():
    from dfagent_harness.hospital import triage_patient
    p = triage_patient({
        "id": 10122, "name": "Kûbuk Ildomdumat",
        "wounds": [{"id": 44, "parts": 2}], "wound_count": 1,
        "health_flags": []})
    assert p["is_patient"] is False
    assert p["wound_count"] == 1


def test_triage_health_flags_patient_and_prescribed():
    from dfagent_harness.hospital import triage_patient
    p = triage_patient({
        "id": 10164, "name": "Rakust Alnistun",
        "wounds": [{"id": 50, "parts": 3}], "wound_count": 1,
        "health_flags": ["needs_healthcare", "rq_suture",
                         "rq_cleaning"]})
    assert p["is_patient"] is True
    assert p["needs_diagnosis"] is False
    assert p["prescribed_treatments"] == ["suturing",
                                           "cleaning"]
    p2 = triage_patient({
        "id": 10164, "name": "Rakust Alnistun",
        "wounds": [{"id": 50, "parts": 3}], "wound_count": 1,
        "health_flags": ["needs_healthcare", "rq_diagnosis"]})
    assert p2["needs_diagnosis"] is True
    assert p2["next_step"] == "diagnose"
    # Old collect, no flags: wound heuristic stands.
    p3 = triage_patient({
        "id": 10122, "name": "Kûbuk Ildomdumat",
        "wounds": [{"id": 44, "parts": 2}], "wound_count": 1})
    assert p3["is_patient"] is True


def _summary(missing, present=True, gaps=()):
    return {
        "triage": {"needs_hospital": True, "total": 1},
        "hospital": {"hospital_present": present,
                     "missing": list(missing),
                     "hospital_zones": [{
                         "id": 26, "kind": "hospital",
                         "x1": 91, "y1": 105, "x2": 93,
                         "y2": 107, "z": 55}]},
        "staffing": {"gaps": list(gaps), "roles": {},
                     "recommendations": []},
        "supplies": {"short": False},
    }


def test_next_step_no_patient_no_step():
    from dfagent_harness.survival import hospital_next_step
    wounded = [{"id": 10122, "wound_count": 1}]
    summ = _summary(["bed"], present=False)
    summ["triage"] = {"needs_hospital": False, "total": 0}
    assert hospital_next_step(wounded, summ) is None


def test_next_step_furniture_before_staffing():
    from dfagent_harness.survival import hospital_next_step
    wounded = [{"id": 10164, "wound_count": 1}]
    step = hospital_next_step(
        wounded, _summary(["bed", "table", "chest"],
                          gaps=["diagnostician"]))
    assert step["action"] == "build_furniture"
    assert step["kwargs"] == {"kind": "Bed"}
    # Table/chest never block staffing (no accessible TABLE
    # item held the chain live 2026-12-14).
    summ = _summary(["table", "chest"], gaps=["diagnostician"])
    summ["staffing"]["roles"] = {
        "diagnostician": {"labor": "DIAGNOSE", "best": None}}
    step = hospital_next_step(wounded, summ)
    assert step["action"] == "labor_toggle"
    # Traction alone does not block staffing.
    summ = _summary(["traction_bench"], gaps=["diagnostician"])
    summ["staffing"]["roles"] = {
        "diagnostician": {"labor": "DIAGNOSE", "best": None}}
    step = hospital_next_step(wounded, summ)
    assert step["action"] == "labor_toggle"
    assert step["kwargs"]["labor"] == "DIAGNOSE"


def test_resolve_furniture_tile_and_staffing_fallback():
    from dfagent_harness.daemon import _resolve_hospital_step
    state = {
        "buildings": {"list": [
            {"type": "Civzone", "id": 26,
             "center": [92, 106, 55]},
            {"type": "Bed", "id": 30,
             "center": [91, 105, 55]}]},
        "units": {"citizens": [
            {"id": 10122, "name": "Kûbuk Ildomdumat",
             "mood_name": "none", "wound_count": 1,
             "labors": []},
            {"id": 10164, "name": "Rakust Alnistun",
             "mood_name": "none", "wound_count": 0,
             "labors": ["DRESSING_WOUNDS"]}]},
    }
    step = {"action": "build_furniture",
            "kwargs": {"kind": "Table"}}
    out = _resolve_hospital_step(step, _summary(["table"]),
                                 state)
    assert out["kwargs"]["pos"] == [92, 105, 55]
    # No skilled diagnostician: fallback is the sane
    # unwounded citizen, never the wounded one.
    step = {"action": "labor_toggle",
            "kwargs": {"labor": "DIAGNOSE"}}
    summ = _summary([], gaps=["diagnostician"])
    summ["staffing"]["roles"] = {
        "diagnostician": {"labor": "DIAGNOSE", "best": None}}
    out = _resolve_hospital_step(step, summ, state)
    assert out["kwargs"]["unit"] == 10164
    assert out["kwargs"]["on"] is True


def test_furniture_item_types_live_spellings():
    from dfagent_harness.actions import FURNITURE_ITEMS
    assert FURNITURE_ITEMS["Chest"] == "BOX"
    assert FURNITURE_ITEMS["TractionBench"] == "TRACTION_BENCH"


def test_diary_prompt_dedups_pet_death_report():
    feed = {"summary": {"fort_name": "Zokunthob",
                        "date": "1052-05-09",
                        "date_words": "9th of Felsite",
                        "season": "late spring"},
            "dwarves": [{"name": "Sigun Osoderush",
                         "relations": []}],
            "events": {
                "has_events": True,
                "reports": ["Stukos Uzolluslem, Cat (Tame) "
                            "has been found dead."],
                "pet_deaths": [{
                    "name": "Stukos Uzolluslem", "race": "CAT",
                    "owner": "Sigun Osoderush",
                    "owner_id": 10205, "unit_id": 10206}]}}
    user = diary.diary_prompt(feed)[1]["content"]
    assert "found dead" not in user
    assert "Sigun Osoderush's pet" in user
