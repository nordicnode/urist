"""R2-21 milk-completion: cheese conversion, guard-post
reachability, pet relation direction.

Fixture values are live-grounded (scratch :191/5091,
Zokunthob 1052-05-09, 24 citizens): yaks 10133/10134
milk-ready, farmer's workshop #26 built [109,96,55],
3 empty buckets, milk 2 -> cheese 2 with buckets freed;
cat 10206 owner 10205 (Sigun Osoderush), work dog 10295
owner 10122 (Kûbuk Ildomdumat, spouse slot 10124 = Uvash
Berkat), war dogs 10294/10297, restraints #22 [100,96,55]
chained 10294, #23 jail, #25 [99,97,55] assigned 10297
never chained. The live proof is
proof/r2-21-milk-completion/.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "src"))

from dfagent_harness import (  # noqa: E402
    actions, animals, dwarves, materials, outcome,
    postcondition, suspended_job, survival)
from dfagent_harness.animal_planner import (  # noqa: E402
    animal_decisions)

FARMERS = {"id": 26, "type": "Workshop",
           "subtype": "Farmers", "construction_stage": 3}
# Lite collect citizen: no labors field (live shape).
LITE = [{"id": 10122}, {"id": 10205}]


def _summary(**over):
    summary = {"buildings": [FARMERS], "jobs": [],
               "milk_units": 2, "bucket_units": 3,
               "citizen_list": list(LITE)}
    summary.update(over)
    return summary


def _herd(animal_list=(), restraints=()):
    return animals.normalize_probe({
        "ok": True, "probe": "animals",
        "animals": list(animal_list), "pastures": [],
        "nest_boxes": [], "training_zones": [],
        "cages": [], "restraints": list(restraints),
        "wild_caged": []})


def _decide(summary, herd=None, crit=False, warn=False,
            sites=None):
    return animal_decisions(
        summary, herd if herd is not None else _herd(),
        {}, sites or [], set(), crit, warn, "food 416")


def _goals(out):
    return [d["goal_key"] for d in out]


class TestCheesePlanner:
    def test_milk_converts_at_any_food_level(self):
        out = _decide(_summary())
        assert "food:cheese" in _goals(out)
        cheese = [d for d in out
                  if d["goal_key"] == "food:cheese"][0]
        assert cheese["action"] == "manager_order_create"
        assert cheese["kwargs"] == {
            "job_type": "MakeCheese", "amount": 1}
        assert cheese["priority"] == 3

    def test_no_known_holder_enables_make_cheese(self):
        out = _decide(_summary())
        labor = [d for d in out
                 if d["goal_key"].startswith(
                     "labor:MAKE_CHEESE:")]
        assert len(labor) == 1
        assert labor[0]["kwargs"]["labor"] == "MAKE_CHEESE"

    def test_holder_present_no_labor_toggle(self):
        citizens = [{"id": 10122,
                     "labors": ["MILK", "MAKE_CHEESE"]}]
        out = _decide(_summary(citizen_list=citizens))
        assert not [d for d in out
                    if d["goal_key"].startswith(
                        "labor:MAKE_CHEESE:")]
        assert "food:cheese" in _goals(out)

    def test_pending_cheese_job_is_silence(self):
        jobs = [{"type": "MakeCheese", "suspend": False}]
        out = _decide(_summary(jobs=jobs))
        assert "food:cheese" not in _goals(out)

    def test_pending_cheese_order_is_silence(self):
        orders = [{"job_type_name": "MakeCheese",
                   "amount_left": 1}]
        out = _decide(_summary(manager_orders=orders))
        assert "food:cheese" not in _goals(out)

    def test_suspended_cheese_job_does_not_block(self):
        jobs = [{"type": "MakeCheese", "suspend": True}]
        out = _decide(_summary(jobs=jobs))
        assert "food:cheese" in _goals(out)

    def test_no_milk_no_cheese(self):
        for milk in (0, None, "2", True, -1):
            out = _decide(_summary(milk_units=milk))
            assert "food:cheese" not in _goals(out), milk

    def test_cheese_without_herd(self):
        # Traded-in milk, no animals: conversion still fires.
        out = _decide(_summary(), herd=_herd())
        assert "food:cheese" in _goals(out)

    def test_critical_priority_and_shop_build(self):
        out = _decide(_summary(), crit=True)
        cheese = [d for d in out
                  if d["goal_key"] == "food:cheese"][0]
        assert cheese["priority"] == 1
        out = _decide(_summary(buildings=[]), crit=True,
                      sites=[[109, 96, 55]])
        build = [d for d in out
                 if d["goal_key"] == "food:farmers"]
        assert len(build) == 1
        assert build[0]["kwargs"]["kind"] == "farmers"
        assert "food:cheese" not in _goals(out)

    def test_no_shop_not_critical_is_silence(self):
        out = _decide(_summary(buildings=[]),
                      sites=[[109, 96, 55]])
        assert "food:cheese" not in _goals(out)
        assert "food:farmers" not in _goals(out)


class TestMakeCheeseRegistration:
    def test_no_direct_job_spec(self):
        # The direct bare MakeCheese job cancels live; a
        # queue_job spec would be a trap.
        assert "make_cheese" not in actions.JOB_SPECS
        assert "make_cheese" not in materials.JOB_MATERIALS
        assert "make_cheese" not in \
            postcondition._QUEUE_JOB_MATERIALS

    def test_outcome_manager_route(self):
        assert outcome._PRODUCTION_JOBS["make_cheese"] == (
            "cheese", "cheese_units")
        assert outcome._PRODUCTION_MANAGER[
            "MakeCheese"] == "make_cheese"

    def test_suspended_job_rows(self):
        assert suspended_job._JOB_LABOR[
            ("MakeCheese", None)] == "MAKE_CHEESE"
        assert suspended_job._JOB_MATERIALS[
            ("MakeCheese", None)] == [
                ("milk_units", 1, "1 unit of milk")]

    def test_survival_escalation(self):
        assert "food:cheese" in \
            survival.ESCALATION_CANDIDATE_GOAL_KEYS
        assert "labor:MAKE_CHEESE:" in \
            survival.ESCALATION_CANDIDATE_PREFIXES


def _dog(**over):
    base = {
        "id": 10297, "race": "DOG", "sex": 1, "age": 2.0,
        "pos": [96, 96, 55], "owner": None, "grazer": 0,
        "milkable": False, "milk_ready": False,
        "milk_counter": None, "shearable": False,
        "shear_ready": False, "egg_layer": False,
        "pregnant": False, "marked_slaughter": False,
        "gelded": False, "marked_gelding": False,
        "pasture": None, "pasture_ref": None,
        "pasture_listed": None, "training_level": 7,
        "trainable_war": False, "trainable_hunting": False,
        "profession": "TRAINED_WAR", "caged": False,
        "cage": None, "training_mode": None,
        "trainer_id": None, "wound_count": 0, "job": None,
        "restraint": None, "chained": False,
    }
    base.update(over)
    return base


def _restraint(rid, reachable, **over):
    base = {"id": rid, "pos": [99, 97, 55], "stage": 1,
            "assigned": [], "chained_id": None,
            "jail": False, "reachable": reachable}
    base.update(over)
    return base


class TestGuardReachability:
    def test_unreachable_only_no_guard_post(self):
        herd = _herd([_dog()],
                     [_restraint(25, False)])
        out = _decide(_summary(milk_units=0), herd=herd)
        assert not [d for d in out
                    if d["goal_key"].startswith("food:guard")]

    def test_reachable_preferred_over_unknown(self):
        herd = _herd([_dog()],
                     [_restraint(25, None),
                      _restraint(22, True,
                                 pos=[100, 96, 55])])
        out = _decide(_summary(milk_units=0), herd=herd)
        guard = [d for d in out
                 if d["goal_key"].startswith("food:guard")]
        assert len(guard) == 1
        assert guard[0]["kwargs"]["building_id"] == 22

    def test_unknown_reach_stays_eligible(self):
        herd = _herd([_dog()], [_restraint(25, None)])
        out = _decide(_summary(milk_units=0), herd=herd)
        guard = [d for d in out
                 if d["goal_key"].startswith("food:guard")]
        assert len(guard) == 1
        assert guard[0]["kwargs"]["building_id"] == 25

    def test_malformed_reachable_refused(self):
        with pytest.raises(ValueError, match="reachable"):
            _herd([], [_restraint(25, "yes")])

    def test_summary_empty_restraints_excludes_unreachable(
            self):
        herd = _herd([_dog()],
                     [_restraint(25, False),
                      _restraint(22, True,
                                 pos=[100, 96, 55])])
        summary = animals.summarize(herd)
        assert summary["empty_restraints"] == [22]


class TestPetRelations:
    # Live shapes after the json.lua fix: owner 10205's pet
    # cat 10206; work dog 10295's pet_owner 10122; spouse
    # slot 10124 (Uvash Berkat) strength None, link spouse
    # strength 100 is the ghost-family shape.
    RELS = [
        {"type": "pet", "name": "Stukos Uzolluslem",
         "histfig_id": 74652, "unit_id": 10206,
         "in_fort": True, "strength": None},
        {"type": "pet_owner", "name": "Kûbuk Ildomdumat",
         "histfig_id": 74630, "unit_id": 10122,
         "in_fort": True, "strength": 100},
        {"type": "spouse", "name": "Uvash Berkat",
         "histfig_id": 74632, "unit_id": 10124,
         "in_fort": True, "strength": None},
        {"type": "spouse", "name": "Ghost",
         "histfig_id": 999, "unit_id": None,
         "in_fort": False, "strength": 100},
    ]

    def test_pet_and_pet_owner_kept_spouse_ghost_dropped(
            self):
        kept = dwarves._real_relations(list(self.RELS))
        types = [r["type"] for r in kept]
        assert types == ["pet", "pet_owner", "spouse"]
        assert kept[2]["name"] == "Uvash Berkat"

    def test_malformed_relations(self):
        assert dwarves._real_relations(None) == []
        assert dwarves._real_relations("pet") == []
        assert dwarves._real_relations(
            [None, {"type": "pet", "strength": 100}]) == [
                {"type": "pet", "strength": 100}]
