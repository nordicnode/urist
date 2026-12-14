"""Animal routes in planner/snapshot (animal-planner track).

Fixture animal values are live-grounded (r2-21 clean base:
yak 5418 female grazer 464 milkable/milk-ready, sex 0 female;
proof/r2-21-farming). The fort state is the planner fixture
with targeted mutations, like test_planner.py.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "src"))

from dfagent_harness import animals, survival  # noqa: E402
from dfagent_harness.assembler import _animals_section  # noqa: E402
from dfagent_harness.planner import decide  # noqa: E402

FIXTURE = (Path(__file__).resolve().parent / "fixtures"
           / "observe-athelunol.json")


def _animal(**over):
    base = {
        "id": 5418, "race": "YAK", "sex": 0, "age": 5.87,
        "pos": [47, 13, 179], "owner": None, "grazer": 464,
        "milkable": True, "milk_ready": True,
        "milk_counter": None, "shearable": False,
        "shear_ready": False, "egg_layer": False,
        "pregnant": False, "marked_slaughter": False,
        "gelded": False, "marked_gelding": False,
        "pasture": None, "pasture_ref": None,
        "pasture_listed": None, "training_level": 7,
        "wound_count": 0, "job": None,
    }
    base.update(over)
    return base


def _herd(animal_list, pastures=None):
    return animals.normalize_probe(
        {"ok": True, "probe": "animals",
         "animals": animal_list, "pastures": pastures or []})


def _state(edible=0, drink=60, buildings=()):
    state = json.loads(FIXTURE.read_text())
    state["stocks"].update(
        drink_units=drink, food_units=edible,
        edible_raw_units=edible, cookable_stacks=0,
        raw_food_stacks=0, food_stacks=0, seeds_units=20)
    state["buildings"] = {"list": [], "summary": [], "count": 0}
    for bid, subtype in buildings:
        state["buildings"]["list"].append({
            "id": bid, "type": "Workshop", "subtype": subtype,
            "x1": 88, "y1": 85, "x2": 90, "y2": 87, "z": 175,
            "center": [89, 86, 175], "construction_stage": 3,
            "jobs": 0, "contained_items": 0})
    state["buildings"]["summary"] = [
        {"type": "Workshop", "count": len(buildings)}]
    state["buildings"]["count"] = len(buildings)
    state["jobs"] = {"list": [], "manager_orders": []}
    return state


def _sites(**over):
    sites = {
        "workshop_sites": [(97, 96, 175), (96, 96, 175),
                           (98, 96, 175)],
        "bed_sites": [(92, 90, 175), (93, 90, 175)],
        "farm_site": (90, 95, 175),
        "surface_z": 175,
        "food_stockpile_box": (93, 87, 176, 97, 91, 176),
    }
    sites.update(over)
    return sites


def _keys(decisions):
    return [d.goal_key for d in decisions]


class TestSlaughterCandidates:
    def test_breeding_core_kept_surplus_ranked(self):
        herd = _herd([
            _animal(id=1, sex=0, age=3.0),
            _animal(id=2, sex=0, age=4.0),
            _animal(id=3, sex=0, age=9.0),
            _animal(id=4, sex=1, age=2.0),
            _animal(id=5, sex=1, age=8.0),
            _animal(id=6, sex=1, age=6.0, owner=99),
            _animal(id=7, sex=0, age=7.0, pregnant=True),
        ])
        ids = [a["id"] for a in
               animals.slaughter_candidates(herd)]
        # Keepers: females 1,2 (youngest milk-ready) + pregnant
        # 7 is not a keeper by rank but pregnant excludes her;
        # male keeper 4. Candidates: surplus males first (5),
        # then old female 3. Pet 6 never.
        assert ids == [5, 3]

    def test_sole_animal_never_candidate(self):
        herd = _herd([_animal(id=1, race="SHEEP")])
        assert animals.slaughter_candidates(herd) == []

    def test_juvenile_and_marked_excluded(self):
        herd = _herd([
            _animal(id=1, sex=0), _animal(id=2, sex=0),
            _animal(id=3, sex=1),
            _animal(id=4, sex=1, age=0.5),
            _animal(id=5, sex=1, marked_slaughter=True),
        ])
        assert animals.slaughter_candidates(herd) == []

    def test_malformed_herd_no_candidates(self):
        assert animals.slaughter_candidates(None) == []
        assert animals.slaughter_candidates(
            {"animals": "x"}) == []
        assert animals.pasture_choice(None, _animal()) is None


class TestPastureChoice:
    def test_smallest_sufficient_pasture(self):
        pastures = [
            {"id": 8, "pos": [0, 0, 175], "width": 10,
             "height": 10, "tiles": 100, "active": True,
             "assigned": []},
            {"id": 9, "pos": [20, 0, 175], "width": 7,
             "height": 7, "tiles": 49, "active": True,
             "assigned": []},
        ]
        herd = _herd([_animal()], pastures)
        # Yak needs 44 tiles: 49-tile zone 9 is smallest fit.
        assert animals.pasture_choice(
            herd, herd["animals"][0]) == 9


class TestAnimalDecisions:
    def test_food_critical_milk_and_butcher_build(self):
        # Zokunthob shape: edible 0, milk-ready yak, surplus
        # yak, no farmer's/butcher's shop.
        herd = _herd([
            _animal(id=1, sex=0), _animal(id=2, sex=0),
            _animal(id=3, sex=1), _animal(id=4, sex=1, age=8.0),
        ])
        decisions = decide(
            _state(edible=0), sites=_sites(
                pasture_site={"pos": [80, 80, 175],
                              "width": 8, "height": 8}),
            animals=herd)
        keys = _keys(decisions)
        assert "food:pasture-zone" in keys
        assert "food:farmers" in keys
        assert "food:butcher" in keys
        builds = [d for d in decisions
                  if d.action == "build_workshop"
                  and d.goal_key in ("food:farmers",
                                     "food:butcher")]
        # Distinct sites: the two builds never share a tile.
        assert builds[0].kwargs["pos"] != builds[1].kwargs["pos"]

    def test_milk_queue_at_built_farmers(self):
        herd = _herd([_animal(id=1)])
        decisions = decide(
            _state(edible=0, buildings=[(9, "Farmers")]),
            sites=_sites(), animals=herd)
        milk = [d for d in decisions
                if d.goal_key == "food:milk"]
        assert len(milk) == 1
        assert milk[0].priority == 1
        assert milk[0].kwargs == {
            "building_id": 9, "job": "milk_creature",
            "count": 1}

    def test_mark_surplus_at_built_butcher(self):
        herd = _herd([
            _animal(id=1, sex=0, milk_ready=False),
            _animal(id=2, sex=0, milk_ready=False),
            _animal(id=3, sex=1, milk_ready=False),
            _animal(id=4, sex=1, age=8.0, milk_ready=False),
        ])
        decisions = decide(
            _state(edible=0, buildings=[(10, "Butchers")]),
            sites=_sites(), animals=herd)
        marks = [d for d in decisions
                 if d.action == "mark_slaughter"]
        assert len(marks) == 1
        assert marks[0].kwargs == {"unit_id": 4}
        assert marks[0].priority == 1

    def test_marked_queues_slaughter_job(self):
        herd = _herd([_animal(id=1, marked_slaughter=True,
                              milk_ready=False)])
        decisions = decide(
            _state(edible=0, buildings=[(10, "Butchers")]),
            sites=_sites(), animals=herd)
        queue = [d for d in decisions
                 if d.goal_key == "food:slaughter"]
        assert len(queue) == 1
        assert queue[0].kwargs["job"] == "slaughter_animal"

    def test_no_slaughter_at_warn_milk_at_warn(self):
        herd = _herd([
            _animal(id=1, sex=0), _animal(id=2, sex=0),
            _animal(id=3, sex=1), _animal(id=4, sex=1, age=8.0),
        ])
        decisions = decide(
            _state(edible=10, buildings=[(9, "Farmers"),
                                         (10, "Butchers")]),
            sites=_sites(), animals=herd)
        keys = _keys(decisions)
        assert "food:milk" in keys
        assert not any(k.startswith("food:slaughter")
                       for k in keys)
        milk = [d for d in decisions
                if d.goal_key == "food:milk"][0]
        assert milk.priority == 3

    def test_pasture_assign_and_held(self):
        pastures = [{"id": 8, "pos": [0, 0, 175], "width": 10,
                     "height": 10, "tiles": 100,
                     "active": True, "assigned": []}]
        herd = _herd([_animal(id=1)], pastures)
        decisions = decide(_state(edible=100), sites=_sites(),
                           animals=herd)
        assign = [d for d in decisions
                  if d.action == "assign_pasture"]
        assert len(assign) == 1
        assert assign[0].kwargs == {"unit_id": 1,
                                    "building_id": 8}
        # No pasture, no grass site: held log, even fed.
        herd2 = _herd([_animal(id=1)])
        decisions2 = decide(_state(edible=100), sites=_sites(),
                            animals=herd2)
        assert "food:pasture:held" in _keys(decisions2)

    def test_undersized_pasture_partial_assign(self):
        # Zokunthob live 2026-12-12: no 5x5 all-grass rect
        # within r45, 3x3 exists; a yak needs 44 tiles. Once
        # an undersized pasture exists the planner assigns
        # into it instead of zoning another patch forever.
        pastures = [{"id": 8, "pos": [0, 0, 175], "width": 3,
                     "height": 3, "tiles": 9,
                     "active": True, "assigned": []}]
        herd = _herd([_animal(id=1)], pastures)
        sites = _sites(pasture_site={"pos": [80, 80, 175],
                                     "width": 3, "height": 3})
        decisions = decide(_state(edible=100), sites=sites,
                           animals=herd)
        assign = [d for d in decisions
                  if d.action == "assign_pasture"]
        assert len(assign) == 1
        assert assign[0].kwargs == {"unit_id": 1,
                                    "building_id": 8}
        assert "food:pasture-zone" not in _keys(decisions)

    def test_no_animals_payload_silent(self):
        decisions = decide(_state(edible=0), sites=_sites())
        assert not any(k.startswith("food:milk")
                       or k.startswith("food:pasture")
                       or k.startswith("food:butcher")
                       for k in _keys(decisions))
        decisions = decide(_state(edible=0), sites=_sites(),
                           animals={"animals": "bogus"})
        assert not any(k.startswith("food:milk")
                       for k in _keys(decisions))

    def test_pending_shop_no_duplicate_build(self):
        state = _state(edible=0, buildings=[(10, "Butchers")])
        state["buildings"]["list"][0]["construction_stage"] = 1
        herd = _herd([
            _animal(id=1, sex=0, milk_ready=False),
            _animal(id=2, sex=0, milk_ready=False),
            _animal(id=3, sex=1, milk_ready=False),
            _animal(id=4, sex=1, age=8.0, milk_ready=False),
        ])
        decisions = decide(state, sites=_sites(), animals=herd)
        assert "food:butcher" not in _keys(decisions)
        assert not any(d.action == "mark_slaughter"
                       for d in decisions)


class TestUndergroundStaple:
    def _plot_state(self, edible=30, drink=60):
        state = _state(edible=edible, drink=drink,
                       buildings=[(7, "Still")])
        state["buildings"]["list"].append({
            "id": 5, "type": "FarmPlot", "x1": 88, "y1": 85,
            "x2": 90, "y2": 87, "z": 175,
            "center": [89, 86, 175], "construction_stage": 3,
            "crop_index": -1, "crop": None, "jobs": 0,
            "contained_items": 0})
        state["buildings"]["summary"].append(
            {"type": "FarmPlot", "count": 1})
        return state

    def test_biome_dead_escalates_underground(self):
        plan = {5: {"plant": None, "why": "biome",
                    "biome_biomes": ("BIOME_GLACIER",)}}
        decisions = decide(
            self._plot_state(), sites=_sites(
                underground_farm_site=(96, 97, 170)),
            farm_plan=plan)
        builds = [d for d in decisions
                  if d.action == "build_farm_plot"]
        assert len(builds) == 1
        assert builds[0].goal_key == "expansion:farm-underground"
        assert builds[0].priority == 2
        assert builds[0].domain == "needs"
        assert "BIOME_GLACIER" in builds[0].reason

    def test_biome_dead_no_site_held_no_surface_build(self):
        plan = {5: {"plant": None, "why": "biome",
                    "biome_biomes": ("BIOME_GLACIER",)}}
        decisions = decide(self._plot_state(), sites=_sites(),
                           farm_plan=plan)
        keys = _keys(decisions)
        assert "expansion:farm-underground:held" in keys
        assert "expansion:farm" not in keys

    def test_peacetime_stays_p5(self):
        decisions = decide(
            self._plot_state(), sites=_sites(
                underground_farm_site=(96, 97, 170)))
        builds = [d for d in decisions
                  if d.goal_key == "expansion:farm-underground"]
        assert len(builds) == 1
        assert builds[0].priority == 5


class TestSnapshotAndEscalation:
    def test_animals_section_guidance(self):
        herd = _herd([_animal(id=1)])
        text, short = _animals_section(herd)
        assert "Animals: 1 tame (yak x1)" in text
        assert "milk-ready" in text
        assert "no pasture" in text
        assert _animals_section(None) == ("", "")
        assert _animals_section({"animals": "x"}) == ("", "")

    def test_escalation_candidates(self):
        class D:
            def __init__(self, goal_key, action="queue_job",
                         kwargs=None):
                self.goal_key = goal_key
                self.action = action
                self.kwargs = kwargs or {}
        for key in ("food:milk", "food:slaughter",
                    "food:butcher", "food:farmers",
                    "food:pasture-zone", "food:pasture:5418",
                    "food:slaughter-mark:5418",
                    "labor:MILK:3", "labor:BUTCHER:3"):
            assert survival.is_escalation_candidate(D(key)), key
        assert not survival.is_escalation_candidate(
            D("food:pasture:held", action="log"))
        fams = survival.model_survival_families([
            D("", action="mark_slaughter"),
            D("", action="queue_job",
              kwargs={"job": "milk_creature"})])
        assert fams == {"food"}


class TestGuardPost:
    """R2-21 work/restraint: planner posts a trained dog on
    an empty restraint (reversible); never assigns a work
    animal (irreversible, model decision)."""

    def _herd_with_restraint(self, restraint):
        herd = _herd([_animal(
            id=10295, race="DOG", sex=1, grazer=0,
            milkable=False, milk_ready=False,
            profession="TRAINED_HUNTER",
            trainable_war=True, trainable_hunting=True)])
        herd["restraints"] = [restraint]
        return herd

    def test_guard_post_proposed(self):
        from dfagent_harness.animal_planner import (
            animal_decisions)
        herd = self._herd_with_restraint(
            {"id": 22, "pos": [99, 96, 55], "stage": 1,
             "assigned": [], "chained_id": None,
             "jail": False})
        decisions = animal_decisions(
            {"citizen_list": []}, herd, {}, {}, set(),
            False, False, "")
        guard = [d for d in decisions
                 if d["action"] == "assign_restraint"]
        assert len(guard) == 1
        assert guard[0]["kwargs"] == {"unit_id": 10295,
                                      "building_id": 22}
        assert not [d for d in decisions
                    if d["action"] == "assign_work_animal"]

    def test_jail_and_occupied_restraints_silent(self):
        from dfagent_harness.animal_planner import (
            animal_decisions)
        for restraint in (
                {"id": 22, "pos": [99, 96, 55], "stage": 1,
                 "assigned": [], "jail": True},
                {"id": 22, "pos": [99, 96, 55], "stage": 1,
                 "assigned": [999], "jail": False},
                {"id": 22, "pos": [99, 96, 55], "stage": 0,
                 "assigned": [], "jail": False}):
            herd = self._herd_with_restraint(restraint)
            decisions = animal_decisions(
                {"citizen_list": []}, herd, {}, {}, set(),
                False, False, "")
            assert not [d for d in decisions
                        if d["action"] == "assign_restraint"]
