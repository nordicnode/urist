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

from dfagent_harness import planner as planner_mod  # noqa: E402
from dfagent_harness import survival as survival_mod  # noqa: E402
from dfagent_harness.survival import (  # noqa: E402
    EAT_NEVER_SUSPEND_JOBS,
    EAT_SUSPENDABLE_JOBS,
    HUNGER_EAT_RESUME,
    HUNGER_EAT_SUSPEND,
    construction_boundary_actions,
    days_left,
    distress_drink_clause,
    distress_signature,
    dying_citizens,
    eat_boundary_actions,
    family_addressed,
    hospital_next_step,
    is_escalation_candidate,
    model_survival_families,
    parse_trends,
    pending_workshop_constructions,
    rule_survival_family,
    should_log_distress,
    stuck_hungry_citizens,
    survival_attention_items,
    survival_block_text,
    survival_immediate,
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

    def test_critical_drink_brew_reason_is_stacks_led(self):
        # One brew consumes one whole STACK, so the reason cites
        # stacks first — and the affordable count, what will
        # actually land (the planner caps this x5 ask at it).
        # Live shape 2026-12-07: 5u in 1 stack, 1 barrel, 1
        # affordable. Here: 10u in 2 stacks, 3 barrels, 2
        # affordable (the planner's cap on this context).
        trends = {"drink": {"level": 8, "burn_rate": 2.0,
                            "days_left": 4.0}}
        acts = trend_survival_actions(
            LIVE_SUMMARY, trends,
            {"stills": 1, "brewable": 10, "brewable_stacks": 2,
             "brews_affordable": 2, "barrels": 3,
             "gather": True})
        self.assertEqual(len(acts), 1)
        self.assertEqual(
            acts[0]["reason"],
            "drink 30u, 4.0 days left (critical <= 7) with "
            "2 brewable plant stacks (10 units), 2 brews "
            "affordable and 3 empty barrels")

    def test_critical_drink_brew_reason_units_only_without_stacks(self):
        # An old context without the stacks key keeps the units
        # wording — the numbers it cites are still true.
        trends = {"drink": {"level": 8, "burn_rate": 2.0,
                            "days_left": 4.0}}
        acts = trend_survival_actions(
            LIVE_SUMMARY, trends,
            {"stills": 1, "brewable": 10, "barrels": 3,
             "gather": True})
        self.assertEqual(len(acts), 1)
        self.assertEqual(
            acts[0]["reason"],
            "drink 30u, 4.0 days left (critical <= 7) with "
            "10 brewable plants and 3 empty barrels")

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

    def test_distress_thirsty_drink_in_stock_is_transient(self):
        # M8 (error surfacing): the design's live case, tick
        # 249664 — 7 thirsty citizens, drink 49 in stock. The
        # item reconciles instead of saying "check stocks".
        distressed = [
            {"id": 1, "name": "A", "kinds": ["thirsty"]},
            {"id": 2, "name": "B", "kinds": ["thirsty"]},
            {"id": 3, "name": "C", "kinds": ["starving"]}]
        trends = {"drink": {"level": 49, "burn_rate": 0.3,
                            "days_left": 100.0}}
        items = survival_attention_items(
            LIVE_SUMMARY, trends, distressed, [])
        distress = next(i for i in items if i["kind"] == "distress")
        self.assertIn(
            "2 thirsty, but drink 49 is in stock — thirst is "
            "transient, they will drink",
            distress["text"])

    def test_distress_thirsty_drink_zero_says_brew(self):
        # M8: the structural case — the journal's decision 646
        # window (tick 329961, Tosid Kolîd starving/thirsty,
        # brewable plants 0 -> a single plant): thirsty
        # citizens and no drink means brew.
        distressed = [{"id": 1, "name": "Tosid Kolîd",
                       "kinds": ["starving", "thirsty"]}]
        trends = {"drink": {"level": 0, "burn_rate": 0.3,
                            "days_left": 0.0}}
        items = survival_attention_items(
            LIVE_SUMMARY, trends, distressed, [])
        distress = next(i for i in items if i["kind"] == "distress")
        self.assertIn("1 thirsty and drink is 0 — brew",
                      distress["text"])

    def test_distress_no_thirsty_renders_no_clause(self):
        # M8: starving/stressed citizens only — the clause is
        # about thirst vs drink, so nothing is appended.
        items = survival_attention_items(
            LIVE_SUMMARY, LIVE_TRENDS, LIVE_DISTRESSED, [])
        distress = next(i for i in items if i["kind"] == "distress")
        self.assertNotIn("transient", distress["text"])
        self.assertNotIn("brew", distress["text"])

    def test_distress_thirsty_unknown_drink_renders_no_clause(self):
        # M8: thirsty citizens but no drink trend — unknown is
        # never read as a stock: the item stands on its old
        # text, never a guessed clause.
        distressed = [{"id": 1, "name": "A",
                       "kinds": ["thirsty"]}]
        items = survival_attention_items(
            LIVE_SUMMARY, {}, distressed, [])
        distress = next(i for i in items if i["kind"] == "distress")
        self.assertNotIn("transient", distress["text"])
        self.assertNotIn("brew", distress["text"])

    def test_distress_drink_clause_malformed_inputs(self):
        # Malformed-input table: every row degrades to "" —
        # never a raise, never a clause on bad data.
        for distressed, level in (
                (None, 49), ("x", 49), ([], 49),
                ([{"id": 1, "name": "A"}], 49),
                ([{"id": 1, "name": "A", "kinds": "thirsty"}], 49),
                ([{"id": 1, "name": "A", "kinds": ["thirsty"]}],
                 None),
                ([{"id": 1, "name": "A", "kinds": ["thirsty"]}],
                 "49"),
                ([{"id": 1, "name": "A", "kinds": ["thirsty"]}],
                 True),
                ([{"id": 1, "name": "A", "kinds": ["thirsty"]}],
                 -1),
                ([{"id": 1, "name": "A", "kinds": ["thirsty"]}],
                 float("nan"))):
            with self.subTest(distressed=distressed, level=level):
                self.assertEqual(
                    distress_drink_clause(distressed, level), "")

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

    # Audit #11: the ghost item must name the slab prerequisite
    # chain (dig stone -> build mason's -> make/engrave slab)
    # instead of assuming the workshop exists. The facts come
    # from the summary the caller already has (buildings/stone,
    # the same shape slab.next_slab_step reads).
    def _ghost_text(self, summary):
        items = survival_attention_items(
            summary, {}, [],
            [{"id": 99, "name": "Lòr Mebzuthkin", "race": "Dwarf",
              "pos": [97, 100, 174]}])
        return next(i for i in items if i["kind"] == "ghost")["text"]

    def test_ghost_no_workshop_stone_zero_says_dig_first(self):
        # The live S2 case: stone 0, no mason's — the old text
        # told the model to engrave at a workshop that did not
        # exist while the build kept failing for no stone.
        summary = dict(LIVE_SUMMARY, stone=0, buildings=[],
                       has_buildings=True)
        text = self._ghost_text(summary)
        self.assertIn("dig stone first", text)
        self.assertIn("No mason's workshop", text)
        self.assertNotIn("Engrave and place", text)

    def test_ghost_no_workshop_stone_in_stock_says_build_first(self):
        summary = dict(LIVE_SUMMARY, stone=5, buildings=[],
                       has_buildings=True)
        text = self._ghost_text(summary)
        self.assertIn("build one first", text)
        self.assertIn("stone in stock", text)
        self.assertNotIn("Engrave and place", text)

    def test_ghost_workshop_present_keeps_engrave_form(self):
        summary = dict(LIVE_SUMMARY, stone=0, buildings=[
            {"type": "Workshop", "subtype": "Masons", "id": 12}],
            has_buildings=True)
        text = self._ghost_text(summary)
        self.assertIn("Engrave and place a memorial slab for them "
                      "at the mason's workshop", text)

    def test_ghost_malformed_summary_keeps_old_form(self):
        # A non-dict summary never raises and never claims a
        # workshop state: the old text stands.
        for summary in (None, "Logem", 42, True):
            with self.subTest(summary=summary):
                items = survival_attention_items(
                    summary, {}, [],
                    [{"id": 99, "name": "Lòr Mebzuthkin",
                      "race": "Dwarf", "pos": [97, 100, 174]}])
                ghost = next(i for i in items if i["kind"] == "ghost")
                self.assertIn(
                    "Engrave and place a memorial slab for them "
                    "at the mason's workshop", ghost["text"])

    def test_ghost_no_workshop_unknown_stone_names_stone_need(self):
        # Unknown stone is never read as a stock: the build is
        # still named first, with its 1-stone need stated. A bool
        # stone is malformed, so it reads the same way.
        for stone in (None, "5", True):
            with self.subTest(stone=stone):
                summary = dict(LIVE_SUMMARY, stone=stone,
                               buildings=[], has_buildings=True)
                text = self._ghost_text(summary)
                self.assertIn("build one first (it needs 1 stone)",
                              text)
                self.assertNotIn("stone in stock", text)

    def test_ghost_unknown_workshop_keeps_old_form(self):
        # No buildings list (old fixture shape), a malformed one,
        # or a missing buildings section: unknown is never read
        # as "no workshop" — the old text stands.
        for summary in (
                LIVE_SUMMARY,
                dict(LIVE_SUMMARY, buildings="not a list"),
                dict(LIVE_SUMMARY, stone=0, buildings=[],
                     has_buildings=False)):
            with self.subTest(summary=summary):
                text = self._ghost_text(summary)
                self.assertIn(
                    "Engrave and place a memorial slab for them "
                    "at the mason's workshop", text)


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


def _eat_citizen(uid=1, name="Logem", hunger=0, job=None,
                 mood=-1, mood_name="none"):
    return {"id": uid, "name": name, "profession": "Peasant",
            "counters": {"hunger": hunger, "thirst": 0,
                         "sleepiness": 0},
            "job": job, "mood": mood, "mood_name": mood_name,
            "stress": {"category": 3, "level": 0}}


def _pickup(job_id=5754):
    return {"type": "PickupEquipment", "id": job_id,
            "pos": [29, 22, 180]}


def _pickup_job(job_id=5754, suspend=False):
    return {"id": job_id, "type": "PickupEquipment",
            "pos": [29, 22, 180], "suspend": suspend}


class TestEatBoundary(unittest.TestCase):
    """VG-23: create an eat boundary for a hungry dwarf stuck
    mid-long-job. Live shape (VG-18 watch): Logem, sole citizen,
    hunger crossed ~39.7k while idle and he ate at once (hunger
    41074 -> 1019), but mid-PickupEquipment he starved to berserk
    at 50885 — Eat fires only at job boundaries."""

    def test_live_shape_suspends_pickup_equipment(self):
        got = eat_boundary_actions(
            [_eat_citizen(hunger=35000, job=_pickup())],
            [_pickup_job()], eat_now=329)
        self.assertEqual(len(got), 1)
        d = got[0]
        self.assertEqual(d["action"], "suspend_job")
        self.assertEqual(d["kwargs"],
                         {"job_id": 5754, "unit": 1})
        self.assertEqual(d["priority"], 1)
        self.assertEqual(d["domain"], "needs")
        self.assertEqual(d["goal_key"], "needs:eat-suspend:1")
        self.assertIn("35000", d["reason"])
        self.assertIn("5754", d["reason"])

    def test_suspend_threshold_is_30000(self):
        self.assertEqual(HUNGER_EAT_SUSPEND, 30000)
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=29999, job=_pickup())],
            [_pickup_job()], eat_now=329), [])
        self.assertEqual(len(eat_boundary_actions(
            [_eat_citizen(hunger=30000, job=_pickup())],
            [_pickup_job()], eat_now=329)), 1)

    def test_fed_citizen_unaffected(self):
        # Hunger 1019 is the live post-meal value (VG-18 V25).
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=1019, job=_pickup())],
            [_pickup_job()], eat_now=329), [])

    def test_gather_plants_suspends_at_live_hunger(self):
        # VG-29: GatherPlants jobs are ALSO long — job #5777
        # lasted ~14000 ticks, Logem was on #5816 at hunger 32091
        # and #5783 at 39139 — and rule 1e never fired for them.
        # The widened rule fires at the live hunger numbers.
        for hunger in (32091, 39139):
            with self.subTest(hunger=hunger):
                job = {"type": "GatherPlants", "id": 5816,
                       "pos": [1, 2, 3]}
                got = eat_boundary_actions(
                    [_eat_citizen(hunger=hunger, job=job)],
                    [{"id": 5816, "type": "GatherPlants",
                      "pos": [1, 2, 3], "suspend": False}],
                    eat_now=329)
                self.assertEqual(len(got), 1)
                self.assertEqual(got[0]["action"], "suspend_job")
                self.assertEqual(got[0]["kwargs"],
                                 {"job_id": 5816, "unit": 1})

    def test_every_suspendable_job_type_fires(self):
        # The whole VG-29 allowlist fires at hunger >= 30000.
        for job_type in sorted(EAT_SUSPENDABLE_JOBS):
            with self.subTest(job_type=job_type):
                job = {"type": job_type, "id": 99, "pos": [1, 2, 3]}
                got = eat_boundary_actions(
                    [_eat_citizen(hunger=35000, job=job)],
                    [{"id": 99, "type": job_type, "pos": [1, 2, 3],
                      "suspend": False}],
                    eat_now=329)
                self.assertEqual(len(got), 1, job_type)
                self.assertEqual(got[0]["action"], "suspend_job")

    def test_gather_plants_below_threshold_does_not_fire(self):
        job = {"type": "GatherPlants", "id": 5816,
               "pos": [1, 2, 3]}
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=29999, job=job)],
            [{"id": 5816, "type": "GatherPlants", "pos": [1, 2, 3],
              "suspend": False}],
            eat_now=329), [])

    def test_need_jobs_never_suspended(self):
        # Eat/Drink/Sleep preempt or serve already (Sleep preempts
        # mid-job, Drink serves at ~26k thirst — VG-18 V11/V15),
        # and short jobs reach a boundary on their own: only the
        # allowlisted long jobs are suspended. (GatherPlants used
        # to be in this list — VG-29 proved it long and moved it
        # to the allowlist.)
        for job_type in ("Eat", "Drink", "Drink2", "Sleep",
                         "CleanSelf", "Dig"):
            with self.subTest(job_type=job_type):
                job = {"type": job_type, "id": 99, "pos": [1, 2, 3]}
                self.assertEqual(eat_boundary_actions(
                    [_eat_citizen(hunger=35000, job=job)],
                    [_pickup_job()], eat_now=329), [])

    def test_hospital_jobs_never_suspended(self):
        # VG-29: GiveWater / RecoverWounded are survival-adjacent
        # — the patient they serve may die while the job is
        # suspended — so they never fire, however hungry the
        # carrier is.
        for job_type in ("GiveWater", "RecoverWounded"):
            with self.subTest(job_type=job_type):
                job = {"type": job_type, "id": 99, "pos": [1, 2, 3]}
                self.assertEqual(eat_boundary_actions(
                    [_eat_citizen(hunger=45000, job=job)],
                    [_pickup_job()], eat_now=329), [])

    def test_unproven_long_looking_jobs_stay_out(self):
        # Conservative by design (VG-29): FellTree, Dig,
        # PlantSeeds, HarvestPlants, ConstructBuilding, Fish and
        # Hunt look long but have no live evidence of holding a
        # dwarf past the threshold, so they stay out of the rule
        # until such evidence exists.
        for job_type in ("FellTree", "Dig", "PlantSeeds",
                         "HarvestPlants", "ConstructBuilding",
                         "Fish", "Hunt", "CustomReaction"):
            with self.subTest(job_type=job_type):
                job = {"type": job_type, "id": 99, "pos": [1, 2, 3]}
                self.assertEqual(eat_boundary_actions(
                    [_eat_citizen(hunger=45000, job=job)],
                    [_pickup_job()], eat_now=329), [])

    def test_idle_citizen_needs_no_suspension(self):
        # Idle at 35000: the Eat check fires on its own at ~39.7k.
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=35000, job=None)],
            [_pickup_job()], eat_now=329), [])

    def test_no_food_no_suspend(self):
        # Nothing to eat: suspending gains no meal, and the dwarf
        # may as well finish the job or gather instead.
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=35000, job=_pickup())],
            [_pickup_job()], eat_now=0), [])

    def test_insane_citizen_skipped(self):
        # An insane dwarf will not eat (VG-14 rule 1d2) — suspending
        # his job cannot create a meal.
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=35000, job=_pickup(),
                          mood=7, mood_name="Berserk")],
            [_pickup_job()], eat_now=329), [])

    def test_chain_gap_re_suspends_new_job(self):
        # Chain gap (live S2, 2026-12-06 — the edem PROOF.md
        # finding): Mestthos Zassezuk #5412 was suspended once
        # (decision 99, tick 182189, GatherPlants #364, ok=1),
        # then took a NEW gather (#265) and kept working to
        # hunger 44722 — the old one-record map stayed silent
        # while the chain ran. The fix re-suspends each new
        # link: a still-hungry dwarf in the map whose current
        # job is a NEW unsuspended suspendable job gets that
        # job suspended too. Both map shapes read: the legacy
        # int and the VG-35 set.
        for emap in ({5412: 364}, {5412: {364}}):
            with self.subTest(emap=emap):
                got = eat_boundary_actions(
                    [_eat_citizen(uid=5412, name="Mestthos Zassezuk",
                                  hunger=44722,
                                  job={"type": "GatherPlants",
                                       "id": 265, "pos": [1, 2, 3]})],
                    [{"id": 364, "type": "GatherPlants",
                      "pos": [1, 2, 3], "suspend": True},
                     {"id": 265, "type": "GatherPlants",
                      "pos": [1, 2, 3], "suspend": False}],
                    eat_now=329, eat_suspended=emap)
                self.assertEqual(len(got), 1)
                self.assertEqual(got[0]["action"], "suspend_job")
                self.assertEqual(got[0]["kwargs"],
                                 {"job_id": 265, "unit": 5412})
                self.assertEqual(got[0]["goal_key"],
                                 "needs:eat-suspend:5412")

    def test_dead_band_holds_for_gather_plants(self):
        # VG-29: the dead band (at most one suspend per JOB per
        # hunger cycle — the 20000-tick 30000/10000 band means a
        # resumed dwarf needs 20000 more ticks of hunger to
        # re-trigger; resume below 10000) is unchanged in shape
        # by the widening — a GatherPlants job suspended at
        # 35000 gets no second suspend of THAT job while still
        # hungry, and resumes once fed. (A NEW job taken at the
        # boundary IS suspended — the chain-gap fix; see
        # test_chain_gap_re_suspends_new_job.)
        gather = {"type": "GatherPlants", "id": 5816,
                  "pos": [1, 2, 3]}
        gather_job = {"id": 5816, "type": "GatherPlants",
                      "pos": [1, 2, 3], "suspend": True}
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=35000, job=gather)],
            [gather_job], eat_now=329, eat_suspended={1: 5816}), [])
        got = eat_boundary_actions(
            [_eat_citizen(hunger=1019, job=None)],
            [gather_job], eat_now=329, eat_suspended={1: 5816})
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["action"], "resume_job")
        self.assertEqual(got[0]["kwargs"],
                         {"job_id": 5816, "unit": 1})

    def test_never_suspend_set_is_exactly_the_hospital_jobs(self):
        # The VG-29 OUT decision is structural, not just an
        # absence from the allowlist: these two are guarded
        # explicitly so a future allowlist widening cannot sweep
        # them in.
        self.assertEqual(EAT_NEVER_SUSPEND_JOBS,
                         {"GiveWater", "RecoverWounded"})
        self.assertFalse(
            EAT_NEVER_SUSPEND_JOBS & EAT_SUSPENDABLE_JOBS)

    def test_resume_after_meal(self):
        got = eat_boundary_actions(
            [_eat_citizen(hunger=1019, job=None)],
            [_pickup_job(suspend=True)], eat_now=329,
            eat_suspended={1: 5754})
        self.assertEqual(len(got), 1)
        d = got[0]
        self.assertEqual(d["action"], "resume_job")
        self.assertEqual(d["kwargs"],
                         {"job_id": 5754, "unit": 1})
        self.assertEqual(d["priority"], 2)
        self.assertEqual(d["domain"], "needs")
        self.assertEqual(d["goal_key"], "needs:eat-resume:1")

    def test_resume_threshold_is_10000(self):
        self.assertEqual(HUNGER_EAT_RESUME, 10000)
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=10000, job=None)],
            [_pickup_job(suspend=True)], eat_now=329,
            eat_suspended={1: 5754}), [])
        self.assertEqual(len(eat_boundary_actions(
            [_eat_citizen(hunger=9999, job=None)],
            [_pickup_job(suspend=True)], eat_now=329,
            eat_suspended={1: 5754})), 1)

    def test_no_resume_while_still_hungry(self):
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=35000, job=None)],
            [_pickup_job(suspend=True)], eat_now=329,
            eat_suspended={1: 5754}), [])

    def test_no_resume_when_job_gone(self):
        # The job completed or was cancelled while suspended: no
        # resume decision — the Planner prunes the record instead.
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=1019, job=None)],
            [], eat_now=329, eat_suspended={1: 5754}), [])

    def test_no_resume_when_citizen_gone_or_insane(self):
        self.assertEqual(eat_boundary_actions(
            [], [_pickup_job(suspend=True)], eat_now=329,
            eat_suspended={1: 5754}), [])
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=1019, job=None,
                          mood=7, mood_name="Berserk")],
            [_pickup_job(suspend=True)], eat_now=329,
            eat_suspended={1: 5754}), [])

    def test_suspend_and_resume_are_per_citizen(self):
        # Two hungry dwarves mid-PickupEquipment: one decision each.
        got = eat_boundary_actions(
            [_eat_citizen(uid=1, hunger=35000, job=_pickup(5754)),
             _eat_citizen(uid=2, name="Udil", hunger=32000,
                          job=_pickup(5756))],
            [_pickup_job(5754), _pickup_job(5756)],
            eat_now=329)
        self.assertEqual(
            sorted(d["goal_key"] for d in got),
            ["needs:eat-suspend:1", "needs:eat-suspend:2"])

    # Malformed-input table: every row must degrade to "no
    # decision", never raise, never drive a rule.
    def test_malformed_inputs(self):
        cases = [
            # (citizens, jobs, eat_now, eat_suspended)
            (None, [], 329, None),
            ("x", [], 329, None),
            ([None, "x", 42], [], 329, None),
            ([{"id": "1", "counters": {"hunger": 35000},
               "job": _pickup()}], [_pickup_job()], 329, None),
            ([{"id": True, "counters": {"hunger": 35000},
               "job": _pickup()}], [_pickup_job()], 329, None),
            ([{"id": 1}], [_pickup_job()], 329, None),
            ([{"id": 1, "counters": "x", "job": _pickup()}],
             [_pickup_job()], 329, None),
            ([{"id": 1, "counters": {"hunger": "35000"},
               "job": _pickup()}], [_pickup_job()], 329, None),
            ([{"id": 1, "counters": {"hunger": True},
               "job": _pickup()}], [_pickup_job()], 329, None),
            ([{"id": 1, "counters": {"hunger": 35000},
               "job": "pickup"}], [_pickup_job()], 329, None),
            ([{"id": 1, "counters": {"hunger": 35000},
               "job": {"type": "PickupEquipment"}}],
             [_pickup_job()], 329, None),
            ([{"id": 1, "counters": {"hunger": 35000},
               "job": {"type": "PickupEquipment", "id": True}}],
             [_pickup_job()], 329, None),
            ([_eat_citizen(hunger=35000, job=_pickup())],
             [_pickup_job()], "329", None),
            ([_eat_citizen(hunger=35000, job=_pickup())],
             [_pickup_job()], None, None),
            ([_eat_citizen(hunger=35000, job=_pickup())],
             [_pickup_job()], -5, None),
            ([_eat_citizen(hunger=1019, job=None)],
             [_pickup_job(suspend=True)], 329, "x"),
            ([_eat_citizen(hunger=1019, job=None)],
             [_pickup_job(suspend=True)], 329, {1: "5754"}),
            ([_eat_citizen(hunger=1019, job=None)],
             [_pickup_job(suspend=True)], 329, {"1": 5754}),
            ([_eat_citizen(hunger=1019, job=None)],
             [_pickup_job(suspend=True)], 329, {1: True}),
        ]
        for citizens, jobs, eat_now, suspended in cases:
            with self.subTest(citizens=citizens, jobs=jobs,
                              eat_now=eat_now, suspended=suspended):
                self.assertEqual(
                    eat_boundary_actions(citizens, jobs, eat_now,
                                         eat_suspended=suspended), [])

    def test_malformed_jobs_list_blocks_resume_not_suspend(self):
        # The jobs list only gates the resume path (it confirms the
        # suspended job still exists). The suspend path reads only
        # the citizen's current job — the action itself verifies
        # the job against the live jobs list before writing, so a
        # malformed list must not block a suspend.
        for jobs in (None, "jobs", 42):
            with self.subTest(jobs=jobs):
                self.assertEqual(len(eat_boundary_actions(
                    [_eat_citizen(hunger=35000, job=_pickup())],
                    jobs, 329)), 1)
                self.assertEqual(eat_boundary_actions(
                    [_eat_citizen(hunger=1019, job=None)],
                    jobs, 329, eat_suspended={1: 5754}), [])

    def test_no_second_suspend_when_job_already_suspended(self):
        # Run-review item 6 (live S2, 2026-12-06): Edëm
        # Ulzesttulon on PickupEquipment #15471 was suspended
        # EIGHT times (decisions 2644-2809, all ok=1) while the
        # game sat paused at tick 11780 — the rule never checked
        # the flag, so each tick re-suspended a job that was
        # already suspended. A suspended job never runs until
        # resumed; re-suspending it is a no-op that journals as
        # a fresh suspend.
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=45840, job=_pickup(15471))],
            [_pickup_job(15471, suspend=True)],
            eat_now=329), [])

    def test_no_second_suspend_when_gather_already_suspended(self):
        # Same shape for the VG-29 widening: a suspended
        # GatherPlants job is not re-suspended either.
        gather = {"type": "GatherPlants", "id": 5816,
                  "pos": [1, 2, 3]}
        gather_job = {"id": 5816, "type": "GatherPlants",
                      "pos": [1, 2, 3], "suspend": True}
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=35000, job=gather)],
            [gather_job], eat_now=329), [])

    def test_re_suspension_accumulates_across_job_types(self):
        # The third boundary, VG-35 shape: two jobs already
        # suspended, the dwarf took a GatherPlants job next —
        # it is suspended too, and the set grows to three.
        got = eat_boundary_actions(
            [_eat_citizen(hunger=40000,
                          job={"type": "GatherPlants", "id": 5901,
                               "pos": [1, 2, 3]})],
            [_pickup_job(5830, suspend=True),
             _pickup_job(5846, suspend=True),
             {"id": 5901, "type": "GatherPlants",
              "pos": [1, 2, 3], "suspend": False}],
            eat_now=329, eat_suspended={1: {5830, 5846}})
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["action"], "suspend_job")
        self.assertEqual(got[0]["kwargs"],
                         {"job_id": 5901, "unit": 1})

    def test_resume_all_suspended_jobs_once_fed(self):
        # VG-35 invariant for the eat rule: no suspended job
        # may be lost — once fed, EVERY suspended job gets its
        # own resume decision (one per job id, same goal key).
        got = eat_boundary_actions(
            [_eat_citizen(hunger=1019, job=None)],
            [_pickup_job(5830, suspend=True),
             _pickup_job(5846, suspend=True)],
            eat_now=329, eat_suspended={1: {5830, 5846}})
        self.assertEqual(len(got), 2)
        self.assertTrue(all(d["action"] == "resume_job"
                            for d in got))
        self.assertEqual({d["kwargs"]["job_id"] for d in got},
                         {5830, 5846})
        self.assertTrue(all(d["kwargs"]["unit"] == 1 for d in got))
        self.assertTrue(all(d["goal_key"]
                            == "needs:eat-resume:1" for d in got))

    def test_resume_skips_vanished_job_but_resumes_survivor(self):
        # One suspended job vanished (the Planner prunes it);
        # the survivor still gets its resume.
        got = eat_boundary_actions(
            [_eat_citizen(hunger=1019, job=None)],
            [_pickup_job(5846, suspend=True)],
            eat_now=329, eat_suspended={1: {5830, 5846}})
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["action"], "resume_job")
        self.assertEqual(got[0]["kwargs"],
                         {"job_id": 5846, "unit": 1})

    def test_no_re_suspend_when_new_job_is_need_job(self):
        # The fall-through must not suspend a need job: the
        # dwarf in the map is now on Eat (the meal started) —
        # suspending it would block the need it serves.
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=35000,
                          job={"type": "Eat", "id": 99,
                               "pos": [1, 2, 3]})],
            [_pickup_job(5754, suspend=True),
             {"id": 99, "type": "Eat", "pos": [1, 2, 3],
              "suspend": False}],
            eat_now=329, eat_suspended={1: {5754}}), [])

    def test_no_re_suspend_when_other_rule_owns_unit(self):
        # VG-34, belt-and-braces: a unit in BOTH maps (the
        # other rule suspended his job too) is not
        # re-suspended by the eat rule — the other rule owns
        # its resume trigger.
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=35000, job=_pickup(5756))],
            [_pickup_job(5754, suspend=True),
             _pickup_job(5756)],
            eat_now=329, eat_suspended={1: {5754}},
            other_suspended={1: {5754}}), [])

    def test_no_re_suspend_without_food(self):
        # The fall-through still respects the food gate: a
        # still-hungry dwarf on a new long job with nothing
        # in stock to eat gains no meal from a suspend.
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=35000, job=_pickup(5756))],
            [_pickup_job(5754, suspend=True),
             _pickup_job(5756)],
            eat_now=0, eat_suspended={1: {5754}}), [])

    def test_set_map_value_with_bad_member_still_reads_valid_job(self):
        # A malformed member in the set (a str job id) is
        # dropped, never raised over — the valid job still
        # resumes once fed.
        got = eat_boundary_actions(
            [_eat_citizen(hunger=1019, job=None)],
            [_pickup_job(5754, suspend=True)],
            eat_now=329, eat_suspended={1: {5754, "x"}})
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["action"], "resume_job")
        self.assertEqual(got[0]["kwargs"],
                         {"job_id": 5754, "unit": 1})

    def test_resume_readopted_when_map_lost_but_job_attached(self):
        # Run-review item 6: the resume map is per daemon run, so
        # a restart between the suspend and the meal loses it —
        # and the resume branch keyed only on the map. But the
        # game state still names the job: the dwarf's current job
        # IS the suspended job. The game releases the worker when
        # IT suspends a job, so an attached suspended job is the
        # harness's own — a fed dwarf on it resumes it, map or
        # no map. Live numbers: Edëm hunger 45840 at suspend,
        # post-meal hunger ~1019 (VG-18 V25).
        got = eat_boundary_actions(
            [_eat_citizen(hunger=1019, job=_pickup(15471))],
            [_pickup_job(15471, suspend=True)], eat_now=329)
        self.assertEqual(len(got), 1)
        d = got[0]
        self.assertEqual(d["action"], "resume_job")
        self.assertEqual(d["kwargs"], {"job_id": 15471, "unit": 1})
        self.assertEqual(d["priority"], 2)
        self.assertEqual(d["domain"], "needs")
        self.assertEqual(d["goal_key"], "needs:eat-resume:1")

    def test_no_readopt_while_still_hungry(self):
        # Still hungry on the attached suspended job: stay
        # suspended, no decision — the meal has not happened yet.
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=45840, job=_pickup(15471))],
            [_pickup_job(15471, suspend=True)], eat_now=329), [])

    def test_no_readopt_for_non_suspendable_suspended_job(self):
        # The eat rule resumes only jobs it would suspend. A
        # suspended CustomReaction job (suspended by the game or
        # the model for its own reasons) is not the eat rule's
        # to resume — resuming it would fight whoever suspended
        # it.
        job = {"type": "CustomReaction", "id": 94,
               "pos": [1, 2, 3]}
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=1019, job=job)],
            [{"id": 94, "type": "CustomReaction",
              "pos": [1, 2, 3], "suspend": True,
              "reaction": "BREW_DRINK_FROM_PLANT"}],
            eat_now=329), [])

    def test_no_readopt_when_job_not_suspended(self):
        # A fed dwarf on an UNSUSPENDED job: nothing to resume.
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=1019, job=_pickup())],
            [_pickup_job()], eat_now=329), [])

    def test_no_readopt_when_other_rule_owns_the_suspension(self):
        # VG-34: a unit suspended by the construction rule is
        # owned by that rule's resume trigger — the eat rule
        # neither re-suspends nor resumes it, even fed.
        self.assertEqual(eat_boundary_actions(
            [_eat_citizen(hunger=1019, job=_pickup(15471))],
            [_pickup_job(15471, suspend=True)], eat_now=329,
            other_suspended={1: {15471}}), [])


