"""R2-21 remainder2: training, cage assignment/taming,
clutch forbidding.

Fixture values are live-grounded (scratch copy of Zokunthob,
2026-12-13): dog unit 10130 female age 5.88 trainable
war+hunting (caste TRAINABLE_WAR/TRAINABLE_HUNTING,
petvalue 30), profession STANDARD 102 before training and
TRAINED_WAR 99 after (TRAINED_HUNTER 98), training_level 7
Domesticated; cat 10206 male; cage building #23 stage 1;
animal_training zone #22 3x3 at (99,93,55); pasture #20.
The live proof is proof/r2-21-remainder2/.
"""
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "src"))

from dfagent_harness import actions, animals  # noqa: E402
from dfagent_harness.animal_planner import (  # noqa: E402
    animal_decisions)


def _dog(**over):
    base = {
        "id": 10130, "race": "DOG", "sex": 0, "age": 5.87825,
        "pos": [96, 95, 55], "owner": None, "grazer": 0,
        "milkable": False, "milk_ready": False,
        "milk_counter": None, "shearable": False,
        "shear_ready": False, "egg_layer": False,
        "pregnant": False, "marked_slaughter": False,
        "gelded": False, "marked_gelding": False,
        "pasture": None, "pasture_ref": None,
        "pasture_listed": None, "training_level": 7,
        "trainable_war": True, "trainable_hunting": True,
        "profession": "STANDARD", "caged": False,
        "cage": None, "training_mode": None,
        "trainer_id": None,
        "wound_count": 0, "job": None,
    }
    base.update(over)
    return base


def _hen(**over):
    base = _dog(id=10297, race="BIRD_CHICKEN", sex=0,
                trainable_war=False, trainable_hunting=False,
                egg_layer=True)
    base.update(over)
    return base


def _herd(animal_list, **sections):
    payload = {"ok": True, "probe": "animals",
               "animals": animal_list, "pastures": [],
               "nest_boxes": [], "training_zones": [],
               "cages": [], "wild_caged": []}
    payload.update(sections)
    return animals.normalize_probe(payload)


def _summary(**over):
    summary = {"buildings": [], "jobs": [], "wood": 5,
               "nest_box_units": 0}
    summary.update(over)
    return summary


def _decide(herd, summary=None, crit=False, warn=False,
            sites=None):
    return animal_decisions(
        summary or _summary(), herd, {},
        sites if sites is not None else [(97, 96, 55)],
        set(), crit, warn, "0")


