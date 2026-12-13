"""Safety-net drink/food chains + survival labors (RR3-5 head).

Rules 1b/1c/1e/1e4/2/2b lived in decide() only: on model
ticks the survival-escalation ladder was the only
deterministic route — one candidate per tick after 2
confirmed-ignored ticks — so parallel warn brew+cook, the
HERBALIST/BREWER/COOK/MINE toggles that staff them, the
gathers, and the eat/drink boundary suspends queued behind
each other at planner cadence. The shared blocks
(_survival_labor_decisions, _miner_labor_decisions,
_boundary_decisions, _drink_decisions, _food_decisions) now
ride the safety net at decide() priorities. Rule 1b also
fires at the warn lines now: with zero BREWER holders
_brew_affordable caps at 0, so no warn brew row existed at
all and the chain stalled for the whole warn band.

Fixtures: the live observe dump (7 citizens; Bomrek 15201
holds HERBALIST+BREWER+COOK+PLANT, Udil 15196 holds MINE)
with targeted mutations, mirroring the brew-warn staged
shape (drink 18 warn, brewable stacks, Still+Carpenters).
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
BOX = (70, 87, 175, 92, 98, 175)
SITES = {"workshop_sites": [(97, 96, 175), (96, 96, 175)],
         "bed_sites": [(92, 90, 175)],
         "farm_site": (90, 95, 175),
         "food_stockpile_box": (93, 87, 176, 97, 91, 176),
         "wood_stockpile_box": (93, 92, 176, 97, 96, 176),
         "stone_stockpile_box": (93, 92, 176, 97, 96, 176)}
DIG_SITE = {"stairs": (90, 90, 175),
            "room": (88, 88, 174, 94, 94, 174)}


def staged(drink=18, eat=12, barrels=3, strip=()):
    """Warn drink+food (7 citizens: warn 20/15), Still +
    Carpenters + Kitchen standing, brewable stacks and
    cookable stacks in stock, wood/stone above floors."""
    state = json.loads(FIXTURE.read_text())
    state["stocks"].update(
        drink_units=drink, empty_barrels=barrels,
        wood_units=20, stone_units=20, food_units=eat,
        edible_raw_units=eat, prepared_meal_units=0,
        food_stacks=6, raw_food_stacks=6, cookable_stacks=6,
        brewable_stacks=9)
    state["stocks"]["by_material"] = [
        {"type": "PLANT", "units": 18,
         "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL"}]
    for subtype, bid in (("Still", 10), ("Carpenters", 11),
                         ("Kitchen", 12)):
        state["buildings"]["list"].append({
            "id": bid, "type": "Workshop", "subtype": subtype,
            "x1": 88, "y1": 85, "x2": 90, "y2": 87, "z": 175,
            "center": [89, 86, 175], "construction_stage": 3,
            "jobs": 0, "contained_items": 0})
    for c in state["units"]["citizens"]:
        c["labors"] = [lab for lab in c["labors"]
                       if lab not in strip]
    return state


def net(state, model=(), **kw):
    kw.setdefault("manager", True)
    kw.setdefault("gather_box", BOX)
    kw.setdefault("dig_site", DIG_SITE)
    return _safety_net_decisions(state, None, SITES,
                                 list(model), **kw)


def by_key(decisions, key):
    return [d for d in decisions if d.goal_key == key]


def toggles(decisions, labor=None):
    return [d for d in decisions
            if d.action == "labor_toggle"
            and (labor is None
                 or d.kwargs.get("labor") == labor)]


class WarnChainNetTests(unittest.TestCase):
    def test_warn_brew_and_cook_parallel_on_model_tick(self):
        rows = net(staged())
        brew = by_key(rows, "drink:brew")
        cook = by_key(rows, "food:cook")
        self.assertEqual(len(brew), 1)
        self.assertEqual(len(cook), 1)
        for row in (brew[0], cook[0]):
            self.assertEqual(row.priority, 2)
            self.assertEqual(row.domain, "needs")
            self.assertTrue(_is_survival_decision(row))
            self.assertEqual(row.decider, "rule")
            self.assertEqual(row.fallback_reason, "safety_net")
        self.assertEqual(brew[0].action, "queue_job")
        self.assertEqual(brew[0].kwargs["job"], "brew")
        self.assertEqual(cook[0].action, "manager_order_create")
        # Warn food gather rides in parallel (food-buffer-rot).
        self.assertEqual(len(by_key(rows, "food:gather")), 1)

    def test_critical_brew_and_cook_p1_on_model_tick(self):
        rows = net(staged(drink=3, eat=3))
        brew = by_key(rows, "drink:brew")
        cook = by_key(rows, "food:cook")
        self.assertEqual(len(brew), 1)
        self.assertEqual(len(cook), 1)
        self.assertEqual(brew[0].priority, 1)
        self.assertEqual(cook[0].priority, 1)

    def test_labors_all_wants_distinct_dwarves_at_warn(self):
        # Zero HERBALIST/BREWER/COOK/MINE holders at warn:
        # every want proposed on the one model tick (budget +
        # aging sequence execution), on distinct dwarves.
        rows = net(staged(strip=("HERBALIST", "BREWER",
                                 "COOK", "MINE")))
        for labor in ("HERBALIST", "BREWER", "COOK", "MINE"):
            got = toggles(rows, labor)
            self.assertEqual(len(got), 1, labor)
            self.assertEqual(got[0].priority, 2)
            self.assertTrue(got[0].kwargs["on"])
            self.assertEqual(
                got[0].goal_key,
                f"labor:{labor}:{got[0].kwargs['unit']}")
        units = [toggles(rows, lab)[0].kwargs["unit"]
                 for lab in ("HERBALIST", "BREWER", "COOK")]
        self.assertEqual(len(set(units)), 3)
        # PLANT is the farm rule's toggle in the net, never
        # 1b's copy (no double toggle).
        self.assertFalse(toggles(rows, "PLANT"))

    def test_decide_labor_one_per_tick_parity(self):
        # decide() keeps the LP-3 one-toggle discipline; the
        # warn extension applies there too.
        rows = decide(staged(strip=("HERBALIST", "BREWER",
                                    "COOK")),
                      sites=SITES, gather_box=BOX, manager=True)
        survival = [d for d in toggles(rows)
                    if d.kwargs["labor"] in
                    ("HERBALIST", "BREWER", "COOK")]
        self.assertEqual(len(survival), 1)
        self.assertEqual(survival[0].kwargs["labor"],
                         "HERBALIST")

    def test_no_brewer_warn_chain_starts_with_toggle(self):
        # 0 BREWER holders caps _brew_affordable at 0: no
        # brew row can land, so the BREWER toggle IS the
        # warn chain's first step (the old critical-only 1b
        # left the whole warn band stalled).
        rows = net(staged(strip=("BREWER",)))
        self.assertFalse(by_key(rows, "drink:brew"))
        self.assertEqual(len(toggles(rows, "BREWER")), 1)

    def test_gather_when_plants_binding(self):
        state = staged()
        state["stocks"]["by_material"] = []
        state["stocks"]["brewable_stacks"] = 0
        rows = net(state)
        self.assertEqual(len(by_key(rows, "drink:gather")), 1)
        self.assertFalse(by_key(rows, "drink:brew"))

    def test_gather_backlog_gate_applies_to_net(self):
        state = staged()
        state["jobs"]["list"] = [
            {"id": 9000 + i, "type": "GatherPlants",
             "pos": [80, 90, 175]} for i in range(20)]
        rows = net(state)
        self.assertFalse([d for d in rows
                          if d.action == "designate_gather"])
        # Brew/cook are not gated (bounded supply).
        self.assertEqual(len(by_key(rows, "drink:brew")), 1)
        self.assertEqual(len(by_key(rows, "food:cook")), 1)

    def test_held_logs_stay_off_net(self):
        # Critical, nothing brewable, no gather box: decide()
        # logs the block; the net must not journal it every
        # model tick.
        state = staged(drink=3, eat=3)
        state["stocks"]["by_material"] = []
        state["stocks"]["brewable_stacks"] = 0
        rows = net(state, gather_box=None)
        self.assertFalse([d for d in rows if d.action == "log"
                          and d.goal_key.endswith(":held")])
        rule_rows = decide(state, sites=SITES, gather_box=None,
                           manager=True)
        self.assertTrue(by_key(rule_rows, "drink:gather:held"))


class SuppressionTests(unittest.TestCase):
    def test_model_brew_cook_gather_suppress_net(self):
        model = [
            Decision(2, "needs", "brew", "model", "queue_job",
                     {"building_id": 10, "job": "brew",
                      "count": 1}, goal_key="model:brew"),
            Decision(2, "needs", "cook", "model",
                     "manager_order_create",
                     {"job_type": "PrepareMeal", "amount": 2},
                     goal_key="model:cook"),
            Decision(2, "needs", "gather", "model",
                     "designate_gather", {"box": list(BOX)},
                     goal_key="model:gather"),
        ]
        rows = net(staged(), model=model)
        self.assertFalse(by_key(rows, "drink:brew"))
        self.assertFalse(by_key(rows, "food:cook"))
        self.assertFalse(by_key(rows, "food:gather"))

    def test_model_labor_enable_suppresses_net_toggle(self):
        model = [Decision(
            2, "needs", "enable BREWER", "model",
            "labor_toggle",
            {"unit": 15197, "labor": "BREWER", "on": True},
            goal_key="model:labor")]
        rows = net(staged(strip=("BREWER", "COOK")),
                   model=model)
        self.assertFalse(toggles(rows, "BREWER"))
        self.assertEqual(len(toggles(rows, "COOK")), 1)

    def test_blocked_keys_skip(self):
        rows = net(staged(),
                   blocked=frozenset({"drink:brew",
                                      "food:cook"}))
        self.assertFalse(by_key(rows, "drink:brew"))
        self.assertFalse(by_key(rows, "food:cook"))

    def test_merge_no_double_fire(self):
        rows = net(staged())
        merged = _merge_safety_net([], rows, {}, None)
        keys = [d.goal_key for d in merged
                if d.goal_key in ("drink:brew", "food:cook",
                                  "food:gather")]
        self.assertEqual(sorted(keys),
                         ["drink:brew", "food:cook",
                          "food:gather"])


class BoundaryNetTests(unittest.TestCase):
    def _boundary_state(self):
        state = staged(drink=60, eat=45)
        # Bomrek on a long GatherPlants job, hunger past the
        # eat-suspend line (live shape: job pos + worker id).
        for c in state["units"]["citizens"]:
            if c["id"] == 15201:
                c["counters"] = {"hunger": 31000,
                                 "thirst": 31000,
                                 "sleepiness": 1000}
                c["job"] = {"type": "GatherPlants", "id": 7001}
        state["jobs"]["list"] = [{
            "id": 7001, "type": "GatherPlants",
            "pos": [80, 90, 175], "worker": 15201}]
        return state

    def test_eat_and_drink_suspend_on_model_tick(self):
        rows = net(self._boundary_state())
        suspends = [d for d in rows
                    if d.action == "suspend_job"]
        keys = {d.goal_key for d in suspends}
        self.assertTrue(
            any(k.startswith("needs:eat-suspend:")
                or k.startswith("needs:drink-suspend:")
                for k in keys), keys)
        for d in suspends:
            self.assertEqual(d.priority, 1)
            self.assertTrue(_is_survival_decision(d))

    def test_model_suspend_same_job_suppresses_net(self):
        model = [Decision(
            1, "needs", "suspend", "model", "suspend_job",
            {"job_id": 7001, "unit": 15201},
            goal_key="model:suspend")]
        rows = net(self._boundary_state(), model=model)
        self.assertFalse([d for d in rows
                          if d.action == "suspend_job"
                          and d.kwargs.get("job_id") == 7001])


class MalformedTests(unittest.TestCase):
    def test_malformed_state_no_net_rows_no_raise(self):
        for state in ({}, {"stocks": "junk"},
                      {"units": {"citizens": "junk"}},
                      staged(drink="junk")):
            rows = _safety_net_decisions(
                state, None, SITES, [], manager=True,
                gather_box=BOX, dig_site=DIG_SITE,
                trends="junk", eat_suspended="junk",
                drink_suspended="junk",
                construction_suspended="junk")
            self.assertIsInstance(rows, list)


if __name__ == "__main__":
    unittest.main()