def _construction_citizen(uid=5073, name="Logem Uzolònul",
                          labors=("CARPENTER", "WOOD_CRAFT"),
                          job=None, mood=-1, mood_name="none"):
    return {"id": uid, "name": name, "profession": "Farmer",
            "job": job, "mood": mood, "mood_name": mood_name,
            "labors": list(labors),
            "counters": {"hunger": 30041, "thirst": 0,
                         "sleepiness": 0}}


def _craftsdwarf_workshop(bid=22, center=(106, 106, 175), stage=0):
    return {"id": bid, "type": "Workshop", "subtype": "Craftsdwarfs",
            "x1": 105, "y1": 105, "x2": 107, "y2": 107, "z": 175,
            "center": list(center), "construction_stage": stage,
            "jobs": 1, "contained_items": 0}


def _clothier_workshop(bid=43, center=(101, 97, 65), stage=0):
    # Live-grounded (build-workshop-timeout, 2026-12-06, pristine
    # 337-04-08): Clothiers bldg_43 at (101,97,65); its
    # ConstructBuilding job is claimable only by the sole
    # CLOTHESMAKER holder, Bembul id 13525.
    return {"id": bid, "type": "Workshop", "subtype": "Clothiers",
            "x1": 100, "y1": 96, "x2": 102, "y2": 98, "z": 65,
            "center": list(center), "construction_stage": stage,
            "jobs": 1, "contained_items": 0}