class TestNormalize:
    def test_training_cage_fields_and_summary(self):
        herd = _herd(
            [_dog(),
             _dog(id=10300, sex=1, age=2.0, pasture=20,
                  pasture_ref=20, pasture_listed=20)],
            training_zones=[{
                "id": 22, "pos": [99, 93, 55], "width": 3,
                "height": 3, "tiles": 9, "active": True}],
            cages=[{"id": 23, "pos": [99, 96, 55],
                    "stage": 1, "assigned": []}],
            wild_caged=[{
                "id": 10310, "race": "WOLF", "sex": 1,
                "age": 3.0, "pos": [99, 96, 55],
                "training_level": 9, "tamable": True,
                "cage": 23, "training_mode": None,
                "trainer_id": None}])
        summary = animals.summarize(herd)
        # Breeding female kept; the male is the candidate.
        assert summary["training_candidates"] == [10300]
        assert summary["training_zone_count"] == 1
        assert summary["cage_count"] == 1
        assert summary["wild_tamable"] == [10310]
        text = "\n".join(summary["guidance"])
        assert "assign_training mode=war" in text
        assert "assign_training mode=tame" in text

    def test_old_collect_defaults(self):
        herd = animals.normalize_probe(
            {"ok": True, "animals": [{
                k: v for k, v in _dog().items()
                if k not in ("trainable_war",
                             "trainable_hunting",
                             "profession", "caged", "cage",
                             "training_mode", "trainer_id")}],
             "pastures": []})
        assert herd["training_zones"] == []
        assert herd["cages"] == []
        assert herd["wild_caged"] == []
        assert herd["animals"][0]["trainable_war"] is False

    @pytest.mark.parametrize("over", [
        {"trainable_war": "yes"},
        {"profession": 99},
        {"training_mode": "guard"},
        {"cage": "23"},
        {"trainer_id": True},
    ])
    def test_malformed_animal_refused(self, over):
        with pytest.raises(ValueError):
            _herd([_dog(**over)])

    def test_malformed_sections_refused(self):
        with pytest.raises(ValueError):
            _herd([_dog()], cages=[{"id": 23,
                                    "pos": [1, 2],
                                    "stage": 1,
                                    "assigned": []}])
        with pytest.raises(ValueError):
            _herd([_dog()], wild_caged=[{
                "id": 1, "race": "WOLF", "sex": 2,
                "pos": [1, 2, 3], "training_level": 9,
                "tamable": True}])
        with pytest.raises(ValueError):
            _herd([_hen()], nest_boxes=[{
                "id": 11, "pos": [95, 96, 55], "stage": 1,
                "eggs": 4, "egg_stacks": 1,
                "eggs_forbidden": 5}])

    def test_clutch_forbidden_summary(self):
        herd = _herd([_hen()], nest_boxes=[{
            "id": 11, "pos": [95, 96, 55], "stage": 1,
            "eggs": 10, "egg_stacks": 1,
            "eggs_forbidden": 10}])
        summary = animals.summarize(herd)
        assert summary["eggs_in_boxes"] == 10
        assert summary["eggs_forbidden"] == 10
        assert "10 already forbidden" in "\n".join(
            summary["guidance"])


class TestTrainingCandidates:
    def test_single_adult_no_candidate(self):
        assert animals.training_candidates(
            _herd([_dog()])) == []

    def test_pet_caged_trained_assigned_excluded(self):
        herd = _herd([
            _dog(),
            _dog(id=1, sex=1, owner=10122),
            _dog(id=2, sex=1, caged=True),
            _dog(id=3, sex=1, profession="TRAINED_WAR"),
            _dog(id=4, sex=1, training_mode="war"),
            _dog(id=5, sex=1, age=0.5),
            _dog(id=6, sex=1, age=3.0),
        ])
        ids = [a["id"] for a in
               animals.training_candidates(herd)]
        assert ids == [6]


    def test_war_dog_not_slaughter_candidate(self):
        herd = _herd([
            _dog(),
            _dog(id=10300, sex=1, age=2.0,
                 profession="TRAINED_WAR"),
            _dog(id=10301, sex=1, age=2.0)])
        ids = [a["id"] for a in
               animals.slaughter_candidates(herd)]
        assert 10300 not in ids


