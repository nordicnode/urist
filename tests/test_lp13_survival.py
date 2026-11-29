"""Offline tests for LP-13 fort survival (survival.py).

No game needed. The live-fort scenario is the coordinator-verified
state of Erushtathtat 127-12-23: food 26u falling 2.3/day (11.2
days left), drink 30u falling 0.3/day (92 days left), 7 citizens,
stone 0, no kitchen, no mason's.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.survival import (  # noqa: E402
    days_left,
    distress_signature,
    hospital_next_step,
    parse_trends,
    should_log_distress,
    survival_attention_items,
    trend_survival_actions,
    trend_tier,
    wounded_citizens,
)

# The live fort's trends, as the Store would compute them.
LIVE_TRENDS = {
    "drink": {"level": 30, "burn_rate": 0.3, "days_left": 100.0},
    "food": {"level": 26, "burn_rate": 2.3, "days_left": 11.2},
}
LIVE_SUMMARY = {"drink": 30, "food": 26, "stone": 0, "barrels": 37,
                "citizens": 7, "has_stocks": True,
                "has_buildings": True, "has_jobs": True}
LIVE_DISTRESSED = [
    {"id": 1, "name": "Kogan", "kinds": ["stressed"]},
    {"id": 2, "name": "Catten", "kinds": ["stressed", "starving"]},
    {"id": 3, "name": "Olon", "kinds": ["stressed"]},
]


class TestParseTrends(unittest.TestCase):
    def test_live_trends_pass_through(self):
        self.assertEqual(parse_trends(LIVE_TRENDS), {
            "drink": {"level": 30.0, "burn_rate": 0.3,
                      "days_left": 100.0},
            "food": {"level": 26.0, "burn_rate": 2.3,
                     "days_left": 11.2}})

    def test_days_left_may_be_none(self):
        got = parse_trends(
            {"drink": {"level": 30, "burn_rate": 0,
                       "days_left": None}})
        self.assertEqual(got["drink"]["days_left"], None)

    # Malformed-input table: every row must degrade to "metric
    # dropped", never raise, never drive a rule.
    def test_malformed_inputs(self):
        cases = [
            None, "food", 42, [], True,
            {"food": None},
            {"food": {"level": "26", "burn_rate": 2.3,
                      "days_left": 11.2}},
            {"food": {"level": 26, "burn_rate": -2.3,
                      "days_left": 11.2}},
            {"food": {"level": -1, "burn_rate": 2.3,
                      "days_left": 11.2}},
            {"food": {"level": True, "burn_rate": 2.3,
                      "days_left": 11.2}},
            {"food": {"level": 26, "burn_rate": 2.3,
                      "days_left": "soon"}},
            {"food": {"level": 26}},
            # days_left absent reads as None (valid: not falling
            # / no slope) — so it is NOT in this table.
            {"drink": {"level": float("nan"), "burn_rate": 0.3,
                       "days_left": 92.0}},
            {"drink": {"level": 30, "burn_rate": float("inf"),
                       "days_left": 92.0}},
            # Unknown metric: dropped, never drives a rule.
            {"gold": {"level": 5, "burn_rate": 1,
                      "days_left": 5.0}},
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                got = parse_trends(raw)
                self.assertEqual(got, {})


class TestDaysLeft(unittest.TestCase):
    def test_live_food(self):
        self.assertAlmostEqual(days_left(26, 2.3), 11.304, places=2)

    def test_not_falling_is_none(self):
        self.assertIsNone(days_left(30, 0))
        self.assertIsNone(days_left(30, -1))

    def test_zero_stock_burning_is_zero(self):
        self.assertEqual(days_left(0, 2.3), 0.0)

    def test_malformed_is_none(self):
        for level, burn in ((None, 1), ("26", 2.3), (26, "2.3"),
                            (True, 1), (26, True), (-5, 1),
                            (26, -1), (float("nan"), 1)):
            with self.subTest(level=level, burn=burn):
                self.assertIsNone(days_left(level, burn))


class TestTrendTier(unittest.TestCase):
    def test_tiers(self):
        self.assertEqual(trend_tier(5.0, 20.0, 7.0), "critical")
        self.assertEqual(trend_tier(7.0, 20.0, 7.0), "critical")
        self.assertEqual(trend_tier(11.2, 20.0, 7.0), "warn")
        self.assertEqual(trend_tier(20.0, 20.0, 7.0), "warn")
        self.assertEqual(trend_tier(92.0, 20.0, 7.0), "ok")
        self.assertEqual(trend_tier(None, 20.0, 7.0), "unknown")


class TestDistressGate(unittest.TestCase):
    def test_first_log_fires(self):
        self.assertTrue(should_log_distress(
            LIVE_DISTRESSED, None, None, 396113))

    def test_same_set_same_tick_does_not_fire(self):
        sig = distress_signature(LIVE_DISTRESSED)
        self.assertFalse(should_log_distress(
            LIVE_DISTRESSED, sig, 396113, 396113))

    def test_same_set_next_day_fires(self):
        sig = distress_signature(LIVE_DISTRESSED)
        self.assertTrue(should_log_distress(
            LIVE_DISTRESSED, sig, 396113, 396113 + 1200))
        self.assertFalse(should_log_distress(
            LIVE_DISTRESSED, sig, 396113, 396113 + 1199))

    def test_changed_set_fires_immediately(self):
        sig = distress_signature(LIVE_DISTRESSED)
        changed = LIVE_DISTRESSED + [
            {"id": 4, "name": "Logem", "kinds": ["starving"]}]
        self.assertTrue(should_log_distress(
            changed, sig, 396113, 396114))

    def test_no_distress_never_fires(self):
        self.assertFalse(should_log_distress([], None, None, 1))
        self.assertFalse(should_log_distress(None, None, None, 1))

    def test_signature_ignores_order_and_malformed(self):
        rev = list(reversed(LIVE_DISTRESSED))
        self.assertEqual(distress_signature(rev),
                         distress_signature(LIVE_DISTRESSED))
        messy = LIVE_DISTRESSED + [
            None, "Kogan", {"id": "x", "kinds": ["stressed"]},
            {"id": 9, "kinds": "stressed"},
            {"id": True, "kinds": ["stressed"]}]
        self.assertEqual(distress_signature(messy),
                         distress_signature(LIVE_DISTRESSED))


class TestTrendSurvivalActions(unittest.TestCase):
    def test_live_fort_gathers_on_trend(self):
        # The core LP-13 case: food 26u is ABOVE every level warn
        # line, but 11.2 days left fires a gather.
        acts = trend_survival_actions(
            LIVE_SUMMARY, LIVE_TRENDS,
            {"kitchen": False, "stills": 2, "brewable": 26,
             "barrels": 37, "gather": True, "workshop_sites": 0})
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0]["decision"],
                         "gather plants for food (trend low)")
        self.assertEqual(acts[0]["priority"], 2)
        self.assertEqual(acts[0]["goal_key"], "food:gather:trend")

    def test_live_fort_cooks_when_kitchen_exists(self):
        acts = trend_survival_actions(
            LIVE_SUMMARY, LIVE_TRENDS,
            {"kitchen": True, "stills": 2, "brewable": 26,
             "barrels": 37, "gather": True, "workshop_sites": 0})
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0]["action"], "queue_job")
        self.assertEqual(acts[0]["kwargs"]["job"], "cook")

    def test_drink_trend_ok_fires_nothing(self):
        # Drink 92 days left: no drink action, even with a still.
        acts = trend_survival_actions(
            LIVE_SUMMARY, LIVE_TRENDS,
            {"kitchen": False, "stills": 2, "brewable": 26,
             "barrels": 37, "gather": False, "workshop_sites": 0})
        self.assertEqual(acts, [])

    def test_critical_food_is_priority_1(self):
        trends = {"food": {"level": 10, "burn_rate": 2.0,
                           "days_left": 5.0}}
        acts = trend_survival_actions(
            LIVE_SUMMARY, trends,
            {"kitchen": False, "gather": True})
        self.assertEqual(acts[0]["priority"], 1)
        self.assertEqual(acts[0]["goal_key"], "food:gather:trend")

    def test_critical_drink_brews(self):
        trends = {"drink": {"level": 8, "burn_rate": 2.0,
                            "days_left": 4.0}}
        acts = trend_survival_actions(
            LIVE_SUMMARY, trends,
            {"stills": 1, "brewable": 10, "barrels": 3,
             "gather": True})
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0]["kwargs"]["job"], "brew")

    def test_missing_trend_abstains(self):
        # Unknown is never read as safe OR critical: no trend
        # data, no trend decision (the level rules still run).
        self.assertEqual(
            trend_survival_actions(LIVE_SUMMARY, {}, {}), [])
        self.assertEqual(
            trend_survival_actions(
                LIVE_SUMMARY,
                {"food": {"level": 26, "burn_rate": 2.3,
                          "days_left": None}}, {}), [])

    def test_no_stocks_section_abstains(self):
        summary = dict(LIVE_SUMMARY, has_stocks=False)
        self.assertEqual(
            trend_survival_actions(summary, LIVE_TRENDS, {}), [])

    def test_malformed_summary_and_context_abstain(self):
        for summary, ctx in ((None, {}), ({}, None),
                             ("x", "y"), ({"drink": "30"}, {})):
            with self.subTest(summary=summary, ctx=ctx):
                self.assertEqual(
                    trend_survival_actions(summary, LIVE_TRENDS,
                                           ctx), [])


class TestSurvivalAttention(unittest.TestCase):
    def test_live_fort_names_food_days_left(self):
        items = survival_attention_items(
            LIVE_SUMMARY, LIVE_TRENDS, LIVE_DISTRESSED, [])
        kinds = {i["kind"] for i in items}
        self.assertIn("trend_food", kinds)
        self.assertNotIn("trend_drink", kinds)
        food = next(i for i in items if i["kind"] == "trend_food")
        self.assertEqual(food["priority"], 2)
        self.assertIn("11.2 days", food["text"])

    def test_distress_item_names_citizens_capped(self):
        many = [{"id": i, "name": f"D{i}", "kinds": ["stressed"]}
                for i in range(5)]
        items = survival_attention_items(
            LIVE_SUMMARY, {}, many, [])
        distress = next(i for i in items if i["kind"] == "distress")
        self.assertIn("D0", distress["text"])
        self.assertIn("and 2 more", distress["text"])
        self.assertEqual(distress["priority"], 2)

    def test_ghost_item_is_priority_1(self):
        items = survival_attention_items(
            LIVE_SUMMARY, {}, [],
            [{"id": 99, "name": "Lòr Mebzuthkin", "race": "Dwarf",
              "pos": [97, 100, 174]}])
        ghost = next(i for i in items if i["kind"] == "ghost")
        self.assertEqual(ghost["priority"], 1)
        self.assertIn("memorial slab", ghost["text"])

    def test_no_trends_no_items(self):
        self.assertEqual(
            survival_attention_items(LIVE_SUMMARY, {}, [], []), [])


class TestHospitalHookup(unittest.TestCase):
    def test_no_wounded_is_none(self):
        self.assertIsNone(hospital_next_step([], {}))
        self.assertIsNone(hospital_next_step(
            [{"id": 1, "wound_count": 0}], {}))

    def test_wounded_without_summary_is_none(self):
        wounded = [{"id": 1, "wound_count": 2}]
        self.assertIsNone(hospital_next_step(wounded, None))
        self.assertIsNone(hospital_next_step(wounded, {}))
        self.assertIsNone(hospital_next_step(wounded, "x"))

    def test_zone_first(self):
        wounded = [{"id": 1, "wound_count": 2}]
        hospital = {"triage": {"needs_hospital": True},
                    "hospital": {"hospital_present": False},
                    "staffing": {"gaps": ["DIAGNOSE"]},
                    "supplies": {"short": True}}
        step = hospital_next_step(wounded, hospital)
        self.assertEqual(step["goal_key"], "needs:hospital:zone")
        self.assertEqual(step["action"], "create_zone")

    def test_staffing_after_zone(self):
        wounded = [{"id": 1, "wound_count": 2}]
        hospital = {"triage": {"needs_hospital": True},
                    "hospital": {"hospital_present": True},
                    "staffing": {
                        "gaps": ["diagnostician"],
                        "roles": {"diagnostician":
                                  {"labor": "DIAGNOSE"}},
                        "recommendations": [
                            "Assign Mestthos to diagnostician "
                            "(best DIAGNOSE skill, rating 3)."]},
                    "supplies": {"short": True}}
        step = hospital_next_step(wounded, hospital)
        self.assertEqual(step["goal_key"],
                         "needs:hospital:staffing")
        self.assertEqual(step["kwargs"]["labor"], "DIAGNOSE")
        self.assertIn("Mestthos", step["reason"])

    def test_staffing_gap_without_role_is_not_executable(self):
        # A gap with no roles entry names no labor: the step must
        # not fire with a role name as a labor (the old bug).
        wounded = [{"id": 1, "wound_count": 2}]
        hospital = {"triage": {"needs_hospital": True},
                    "hospital": {"hospital_present": True},
                    "staffing": {"gaps": ["diagnostician"]},
                    "supplies": {"short": False}}
        self.assertIsNone(hospital_next_step(wounded, hospital))

    def test_supplies_last(self):
        wounded = [{"id": 1, "wound_count": 2}]
        hospital = {"triage": {"needs_hospital": True},
                    "hospital": {"hospital_present": True},
                    "staffing": {"gaps": []},
                    "supplies": {"short": True}}
        step = hospital_next_step(wounded, hospital)
        self.assertEqual(step["goal_key"],
                         "needs:hospital:supplies")

    def test_wounded_citizens_skips_malformed(self):
        citizens = [None, "x", {"id": 1, "wound_count": 0},
                    {"id": 2, "wound_count": 3},
                    {"id": 3, "wound_count": True},
                    {"id": 4}]
        self.assertEqual(
            [c["id"] for c in wounded_citizens(citizens)], [2])


if __name__ == "__main__":
    unittest.main()