def _forge_workshop(bid=44, center=(110, 82, 65), stage=0):
    # Subtype MetalsmithsForge; the forge labor tuple is the
    # live-grounded map (forge-anvil track, 2026-12-04).
    return {"id": bid, "type": "Workshop",
            "subtype": "MetalsmithsForge",
            "x1": 109, "y1": 81, "x2": 111, "y2": 83, "z": 65,
            "center": list(center), "construction_stage": stage,
            "jobs": 1, "contained_items": 0}


def _bembul(job=None, labors=("CLOTHESMAKER",)):
    # Live-grounded: Bembul Ustuthvush, id 13525, sole
    # CLOTHESMAKER holder on the pristine 337-04-08 fort
    # (build-workshop-timeout, 2026-12-06).
    return _construction_citizen(uid=13525,
                                 name="B\u00ebmbul Ustuthv\u00fash",
                                 labors=labors, job=job)


def _construction_job(job_id=6001, pos=(106, 106, 175),
                      suspend=False):
    return {"id": job_id, "type": "ConstructBuilding",
            "pos": list(pos), "suspend": suspend}


def _still_workshop(bid=23, center=(106, 106, 175), stage=0):
    # VG-55, genuinely unmapped kind (workshop-construction-
    # labors-map, 2026-12-06, PROOF.md): Cog #5075 built still
    # #45 with no BREWER, stage 3 in 2747 ticks — no labor
    # gates a still's construction, so the rule keeps its old
    # behaviour (any sane citizen able) for this pending job.
    return {"id": bid, "type": "Workshop", "subtype": "Still",
            "x1": 105, "y1": 105, "x2": 107, "y2": 107, "z": 175,
            "center": list(center), "construction_stage": stage,
            "jobs": 1, "contained_items": 0}