class TestPlannerRoutes:
    def test_war_train_pastured_candidate(self):
        herd = _herd([
            _dog(),
            _dog(id=10300, sex=1, age=2.0, pasture=20,
                 pasture_ref=20, pasture_listed=20)])
        out = _decide(herd)
        train = [d for d in out
                 if d["action"] == "assign_training"]
        assert len(train) == 1
        assert train[0]["kwargs"] == {
            "unit_id": 10300, "mode": "war"}
        assert train[0]["priority"] == 3

    def test_unpastured_candidate_creates_zone(self):
        herd = _herd([_dog(),
                      _dog(id=10300, sex=1, age=2.0)])
        out = _decide(herd)
        zone = [d for d in out
                if d["goal_key"] == "food:training-zone"]
        assert len(zone) == 1
        assert zone[0]["kwargs"]["zone_type"] == \
            "animal_training"

    def test_tame_wild_caged_with_zone(self):
        herd = _herd(
            [_dog()],
            training_zones=[{
                "id": 22, "pos": [99, 93, 55], "width": 3,
                "height": 3, "tiles": 9, "active": True}],
            wild_caged=[{
                "id": 10310, "race": "WOLF", "sex": 1,
                "age": 3.0, "pos": [99, 96, 55],
                "training_level": 9, "tamable": True,
                "cage": 23, "training_mode": None,
                "trainer_id": None}])
        out = _decide(herd)
        tame = [d for d in out
                if d["goal_key"] == "food:tame:10310"]
        assert len(tame) == 1
        assert tame[0]["kwargs"]["mode"] == "tame"

    def test_forbid_clutch_small_flock_not_critical(self):
        herd = _herd(
            [_hen(), _hen(id=10298, sex=1, egg_layer=False)],
            nest_boxes=[{
                "id": 11, "pos": [95, 96, 55], "stage": 1,
                "eggs": 10, "egg_stacks": 1,
                "eggs_forbidden": 0}])
        out = _decide(herd)
        clutch = [d for d in out
                  if d["action"] == "forbid_clutch"]
        assert len(clutch) == 1
        assert clutch[0]["kwargs"] == {
            "building_id": 11, "enable": True}
        # Food critical: eggs are food, no forbidding.
        out_crit = _decide(herd, crit=True)
        assert not [d for d in out_crit
                    if d["action"] == "forbid_clutch"]

    def test_forbid_clutch_no_male_no_decision(self):
        herd = _herd(
            [_hen()],
            nest_boxes=[{
                "id": 11, "pos": [95, 96, 55], "stage": 1,
                "eggs": 10, "egg_stacks": 1,
                "eggs_forbidden": 0}])
        assert not [d for d in _decide(herd)
                    if d["action"] == "forbid_clutch"]


class TestAnimaltrainLabor:
    def _herd(self):
        return _herd([
            _dog(),
            _dog(id=10300, sex=1, age=2.0, pasture=20,
                 pasture_ref=20, pasture_listed=20)])

    def test_toggle_when_no_holder(self):
        summary = _summary(citizen_list=[
            {"id": 10122, "labors": ["ANIMALCARE"]}])
        decisions = _decide(self._herd(), summary)
        toggles = [d for d in decisions
                   if d["action"] == "labor_toggle"]
        assert len(toggles) == 1
        assert toggles[0]["kwargs"] == {
            "unit": 10122, "labor": "ANIMALTRAIN",
            "on": True}

    def test_no_toggle_with_holder(self):
        summary = _summary(citizen_list=[
            {"id": 10122, "labors": ["ANIMALTRAIN"]}])
        decisions = _decide(self._herd(), summary)
        assert not [d for d in decisions
                    if d["action"] == "labor_toggle"]


class TestActionRegistration:
    def test_actions_registered(self):
        for name in ("assign_training", "assign_cage",
                     "unassign_cage", "forbid_clutch"):
            assert name in actions.ACTIONS

    def test_assign_training_bad_input_refused(self):
        client = mock.Mock()
        for call in (
                lambda: actions.assign_training(
                    client, "dog", mode="war"),
                lambda: actions.assign_training(
                    client, 10130, mode="guard"),
                lambda: actions.assign_training(
                    client, 10130, mode="war",
                    trainer_id="x"),
                lambda: actions.assign_training(
                    client, -1, mode="war")):
            with pytest.raises(actions._Fail):
                call()
        client.run_lua_json.assert_not_called()

    def test_forbid_clutch_bad_input_refused(self):
        client = mock.Mock()
        for call in (
                lambda: actions.forbid_clutch(
                    client, "box", enable=True),
                lambda: actions.forbid_clutch(
                    client, 11, enable="yes")):
            with pytest.raises(actions._Fail):
                call()
        client.run_lua_json.assert_not_called()

    def test_assign_cage_bad_id_refused(self):
        client = mock.Mock()
        with pytest.raises(actions._Fail):
            actions.assign_cage(client, 10206, None)
        client.run_lua_json.assert_not_called()
