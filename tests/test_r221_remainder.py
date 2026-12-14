"""R2-21 remainder: eggs / live shear planner / fertilizer /
gelding.

Fixture values are live-grounded (scratch copy of Zokunthob
1051-11-22, 2026-12-13): sheep unit 10167 male shear-ready,
chicken 10159 / goose 10204 both male (no egg-layer on that
fort), farm plot #5 3x3 seasonal_fertilize false current 0
max 3, nest box TOOL subtype def 'nest box'. The live proof
is proof/r2-21-remainder/.
"""
import json
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "src"))

from dfagent_harness import actions, animals, materials  # noqa: E402
from dfagent_harness.animal_planner import (  # noqa: E402
    animal_decisions, fertilizer_decisions)
from dfagent_harness.planner import decide  # noqa: E402

FIXTURE = (Path(__file__).resolve().parent / "fixtures"
           / "observe-athelunol.json")


def _animal(**over):
    base = {
        "id": 10167, "race": "SHEEP", "sex": 1, "age": 2.05,
        "pos": [96, 97, 55], "owner": None, "grazer": 420,
        "milkable": False, "milk_ready": False,
        "milk_counter": None, "shearable": True,
        "shear_ready": True, "egg_layer": False,
        "pregnant": False, "marked_slaughter": False,
        "gelded": False, "marked_gelding": False,
        "pasture": None, "pasture_ref": None,
        "pasture_listed": None, "training_level": 7,
        "wound_count": 0, "job": None,
    }
    base.update(over)
    return base


def _hen(**over):
    base = _animal(id=10159, race="BIRD_CHICKEN", sex=0,
                   grazer=0, shearable=False, shear_ready=False,
                   egg_layer=True)
    base.update(over)
    return base


def _herd(animal_list, nest_boxes=None):
    return animals.normalize_probe(
        {"ok": True, "probe": "animals",
         "animals": animal_list, "pastures": [],
         "nest_boxes": nest_boxes or []})


def _summary(buildings=(), **over):
    summary = {"buildings": list(buildings), "jobs": [],
               "wood": 5, "nest_box_units": 0,
               "potash_units": 0, "ash_units": 0}
    summary.update(over)
    return summary


def _shop(bid, subtype):
    return {"id": bid, "type": "Workshop", "subtype": subtype,
            "construction_stage": 3}


class TestNestBoxes:
    def test_normalize_and_summary(self):
        out = _herd([_hen()], nest_boxes=[
            {"id": 21, "pos": [97, 96, 55], "stage": 1,
             "eggs": 6, "egg_stacks": 1}])
        summary = animals.summarize(out)
        assert summary["egg_layers"] == [10159]
        assert summary["nest_box_count"] == 1
        assert summary["eggs_in_boxes"] == 6
        assert "6 egg(s) in nest box" in "\n".join(
            summary["guidance"])

    def test_no_box_guidance_names_route(self):
        summary = animals.summarize(_herd([_hen()]))
        text = "\n".join(summary["guidance"])
        assert "make_nest_box" in text
        assert "build_furniture kind=NestBox" in text

    def test_absent_nest_boxes_old_collect(self):
        out = animals.normalize_probe(
            {"ok": True, "animals": [_hen()], "pastures": []})
        assert out["nest_boxes"] == []

    @pytest.mark.parametrize("box", [
        {"id": "21", "pos": [1, 2, 3], "stage": 1,
         "eggs": 0, "egg_stacks": 0},
        {"id": 21, "pos": [1, 2], "stage": 1,
         "eggs": 0, "egg_stacks": 0},
        {"id": 21, "pos": [1, 2, 3], "stage": "built",
         "eggs": 0, "egg_stacks": 0},
        {"id": 21, "pos": [1, 2, 3], "stage": 1,
         "eggs": -1, "egg_stacks": 0},
        "not-a-box",
    ])
    def test_malformed_box_refused(self, box):
        with pytest.raises(ValueError):
            _herd([_hen()], nest_boxes=[box])