def _mason_workshop(bid=24, center=(120, 120, 175), stage=0):
    # Mapped kind (workshop-construction-labors-map, 2026-12-06,
    # PROOF.md): mason -> MASON — phase A expired unclaimed 3277
    # ticks with MASON off; phase B Bembul #13525 claimed in 418
    # ticks, built stage 3 in 6227 ticks.
    return {"id": bid, "type": "Workshop", "subtype": "Masons",
            "x1": 119, "y1": 119, "x2": 121, "y2": 121, "z": 175,
            "center": list(center), "construction_stage": stage,
            "jobs": 1, "contained_items": 0}


class TestConstructionBoundary(unittest.TestCase):
    """VG-34: create an idle boundary for a pending workshop
    construction no dwarf takes. Live shape: Logem #5073, sole
    citizen, craftsdwarf's workshop #22 placed (decision 1686,
    tick 173774) and still under construction at tick 189527
    (~16,000 ticks later), Logem on PickupEquipment continuously
    (ticks 179249-183773, hunger 30041) — he never took the
    ConstructBuilding job. The fixture citizen holds WOOD_CRAFT:
    the VG-34 placement held CARPENTER (decision 1682 ok=1), but
    the construction labor for craftsdwarf is WOOD_CRAFT, live-
    grounded 2026-12-06 (workshop-construction-labors-map,
    proof/workshop-construction-labors-map/PROOF.md: phase A
    expired unclaimed 3255 ticks with all four craft labors off
    on all 9 holders; phase B Bembul #13525 claimed in 477
    ticks, built stage 3 in 4455 ticks) — and rule 1e2's holder-
    first scoping (42f3889) suspends only a holder for a mapped
    kind, so only the WOOD_CRAFT holder is the able dwarf here."""

    def _live(self, citizen=None, jobs=None, buildings=None,
              **kw):
        citizen = citizen if citizen is not None \
            else _construction_citizen(job=_pickup())
        jobs = jobs if jobs is not None else \
            [_pickup_job(), _construction_job()]
        buildings = buildings if buildings is not None else \
            [_craftsdwarf_workshop()]
        return construction_boundary_actions(
            [citizen], jobs, buildings, **kw)

    def test_live_shape_suspends_pickup_equipment(self):
        got = self._live()
        self.assertEqual(len(got), 1)
        d = got[0]
        self.assertEqual(d["action"], "suspend_job")
        self.assertEqual(d["kwargs"],
                         {"job_id": 5754, "unit": 5073})
        self.assertEqual(d["priority"], 2)
        self.assertEqual(d["domain"], "needs")
        self.assertEqual(d["goal_key"],
                         "needs:construction-suspend:5073")
        self.assertIn("6001", d["reason"])
        self.assertIn("5754", d["reason"])

    def test_mason_holder_suspends(self):
        # Holder-first, per-kind: mason is mapped to MASON
        # (workshop-construction-labors-map, live 2026-12-06,
        # PROOF.md: phase A expired unclaimed 3277 ticks with
        # MASON off; phase B Bembul #13525 claimed in 418 ticks,
        # built stage 3), so a MASON holder is suspended for a
        # mason's workshop — he is the only dwarf who can take
        # that construction job.
        got = self._live(
            citizen=_construction_citizen(
                labors=("MASON",), job=_pickup()),
            jobs=[_pickup_job(),
                  _construction_job(pos=(120, 120, 175))],
            buildings=[_mason_workshop()])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["action"], "suspend_job")
        # And the per-kind contract the other way: the same
        # MASON holder is NOT suspended for a craftsdwarf
        # workshop — its labor is WOOD_CRAFT, not MASON.
        got = self._live(citizen=_construction_citizen(
            labors=("MASON",), job=_pickup()))
        self.assertEqual(got, [])

    def test_clothier_suspends_holder_only(self):
        # Holder-first (this track): a pending clothier
        # construction is claimable only by the CLOTHESMAKER
        # holder, so with the holder and two non-holders all on
        # long jobs only the holder's job is suspended — the
        # other two suspensions would be pointless disruption.
        holder = _bembul(job=_pickup(5754))
        other1 = _construction_citizen(
            uid=5074, name="Other One", labors=("MINE", "BREWER"),
            job=_pickup(5755))
        other2 = _construction_citizen(
            uid=5075, name="Other Two", labors=("CARPENTER",),
            job=_pickup(5756))
        jobs = [_pickup_job(5754), _pickup_job(5755),
                _pickup_job(5756),
                _construction_job(job_id=6001, pos=(101, 97, 65))]
        got = construction_boundary_actions(
            [holder, other1, other2], jobs, [_clothier_workshop()])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["action"], "suspend_job")
        self.assertEqual(got[0]["kwargs"],
                         {"job_id": 5754, "unit": 13525})
        self.assertIn("holder-first", got[0]["reason"])
        self.assertIn("CLOTHESMAKER", got[0]["reason"])

    def test_clothier_idle_non_holder_does_not_block_holder(self):
        # The idle gate is holder-scoped too: an idle non-holder
        # cannot take a clothier build, so he does not count as
        # an idle boundary — the busy holder is still suspended.
        holder = _bembul(job=_pickup(5754))
        idle = _construction_citizen(
            uid=5074, name="Idle Other", labors=("MINE",),
            job=None)
        jobs = [_pickup_job(5754),
                _construction_job(job_id=6001, pos=(101, 97, 65))]
        got = construction_boundary_actions(
            [holder, idle], jobs, [_clothier_workshop()])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["kwargs"],
                         {"job_id": 5754, "unit": 13525})

    def test_clothier_no_suspend_when_holder_on_need_job(self):
        # The holder is mid-Eat (never suspended) and the
        # non-holders cannot claim the clothier — suspending
        # them gains nothing, so the rule stays silent and the
        # holder takes the job when his meal ends.
        holder = _bembul(job={"type": "Eat", "id": 5754,
                              "pos": [1, 2, 3]})
        other = _construction_citizen(
            uid=5074, name="Other One", labors=("MINE",),
            job=_pickup(5755))
        jobs = [{"id": 5754, "type": "Eat", "pos": [1, 2, 3],
                 "suspend": False},
                _pickup_job(5755),
                _construction_job(job_id=6001, pos=(101, 97, 65))]
        got = construction_boundary_actions(
            [holder, other], jobs, [_clothier_workshop()])
        self.assertEqual(got, [])

    def test_clothier_no_suspend_when_no_holder(self):
        # No citizen holds CLOTHESMAKER: nobody can claim the
        # clothier, so no suspension can help — the rule stays
        # silent (the build fails fast instead, at placement).
        other1 = _construction_citizen(
            uid=5074, name="Other One", labors=("MINE",),
            job=_pickup(5755))
        other2 = _construction_citizen(
            uid=5075, name="Other Two", labors=("CARPENTER",),
            job=_pickup(5756))
        jobs = [_pickup_job(5755), _pickup_job(5756),
                _construction_job(job_id=6001, pos=(101, 97, 65))]
        got = construction_boundary_actions(
            [other1, other2], jobs, [_clothier_workshop()])
        self.assertEqual(got, [])

    def test_forge_suspends_each_holder_not_non_holders(self):
        # Forge has four own labors (live-grounded forge-anvil
        # track): both holders are suspended, the non-holder is
        # not — one suspend per able citizen per tick, scoped to
        # holders.
        holder1 = _construction_citizen(
            uid=5074, name="Forge One", labors=("FORGE_WEAPON",),
            job=_pickup(5755))
        holder2 = _construction_citizen(
            uid=5075, name="Forge Two", labors=("FORGE_ARMOR",),
            job=_pickup(5756))
        other = _construction_citizen(
            uid=5076, name="Other One", labors=("MINE",),
            job=_pickup(5757))
        jobs = [_pickup_job(5755), _pickup_job(5756),
                _pickup_job(5757),
                _construction_job(job_id=6002, pos=(110, 82, 65))]
        got = construction_boundary_actions(
            [holder1, holder2, other], jobs, [_forge_workshop()])
        self.assertEqual(len(got), 2)
        self.assertEqual({d["kwargs"]["unit"] for d in got},
                         {5074, 5075})
        self.assertTrue(all(d["action"] == "suspend_job"
                            for d in got))
        self.assertIn("FORGE_WEAPON", got[0]["reason"])

    def test_mapped_plus_unmapped_keeps_old_behaviour(self):
        # One unmapped pending construction (still, VG-55) makes
        # every sane citizen able for the whole tick, so the
        # non-holder is suspended too — the old behaviour, kept
        # exactly for the unmapped half of the tick. (The old
        # shape used the craftsdwarf workshop as the unmapped
        # half; craftsdwarf is now mapped to WOOD_CRAFT by the
        # workshop-construction-labors-map track, so it no longer
        # keeps the old behaviour.)
        holder = _bembul(job=_pickup(5754))
        other = _construction_citizen(
            uid=5074, name="Other One", labors=("MINE",),
            job=_pickup(5755))
        jobs = [_pickup_job(5754), _pickup_job(5755),
                _construction_job(job_id=6001, pos=(101, 97, 65)),
                _construction_job(job_id=6002, pos=(106, 106, 175))]
        got = construction_boundary_actions(
            [holder, other], jobs,
            [_clothier_workshop(), _still_workshop()])
        self.assertEqual(len(got), 2)
        self.assertEqual({d["kwargs"]["unit"] for d in got},
                         {13525, 5074})
        self.assertTrue(all("holder-first" not in d["reason"]
                            for d in got))

    def test_two_mapped_kinds_idle_other_holder_does_not_block(
            self):
        # Per-kind idle gate (rule-1e2-per-kind-able-check): with
        # a clothier AND a mason's workshop pending, an idle
        # MASON holder covers only the mason's job — he cannot
        # take the clothier, so he does not count as an idle
        # boundary for it, and the busy CLOTHESMAKER holder is
        # still suspended for the clothier. The old union read
        # the idle mason holder as able for the whole tick and
        # stayed silent for both jobs.
        holder = _bembul(job=_pickup(5754))
        idle_mason = _construction_citizen(
            uid=5074, name="Mason Idle", labors=("MASON",),
            job=None)
        jobs = [_pickup_job(5754),
                _construction_job(job_id=6001, pos=(101, 97, 65)),
                _construction_job(job_id=6002,
                                  pos=(120, 120, 175))]
        got = construction_boundary_actions(
            [holder, idle_mason], jobs,
            [_clothier_workshop(), _mason_workshop()])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["action"], "suspend_job")
        self.assertEqual(got[0]["kwargs"],
                         {"job_id": 5754, "unit": 13525})
        # The reason names only the uncovered job the holder is
        # able for (the clothier, 6001) — not the mason's 6002.
        self.assertIn("6001", got[0]["reason"])
        self.assertNotIn("6002", got[0]["reason"])

    def test_two_mapped_kinds_cross_holder_never_suspended(
            self):
        # Per-kind suspend, the mirror: the mason's holder is
        # busy on a long job while the clothier's holder
        # (Bembul) is idle, so only the mason's holder is
        # suspended — for the mason's job only. Bembul holds no
        # mason labor, so he is never suspended for the mason's
        # construction, and the idle clothier holder covers the
        # clothier's job.
        mason = _construction_citizen(
            uid=5074, name="Mason Busy", labors=("MASON",),
            job=_pickup(5755))
        idle_clothier = _bembul(job=None)
        jobs = [_pickup_job(5755),
                _construction_job(job_id=6001, pos=(101, 97, 65)),
                _construction_job(job_id=6002,
                                  pos=(120, 120, 175))]
        got = construction_boundary_actions(
            [mason, idle_clothier], jobs,
            [_clothier_workshop(), _mason_workshop()])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["action"], "suspend_job")
        self.assertEqual(got[0]["kwargs"],
                         {"job_id": 5755, "unit": 5074})
        self.assertIn("6002", got[0]["reason"])
        self.assertNotIn("6001", got[0]["reason"])

    def test_two_mapped_kinds_both_holders_busy_both_suspended(
            self):
        # Per-kind does not lose the both-busy case: with no
        # idle holder for either pending kind, each holder's
        # long job is suspended — one per citizen, each reason
        # naming only its own construction job.
        holder = _bembul(job=_pickup(5754))
        mason = _construction_citizen(
            uid=5074, name="Mason Busy", labors=("MASON",),
            job=_pickup(5755))
        jobs = [_pickup_job(5754), _pickup_job(5755),
                _construction_job(job_id=6001, pos=(101, 97, 65)),
                _construction_job(job_id=6002,
                                  pos=(120, 120, 175))]
        got = construction_boundary_actions(
            [holder, mason], jobs,
            [_clothier_workshop(), _mason_workshop()])
        self.assertEqual(len(got), 2)
        self.assertEqual({d["kwargs"]["unit"] for d in got},
                         {13525, 5074})
        by_unit = {d["kwargs"]["unit"]: d for d in got}
        self.assertIn("6001", by_unit[13525]["reason"])
        self.assertNotIn("6002", by_unit[13525]["reason"])
        self.assertIn("6002", by_unit[5074]["reason"])
        self.assertNotIn("6001", by_unit[5074]["reason"])

    def test_two_mapped_kinds_both_holders_idle_no_suspend(self):
        # Each pending kind has its own idle holder, so each
        # job is covered and nothing is suspended.
        holder = _bembul(job=None)
        mason = _construction_citizen(
            uid=5074, name="Mason Idle", labors=("MASON",),
            job=None)
        jobs = [_construction_job(job_id=6001, pos=(101, 97, 65)),
                _construction_job(job_id=6002,
                                  pos=(120, 120, 175))]
        got = construction_boundary_actions(
            [holder, mason], jobs,
            [_clothier_workshop(), _mason_workshop()])
        self.assertEqual(got, [])

    def test_two_mapped_kinds_re_suspension_is_per_kind(self):
        # VG-35 re-suspension respects the per-kind gate too:
        # the clothier holder's NEW long job is suspended even
        # though the mason's job is covered by its idle holder
        # — the idle mason holder does not block the
        # re-suspension for the clothier.
        holder = _bembul(job=_pickup(5756))
        idle_mason = _construction_citizen(
            uid=5074, name="Mason Idle", labors=("MASON",),
            job=None)
        jobs = [_pickup_job(5754, suspend=True),
                _pickup_job(5756),
                _construction_job(job_id=6001, pos=(101, 97, 65)),
                _construction_job(job_id=6002,
                                  pos=(120, 120, 175))]
        got = construction_boundary_actions(
            [holder, idle_mason], jobs,
            [_clothier_workshop(), _mason_workshop()],
            construction_suspended={13525: {5754}})
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["kwargs"],
                         {"job_id": 5756, "unit": 13525})
        self.assertIn("6001", got[0]["reason"])
        self.assertNotIn("6002", got[0]["reason"])

    def test_unknown_subtype_keeps_old_behaviour(self):
        # A workshop whose subtype maps to no kind fails open:
        # the rule cannot scope to a holder, so it suspends
        # whoever is on the long job, as before. ScrewPress is
        # a real workshop subtype absent from
        # WORKSHOP_SUBTYPE_TO_KIND; a missing subtype reads
        # the same way.
        for subtype in ("ScrewPress", None):
            with self.subTest(subtype=subtype):
                other1 = _construction_citizen(
                    uid=5074, name="Other One", labors=("MINE",),
                    job=_pickup(5755))
                other2 = _construction_citizen(
                    uid=5075, name="Other Two",
                    labors=("CARPENTER",), job=_pickup(5756))
                building = {"id": 45, "type": "Workshop",
                            "center": [101, 97, 65],
                            "construction_stage": 0, "jobs": 1,
                            "contained_items": 0}
                if subtype is not None:
                    building["subtype"] = subtype
                jobs = [_pickup_job(5755), _pickup_job(5756),
                        _construction_job(job_id=6001,
                                          pos=(101, 97, 65))]
                got = construction_boundary_actions(
                    [other1, other2], jobs, [building])
                self.assertEqual(len(got), 2)

    def test_clothier_holder_re_suspension_only(self):
        # VG-35 re-suspension is holder-scoped too: the holder's
        # NEW job is suspended, but a non-holder's new job is
        # not — his old suspension already sits in the map and
        # resumes when the construction clears.
        holder = _bembul(job=_pickup(5756))
        other = _construction_citizen(
            uid=5074, name="Other One", labors=("MINE",),
            job=_pickup(5757))
        jobs = [_pickup_job(5754, suspend=True),
                _pickup_job(5755, suspend=True),
                _pickup_job(5756), _pickup_job(5757),
                _construction_job(job_id=6001, pos=(101, 97, 65))]
        got = construction_boundary_actions(
            [holder, other], jobs, [_clothier_workshop()],
            construction_suspended={13525: {5754}, 5074: {5755}})
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["kwargs"],
                         {"job_id": 5756, "unit": 13525})

    def test_clothier_resume_all_when_construction_clears(self):
        # The resume path is untouched by holder scoping: when
        # the clothier clears, every suspended job resumes.
        holder = _bembul(job=None)
        jobs = [_pickup_job(5754, suspend=True),
                _pickup_job(5756, suspend=True)]
        got = construction_boundary_actions(
            [holder], jobs, [_clothier_workshop(stage=2)],
            construction_suspended={13525: {5754, 5756}})
        self.assertEqual(len(got), 2)
        self.assertTrue(all(d["action"] == "resume_job"
                            for d in got))
        self.assertEqual({d["kwargs"]["job_id"] for d in got},
                         {5754, 5756})

    def test_every_suspendable_job_type_fires(self):
        # The whole VG-29 allowlist is the suspendable set here
        # too: the same pure walk-carry-drop shape, trivially
        # resumable, proven long.
        for job_type in sorted(EAT_SUSPENDABLE_JOBS):
            with self.subTest(job_type=job_type):
                job = {"type": job_type, "id": 99, "pos": [1, 2, 3]}
                got = construction_boundary_actions(
                    [_construction_citizen(job=job)],
                    [{"id": 99, "type": job_type, "pos": [1, 2, 3],
                      "suspend": False}, _construction_job()],
                    [_craftsdwarf_workshop()])
                self.assertEqual(len(got), 1, job_type)
                self.assertEqual(got[0]["action"], "suspend_job")

    def test_no_suspend_when_any_citizen_idle(self):
        # An idle ABLE dwarf takes the construction job at the
        # next boundary — the boundary already exists. For the
        # mapped craftsdwarf kind "able" is the WOOD_CRAFT
        # holder (holder-first, 42f3889): the idle citizen must
        # hold WOOD_CRAFT to count. (The old shape let any idle
        # dwarf count — the VG-55 premise Kogan built workshops
        # #21-#24 with no labor — refuted for craftsdwarf by the
        # live grounding: phase A expired unclaimed 3255 ticks
        # with all four craft labors off.)
        for labors in (("WOOD_CRAFT",),
                       ("WOOD_CRAFT", "MINE")):
            with self.subTest(labors=labors):
                idle = _construction_citizen(
                    uid=5074, name="Idun Idle", labors=labors,
                    job=None)
                busy = _construction_citizen(job=_pickup())
                got = construction_boundary_actions(
                    [busy, idle], [_pickup_job(), _construction_job()],
                    [_craftsdwarf_workshop()])
                self.assertEqual(got, [])

    def test_idle_non_holder_does_not_block_holder(self):
        # Holder-first idle scoping for the mapped craftsdwarf
        # kind: an idle non-holder cannot take the job, so he
        # does not count as an idle boundary — the busy
        # WOOD_CRAFT holder is still suspended.
        holder = _construction_citizen(job=_pickup())
        idle = _construction_citizen(
            uid=5074, name="Idun Idle", labors=("MINE",),
            job=None)
        got = construction_boundary_actions(
            [holder, idle], [_pickup_job(), _construction_job()],
            [_craftsdwarf_workshop()])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["kwargs"],
                         {"job_id": 5754, "unit": 5073})

    def test_suspends_without_construction_labor(self):
        # VG-55, genuinely unmapped kind: the still was built by
        # a labor-less dwarf live (workshop-construction-labors-
        # map, 2026-12-06, PROOF.md: Cog #5075 built still #45
        # with no BREWER, stage 3 in 2747 ticks), so a dwarf
        # WITHOUT any construction labor is suspended all the
        # same — for an unmapped kind the rule suspends whoever
        # is on the long job. (The old shape used the craftsdwarf
        # workshop here; craftsdwarf is now mapped to WOOD_CRAFT,
        # so that shape no longer fires.)
        got = self._live(
            citizen=_construction_citizen(
                labors=("MINE", "BREWER"), job=_pickup()),
            buildings=[_still_workshop()])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["action"], "suspend_job")
        self.assertEqual(got[0]["kwargs"],
                         {"job_id": 5754, "unit": 5073})

    def test_no_suspend_on_non_suspendable_job(self):
        # Dig reaches a boundary on its own (VG-29 conservative
        # rule): the allowlist is closed, not "looks long".
        for job_type in ("Dig", "FellTree", "ConstructBuilding",
                         "CustomReaction", "Fish", "Hunt"):
            with self.subTest(job_type=job_type):
                job = {"type": job_type, "id": 99, "pos": [1, 2, 3]}
                got = construction_boundary_actions(
                    [_construction_citizen(job=job)],
                    [{"id": 99, "type": job_type, "pos": [1, 2, 3],
                      "suspend": False}, _construction_job()],
                    [_craftsdwarf_workshop()])
                self.assertEqual(got, [], job_type)

    def test_need_and_hospital_jobs_never_suspended(self):
        for job_type in ("Eat", "Drink", "Drink2", "Sleep",
                         "GiveWater", "RecoverWounded"):
            with self.subTest(job_type=job_type):
                job = {"type": job_type, "id": 99, "pos": [1, 2, 3]}
                got = construction_boundary_actions(
                    [_construction_citizen(job=job)],
                    [{"id": 99, "type": job_type, "pos": [1, 2, 3],
                      "suspend": False}, _construction_job()],
                    [_craftsdwarf_workshop()])
                self.assertEqual(got, [], job_type)

    def test_no_suspend_when_construction_suspended_by_game(self):
        # A suspended construction never runs until resumed —
        # suspending the dwarf's job cannot help it.
        got = self._live(jobs=[_pickup_job(),
                               _construction_job(suspend=True)])
        self.assertEqual(got, [])

    def test_no_suspend_when_construction_has_worker(self):
        # Another dwarf is already working the construction job:
        # it is in progress, however old it is.
        worker = _construction_citizen(
            uid=5074, name="Builder", labors=("MASON",),
            job={"type": "ConstructBuilding", "id": 6001,
                 "pos": [106, 106, 175]})
        got = construction_boundary_actions(
            [_construction_citizen(job=_pickup()), worker],
            [_pickup_job(), _construction_job()],
            [_craftsdwarf_workshop()])
        self.assertEqual(got, [])

    def test_no_suspend_when_job_pos_matches_no_workshop(self):
        # The construction job's pos is not a Workshop center:
        # an orphaned job is not a workshop to build.
        got = self._live(
            jobs=[_pickup_job(),
                  _construction_job(pos=(50, 50, 175))])
        self.assertEqual(got, [])

    def test_no_suspend_when_buildings_missing(self):
        # A missing buildings section reads as no corroborated
        # construction — the rule stays silent on unknown state.
        got = construction_boundary_actions(
            [_construction_citizen(job=_pickup())],
            [_pickup_job(), _construction_job()], None)
        self.assertEqual(got, [])

    def test_no_suspend_for_insane_citizen(self):
        # An insane dwarf will not construct (VG-14).
        got = self._live(citizen=_construction_citizen(
            job=_pickup(), mood=7, mood_name="Berserk"))
        self.assertEqual(got, [])

    def test_no_re_suspend_of_already_suspended_job(self):
        # Unit 5073 already has job 5754 suspended for the
        # construction, and his current job record (5756, the
        # next chain link) is ALREADY suspended — suspending
        # again is a no-op that would double-record. (VG-35: a
        # NEW unsuspended job IS re-suspended — see
        # test_vg35_live_shape_re_suspends_new_job below.)
        got = construction_boundary_actions(
            [_construction_citizen(job=_pickup(5756))],
            [_pickup_job(), _pickup_job(5756, suspend=True),
             _construction_job()],
            [_craftsdwarf_workshop()],
            construction_suspended={5073: 5754})
        self.assertEqual(got, [])

    def test_vg35_live_shape_re_suspends_new_job(self):
        # VG-35 live shape (2026-11-30 ~14:20 UTC): rule 1e2
        # suspended PickupEquipment #5830 (decision 1700, tick
        # 185032) and at the created boundary Logem took a NEW
        # PickupEquipment job #5846 instead of the construction
        # (#5828, suspend False). The old one-record map stayed
        # silent while #5846 ran; the fix suspends the new job
        # too. Both map shapes read: the legacy int and the
        # VG-35 set.
        for cmap in ({5073: 5830}, {5073: {5830}}):
            with self.subTest(cmap=cmap):
                got = construction_boundary_actions(
                    [_construction_citizen(job=_pickup(5846))],
                    [_pickup_job(5830, suspend=True),
                     _pickup_job(5846),
                     _construction_job(job_id=5828)],
                    [_craftsdwarf_workshop()],
                    construction_suspended=cmap)
                self.assertEqual(len(got), 1)
                self.assertEqual(got[0]["action"], "suspend_job")
                self.assertEqual(got[0]["kwargs"],
                                 {"job_id": 5846, "unit": 5073})
                self.assertEqual(got[0]["goal_key"],
                                 "needs:construction-suspend:5073")

    def test_re_suspension_accumulates_across_job_types(self):
        # The third boundary: two jobs already suspended, the
        # dwarf took a GatherPlants job next — it is suspended
        # too, and the set grows to three.
        got = construction_boundary_actions(
            [_construction_citizen(
                job={"type": "GatherPlants", "id": 5901,
                     "pos": [1, 2, 3]})],
            [_pickup_job(5830, suspend=True),
             _pickup_job(5846, suspend=True),
             {"id": 5901, "type": "GatherPlants",
              "pos": [1, 2, 3], "suspend": False},
             _construction_job(job_id=5828)],
            [_craftsdwarf_workshop()],
            construction_suspended={5073: {5830, 5846}})
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["action"], "suspend_job")
        self.assertEqual(got[0]["kwargs"],
                         {"job_id": 5901, "unit": 5073})

    def test_resume_all_suspended_jobs_when_construction_clears(
            self):
        # VG-35: no suspended job may be lost — when the
        # construction clears, EVERY suspended job gets its own
        # resume decision (one per job id, same goal key).
        got = construction_boundary_actions(
            [_construction_citizen(job=None)],
            [_pickup_job(5830, suspend=True),
             _pickup_job(5846, suspend=True)],
            [_craftsdwarf_workshop(stage=2)],
            construction_suspended={5073: {5830, 5846}})
        self.assertEqual(len(got), 2)
        self.assertTrue(all(d["action"] == "resume_job"
                            for d in got))
        self.assertEqual({d["kwargs"]["job_id"] for d in got},
                         {5830, 5846})
        self.assertTrue(all(d["kwargs"]["unit"] == 5073
                            for d in got))
        self.assertTrue(all(d["goal_key"]
                            == "needs:construction-resume:5073"
                            for d in got))

    def test_resume_skips_vanished_job_but_resumes_survivor(self):
        # One suspended job vanished (the Planner prunes it);
        # the survivor still gets its resume.
        got = construction_boundary_actions(
            [_construction_citizen(job=None)],
            [_pickup_job(5846, suspend=True)],
            [_craftsdwarf_workshop(stage=2)],
            construction_suspended={5073: {5830, 5846}})
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["action"], "resume_job")
        self.assertEqual(got[0]["kwargs"],
                         {"job_id": 5846, "unit": 5073})

    def test_malformed_construction_map_values(self):
        # VG-35 malformed-input table for the multi-job map: a
        # set with a bad member keeps the valid ids; an empty
        # set, None, or a non-dict value reads as no map, so the
        # rule fires normally on the live shape (fail open on
        # unknown MAP state — the map only ever suppresses a
        # suspend, never enables one the good state would not
        # fire); a list reads like a set.
        good_citizen = [_construction_citizen(job=_pickup())]
        good_jobs = [_pickup_job(), _construction_job()]
        good_buildings = [_craftsdwarf_workshop()]
        cleared_citizen = [_construction_citizen(job=None)]
        cleared_jobs = [_pickup_job(suspend=True)]
        cleared_buildings = [_craftsdwarf_workshop(stage=2)]
        # Valid ids survive a bad member: resume fires for 5754.
        got = construction_boundary_actions(
            cleared_citizen, cleared_jobs, cleared_buildings,
            construction_suspended={5073: {5754, "x"}})
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["kwargs"],
                         {"job_id": 5754, "unit": 5073})
        # A list value reads like a set.
        got = construction_boundary_actions(
            cleared_citizen, cleared_jobs, cleared_buildings,
            construction_suspended={5073: [5754]})
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["action"], "resume_job")
        # Empty set / None / non-dict value: no map, so the live
        # shape suspends normally.
        for cmap in ({5073: set()}, {5073: None}, {5073: {"x"}},
                     {"x": {5754}}):
            with self.subTest(cmap=cmap):
                got = construction_boundary_actions(
                    good_citizen, good_jobs, good_buildings,
                    construction_suspended=cmap)
                self.assertEqual(len(got), 1)
                self.assertEqual(got[0]["action"], "suspend_job")

    def test_pending_workshop_constructions(self):
        # The shared pending list rule 1e2 and the VG-35 gather
        # gate both read: unsuspended, unworked, at a Workshop
        # center. Worked / game-suspended / orphaned / malformed
        # jobs are out; a missing section reads as none.
        citizen = _construction_citizen(job=_pickup())
        workshop = _craftsdwarf_workshop()
        pending = pending_workshop_constructions(
            [citizen], [_pickup_job(), _construction_job()],
            [workshop])
        self.assertEqual([j["id"] for j in pending], [6001])
        worker = _construction_citizen(
            uid=5074, name="Builder", labors=("MASON",),
            job={"type": "ConstructBuilding", "id": 6001,
                 "pos": [106, 106, 175]})
        self.assertEqual(pending_workshop_constructions(
            [citizen, worker],
            [_pickup_job(), _construction_job()], [workshop]), [])
        self.assertEqual(pending_workshop_constructions(
            [citizen],
            [_pickup_job(), _construction_job(suspend=True)],
            [workshop]), [])
        self.assertEqual(pending_workshop_constructions(
            [citizen],
            [_pickup_job(),
             _construction_job(pos=(50, 50, 175))],
            [workshop]), [])
        for citizens, jobs, buildings in (
                (None, [_construction_job()], [workshop]),
                ([citizen], "jobs", [workshop]),
                ([citizen], [_construction_job()], None),
                ([citizen], [_construction_job()], "buildings"),
                ([citizen], [None, "nope"], [workshop])):
            with self.subTest(citizens=citizens, jobs=jobs,
                              buildings=buildings):
                self.assertEqual(pending_workshop_constructions(
                    citizens, jobs, buildings), [])

    def test_skips_eat_suspended_unit(self):
        # Rule 1e already suspended this dwarf's job for a meal:
        # the eat rule owns that suspension and its resume.
        got = self._live(eat_suspended={5073: 5754})
        self.assertEqual(got, [])

    def test_resume_when_construction_clears(self):
        # The construction job is gone (completed or cancelled)
        # and the suspended job still exists: resume it.
        got = construction_boundary_actions(
            [_construction_citizen(job=None)],
            [_pickup_job(suspend=True)],
            [_craftsdwarf_workshop(stage=2)],
            construction_suspended={5073: 5754})
        self.assertEqual(len(got), 1)
        d = got[0]
        self.assertEqual(d["action"], "resume_job")
        self.assertEqual(d["kwargs"],
                         {"job_id": 5754, "unit": 5073})
        self.assertEqual(d["priority"], 2)
        self.assertEqual(d["goal_key"],
                         "needs:construction-resume:5073")

    def test_no_resume_while_another_construction_pending(self):
        # One construction cleared, another is still pending
        # unworked: the dwarf is still needed on constructions.
        got = construction_boundary_actions(
            [_construction_citizen(job=None)],
            [_pickup_job(suspend=True), _construction_job()],
            [_craftsdwarf_workshop()],
            construction_suspended={5073: 5754})
        self.assertEqual(got, [])

    def test_no_resume_when_suspended_job_gone(self):
        # The suspended job vanished: the Planner prunes the
        # record instead of resuming a job that is not there.
        got = construction_boundary_actions(
            [_construction_citizen(job=None)],
            [_construction_job()],
            [_craftsdwarf_workshop()],
            construction_suspended={5073: 5754})
        self.assertEqual(got, [])

    def test_no_resume_without_map(self):
        # Without the Planner's record, decide() cannot tell our
        # suspension from the game's — no resume decision.
        got = construction_boundary_actions(
            [_construction_citizen(job=None)],
            [_pickup_job(suspend=True)],
            [_craftsdwarf_workshop(stage=2)])
        self.assertEqual(got, [])

    def test_malformed_input_table(self):
        # Malformed citizens / jobs / buildings never raise and
        # never suspend: every bad shape reads as "no construction
        # to suspend for". A malformed MAP reads as no map, so the
        # rule fires normally on the good state (the live shape) —
        # the map only ever suppresses, never enables.
        good_citizen = [_construction_citizen(job=_pickup())]
        good_jobs = [_pickup_job(), _construction_job()]
        good_buildings = [_craftsdwarf_workshop()]
        cases = [
            (None, good_jobs, good_buildings),
            ("state", good_jobs, good_buildings),
            ([], good_jobs, good_buildings),
            ([None, "nope", {"id": "x"}], good_jobs,
             good_buildings),
            (good_citizen, "jobs", good_buildings),
            (good_citizen, [None, "nope", {"id": 1}],
             good_buildings),
            (good_citizen, good_jobs, None),
            (good_citizen, good_jobs, "buildings"),
            (good_citizen, good_jobs,
             [None, "nope", {"id": 1}]),
        ]
        for citizens, jobs, buildings in cases:
            with self.subTest(citizens=citizens, jobs=jobs,
                              buildings=buildings):
                self.assertEqual(construction_boundary_actions(
                    citizens, jobs, buildings), [])
        for cmap, emap in (("nope", {}), ({5073: "x"}, {}),
                           ({"x": 5754}, {}), ({}, "nope"),
                           ({}, {5073: "x"})):
            with self.subTest(cmap=cmap, emap=emap):
                got = construction_boundary_actions(
                    good_citizen, good_jobs, good_buildings,
                    construction_suspended=cmap,
                    eat_suspended=emap)
                self.assertEqual(len(got), 1)
                self.assertEqual(got[0]["action"], "suspend_job")

    def test_no_construction_labor_set_survives(self):
        # VG-55 removed the planner-side set with the premise
        # it encoded: no CONSTRUCTION_LABORS name may survive
        # in survival.py (the action-side map
        # CONSTRUCTION_LABOR_BY_ITEM_TYPE is kept for the
        # stress-relief labor-enable steps only).
        self.assertFalse(
            hasattr(survival_mod, "CONSTRUCTION_LABORS"))

    def test_eat_rule_skips_construction_suspended_unit(self):
        # VG-34 cross-rule: a dwarf suspended for a construction
        # is not re-suspended by the eat rule, and the eat rule
        # never resumes him (the construction rule owns it).
        # VG-35: the construction map's value is a set (or a
        # list) of job ids now — the skip reads any non-empty
        # set, not just the legacy int.
        for other in ({1: 5754}, {1: {5754}}, {1: [5754]},
                      {1: {5754, 5846}}):
            with self.subTest(other=other):
                self.assertEqual(eat_boundary_actions(
                    [_eat_citizen(hunger=35000, job=_pickup())],
                    [_pickup_job()], eat_now=329,
                    other_suspended=other), [])
        # An empty set reads as no map: the eat rule fires.
        self.assertEqual(len(eat_boundary_actions(
            [_eat_citizen(hunger=35000, job=_pickup())],
            [_pickup_job()], eat_now=329,
            other_suspended={1: set()})), 1)


