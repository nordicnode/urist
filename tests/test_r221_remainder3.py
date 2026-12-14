"""R2-21 remainder3: seed reserve, milk completion gates,
lye potash route.

Fixture values are live-grounded (scratch copy of Zokunthob,
loaded 1052-02-08, 19 citizens): farm plot #5 3x3 crop RYE,
RYE seeds 10 (reserve 9+5=14 — breached), RYE plant 104u
inedible brewable cook-allowed, kitchen #2, carpenter's #3,
yaks 10133/10134 milk-ready pastured, 3 empty buckets,
ash/potash/lye 0, kitchen count 110 seed_cook_ban 110.
The live proof is proof/r2-21-remainder3/.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "src"))

from dfagent_harness import actions, animals, materials  # noqa: E402
from dfagent_harness.animal_planner import (  # noqa: E402
    animal_decisions, fertilizer_decisions)
from dfagent_harness.seed_reserve import (  # noqa: E402
    breached_crops, seed_reserve_rows)

PLOT_RYE = {"id": 5, "type": "FarmPlot", "x1": 96, "y1": 102,
            "x2": 98, "y2": 104, "z": 55, "crop": "RYE",
            "crop_index": 9, "construction_stage": 3,
            "seasonal_fertilize": False,
            "current_fertilization": 0,
            "max_fertilization": 3}
RYE_MATS = [
    {"type": "PLANT", "material": "PLANT:RYE:STRUCTURAL",
     "units": 104, "brewable": True, "edible": False,
     "cook_excluded": False, "brew_excluded": False},
    {"type": "SEEDS", "material": "PLANT:RYE:SEED",
     "units": 10},
]


def _summary(**over):
    summary = {"buildings": [], "jobs": [], "wood": 12,
               "by_material": list(RYE_MATS),
               "bucket_units": 3, "lye_units": 0,
               "ash_units": 0, "potash_units": 0,
               "citizen_list": []}
    summary.update(over)
    return summary


class TestSeedReserve:
    def test_live_rye_breach(self):
        rows = seed_reserve_rows(
            _summary(buildings=[PLOT_RYE]))
        assert rows == [{
            "crop": "RYE", "tiles": 9, "reserve": 14,
            "seeds": 10, "plant_units": 104,
            "edible": False, "breached": True}]
        assert set(breached_crops(
            _summary(buildings=[PLOT_RYE]))) == {"RYE"}

    def test_above_reserve_not_breached(self):
        mats = [dict(RYE_MATS[0]),
                {"type": "SEEDS",
                 "material": "PLANT:RYE:SEED", "units": 15}]
        rows = seed_reserve_rows(_summary(
            buildings=[PLOT_RYE], by_material=mats))
        assert rows[0]["breached"] is False

    def test_no_plot_no_reserve(self):
        assert seed_reserve_rows(_summary()) == []

    def test_fallow_plot_no_reserve(self):
        plot = dict(PLOT_RYE, crop=None, crop_index=-1)
        assert seed_reserve_rows(
            _summary(buildings=[plot])) == []

    def test_missing_seed_row_is_zero_breach(self):
        rows = seed_reserve_rows(_summary(
            buildings=[PLOT_RYE],
            by_material=[dict(RYE_MATS[0])]))
        assert rows[0]["seeds"] == 0
        assert rows[0]["breached"] is True

    def test_malformed_never_raises(self):
        for bad in (None, [], {"buildings": "x"},
                    {"buildings": [None, {"type": "FarmPlot"}],
                     "by_material": [None, {"type": "SEEDS"}]}):
            assert seed_reserve_rows(bad) == []


def _yak(**over):
    base = {
        "id": 10133, "race": "YAK", "sex": 0, "age": 6.25746,
        "pos": [96, 70, 55], "owner": None, "grazer": 10000,
        "milkable": True, "milk_ready": True,
        "milk_counter": None, "shearable": False,
        "shear_ready": False, "egg_layer": False,
        "pregnant": False, "marked_slaughter": False,
        "gelded": False, "marked_gelding": False,
        "pasture": 6, "pasture_ref": None,
        "pasture_listed": None, "training_level": 7,
        "trainable_war": False, "trainable_hunting": False,
        "profession": "STANDARD", "caged": False,
        "cage": None, "training_mode": None,
        "trainer_id": None, "wound_count": 0, "job": None,
    }
    base.update(over)
    return base


def _herd(animal_list):
    return animals.normalize_probe({
        "ok": True, "probe": "animals",
        "animals": animal_list, "pastures": [],
        "nest_boxes": [], "training_zones": [],
        "cages": [], "wild_caged": []})


FARMERS = {"id": 30, "type": "Workshop",
           "subtype": "Farmers", "construction_stage": 3}
CARPENTERS = {"id": 3, "type": "Workshop",
              "subtype": "Carpenters",
              "construction_stage": 3}
ASHERY = {"id": 31, "type": "Workshop", "subtype": "Ashery",
          "construction_stage": 3}


def _animal_decide(summary, crit=True, warn=False):
    herd = _herd([_yak(), _yak(id=10134, pasture=9)])
    return animal_decisions(
        summary, herd, {}, [(97, 96, 55)], set(),
        crit, warn, "0")


class TestMilkGates:
    def test_no_bucket_makes_bucket_not_milk(self):
        out = _animal_decide(_summary(
            buildings=[FARMERS, CARPENTERS],
            bucket_units=0))
        goals = [d["goal_key"] for d in out]
        assert "food:milk-bucket" in goals
        assert "food:milk" not in goals
        bucket = [d for d in out
                  if d["goal_key"] == "food:milk-bucket"][0]
        assert bucket["kwargs"] == {
            "building_id": 3, "job": "make_bucket",
            "count": 1}

    def test_bucket_and_no_milk_holder_enables_labor(self):
        out = _animal_decide(_summary(
            buildings=[FARMERS],
            citizen_list=[{"id": 10127,
                           "labors": ["COOK", "PLANT"]}]))
        goals = [d["goal_key"] for d in out]
        assert "food:milk" in goals
        assert "labor:MILK:10127" in goals

    def test_milk_holder_no_toggle(self):
        out = _animal_decide(_summary(
            buildings=[FARMERS],
            citizen_list=[{"id": 10127,
                           "labors": ["MILK"]}]))
        assert not [d for d in out
                    if d["action"] == "labor_toggle"]
        assert "food:milk" in [d["goal_key"] for d in out]

    def test_unknown_buckets_queue_as_before(self):
        summary = _summary(buildings=[FARMERS])
        del summary["bucket_units"]
        out = _animal_decide(summary)
        assert "food:milk" in [d["goal_key"] for d in out]

    def test_lite_citizens_no_labors_still_toggles(self):
        # Live 2026-12-13: lite collect citizen_list has no
        # labors field; the toggle must still fire.
        out = _animal_decide(_summary(
            buildings=[FARMERS],
            citizen_list=[{"id": 10122,
                           "profession": "manager"}]))
        assert "labor:MILK:10122" in [
            d["goal_key"] for d in out]


class TestLyeRoute:
    def test_job_specs(self):
        assert actions.JOB_SPECS["make_lye"]["job_type"] == 188
        # Direct MakePotashFromLye job disproved live; the
        # manager order is the route, so no JOB_SPEC.
        assert "make_potash_from_lye" not in actions.JOB_SPECS
        items = actions.JOB_SPECS["make_lye"]["job_items"]
        assert items[0]["resolve_token"] == "ASH"
        assert "resolve_token" not in items[1]

    def test_materials_rows(self):
        assert "make_lye" in materials.JOB_MATERIALS
        assert "make_potash_from_lye" not in \
            materials.JOB_MATERIALS

    def test_surplus_lye_makes_potash_keeps_one(self):
        out = fertilizer_decisions(
            _summary(buildings=[PLOT_RYE, ASHERY],
                     lye_units=2),
            [(97, 96, 55)], set(), False, False, "389")
        assert len(out) == 1
        assert out[0]["goal_key"] == "food:potash-lye"
        assert out[0]["action"] == "manager_order_create"
        assert out[0]["kwargs"] == {
            "job_type": "MakePotashFromLye", "amount": 1}

    def test_one_lye_kept_for_soap(self):
        out = fertilizer_decisions(
            _summary(buildings=[PLOT_RYE, ASHERY],
                     lye_units=1),
            [(97, 96, 55)], set(), False, False, "389")
        assert out == []

    def test_ash_route_preferred_over_lye(self):
        out = fertilizer_decisions(
            _summary(buildings=[PLOT_RYE, ASHERY],
                     lye_units=3, ash_units=2),
            [(97, 96, 55)], set(), False, False, "389")
        assert out[0]["goal_key"] == "food:potash"


class TestSeedReservePlanner:
    """decide()-level: K-seed fires, K3 does not clear it."""

    def _state(self, kitchen_brewable):
        import json
        fixture = (Path(__file__).resolve().parent
                   / "fixtures" / "observe-athelunol.json")
        state = json.loads(fixture.read_text())
        state["stocks"]["drink_units"] = 510
        state["stocks"]["food_units"] = 389
        state["stocks"]["edible_raw_units"] = 389
        state["stocks"]["by_material"] = list(RYE_MATS)
        state["buildings"]["list"] = [
            dict(PLOT_RYE),
            {"id": 2, "type": "Workshop",
             "subtype": "Kitchen", "x1": 104, "y1": 96,
             "x2": 106, "y2": 98, "z": 55,
             "construction_stage": 3, "jobs": 0},
        ]
        state["kitchen"] = {
            "count": 110, "seed_cook_ban": 110, "other": 0,
            "brewable": kitchen_brewable}
        return state

    def test_k_seed_forbids_cooking_rye(self):
        from dfagent_harness.planner import decide
        goals = [d.goal_key for d in decide(self._state([]))]
        assert "kitchen:seed-reserve:RYE" in goals

    def test_k3_does_not_clear_reserve_ban(self):
        from dfagent_harness.planner import decide
        banned = [{"plant": "RYE", "type": "cook",
                   "plant_brewable": True}]
        goals = [d.goal_key
                 for d in decide(self._state(banned))]
        assert "kitchen:clear:cook:RYE" not in goals
        assert "kitchen:seed-reserve:RYE" not in goals


    def test_no_manager_no_lye_order(self):
        out = fertilizer_decisions(
            _summary(buildings=[PLOT_RYE, ASHERY],
                     lye_units=3),
            [(97, 96, 55)], set(), False, False, "389",
            manager=False)
        assert out == []

    def test_pending_lye_order_silence(self):
        out = fertilizer_decisions(
            _summary(buildings=[PLOT_RYE, ASHERY],
                     lye_units=3,
                     manager_orders=[{
                         "job_type_name":
                             "MakePotashFromLye",
                         "amount_left": 1}]),
            [(97, 96, 55)], set(), False, False, "389")
        assert out == []