class TestPlannerRoutes:
    def _decide(self, herd, summary, crit=False, warn=False):
        return animal_decisions(
            summary, herd, {}, [(97, 96, 55)], set(),
            crit, warn, "0")

    def test_shear_queues_at_farmers_any_food(self):
        out = self._decide(_herd([_animal()]),
                           _summary([_shop(9, "Farmers")]))
        shear = [d for d in out if d["goal_key"] == "food:shear"]
        assert len(shear) == 1
        assert shear[0]["kwargs"]["job"] == "shear_creature"
        assert shear[0]["priority"] == 3

    def test_shear_silent_when_job_queued(self):
        summary = _summary([_shop(9, "Farmers")],
                           jobs=[{"type": "ShearCreature"}])
        out = self._decide(_herd([_animal()]), summary)
        assert not [d for d in out
                    if d["goal_key"] == "food:shear"]

    def test_eggs_make_then_place(self):
        # No item, craftsdwarf built: make one.
        out = self._decide(
            _herd([_hen()]),
            _summary([_shop(7, "Craftsdwarfs")]), warn=True)
        make = [d for d in out
                if d["goal_key"] == "food:nest-box-make"]
        assert len(make) == 1
        assert make[0]["kwargs"]["job"] == "make_nest_box"
        # Item in stock: place it.
        out = self._decide(
            _herd([_hen()]),
            _summary([_shop(7, "Craftsdwarfs")],
                     nest_box_units=1), warn=True)
        place = [d for d in out
                 if d["goal_key"] == "food:nest-box"]
        assert len(place) == 1
        assert place[0]["action"] == "build_furniture"
        assert place[0]["kwargs"]["kind"] == "NestBox"
        # Box already built for the layer: silent.
        out = self._decide(
            _herd([_hen()], nest_boxes=[
                {"id": 21, "pos": [97, 96, 55], "stage": 1,
                 "eggs": 0, "egg_stacks": 0}]),
            _summary([_shop(7, "Craftsdwarfs")]), warn=True)
        assert not [d for d in out
                    if "nest-box" in d["goal_key"]]

    def test_eggs_held_without_route(self):
        out = self._decide(_herd([_hen()]), _summary(),
                           crit=True)
        held = [d for d in out
                if d["goal_key"] == "food:nest-box:held"]
        assert len(held) == 1 and held[0]["action"] == "log"

    def test_geld_queue_only_when_marked(self):
        yak = _animal(id=10235, race="YAK", shearable=False,
                      shear_ready=False, marked_gelding=True)
        out = self._decide(_herd([yak]),
                           _summary([_shop(9, "Farmers")]))
        geld = [d for d in out if d["goal_key"] == "food:geld"]
        assert len(geld) == 1
        assert geld[0]["kwargs"]["job"] == "geld_animal"
        yak["marked_gelding"] = False
        out = self._decide(_herd([yak]),
                           _summary([_shop(9, "Farmers")]))
        assert not [d for d in out
                    if d["goal_key"] == "food:geld"]


def _plot(**over):
    base = {"id": 5, "type": "FarmPlot",
            "construction_stage": 3, "x1": 109, "x2": 111,
            "y1": 95, "y2": 97, "z": 55, "crop_index": 172,
            "seasonal_fertilize": False,
            "current_fertilization": 0, "max_fertilization": 3}
    base.update(over)
    return base