# ----------------------------------------------------------------------
# Survival escalation (2026-12-04): the P0 surfacing + the ladder's
# pure helpers. The ladder itself (Planner.tick injection) is
# covered in tests/test_planner.py::TestSurvivalEscalationTick.
# ----------------------------------------------------------------------

def _dying_citizen(uid=1, name="Fikod", thirst=1000, hunger=1000,
                   mood=0, mood_name="none"):
    return {"id": uid, "name": name,
            "counters": {"thirst": thirst, "hunger": hunger},
            "mood": mood, "mood_name": mood_name}


def _stuck_citizen(uid=8172, name="Mafol", hunger=41797,
                   job_type="GatherPlants", job_id=13707,
                   mood=0, mood_name="none"):
    citizen = _dying_citizen(uid=uid, name=name, hunger=hunger,
                             mood=mood, mood_name=mood_name)
    citizen["job"] = {"type": job_type, "id": job_id,
                      "pos": [1, 2, 3]}
    return citizen


def _stuck_jobs(*rows):
    # rows: (job_id, suspend flag) for the world jobs list.
    return [{"id": jid, "type": "GatherPlants", "suspend": susp,
             "pos": [1, 2, 3]} for jid, susp in rows]


def _block_summary(drink=85, eat_now=40, citizens=2, citizen_list=None):
    return {"drink": drink, "eat_now": eat_now, "citizens": citizens,
            "citizen_list": (citizen_list if citizen_list is not None
                             else [_dying_citizen(uid=1),
                                    _dying_citizen(uid=2,
                                                   name="Catten")]),
            "has_stocks": True}


