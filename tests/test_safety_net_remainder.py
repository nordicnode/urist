"""Safety-net remainder families (RR3-5): trend 2b2, death
2d, distress 2c, hospital 2e.

These lived in decide() only: on model ticks a trend-critical
brew waited for the escalation ladder's patience, a
thirst-death response fired one candidate after the ignored
count, the distress log never journaled, and a wounded fort
got no hospital zone/staffing step unless the model chose
it. The blocks are shared helpers now
(_trend_decisions/_death_decisions/_distress_decisions/
_hospital_decisions); decide() runs them whole (held logs
journaled), the net carries their actionable rows at
decide() priorities. Held logs stay rule-tick only except
distress (rate-limited by signature/day already).

Fixtures: the live observe dump (7 citizens, year 306,
year_tick 21290; Bomrek holds HERBALIST+BREWER+COOK+PLANT)
with targeted mutations, mirroring test_safety_net_drink's
staged shape but healthy by default (drink/eat 60, above
the warn lines) so the level chains stay silent and each
family fires on its own signal.
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.planner import (  # noqa: E402
    Decision,
    _distressed,
    _safety_net_decisions,
    _summary,
    decide,
)
from dfagent_harness.survival import distress_signature  # noqa: E402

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
# Fixture clock: year 306, year_tick 21290.
ABS_TICK = 306 * 403200 + 21290


def staged(drink=60, eat=60, barrels=6, brewable_stacks=9,
           shops=("Still", "Carpenters", "Kitchen")):
    state = json.loads(FIXTURE.read_text())
    state["stocks"].update(
        drink_units=drink, empty_barrels=barrels,
        wood_units=20, stone_units=20, food_units=eat,
        edible_raw_units=eat, prepared_meal_units=0,
        food_stacks=6, raw_food_stacks=6, cookable_stacks=6,
        brewable_stacks=brewable_stacks)
    state["stocks"]["by_material"] = [
        {"type": "PLANT", "units": 18,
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


def by_key(decisions, key):
    return [d for d in decisions if d.goal_key == key]


def death(cause, tick=ABS_TICK - 1200, unit_id=999001):
    return {"unit_id": unit_id, "tick": tick, "cause": cause}


TREND_DRINK_CRIT = {"drink": {"level": 60, "burn_rate": 20.0,
                              "days_left": 3.0}}
TREND_DRINK_WARN = {"drink": {"level": 60, "burn_rate": 4.0,
                              "days_left": 15.0}}
TREND_FOOD_CRIT = {"food": {"level": 60, "burn_rate": 20.0,
                            "days_left": 3.0}}


class TrendNetTests(unittest.TestCase):
    def test_trend_critical_brew_on_model_tick(self):
        rows = net(staged(), trends=TREND_DRINK_CRIT)
        brew = by_key(rows, "drink:brew:trend")
        self.assertEqual(len(brew), 1)
        self.assertEqual(brew[0].priority, 1)
        self.assertEqual(brew[0].action, "queue_job")
        self.assertEqual(brew[0].kwargs["job"], "brew")
        self.assertEqual(brew[0].decider, "rule")
        self.assertEqual(brew[0].fallback_reason, "safety_net")
        # Level chain silent at drink 60: no plain brew row.
        self.assertEqual(by_key(rows, "drink:brew"), [])

    def test_trend_critical_cook_on_model_tick(self):
        rows = net(staged(), trends=TREND_FOOD_CRIT)
        cook = by_key(rows, "food:cook:trend")
        self.assertEqual(len(cook), 1)
        self.assertEqual(cook[0].priority, 1)
        self.assertEqual(cook[0].action, "manager_order_create")

    def test_trend_warn_barrel_topup_on_model_tick(self):
        rows = net(staged(barrels=1), trends=TREND_DRINK_WARN)
        barrels = [d for d in rows
                   if d.goal_key.startswith("drink:barrels")]
        self.assertEqual(len(barrels), 1)
        self.assertEqual(barrels[0].priority, 2)
        self.assertEqual(barrels[0].kwargs["job"], "make_barrel")

    def test_model_brew_suppresses_trend_brew(self):
        model = [Decision(2, "needs", "brew", "model brew",
                          "queue_job",
                          {"building_id": 10, "job": "brew",
                           "count": 1},
                          goal_key="llm:brew")]
        rows = net(staged(), model, trends=TREND_DRINK_CRIT)
        self.assertEqual(by_key(rows, "drink:brew:trend"), [])

    def test_model_make_barrel_suppresses_topup(self):
        model = [Decision(2, "needs", "barrels", "model barrels",
                          "queue_job",
                          {"building_id": 11,
                           "job": "make_barrel", "count": 2},
                          goal_key="llm:barrels")]
        rows = net(staged(barrels=1), model,
                   trends=TREND_DRINK_WARN)
        self.assertEqual(
            [d for d in rows
             if d.goal_key.startswith("drink:barrels")], [])

    def test_trend_gather_respects_backlog_gate(self):
        # No brewable plants: trend-critical routes to gather.
        state = staged(brewable_stacks=0)
        state["stocks"]["by_material"] = []
        rows = net(state, trends=TREND_DRINK_CRIT)
        self.assertEqual(
            len(by_key(rows, "drink:gather:trend")), 1)
        state["jobs"]["list"] = [
            {"id": 1000 + i, "type": "GatherPlants"}
            for i in range(20)]
        rows = net(state, trends=TREND_DRINK_CRIT)
        self.assertEqual(by_key(rows, "drink:gather:trend"), [])

    def test_trend_blocked_key_skips(self):
        rows = net(staged(), trends=TREND_DRINK_CRIT,
                   blocked=frozenset({"drink:brew:trend"}))
        self.assertEqual(by_key(rows, "drink:brew:trend"), [])


class DeathNetTests(unittest.TestCase):
    def test_thirst_death_brew_on_model_tick(self):
        rows = net(staged(),
                   deaths=[death("died of thirst (thirst 65190)")])
        brew = by_key(rows, "drink:brew:death")
        self.assertEqual(len(brew), 1)
        self.assertEqual(brew[0].priority, 1)
        self.assertEqual(brew[0].decider, "rule")
        self.assertEqual(brew[0].fallback_reason, "safety_net")
        self.assertIn("died of thirst", brew[0].reason)

    def test_hunger_death_cook_on_model_tick(self):
        rows = net(staged(),
                   deaths=[death("died of hunger (hunger 90000)")])
        cook = by_key(rows, "food:cook:death")
        self.assertEqual(len(cook), 1)
        self.assertEqual(cook[0].priority, 1)

    def test_death_escalates_net_level_row_in_place(self):
        # Drink at warn: the net level brew is re-keyed to
        # :death at P1, credit preserved, no duplicate.
        rows = net(staged(drink=18),
                   deaths=[death("died of thirst (thirst 65190)")])
        self.assertEqual(by_key(rows, "drink:brew"), [])
        brew = by_key(rows, "drink:brew:death")
        self.assertEqual(len(brew), 1)
        self.assertEqual(brew[0].priority, 1)
        self.assertEqual(brew[0].fallback_reason, "safety_net")
        self.assertIn("died of thirst", brew[0].reason)

    def test_model_brew_suppresses_death_brew(self):
        model = [Decision(2, "needs", "brew", "model brew",
                          "queue_job",
                          {"building_id": 10, "job": "brew",
                           "count": 1},
                          goal_key="llm:brew")]
        rows = net(staged(), model,
                   deaths=[death("died of thirst (thirst 65190)")])
        self.assertEqual(by_key(rows, "drink:brew:death"), [])

    def test_death_held_log_filtered_on_net(self):
        # Barrels 0, no carpenter, no site: no brew path.
        state = staged(barrels=0, shops=("Still", "Kitchen"))
        sites = dict(SITES, workshop_sites=[])
        rows = _safety_net_decisions(
            state, None, sites, [], manager=True,
            gather_box=BOX, dig_site=DIG_SITE,
            deaths=[death("died of thirst (thirst 65190)")])
        self.assertEqual(by_key(rows, "drink:death:held"), [])
        decided = decide(
            state, manager=True, gather_box=BOX, sites=sites,
            deaths=[death("died of thirst (thirst 65190)")])
        self.assertEqual(
            len(by_key(decided, "drink:death:held")), 1)

    def test_refuted_death_silent_on_net(self):
        row = death("died of thirst (thirst 65190)")
        rows = net(staged(), deaths=[row],
                   refuted_deaths={(row["unit_id"],
                                    row["tick"]): ABS_TICK})
        self.assertEqual(by_key(rows, "drink:brew:death"), [])


class DistressNetTests(unittest.TestCase):
    def _distressed_state(self):
        state = staged()
        state["units"]["citizens"][0]["counters"]["thirst"] = 31000
        return state

    def test_distress_log_on_model_tick(self):
        rows = net(self._distressed_state())
        log = by_key(rows, "needs:distress")
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0].action, "log")
        self.assertEqual(log[0].priority, 1)
        self.assertEqual(log[0].fallback_reason, "safety_net")

    def test_distress_rate_limited_by_signature(self):
        state = self._distressed_state()
        sig = distress_signature(_distressed(_summary(state)))
        rows = net(state, distress_sig=sig,
                   distress_tick=_summary(state)["tick"])
        self.assertEqual(by_key(rows, "needs:distress"), [])

    def test_distress_blocked_key_skips(self):
        rows = net(self._distressed_state(),
                   blocked=frozenset({"needs:distress"}))
        self.assertEqual(by_key(rows, "needs:distress"), [])


ZONE_STEP = {"priority": 2, "domain": "needs",
             "decision": "plan a hospital zone",
             "reason": "1 wounded citizen(s), no hospital zone",
             "action": "create_zone",
             "kwargs": {"zone_type": "hospital"},
             "goal_key": "needs:hospital:zone"}
STAFF_STEP = {"priority": 2, "domain": "needs",
              "decision": "staff the hospital",
              "reason": "1 wounded citizen(s); enable DIAGNOSE",
              "action": "labor_toggle",
              "kwargs": {"unit": 15196, "labor": "DIAGNOSE",
                         "on": True},
              "goal_key": "needs:hospital:staffing"}
SUPPLIES_STEP = {"priority": 3, "domain": "needs",
                 "decision": "make hospital supplies",
                 "reason": "1 wounded citizen(s); supplies short",
                 "action": "log",
                 "kwargs": {"message": "hospital supplies short"},
                 "goal_key": "needs:hospital:supplies"}


class HospitalNetTests(unittest.TestCase):
    def test_hospital_zone_on_model_tick(self):
        rows = net(staged(), hospital_step=dict(ZONE_STEP),
                   hospital_zone_site=(90, 90, 175))
        zone = by_key(rows, "needs:hospital:zone")
        self.assertEqual(len(zone), 1)
        self.assertEqual(zone[0].action, "create_zone")
        self.assertEqual(zone[0].kwargs["zone_type"], "hospital")
        self.assertEqual(zone[0].kwargs["pos"], [90, 90, 175])
        self.assertEqual(zone[0].fallback_reason, "safety_net")

    def test_model_hospital_zone_suppresses_net_copy(self):
        model = [Decision(2, "needs", "zone", "model zone",
                          "create_zone",
                          {"zone_type": "hospital",
                           "pos": [80, 80, 175],
                           "width": 5, "height": 5},
                          goal_key="llm:zone")]
        rows = net(staged(), model,
                   hospital_step=dict(ZONE_STEP),
                   hospital_zone_site=(90, 90, 175))
        self.assertEqual(by_key(rows, "needs:hospital:zone"), [])

    def test_hospital_zone_held_log_filtered_on_net(self):
        rows = net(staged(), hospital_step=dict(ZONE_STEP),
                   hospital_zone_site=None)
        self.assertEqual(
            [d for d in rows
             if d.goal_key.startswith("needs:hospital")], [])
        decided = decide(staged(), manager=True,
                         gather_box=BOX, sites=SITES,
                         hospital_step=dict(ZONE_STEP),
                         hospital_zone_site=None)
        self.assertEqual(
            len(by_key(decided, "needs:hospital:zone:held")), 1)

    def test_hospital_staffing_on_model_tick(self):
        rows = net(staged(), hospital_step=dict(STAFF_STEP))
        staff = by_key(rows, "needs:hospital:staffing")
        self.assertEqual(len(staff), 1)
        self.assertEqual(staff[0].action, "labor_toggle")
        self.assertEqual(staff[0].kwargs["labor"], "DIAGNOSE")

    def test_model_same_labor_suppresses_staffing(self):
        model = [Decision(2, "needs", "toggle", "model toggle",
                          "labor_toggle",
                          {"unit": 15201, "labor": "DIAGNOSE",
                           "on": True},
                          goal_key="llm:toggle")]
        rows = net(staged(), model,
                   hospital_step=dict(STAFF_STEP))
        self.assertEqual(
            by_key(rows, "needs:hospital:staffing"), [])

    def test_hospital_supplies_log_filtered_on_net(self):
        rows = net(staged(), hospital_step=dict(SUPPLIES_STEP))
        self.assertEqual(
            by_key(rows, "needs:hospital:supplies"), [])

    def test_hospital_blocked_key_skips(self):
        rows = net(staged(), hospital_step=dict(ZONE_STEP),
                   hospital_zone_site=(90, 90, 175),
                   blocked=frozenset({"needs:hospital:zone"}))
        self.assertEqual(by_key(rows, "needs:hospital:zone"), [])


class MalformedNetTests(unittest.TestCase):
    def test_malformed_family_inputs_fail_closed(self):
        rows = net(staged(), deaths=[None, "junk", {"tick": "x"}],
                   refuted_deaths="junk",
                   hospital_step={"action": "create_zone"},
                   hospital_zone_site="junk",
                   distress_sig="junk", distress_tick="junk",
                   trends={"drink": {"days_left": "soon"}})
        family = [d for d in rows if d.goal_key.startswith(
            ("drink:brew:trend", "drink:brew:death",
             "needs:hospital", "needs:distress"))]
        self.assertEqual(family, [])

    def test_decide_parity_trend_and_death(self):
        decided = decide(staged(), manager=True, gather_box=BOX,
                         sites=SITES, trends=TREND_DRINK_CRIT,
                         deaths=[death(
                             "died of thirst (thirst 65190)")])
        # Pre-existing decide() shape, pinned: the trend key
        # is not a death-escalation key, and the fresh death
        # brew is byte-identical (same Still, same capped
        # count) to the trend brew, so decide()'s identical-
        # action dedup keeps the trend copy only. Verified
        # identical on origin/main before the extraction.
        self.assertEqual(
            len(by_key(decided, "drink:brew:trend")), 1)
        self.assertEqual(by_key(decided, "drink:brew:death"), [])


if __name__ == "__main__":
    unittest.main()