class TestFertilizer:
    def test_set_flag_with_potash(self):
        out = fertilizer_decisions(
            _summary([_plot()], potash_units=3),
            [], set(), False, True, "2")
        assert len(out) == 1
        assert out[0]["action"] == "set_fertilize"
        assert out[0]["kwargs"] == {"building_id": 5,
                                    "enable": True}
        assert "3 per season" in out[0]["reason"]

    def test_make_potash_from_ash(self):
        out = fertilizer_decisions(
            _summary([_plot(), _shop(11, "Ashery")],
                     ash_units=5),
            [], set(), False, False, "50")
        assert len(out) == 1
        assert out[0]["kwargs"]["job"] == "make_potash_from_ash"
        assert out[0]["kwargs"]["count"] == 3

    def test_build_ashery_at_warn(self):
        out = fertilizer_decisions(
            _summary([_plot()], ash_units=2),
            [(97, 96, 55)], set(), False, True, "2")
        assert len(out) == 1
        assert out[0]["action"] == "build_workshop"
        assert out[0]["kwargs"]["kind"] == "ashery"

    @pytest.mark.parametrize("summary", [
        _summary([_plot(seasonal_fertilize=True)],
                 potash_units=3),
        _summary([_plot(crop_index=-1)], potash_units=3),
        _summary([_plot(current_fertilization=3)],
                 potash_units=3),
        _summary([_plot()], potash_units=None, ash_units=None),
        _summary([_plot()], potash_units=0, ash_units=0),
        _summary([], potash_units=3),
    ])
    def test_silent_cases(self, summary):
        assert fertilizer_decisions(
            summary, [(97, 96, 55)], set(),
            True, True, "0") == []

    def test_planner_end_to_end(self):
        state = json.loads(FIXTURE.read_text())
        state["stocks"].update(
            drink_units=60, food_units=2, edible_raw_units=2,
            cookable_stacks=0, raw_food_stacks=0, food_stacks=0,
            seeds_units=20, potash_units=3, ash_units=0,
            nest_box_units=0, wood_units=5)
        state["buildings"] = {
            "list": [_plot()], "summary": [], "count": 1}
        state["jobs"] = {"list": [], "manager_orders": []}
        decisions = decide(state, animals=_herd([_animal()]))
        keys = [d.goal_key for d in decisions]
        assert "food:fertilize:5" in keys


class TestActionsAndSpecs:
    def test_registered(self):
        for name in ("mark_gelding", "set_fertilize"):
            assert name in actions.ACTIONS
        assert actions.JOB_SPECS["make_nest_box"][
            "job_type"] == 218
        assert actions.JOB_SPECS["make_nest_box"][
            "product_item"] == {"item_type": "TOOL",
                                "subtype": "nest box"}
        assert actions.JOB_SPECS["geld_animal"][
            "job_type"] == 231
        assert actions.JOB_SPECS["make_potash_from_ash"][
            "job_type"] == 191
        assert actions.FURNITURE_ITEMS["NestBox"] == "TOOL"
        assert actions.FURNITURE_SUBTYPES["NestBox"] == "nest box"
        for job in ("make_nest_box", "geld_animal",
                    "make_potash_from_ash"):
            assert job in materials.JOB_MATERIALS

    def test_bad_ids_refused_before_game(self):
        client = mock.Mock()
        for call in (
                lambda: actions.mark_gelding(client, "x"),
                lambda: actions.mark_gelding(client, 1,
                                             enable="yes"),
                lambda: actions.set_fertilize(client, -1),
                lambda: actions.set_fertilize(client, True),
                lambda: actions.set_fertilize(client, 5,
                                              enable=1)):
            with pytest.raises(actions._Fail):
                call()
        client.run_lua_json.assert_not_called()

    def test_set_fertilize_reason_cost(self):
        client = mock.Mock()
        with mock.patch.object(
                actions, "_helper_or_fail",
                return_value={
                    "ok": True, "building_id": 5,
                    "before": False, "enabled": True,
                    "current_fertilization": 0,
                    "max_fertilization": 3, "tiles": 9,
                    "pos": [110, 96, 55]}) as helper:
            res = actions.set_fertilize(client, 5)
        assert helper.call_args[0][1] == "act_fertilize.lua"
        assert res.ok and "3 potash" in res.reason
        assert res.after == {"seasonal_fertilize": True}

    def test_mark_gelding_reason(self):
        client = mock.Mock()
        with mock.patch.object(
                actions, "_helper_or_fail",
                return_value={
                    "ok": True, "op": "mark_gelding",
                    "unit_id": 10235, "race": "YAK",
                    "before": False, "marked": True,
                    "gelded": False}):
            res = actions.mark_gelding(client, 10235)
        assert res.ok and "geld_animal" in res.reason