class TestDyingCitizens(unittest.TestCase):
    def test_thirst_line_fires(self):
        rows = dying_citizens([_dying_citizen(thirst=30000)])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["thirst"], 30000)
        self.assertEqual(rows[0]["name"], "Fikod")
        self.assertFalse(rows[0]["insane"])

    def test_below_the_lines_is_not_dying(self):
        self.assertEqual(
            dying_citizens([_dying_citizen(thirst=29999,
                                           hunger=49999)]), [])

    def test_hunger_line_fires(self):
        rows = dying_citizens([_dying_citizen(hunger=50000)])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["hunger"], 50000)

    def test_insane_is_flagged(self):
        rows = dying_citizens(
            [_dying_citizen(thirst=40000, mood=6,
                            mood_name="Raving")])
        self.assertTrue(rows[0]["insane"])

    def test_malformed_abstains(self):
        for bad in (None, "x", [None, {"id": 1}],
                    [_dying_citizen(thirst="high")],
                    [{"id": 1, "counters": {"thirst": True}}]):
            with self.subTest(bad=bad):
                self.assertEqual(dying_citizens(bad), [])


class TestEscalationCandidates(unittest.TestCase):
    def test_planner_survival_keys_are_candidates(self):
        # The two sets must agree: every survival goal key the
        # rule engine can emit is a step the ladder may take
        # over, or the ladder silently skips the need.
        for key in planner_mod._SURVIVAL_GOAL_KEYS:
            with self.subTest(key=key):
                self.assertTrue(is_escalation_candidate(
                    {"goal_key": key}))

    def test_chain_keys_are_candidates(self):
        for key in ("drink:still", "drink:still2", "drink:barrels",
                    "labor:HERBALIST:7", "labor:PLANT:7",
                    "labor:BREWER:7", "labor:COOK:7",
                    "needs:eat-suspend:5", "needs:eat-resume:5"):
            with self.subTest(key=key):
                self.assertTrue(is_escalation_candidate(
                    {"goal_key": key}))

    def test_log_only_keys_are_not_candidates(self):
        for key in ("survival:last-dwarf-insane",
                    "drink:gather:held", "food:gather:held",
                    "needs:distress", "needs:no-able-worker",
                    "threat:hold", "labor:MINE:7"):
            with self.subTest(key=key):
                self.assertFalse(is_escalation_candidate(
                    {"goal_key": key}))

    def test_malformed_is_not_a_candidate(self):
        for bad in (None, {}, {"goal_key": None},
                    {"goal_key": 7}, {"goal_key": ""}):
            with self.subTest(bad=bad):
                self.assertFalse(is_escalation_candidate(bad))


