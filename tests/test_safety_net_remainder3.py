"""Safety-net remainder3 (RR3-5): animal 2b3, fertilizer
2b3b, fishing 2b4, kitchen exclusions 2b1, strange mood
2f, justice 2g.

These lived in decide() only: on model ticks the routes
waited for the escalation ladder or the model. The blocks
are shared helpers now; decide() runs them whole (parity
pinned by the existing animal/fishing/kitchen/mood/
justice suites), the net carries them in decide() order.
Held logs (animal/fishing) stay rule-tick only; mood/
justice diagnosis logs journal on model ticks (distress
precedent).

Fixtures: the live observe dump with targeted mutations,
healthy by default, mirroring test_safety_net_remainder2.
Animal/fishing payload values are the live-grounded ones
from test_animal_planner / test_fishing.
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import animals, fishing  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    Decision,
    _safety_net_decisions,
    decide,
)

FIXTURE = (Path(__file__).resolve().parent
           / "fixtures" / "observe-athelunol.json")
BOX = (70, 87, 175, 92, 98, 175)
SITES = {"workshop_sites": [(97, 96, 175), (94, 96, 175),
                            (100, 96, 175)],
         "bed_sites": [(92, 90, 175)],
         "farm_site": (90, 95, 175),
         "food_stockpile_box": (93, 87, 176, 97, 91, 176),
         "wood_stockpile_box": (93, 92, 176, 97, 96, 176),
         "stone_stockpile_box": (93, 92, 176, 97, 96, 176),
         "pasture_site": {"pos": [80, 80, 175],
                          "width": 8, "height": 8}}
DIG_SITE = {"stairs": (90, 90, 175),
            "room": (88, 88, 174, 94, 94, 174)}


def staged(drink=60, eat=60,
           shops=("Still", "Carpenters", "Kitchen")):
    state = json.loads(FIXTURE.read_text())
    state["stocks"].update(
        drink_units=drink, empty_barrels=6,
        wood_units=20, stone_units=20, food_units=eat,
        edible_raw_units=eat, prepared_meal_units=0,
        food_stacks=6, raw_food_stacks=6, cookable_stacks=6,
        brewable_stacks=9, potash_units=2)
    state["stocks"]["by_material"] = [
        {"type": "PLANT", "units": 18, "brewable": True,
         "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL"}]
    for i, subtype in enumerate(shops):
        state["buildings"]["list"].append({
            "id": 10 + i, "type": "Workshop", "subtype": subtype,
            "x1": 88, "y1": 85, "x2": 90, "y2": 87, "z": 175,
            "center": [89, 86, 175], "construction_stage": 3,
            "jobs": 0, "contained_items": 0})
    return state


def net(state, model=(), **kw):
    kw.setdefault("manager", True)
    kw.setdefault("gather_box", BOX)
    kw.setdefault("dig_site", DIG_SITE)
    return _safety_net_decisions(state, None, SITES,
                                 list(model), **kw)


def by_key(rows, key):
    return [d for d in rows if d.goal_key == key]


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


RIVER = fishing.normalize_probe({
    "ok": True, "probe": "fishing", "water_tiles": 210,
    "shore_tiles": 88, "nearest_shore": [70, 80, 54],
    "kinds": ["river"],
    "species": [{"race": "FISH_PERCH", "quantity": 7680,
                 "kinds": ["river"]}]})


class AnimalNetTests(unittest.TestCase):
    def _state(self):
        # Food critical, milk-ready + surplus yaks, no
        # farmer's/butcher's shop (test_animal_planner shape).
        return staged(eat=0, shops=("Still",))

    def _herd(self):
        return _herd([_animal(id=1), _animal(id=2),
                      _animal(id=3, sex=1),
                      _animal(id=4, sex=1, age=8.0)])

    def test_animal_routes_ride_net(self):
        rows = net(self._state(), animals=self._herd())
        for key in ("food:pasture-zone", "food:farmers",
                    "food:butcher"):
            found = by_key(rows, key)
            self.assertEqual(len(found), 1, key)
            self.assertEqual(found[0].decider, "rule")
            self.assertEqual(found[0].fallback_reason,
                             "safety_net")

    def test_held_log_filtered(self):
        # No pasture site: decide() logs food:pasture:held;
        # the net must not journal it per model tick.
        sites = dict(SITES)
        sites.pop("pasture_site")
        rows = _safety_net_decisions(
            self._state(), None, sites, [], manager=True,
            gather_box=BOX, dig_site=DIG_SITE,
            animals=self._herd())
        self.assertEqual(by_key(rows, "food:pasture:held"), [])

    def test_blocked_and_model_copy_suppress(self):
        rows = net(self._state(), animals=self._herd(),
                   blocked=frozenset({"food:butcher"}))
        self.assertEqual(by_key(rows, "food:butcher"), [])
        model = [Decision(2, "needs", "build butcher", "m",
                          "build_workshop",
                          {"kind": "butcher",
                           "pos": [97, 96, 175]},
                          goal_key="model:butcher")]
        rows = net(self._state(), model=model,
                   animals=self._herd())
        # Same kind build already claimed by the model.
        self.assertEqual(
            [d for d in rows
             if d.action == "build_workshop"
             and d.kwargs.get("kind") == "butcher"], [])

    def test_malformed_animals_silence(self):
        rows = net(self._state(), animals={"animals": "x"})
        self.assertEqual(
            [d for d in rows
             if d.goal_key.startswith("food:pasture")], [])


class FertilizerNetTests(unittest.TestCase):
    def _state(self):
        state = staged()
        state["buildings"]["list"].append({
            "id": 5, "type": "FarmPlot", "x1": 88, "y1": 85,
            "x2": 90, "y2": 87, "z": 175,
            "center": [89, 86, 175], "construction_stage": 3,
            "crop_index": 0, "crop": "MUSHROOM_HELMET_PLUMP",
            "seasonal_fertilize": False,
            "current_fertilization": 0, "max_fertilization": 3,
            "jobs": 0, "contained_items": 0})
        return state

    def test_set_fertilize_rides_net(self):
        rows = by_key(net(self._state()), "food:fertilize:5")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].action, "set_fertilize")
        self.assertEqual(rows[0].fallback_reason, "safety_net")

    def test_model_copy_suppresses(self):
        model = [Decision(3, "needs", "fertilize", "m",
                          "set_fertilize",
                          {"building_id": 5, "enable": True},
                          goal_key="model:fert")]
        rows = net(self._state(), model=model)
        self.assertEqual(by_key(rows, "food:fertilize:5"), [])


class FishingNetTests(unittest.TestCase):
    def test_fishery_build_rides_net(self):
        # Food critical, viable river, no fishery.
        state = staged(eat=0, shops=("Still",))
        rows = net(state, fishing=RIVER)
        found = [d for d in rows
                 if d.goal_key.startswith("food:fish")]
        self.assertTrue(found, [d.goal_key for d in rows])
        self.assertTrue(all(
            d.fallback_reason == "safety_net" for d in found))
        self.assertFalse([d for d in found
                          if d.action == "log"])

    def test_malformed_fishing_silence(self):
        state = staged(eat=0, shops=("Still",))
        rows = net(state, fishing={"water_tiles": "x"})
        self.assertEqual(
            [d for d in rows
             if d.goal_key.startswith("food:fish")], [])


class KitchenNetTests(unittest.TestCase):
    def test_k1_forbid_cooking_rides_net(self):
        state = staged(drink=2, eat=45)
        rows = by_key(net(state),
                      "kitchen:cook:MUSHROOM_HELMET_PLUMP")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].action,
                         "set_kitchen_exclusion")
        self.assertEqual(rows[0].kwargs["enable"], True)
        self.assertEqual(rows[0].fallback_reason, "safety_net")

    def test_k3_clear_rides_net(self):
        state = staged(drink=60, eat=60)
        state["kitchen"] = {
            "count": 111, "seed_cook_ban": 110, "other": 0,
            "brewable": [{"plant": "MUSHROOM_HELMET_PLUMP",
                          "type": "cook",
                          "item_type": "PLANT",
                          "item_subtype": -1, "mat_type": 0,
                          "mat_index": 172}]}
        rows = by_key(
            net(state),
            "kitchen:clear:cook:MUSHROOM_HELMET_PLUMP")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].kwargs["enable"], False)

    def test_model_exclusion_suppresses(self):
        state = staged(drink=2, eat=45)
        model = [Decision(
            2, "needs", "forbid", "m", "set_kitchen_exclusion",
            {"plant": "MUSHROOM_HELMET_PLUMP",
             "exc_type": "cook", "enable": True},
            goal_key="model:kitchen")]
        rows = net(state, model=model)
        self.assertEqual(
            by_key(rows, "kitchen:cook:MUSHROOM_HELMET_PLUMP"),
            [])

    def test_healthy_silence(self):
        rows = net(staged())
        self.assertEqual(
            [d for d in rows
             if d.goal_key.startswith("kitchen:")], [])


class MoodNetTests(unittest.TestCase):
    def _state(self):
        state = staged(shops=("Still", "Carpenters", "Kitchen"))
        citizen = state["units"]["citizens"][1]
        citizen["mood"] = 0
        citizen["mood_name"] = "Fey"
        citizen["skills"] = [{
            "skill": "MASONRY", "experience": 0,
            "rating_num": 5, "rating": "Skilled"}]
        citizen["job"] = None
        return state

    def test_workshop_build_rides_net(self):
        rows = by_key(net(self._state()), "mood:workshop")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].action, "build_workshop")
        self.assertEqual(rows[0].kwargs["kind"], "mason")
        self.assertEqual(rows[0].fallback_reason, "safety_net")

    def test_material_log_journals(self):
        state = self._state()
        citizen = state["units"]["citizens"][1]
        citizen["job"] = {"type": "StrangeMoodMason", "id": 77,
                          "pos": [-30000, -30000, -30000]}
        state["moods"] = {
            "active": True, "dwarf_id": citizen["id"],
            "claimed_workshop": {"id": 14, "type": "Workshop",
                                 "subtype": "Masons",
                                 "center": [100, 96, 175]},
            "demands": [{"item_type": "BOULDER",
                         "item_subtype": -1, "material": None,
                         "quantity": 2, "flags1": 0,
                         "flags2": 0, "flags3": 0,
                         "label": "2 boulders"}]}
        state["stocks"]["stone_units"] = 0
        rows = by_key(net(state), "mood:material")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].action, "log")

    def test_no_mood_silence_and_blocked(self):
        self.assertEqual(by_key(net(staged()), "mood:workshop"),
                         [])
        rows = net(self._state(),
                   blocked=frozenset({"mood:workshop"}))
        self.assertEqual(by_key(rows, "mood:workshop"), [])


class JusticeNetTests(unittest.TestCase):
    def _state(self, **over):
        state = staged()
        state["justice"] = {
            "justice_active": over.get("justice_active", True),
            "crimes": over.get("crimes", []), "incidents": [],
            "punishments": over.get("punishments", []),
            "officers": {}, "guard": {"squad_count": 0}}
        if "mandates" in over:
            state["mandates"] = over["mandates"]
        return state

    def test_designate_jail_rides_net(self):
        state = self._state()
        state["buildings"]["list"].append({
            "id": 7, "type": "Chain", "x1": 88, "y1": 85,
            "x2": 88, "y2": 85, "z": 175,
            "center": [88, 85, 175], "construction_stage": 3,
            "is_room": False, "justice": False,
            "is_metal": False, "jobs": 0,
            "contained_items": 0})
        rows = by_key(net(state), "justice:jail")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].action, "designate_jail")
        self.assertEqual(rows[0].kwargs, {"building_id": 7})
        self.assertEqual(rows[0].fallback_reason, "safety_net")

    def test_jail_gap_log_journals(self):
        rows = by_key(net(self._state()), "justice:jail")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].action, "log")

    def test_mandate_and_no_sheriff_logs(self):
        mandate = {"id": 3, "mode": "Make",
                   "item_type": "CHAIR", "amount_total": 2,
                   "amount_remaining": 1,
                   "timeout_counter": 800,
                   "timeout_limit": 1000,
                   "punishment": {"hammerstrikes": 0,
                                  "prison_time": 1}}
        crime = {"id": 1, "mode": 99, "criminal": 1,
                 "victim": 2,
                 "flags": {"needs_trial": True,
                           "sentenced": False},
                 "incident_id": 5,
                 "witnesses": [{"witness_id": 3}]}
        rows = net(self._state(justice_active=False,
                               crimes=[crime],
                               mandates=[mandate]))
        self.assertEqual(
            len(by_key(rows, "justice:mandate-expiring")), 1)
        self.assertEqual(
            len(by_key(rows, "justice:no-sheriff")), 1)

    def test_quiet_and_malformed_silence(self):
        rows = net(self._state(justice_active=False))
        self.assertEqual(
            [d for d in rows
             if d.goal_key.startswith("justice:")], [])
        state = staged()
        state["justice"] = {"crimes": "x"}
        rows = net(state)
        self.assertEqual(
            [d for d in rows
             if d.goal_key.startswith("justice:")], [])


class ParityTests(unittest.TestCase):
    def test_decide_rows_match_net_families(self):
        # decide() still emits the family rows whole; the
        # net copies carry the same priority/action/kwargs.
        state = staged(drink=2, eat=45)
        decided = by_key(
            decide(state, sites=SITES, manager=True,
                   gather_box=BOX),
            "kitchen:cook:MUSHROOM_HELMET_PLUMP")
        netted = by_key(net(state),
                        "kitchen:cook:MUSHROOM_HELMET_PLUMP")
        self.assertEqual(len(decided), 1)
        self.assertEqual(len(netted), 1)
        self.assertEqual(
            (decided[0].priority, decided[0].action,
             decided[0].kwargs, decided[0].reason),
            (netted[0].priority, netted[0].action,
             netted[0].kwargs, netted[0].reason))


if __name__ == "__main__":
    unittest.main()
