"""Safety-net farm step + PLANT labor (safety-net-farm).

The farm rule (crop set / urgent underground staple) lived in
decide() only, so on model ticks it never fired deterministically:
live food hit 0 edible with dwarves starving (decision 860) while
the farm route waited on the model noticing, and PLANT enablement
was model-improvised (decision 859). The net now carries the P2
survival half of the shared _farm_decisions rule plus the PLANT
toggle. Fixtures are the live observe dump (7 citizens, one PLANT
holder Bomrek 15201, seeds 30u) with targeted mutations, and the
live plot shape (FarmPlot crop_index -1 = fallow, buildings.lua).
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.planner import (  # noqa: E402
    Decision,
    _is_survival_decision,
    _merge_safety_net,
    _safety_net_decisions,
    decide,
)

FIXTURE = (Path(__file__).resolve().parent
           / "fixtures" / "observe-athelunol.json")

SITES = {
    "workshop_sites": [(97, 96, 175), (96, 96, 175)],
    "bed_sites": [(92, 90, 175)],
    "farm_site": (90, 95, 175),
    "surface_z": 175,
    "food_stockpile_box": (93, 87, 176, 97, 91, 176),
    "wood_stockpile_box": (93, 92, 176, 97, 96, 176),
}


def load_state():
    state = json.loads(FIXTURE.read_text())
    # Wood above the reserve floor + a food stockpile: isolate
    # the farm steps from the wood/food-pile net steps.
    state["stocks"]["wood_units"] = 20
    state["buildings"]["list"].append({
        "id": 98, "type": "Stockpile", "x1": 93, "y1": 87,
        "x2": 97, "y2": 91, "z": 176, "center": [95, 89, 176],
        "construction_stage": 3, "jobs": 0, "contained_items": 0,
        "stockpile_categories": ["food", "wood"]})
    state["buildings"]["summary"].append(
        {"type": "Stockpile", "count": 1})
    return state


def add_plot(state, bid=5, z=175, crop_index=-1, crop=None):
    state["buildings"]["list"].append({
        "id": bid, "type": "FarmPlot", "x1": 88, "y1": 85,
        "x2": 90, "y2": 87, "z": z, "center": [89, 86, z],
        "construction_stage": 3, "crop_index": crop_index,
        "crop": crop, "jobs": 0, "contained_items": 0})
    for e in state["buildings"]["summary"]:
        if e["type"] == "FarmPlot":
            e["count"] += 1
            break
    else:
        state["buildings"]["summary"].append(
            {"type": "FarmPlot", "count": 1})


def strip_plant(state):
    for c in state["units"]["citizens"]:
        c["labors"] = [lab for lab in c["labors"]
                       if lab != "PLANT"]


def farm_keys(decisions):
    return [d for d in decisions
            if d.goal_key in ("needs:farm-crop",
                              "expansion:farm-underground")
            or (d.action == "labor_toggle"
                and d.kwargs.get("labor") == "PLANT")]


PLAN = {5: {"plant": "RYE", "why": "seeded, grows here"}}


class SafetyNetFarmTests(unittest.TestCase):
    def test_fallow_seeded_plot_crop_set_on_model_tick(self):
        state = load_state()
        add_plot(state)
        net = _safety_net_decisions(
            state, None, SITES, [], farm_plan=PLAN)
        crops = [d for d in net
                 if d.goal_key == "needs:farm-crop"]
        self.assertEqual(len(crops), 1)
        self.assertEqual(crops[0].action, "set_farm_crop")
        self.assertEqual(crops[0].kwargs,
                         {"building_id": 5, "plant": "RYE"})
        self.assertEqual(crops[0].priority, 2)
        self.assertEqual(crops[0].domain, "needs")
        self.assertTrue(_is_survival_decision(crops[0]))
        self.assertEqual(crops[0].decider, "rule")
        self.assertEqual(crops[0].fallback_reason, "safety_net")
        # One sane PLANT holder meets the peacetime want of 1.
        self.assertFalse([d for d in farm_keys(net)
                          if d.action == "labor_toggle"])

    def test_plant_toggle_when_no_holder(self):
        state = load_state()
        add_plot(state)
        strip_plant(state)
        net = _safety_net_decisions(
            state, None, SITES, [], farm_plan=PLAN)
        toggles = [d for d in farm_keys(net)
                   if d.action == "labor_toggle"]
        self.assertEqual(len(toggles), 1)
        self.assertEqual(toggles[0].priority, 2)
        self.assertEqual(toggles[0].domain, "needs")
        self.assertTrue(toggles[0].kwargs["on"])
        self.assertEqual(
            toggles[0].goal_key,
            f"labor:PLANT:{toggles[0].kwargs['unit']}")
        self.assertEqual(toggles[0].fallback_reason,
                         "safety_net")

    def test_plant_want_two_when_food_critical(self):
        # Live decision-860 shape: edible food 0. One holder is
        # below rule 1b's critical want of 2, so the toggle
        # fires even though a planter exists.
        state = load_state()
        add_plot(state)
        state["stocks"]["food_units"] = 0
        state["stocks"]["edible_raw_units"] = 0
        net = _safety_net_decisions(
            state, None, SITES, [], farm_plan=PLAN)
        toggles = [d for d in farm_keys(net)
                   if d.action == "labor_toggle"]
        self.assertEqual(len(toggles), 1)
        self.assertIn("want 2", toggles[0].reason)

    def test_biome_dead_underground_build_on_model_tick(self):
        state = load_state()
        add_plot(state)
        sites = dict(SITES, underground_farm_site=(96, 97, 170))
        plan = {5: {"plant": None, "why": "biome",
                    "biome_biomes": ("BIOME_GLACIER",
                                     "BIOME_SWAMP_TEMPERATE_"
                                     "SALTWATER")}}
        net = _safety_net_decisions(
            state, None, sites, [], farm_plan=plan)
        builds = [d for d in net
                  if d.goal_key == "expansion:farm-underground"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].action, "build_farm_plot")
        self.assertEqual(builds[0].priority, 2)
        self.assertEqual(builds[0].domain, "needs")
        self.assertEqual(
            (builds[0].kwargs["x"], builds[0].kwargs["y"],
             builds[0].kwargs["z"]), (96, 97, 170))
        # No fallow/held log rides the net (rule-tick work).
        self.assertFalse(any(d.action == "log" for d in net
                             if "farm" in d.goal_key))

    def test_peacetime_surface_build_rides_net(self):
        # RR3-5 remainder4: no plot, seeds + still, nothing
        # critical — the P5 farm-scaling build rides the net
        # at its decide() priority (it was rule-tick only).
        state = load_state()
        state["buildings"]["list"].append({
            "id": 10, "type": "Workshop", "subtype": "Still",
            "x1": 88, "y1": 85, "x2": 90, "y2": 87, "z": 175,
            "center": [89, 86, 175], "construction_stage": 3,
            "jobs": 0, "contained_items": 0})
        state["buildings"]["summary"].append(
            {"type": "Workshop", "count": 1})
        net = _safety_net_decisions(
            state, None, SITES, [], farm_plan={})
        builds = [d for d in net
                  if d.action == "build_farm_plot"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].goal_key, "expansion:farm")
        self.assertEqual(builds[0].priority, 5)
        self.assertEqual(builds[0].domain, "expansion")

    def test_no_plan_no_crop_guess_on_net(self):
        state = load_state()
        add_plot(state)
        strip_plant(state)
        net = _safety_net_decisions(state, None, SITES, [])
        self.assertFalse(farm_keys(net))

    def test_blocked_farm_steps_stay_out(self):
        state = load_state()
        add_plot(state)
        strip_plant(state)
        net = _safety_net_decisions(
            state, None, SITES, [], farm_plan=PLAN,
            blocked=frozenset({"needs:farm-crop"}))
        self.assertFalse(any(d.goal_key == "needs:farm-crop"
                             for d in net))

    def test_model_crop_set_suppresses_net_copy(self):
        state = load_state()
        add_plot(state)
        model = [Decision(2, "needs", "plant rye", "model",
                          "set_farm_crop",
                          {"building_id": 5, "plant": "RYE"},
                          goal_key="model:farm")]
        net = _safety_net_decisions(
            state, None, SITES, model, farm_plan=PLAN)
        self.assertFalse(any(d.action == "set_farm_crop"
                             for d in net))
        merged = _merge_safety_net(model, net, None, None)
        self.assertEqual(
            len([d for d in merged
                 if d.action == "set_farm_crop"]), 1)

    def test_model_farm_build_suppresses_net_build(self):
        state = load_state()
        add_plot(state)
        sites = dict(SITES, underground_farm_site=(96, 97, 170))
        plan = {5: {"plant": None, "why": "biome",
                    "biome_biomes": ("BIOME_GLACIER",)}}
        model = [Decision(3, "expansion", "build plot",
                          "model", "build_farm_plot",
                          {"x": 80, "y": 80, "z": 170,
                           "width": 3, "height": 3},
                          goal_key="model:plot")]
        net = _safety_net_decisions(
            state, None, sites, model, farm_plan=plan)
        self.assertFalse(any(d.action == "build_farm_plot"
                             for d in net))
        merged = _merge_safety_net(model, net, None, None)
        self.assertEqual(
            len([d for d in merged
                 if d.action == "build_farm_plot"]), 1)

    def test_model_plant_toggle_suppresses_net_toggle(self):
        state = load_state()
        add_plot(state)
        strip_plant(state)
        model = [Decision(2, "needs", "enable PLANT", "model",
                          "labor_toggle",
                          {"unit": 15196, "labor": "PLANT",
                           "on": True},
                          goal_key="model:plant")]
        net = _safety_net_decisions(
            state, None, SITES, model, farm_plan=PLAN)
        self.assertFalse(any(
            d.action == "labor_toggle"
            and d.kwargs.get("labor") == "PLANT" for d in net))

    def test_standing_crop_no_holder_toggles(self):
        # Crop already set (crop_index >= 0, live shape) but
        # nobody can plant/harvest it.
        state = load_state()
        add_plot(state, crop_index=86, crop="RYE")
        strip_plant(state)
        net = _safety_net_decisions(
            state, None, SITES, [], farm_plan={})
        toggles = [d for d in farm_keys(net)
                   if d.action == "labor_toggle"]
        self.assertEqual(len(toggles), 1)
        self.assertFalse(any(d.action == "set_farm_crop"
                             for d in net))

    def test_farm_before_wood_in_net_order(self):
        # Ripen window: growdur 300 = 25 days; live scratch
        # 2026-12-13 the crop step deferred 3 ticks behind
        # wood/escalation and the season plan then named no
        # crop. Farm precedes wood in net order (stable-sort
        # tie-break at equal P2 needs).
        state = load_state()
        add_plot(state)
        state["stocks"]["wood_units"] = 1
        net = _safety_net_decisions(
            state, None, SITES, [], farm_plan=PLAN,
            chop_box=(100, 88, 175, 103, 89, 175))
        keys = [d.goal_key for d in net]
        self.assertIn("needs:farm-crop", keys)
        wood = [i for i, k in enumerate(keys)
                if k.startswith("wood:")]
        self.assertTrue(wood)
        self.assertLess(keys.index("needs:farm-crop"),
                        min(wood))

    def test_malformed_plan_and_state_fail_closed(self):
        for plan in (None, "x", {5: "x"},
                     {5: {"plant": 5, "why": "y"}},
                     {5: {"plant": "RYE"}}):
            state = load_state()
            add_plot(state)
            net = _safety_net_decisions(
                state, None, SITES, [], farm_plan=plan)
            self.assertFalse(any(
                d.action == "set_farm_crop" for d in net),
                plan)
        self.assertEqual(
            _safety_net_decisions({}, None, None, []), [])
        self.assertEqual(
            _safety_net_decisions(
                {"buildings": {"list": "x"}}, None, "x", [],
                farm_plan="x"), [])


class DecideFarmPlantTests(unittest.TestCase):
    def test_decide_crop_and_toggle_share_rule(self):
        state = load_state()
        add_plot(state)
        strip_plant(state)
        decisions = decide(state, sites=SITES, farm_plan=PLAN)
        crops = [d for d in decisions
                 if d.goal_key == "needs:farm-crop"]
        toggles = [d for d in farm_keys(decisions)
                   if d.action == "labor_toggle"]
        self.assertEqual(len(crops), 1)
        self.assertEqual(len(toggles), 1)
        # One labor toggle per tick in decide() overall.
        self.assertEqual(
            len([d for d in decisions
                 if d.action == "labor_toggle"]), 1)

    def test_decide_no_double_toggle_with_rule_1b(self):
        # Food critical: rule 1b toggles HERBALIST first (want
        # 2, holders 1); the farm PLANT toggle must not add a
        # second toggle the same tick.
        state = load_state()
        add_plot(state)
        state["stocks"]["food_units"] = 0
        state["stocks"]["edible_raw_units"] = 0
        decisions = decide(state, sites=SITES, farm_plan=PLAN)
        self.assertEqual(
            len([d for d in decisions
                 if d.action == "labor_toggle"]), 1)


if __name__ == "__main__":
    unittest.main()