class TestModelSurvivalFamilies(unittest.TestCase):
    def test_brew_cook_gather(self):
        self.assertEqual(model_survival_families([
            {"action": "queue_job",
             "kwargs": {"job": "brew"}, "goal_key": "model:x"}]),
            {"drink"})
        # A model cook counts only through a manager order: a
        # direct queue_job cook produces nothing (live
        # 2026-12-04), so it must not stand the ladder down.
        self.assertEqual(model_survival_families([
            {"action": "queue_job",
             "kwargs": {"job": "cook"}, "goal_key": "model:x"}]),
            set())
        self.assertEqual(model_survival_families([
            {"action": "manager_order_create",
             "kwargs": {"job_type": "PrepareMeal"},
             "goal_key": "model:x"}]),
            {"food"})
        self.assertEqual(model_survival_families([
            {"action": "designate_gather", "kwargs": {},
             "goal_key": "model:x"}]), {"both"})

    def test_builds_and_labors(self):
        self.assertEqual(model_survival_families([
            {"action": "build_workshop",
             "kwargs": {"kind": "Still"}, "goal_key": "m"}]),
            {"drink"})
        self.assertEqual(model_survival_families([
            {"action": "build_workshop",
             "kwargs": {"kind": "kitchen"}, "goal_key": "m"}]),
            {"food"})
        self.assertEqual(model_survival_families([
            {"action": "labor_toggle",
             "kwargs": {"labor": "HERBALIST"}, "goal_key": "m"}]),
            {"both"})
        self.assertEqual(model_survival_families([
            {"action": "labor_toggle",
             "kwargs": {"labor": "BREWER"}, "goal_key": "m"}]),
            {"drink"})

    def test_eat_suspend_counts_only_when_named(self):
        # Hunger-preemption: the boundary step credits its own
        # "eat" family, not food supply — cooking/gathering
        # must not reset the eat-suspend ladder counter (live
        # decisions 698-701).
        self.assertEqual(model_survival_families([
            {"action": "suspend_job", "kwargs": {},
             "goal_key": "needs:eat-suspend:5"}]), {"eat"})
        # A bare suspend (no eat key) is ambiguous: not credited.
        self.assertEqual(model_survival_families([
            {"action": "suspend_job", "kwargs": {},
             "goal_key": "model:x"}]), set())

    def test_non_survival_actions_address_nothing(self):
        self.assertEqual(model_survival_families([
            {"action": "set_kitchen_exclusion", "kwargs": {},
             "goal_key": "kitchen:cook:PLUMP"},
            {"action": "designate_dig", "kwargs": {},
             "goal_key": "model:y"},
            {"action": "log", "kwargs": {}, "goal_key": "m"}]),
            set())
        self.assertEqual(model_survival_families(None), set())
        self.assertEqual(model_survival_families("x"), set())

    def test_rule_family_and_addressed(self):
        self.assertEqual(rule_survival_family("drink:brew"),
                         "drink")
        self.assertEqual(rule_survival_family("food:cook:trend"),
                         "food")
        self.assertEqual(rule_survival_family("labor:HERBALIST:7"),
                         "both")
        self.assertEqual(rule_survival_family("labor:BREWER:7"),
                         "drink")
        self.assertEqual(rule_survival_family("needs:eat-suspend:5"),
                         "eat")
        self.assertEqual(
            rule_survival_family("needs:drink-suspend:5"),
            "thirst")
        self.assertFalse(family_addressed("eat", {"food", "both"}))
        self.assertFalse(
            family_addressed("thirst", {"drink", "both"}))
        self.assertIsNone(rule_survival_family("threat:hold"))
        self.assertIsNone(rule_survival_family(None))
        self.assertTrue(family_addressed("drink", {"drink"}))
        self.assertTrue(family_addressed("drink", {"both"}))
        self.assertTrue(family_addressed("both", {"food"}))
        self.assertFalse(family_addressed("drink", {"food"}))
        self.assertFalse(family_addressed(None, {"drink"}))
        self.assertFalse(family_addressed("drink", set()))


