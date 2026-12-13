"""Outcome verification + route escalation tests (2026-12-12).

Live-grounded in proof/food-chain/PROOF.md: Zokunthob gather /
cook / brew ok=1 for ~200k ticks while edible stock never moved
(edible 0, drink falling, PrepareMeal orders pending, brew
cancelled on a brew-forbidden RYE stack). ok meant jobs spawned,
never yield, and repetition produced journal rows, not
escalation. These tests pin: an executed survival action records
an expected metric movement, later collects verify or fail it,
a failed route is not repeated, and the planner escalates to
the next available route or journals one blocked diagnosis
naming the missing routes.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import outcome  # noqa: E402
from dfagent_harness.actions import ActionResult  # noqa: E402
from dfagent_harness.outcome import OutcomeTracker  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    Decision, Journal, Planner)
from test_planner import _add_building, load_state  # noqa: E402


def _metrics(**kw):
    base = {"eat_now": 0, "drink": 0, "meals": 0,
            "brewable_units": 0, "butcher_shops": 0,
            "farm_plots": 0}
    base.update(kw)
    return base


class TestClassifyAndMetrics(unittest.TestCase):
    def test_classify_routes(self):
        self.assertEqual(outcome.classify(
            "designate_gather", {"box": [1] * 6}, "food:gather"),
            ("food", "gather"))
        self.assertEqual(outcome.classify(
            "designate_gather", {}, "drink:gather:trend"),
            ("drink", "gather"))
        self.assertEqual(outcome.classify(
            "task:gather", {}, ""), ("food", "gather"))
        self.assertEqual(outcome.classify(
            "manager_order_create", {"job_type": "PrepareMeal"},
            "food:cook"), ("food", "cook"))
        self.assertEqual(outcome.classify(
            "queue_job", {"job": "brew"}, "drink:brew"),
            ("drink", "brew"))
        self.assertEqual(outcome.classify(
            "build_workshop", {"kind": "butcher"}, ""),
            ("food", "butcher"))
        self.assertEqual(outcome.classify(
            "build_farm_plot", {}, "outcome:food:farm"),
            ("food", "farm"))
        # task:farm is the farm route too: unclassified, its 34
        # failed proposals on Zokunthob never met a route ban.
        self.assertEqual(outcome.classify(
            "task:farm", {"count": 1}, "food:farm"),
            ("food", "farm"))

    def test_classify_malformed_never_raises(self):
        for args in [(None, None, None), (42, "x", []),
                     ("queue_job", None, None),
                     ("manager_order_create", {"job_type": 7}, ""),
                     ("", {}, "")]:
            self.assertIsNone(outcome.classify(*args))

    def test_metric_values_unknown_never_zero(self):
        m = outcome.metric_values({})
        self.assertTrue(all(v is None for v in m.values()))
        m = outcome.metric_values(None)
        self.assertTrue(all(v is None for v in m.values()))
        m = outcome.metric_values({
            "has_stocks": True, "has_items": True,
            "has_buildings": True, "eat_now": True, "drink": 7,
            "items_by_type": {"FOOD": 3},
            "by_material": [
                {"type": "PLANT", "brewable": True, "units": 5},
                {"type": "PLANT", "brewable": True, "units": 2,
                 "brew_excluded": True},
                {"type": "PLANT", "brewable": False, "units": 9},
                None, {"type": "PLANT", "brewable": True,
                       "units": "x"}],
            "buildings": [
                {"type": "Workshop", "subtype": "Butchers"},
                {"type": "FarmPlot"}, {"type": "FarmPlot"},
                "junk"]})
        self.assertIsNone(m["eat_now"])  # bool is not an int
        self.assertEqual(m["drink"], 7)
        self.assertEqual(m["meals"], 3)
        self.assertEqual(m["brewable_units"], 5)
        self.assertEqual(m["butcher_shops"], 1)
        self.assertEqual(m["farm_plots"], 2)


class TestTracker(unittest.TestCase):
    def test_verified_on_peak_rise(self):
        tr = OutcomeTracker()
        exp = tr.record("designate_gather", {}, "food:gather",
                        _metrics(eat_now=0), 1000)
        self.assertIsNotNone(exp)
        # Yield appears then gets eaten before the deadline:
        # peak proves the route worked.
        v = tr.observe(_metrics(eat_now=6), 2000)
        self.assertEqual([x.outcome for x in v], ["verified"])
        self.assertEqual(tr.pending(), [])

    def test_failed_after_window_and_banned(self):
        tr = OutcomeTracker()
        tr.record("designate_gather", {}, "food:gather",
                  _metrics(eat_now=0), 1000)
        self.assertEqual(tr.observe(_metrics(eat_now=0), 2000),
                         [])
        v = tr.observe(_metrics(eat_now=0),
                       1000 + outcome.ROUTE_WINDOWS["gather"])
        self.assertEqual([x.outcome for x in v], ["failed"])
        self.assertTrue(tr.is_failed(
            "food", "gather", 1000 + outcome.ROUTE_WINDOWS["gather"]))
        # Ban is bounded: two windows later the route is back.
        later = 1000 + 3 * outcome.ROUTE_WINDOWS["gather"]
        tr.observe(_metrics(eat_now=0), later)
        self.assertFalse(tr.is_failed("food", "gather", later))

    def test_repeat_ok_does_not_extend_deadline(self):
        tr = OutcomeTracker()
        first = tr.record("queue_job", {"job": "brew"},
                          "drink:brew", _metrics(drink=2), 0)
        again = tr.record("queue_job", {"job": "brew"},
                          "drink:brew", _metrics(drink=2), 5000)
        self.assertIsNone(again)
        self.assertEqual(tr.pending()[0].deadline, first.deadline)
        v = tr.observe(_metrics(drink=2), first.deadline)
        self.assertEqual([x.outcome for x in v], ["failed"])

    def test_unknown_metric_never_fails(self):
        tr = OutcomeTracker()
        tr.record("designate_gather", {}, "food:gather",
                  _metrics(eat_now=0), 0)
        unknown = _metrics(eat_now=None)
        self.assertEqual(tr.observe(
            unknown, outcome.ROUTE_WINDOWS["gather"] + 1), [])
        self.assertFalse(tr.is_failed(
            "food", "gather", outcome.ROUTE_WINDOWS["gather"] + 1))
        v = tr.observe(unknown,
                       2 * outcome.ROUTE_WINDOWS["gather"] + 1)
        self.assertEqual([x.outcome for x in v], ["dropped"])

    def test_unknown_baseline_records_nothing(self):
        tr = OutcomeTracker()
        self.assertIsNone(tr.record(
            "designate_gather", {}, "food:gather",
            _metrics(eat_now=None), 0))
        self.assertIsNone(tr.record(
            "designate_gather", {}, "food:gather",
            _metrics(), "not-a-tick"))
        self.assertIsNone(tr.record(
            "designate_gather", {}, "food:gather", None, 0))

    def test_rewind_drops_expectation(self):
        tr = OutcomeTracker()
        tr.record("designate_gather", {}, "food:gather",
                  _metrics(eat_now=0), 100000)
        v = tr.observe(_metrics(eat_now=0), 50000)
        self.assertEqual([x.outcome for x in v], ["dropped"])
        self.assertFalse(tr.is_failed("food", "gather", 50000))

    def test_clear_need(self):
        tr = OutcomeTracker()
        tr.record("designate_gather", {}, "food:gather",
                  _metrics(eat_now=0), 0)
        tr.observe(_metrics(eat_now=0),
                   outcome.ROUTE_WINDOWS["gather"])
        self.assertTrue(tr.failed_routes(
            "food", outcome.ROUTE_WINDOWS["gather"]))
        tr.clear_need("food")
        self.assertEqual(tr.failed_routes(
            "food", outcome.ROUTE_WINDOWS["gather"]), {})


def _starving_state(tick_offset=0):
    """Fixture state mutated to the Zokunthob shape: edible 0,
    a kitchen with cookable stock, livestock present."""
    state = load_state()
    state["status"]["year_tick"] += tick_offset
    state["stocks"]["edible_raw_units"] = 0
    state["stocks"]["drink_units"] = 40
    state["stocks"]["cookable_stacks"] = 4
    state["stocks"]["raw_food_stacks"] = 4
    state["stocks"]["food_stacks"] = 4
    state["stocks"]["by_material"] = []
    state["units"]["livestock"] = [
        {"id": 1, "race": "YAK"}, {"id": 2, "race": "SHEEP"}]
    _add_building(state, "Workshop", subtype="Kitchen", bid=50)
    return state


def _gather_decision():
    return Decision(2, "needs", "gather plants for food",
                    "edible food 0u (critical)",
                    "designate_gather",
                    {"box": [10, 10, 42, 20, 20, 42]},
                    goal_key="food:gather")


class TestPlannerEscalation(unittest.TestCase):
    def _planner(self, tmp):
        journal = Journal(Path(tmp) / "j.db")
        return journal, Planner(client=object(), journal=journal,
                                backoff_s=0.0)

    def _ok(self, action):
        return ActionResult(ok=True, action=action, reason="ok")

    def test_failing_gather_escalates_to_cook_not_repeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(tmp)
            state = _starving_state()
            with mock.patch(
                    "dfagent_harness.planner.decide",
                    return_value=[_gather_decision()]), \
                    mock.patch(
                        "dfagent_harness.planner.act",
                        side_effect=lambda c, a, **kw:
                        self._ok(a)):
                records = planner.tick(
                    state, manager=True,
                    gather_box=(10, 10, 42, 20, 20, 42))
                self.assertEqual(records[0]["status"], "executed")
                kinds = [e["kind"] for e in
                         journal.recent_events(limit=50)]
                self.assertIn("outcome_expected", kinds)
                # Window expires, edible still 0: the rule
                # proposes gather again — it must be dropped and
                # cook injected instead.
                state2 = _starving_state(
                    outcome.ROUTE_WINDOWS["gather"] + 10)
                records = planner.tick(
                    state2, manager=True,
                    gather_box=(10, 10, 42, 20, 20, 42))
            actions = [(r["action"], r["goal_key"])
                       for r in records]
            self.assertNotIn(
                ("designate_gather", "food:gather"), actions)
            self.assertIn(
                ("manager_order_create", "outcome:food:cook"),
                actions)
            kinds = [e["kind"] for e in
                     journal.recent_events(limit=50)]
            self.assertIn("outcome_failed", kinds)
            self.assertIn("outcome_escalated", kinds)
            journal.close()

    def test_succeeding_gather_verifies_no_escalation(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(tmp)
            with mock.patch(
                    "dfagent_harness.planner.decide",
                    return_value=[_gather_decision()]), \
                    mock.patch(
                        "dfagent_harness.planner.act",
                        side_effect=lambda c, a, **kw:
                        self._ok(a)):
                planner.tick(_starving_state(), manager=True,
                             gather_box=(10, 10, 42, 20, 20, 42))
                state2 = _starving_state(1000)
                state2["stocks"]["edible_raw_units"] = 9
                records = planner.tick(
                    state2, manager=True,
                    gather_box=(10, 10, 42, 20, 20, 42))
            kinds = [e["kind"] for e in
                     journal.recent_events(limit=50)]
            self.assertIn("outcome_verified", kinds)
            self.assertNotIn("outcome_failed", kinds)
            self.assertFalse(any(
                r["goal_key"].startswith("outcome:")
                for r in records))
            journal.close()

    def test_no_route_available_blocked_diagnosis_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(tmp)
            state = _starving_state()
            # No kitchen stock to cook, no livestock, no sites:
            # every escalation route is missing.
            state["stocks"]["cookable_stacks"] = 0
            state["stocks"]["raw_food_stacks"] = 0
            state["units"]["livestock"] = []
            state["stocks"]["seeds_units"] = 0
            with mock.patch(
                    "dfagent_harness.planner.decide",
                    return_value=[_gather_decision()]), \
                    mock.patch(
                        "dfagent_harness.planner.act",
                        side_effect=lambda c, a, **kw:
                        self._ok(a)):
                planner.tick(state, manager=True,
                             gather_box=(10, 10, 42, 20, 20, 42))
                for offset in (
                        outcome.ROUTE_WINDOWS["gather"] + 10,
                        outcome.ROUTE_WINDOWS["gather"] + 20):
                    state2 = _starving_state(offset)
                    state2["stocks"]["cookable_stacks"] = 0
                    state2["stocks"]["raw_food_stacks"] = 0
                    state2["units"]["livestock"] = []
                    state2["stocks"]["seeds_units"] = 0
                    records = planner.tick(
                        state2, manager=True,
                        gather_box=(10, 10, 42, 20, 20, 42))
            blocked = [r for r in records
                       if r["goal_key"] == "outcome:food:blocked"]
            # Second tick in the episode: diagnosis not repeated.
            self.assertEqual(blocked, [])
            events = [e for e in journal.recent_events(limit=50)
                      if e["kind"] == "outcome_blocked"]
            self.assertEqual(len(events), 1)
            detail = events[0]["detail"]
            for missing in ("cook:", "butcher:", "fish:",
                            "farm:"):
                self.assertIn(missing, detail)
            journal.close()

    def test_butcher_route_builds_shop_when_livestock(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(tmp)
            state = _starving_state()
            state["stocks"]["cookable_stacks"] = 0
            state["stocks"]["raw_food_stacks"] = 0
            sites = {"workshop_sites": [(30, 30, 42)],
                     "farm_site": None, "food_stockpile_box": None}
            with mock.patch(
                    "dfagent_harness.planner.decide",
                    return_value=[_gather_decision()]), \
                    mock.patch(
                        "dfagent_harness.planner.act",
                        side_effect=lambda c, a, **kw:
                        self._ok(a)):
                planner.tick(state, manager=True, sites=sites,
                             gather_box=(10, 10, 42, 20, 20, 42))
                state2 = _starving_state(
                    outcome.ROUTE_WINDOWS["gather"] + 10)
                state2["stocks"]["cookable_stacks"] = 0
                state2["stocks"]["raw_food_stacks"] = 0
                records = planner.tick(
                    state2, manager=True, sites=sites,
                    gather_box=(10, 10, 42, 20, 20, 42))
            self.assertIn(
                ("build_workshop", "outcome:food:butcher"),
                [(r["action"], r["goal_key"]) for r in records])
            journal.close()


if __name__ == "__main__":
    unittest.main()