class TestSurvivalImmediate(unittest.TestCase):
    def test_dying_lines_are_immediate(self):
        self.assertTrue(survival_immediate(
            [_dying_citizen(thirst=50000)], {}))
        self.assertTrue(survival_immediate(
            [_dying_citizen(hunger=50000)], {}))
        # Past distress but below the dying line: not immediate.
        self.assertFalse(survival_immediate(
            [_dying_citizen(thirst=30000)], {}))
        self.assertFalse(survival_immediate(
            [_dying_citizen(hunger=49999)], {}))

    def test_recent_death_is_immediate(self):
        self.assertTrue(survival_immediate(
            [], {"thirst": 1, "hunger": 0}))
        self.assertTrue(survival_immediate(
            [], {"thirst": 0, "hunger": 2}))
        self.assertFalse(survival_immediate(
            [], {"thirst": 0, "hunger": 0}))
        self.assertFalse(survival_immediate([], {}))
        self.assertFalse(survival_immediate(None, None))


class TestStuckHungryCitizens(unittest.TestCase):
    # The block-rung decision (2026-12-05): the block names the
    # rung's FULL trigger (past 30,000 AND mid-suspendable long
    # job), never the bare hunger line — every dwarf spends ~24%
    # of each meal cycle above 30,000 while healthy.
    def test_fires_on_the_rung_trigger(self):
        rows = stuck_hungry_citizens(
            [_stuck_citizen()], _stuck_jobs((13707, False)), 40)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0], {"id": 8172, "name": "Mafol",
                                   "hunger": 41797,
                                   "job_type": "GatherPlants",
                                   "job_id": 13707})

    def test_below_the_rung_line_is_not_stuck(self):
        self.assertEqual(stuck_hungry_citizens(
            [_stuck_citizen(hunger=29999)],
            _stuck_jobs((13707, False)), 40), [])

    def test_idle_dwarf_is_not_stuck(self):
        citizen = _dying_citizen(uid=8172, name="Mafol",
                                 hunger=41797)
        self.assertEqual(stuck_hungry_citizens(
            [citizen], _stuck_jobs((13707, False)), 40), [])

    def test_already_suspended_job_is_not_stuck(self):
        self.assertEqual(stuck_hungry_citizens(
            [_stuck_citizen()], _stuck_jobs((13707, True)), 40),
            [])

    def test_no_food_in_stock_is_not_stuck(self):
        self.assertEqual(stuck_hungry_citizens(
            [_stuck_citizen()], _stuck_jobs((13707, False)), 0),
            [])
        self.assertEqual(stuck_hungry_citizens(
            [_stuck_citizen()], _stuck_jobs((13707, False)), None),
            [])

    def test_insane_dwarf_is_not_stuck(self):
        # VG-14: an insane dwarf will not eat, so suspending
        # gains no meal.
        self.assertEqual(stuck_hungry_citizens(
            [_stuck_citizen(mood=6, mood_name="Raving")],
            _stuck_jobs((13707, False)), 40), [])

    def test_short_and_need_and_hospital_jobs_are_not_stuck(self):
        for job_type in ("Dig", "Eat", "Drink", "Sleep",
                         "GiveWater", "RecoverWounded"):
            with self.subTest(job_type=job_type):
                self.assertEqual(stuck_hungry_citizens(
                    [_stuck_citizen(job_type=job_type)],
                    _stuck_jobs((13707, False)), 40), [])

    def test_unreadable_jobs_list_still_fires(self):
        # The suspend flag is a second source: an unreadable jobs
        # list reads as "not suspended" (the rule fires the same
        # way when jobs is not a list), never as a hidden stuck
        # dwarf.
        self.assertEqual(len(stuck_hungry_citizens(
            [_stuck_citizen()], "x", 40)), 1)
        self.assertEqual(len(stuck_hungry_citizens(
            [_stuck_citizen()], [], 40)), 1)

    def test_malformed_abstains(self):
        for citizens, jobs, eat_now in (
                (None, [], 40), ("x", [], 40),
                ([None, {"id": 1}], [], 40),
                ([_stuck_citizen(hunger="high")], [], 40),
                ([_stuck_citizen(job_id="13707")], [], 40)):
            with self.subTest(citizens=citizens, jobs=jobs):
                self.assertEqual(
                    stuck_hungry_citizens(citizens, jobs, eat_now),
                    [])


class TestSurvivalBlock(unittest.TestCase):
    def test_healthy_is_no_block(self):
        self.assertIsNone(survival_block_text(
            _block_summary(), {}, [], {}, "Suggested action: none"))

    def test_drink_critical_block_names_action(self):
        text = survival_block_text(
            _block_summary(drink=4), {}, [],
            {"thirst": 0, "hunger": 0},
            "Suggested action: queue_job brew at Still bldg_10")
        self.assertIn("SURVIVAL — ACT FIRST", text)
        self.assertIn("Drink is CRITICAL: 4u left.", text)
        self.assertIn("DO THIS FIRST: Suggested action: queue_job "
                      "brew at Still bldg_10", text)

    def test_dying_dwarf_is_named_with_counter(self):
        text = survival_block_text(
            _block_summary(citizen_list=[
                _dying_citizen(thirst=40000),
                _dying_citizen(uid=2, name="Catten")]),
            {}, [{"id": 1, "name": "Fikod", "kinds": ["thirsty"]}],
            {"thirst": 0, "hunger": 0}, None)
        self.assertIn("Fikod is dying of thirst (thirst 40000)",
                      text)
        self.assertIn("he will drink if drink is in stock", text)
        self.assertIn("no survival action was suggested", text)

    def test_insane_dwarf_block_says_brewing_will_not_save_him(self):
        # The Fikod correction: the block must never claim a
        # brew saves an insane dwarf, and must never misread
        # his death as a supply failure.
        text = survival_block_text(
            _block_summary(citizen_list=[
                _dying_citizen(thirst=65190, mood=6,
                               mood_name="Raving"),
                _dying_citizen(uid=2, name="Catten")]),
            {}, [], {"thirst": 0, "hunger": 0}, None)
        self.assertIn("Fikod is dying of thirst (thirst 65190)",
                      text)
        self.assertIn("insane dwarves do not drink reliably", text)
        self.assertIn("brewing will not save him", text)

    def test_last_dwarf_insane_names_the_slab_route(self):
        text = survival_block_text(
            _block_summary(drink=2, citizens=1, citizen_list=[
                _dying_citizen(thirst=40000, mood=6,
                               mood_name="Raving")]),
            {}, [], {"thirst": 0, "hunger": 0},
            "Suggested action: queue_job brew at Still bldg_10")
        self.assertIn("last living citizen and insane", text)
        self.assertIn("memorial slabs", text)
        self.assertNotIn("DO THIS FIRST: Suggested action", text)

    def test_last_dwarf_insane_not_yet_dying_names_slab_too(self):
        # Rule 1d2, not the dying line: a single insane dwarf
        # with drink critical but counters still low must not
        # get a "brew" demand — no supply step can save him.
        text = survival_block_text(
            _block_summary(drink=0, citizens=1, citizen_list=[
                _dying_citizen(thirst=1000, hunger=1000, mood=6,
                               mood_name="Raving")]),
            {}, [], {"thirst": 0, "hunger": 0},
            "Suggested action: queue_job brew at Still bldg_10")
        self.assertIn("last living citizen and insane", text)
        self.assertIn("memorial slabs", text)
        self.assertNotIn("Drink is CRITICAL", text)
        self.assertNotIn("DO THIS FIRST: Suggested action", text)

    def test_trend_and_death_lines(self):
        text = survival_block_text(
            _block_summary(),
            {"drink": {"level": 30, "burn_rate": 5.0,
                       "days_left": 6.0}},
            [], {"thirst": 1, "hunger": 0}, None)
        self.assertIn("Drink runs out in 6.0 days", text)
        self.assertIn("died of thirst recently", text)
        self.assertIn("Store diagnosis", text)

    def test_stuck_hungry_names_the_suspend_step(self):
        summary = _block_summary(citizen_list=[_stuck_citizen()])
        summary["jobs"] = _stuck_jobs((13707, False))
        text = survival_block_text(summary, {}, [], {}, None)
        self.assertIn("SURVIVAL — ACT FIRST", text)
        self.assertIn(
            "Mafol is hungry (hunger 41797) and stuck "
            "mid-GatherPlants job 13707", text)
        self.assertIn(
            "suspend the job (action suspend_job, job_id 13707, "
            "unit 8172) so he can eat (40 edible units in stock)",
            text)
        self.assertIn(
            "DO THIS FIRST: action suspend_job, job_id 13707, "
            "unit 8172 — suspend Mafol's GatherPlants job 13707 "
            "so he can eat.", text)
        self.assertNotIn("is starving", text)
        self.assertNotIn("no survival action was suggested", text)

    def test_stuck_hungry_plus_dying_keeps_the_suggestion(self):
        # A dying dwarf outranks the stuck one: the assembler's
        # suggestion (built for the dying case) stays the
        # DO THIS FIRST, and both lines are named.
        summary = _block_summary(citizen_list=[
            _stuck_citizen(),
            _dying_citizen(uid=2, name="Catten", thirst=40000)])
        summary["jobs"] = _stuck_jobs((13707, False))
        text = survival_block_text(
            summary, {}, [], {"thirst": 0, "hunger": 0},
            "Suggested action: queue_job brew at Still bldg_10")
        self.assertIn("Catten is dying of thirst (thirst 40000)",
                      text)
        self.assertIn("Mafol is hungry (hunger 41797)", text)
        self.assertIn("DO THIS FIRST: Suggested action: queue_job "
                      "brew at Still bldg_10", text)

    def test_stuck_hungry_caps_at_three_names(self):
        citizens = [_stuck_citizen(uid=8172 + i,
                                   name=f"Dwarf{i}",
                                   hunger=35000 + i,
                                   job_id=13707 + i)
                    for i in range(4)]
        summary = _block_summary(citizen_list=citizens)
        summary["jobs"] = _stuck_jobs(*[(13707 + i, False)
                                        for i in range(4)])
        text = survival_block_text(summary, {}, [], {}, None)
        self.assertIn("Dwarf0 is hungry (hunger 35000)", text)
        self.assertIn("Dwarf2 is hungry (hunger 35002)", text)
        self.assertNotIn("Dwarf3 is hungry", text)
        self.assertIn("+1 more dwarves hungry and stuck mid-job",
                      text)

    def test_healthy_hunger_below_the_rung_is_no_block(self):
        # The anti-crying-wolf case: a dwarf at 29,999 mid-job
        # (and a dwarf at 35,000 idle) must not summon the block.
        summary = _block_summary(citizen_list=[
            _stuck_citizen(hunger=29999),
            _dying_citizen(uid=2, name="Catten", hunger=35000)])
        summary["jobs"] = _stuck_jobs((13707, False))
        self.assertIsNone(survival_block_text(
            summary, {}, [], {}, None))

    def test_starving_line_still_says_starving(self):
        text = survival_block_text(
            _block_summary(citizen_list=[
                _dying_citizen(hunger=50000)]),
            {}, [], {"thirst": 0, "hunger": 0}, None)
        self.assertIn("Fikod is starving (hunger 50000)", text)
        self.assertIn("he will eat if food is in stock", text)

    def test_malformed_abstains(self):
        for summary in (None, {}, "x", {"drink": "low"}):
            with self.subTest(summary=summary):
                self.assertIsNone(survival_block_text(
                    summary, {}, [], {}, None))


if __name__ == "__main__":
    unittest.main()
