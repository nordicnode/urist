"""Outcome bans / failure memory across daemon restarts.

Root cause: OutcomeTracker bans + pending expectations and the
LoopDetector's history/episodes were per-daemon-run. Loop blocks
already rebuilt from the journal (LP-6) and craft futility too,
but a restart still forgot every outcome ban (the known-failing
route re-ran for another full window) and reset loop severity.

Fixtures are grounded in live S2 journal rows (2026-12-12,
journal.db ids 5411/5429): outcome_expected "food:gather via
designate_gather (food:gather_plants): expect eat_now > 7 by
tick 423581727" at year 1050 tick 218127, outcome_failed at
year 1050 tick 225063. Absolute tick = 1050*403200 + tick.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import outcome  # noqa: E402
from dfagent_harness.actions import ActionResult  # noqa: E402
from dfagent_harness.loop_detector import LoopDetector  # noqa: E402
from dfagent_harness.outcome import rebuild_outcome  # noqa: E402
from dfagent_harness.planner import Journal, Planner  # noqa: E402
from test_outcome_verify import _gather_decision, _starving_state  # noqa: E402

# Live S2 rows (see module docstring).
LIVE_EXPECTED = {
    "id": 5411, "kind": "outcome_expected", "tick": 218127,
    "year": 1050, "abs_tick": 423578127,
    "detail": "food:gather via designate_gather "
              "(food:gather_plants): expect eat_now > 7 by tick "
              "423581727"}
LIVE_FAILED = {
    "id": 5429, "kind": "outcome_failed", "tick": 225063,
    "year": 1050, "abs_tick": 423585063,
    "detail": "food:gather via designate_gather: eat_now never "
              "rose above 7 in 3600 ticks (peak 7, now 5) — ok "
              "meant jobs spawned, not yield"}


def _metrics(**kw):
    base = {"eat_now": 0, "drink": 0, "meals": 0,
            "brewable_units": 0, "butcher_shops": 0,
            "farm_plots": 0}
    base.update(kw)
    return base


class TestRebuildOutcome(unittest.TestCase):
    def test_live_ban_rebuilt_and_expires(self):
        tr = rebuild_outcome([LIVE_EXPECTED, LIVE_FAILED])
        self.assertEqual(tr.pending(), [])
        failed = tr.failed_routes("food", 423585063)
        self.assertIn("gather", failed)
        self.assertIn("never rose above 7", failed["gather"])
        # Ban = verdict + 2 windows, then the route is eligible.
        ban_until = 423585063 + 2 * outcome.ROUTE_WINDOWS["gather"]
        self.assertTrue(tr.is_failed("food", "gather",
                                     ban_until - 1))
        self.assertFalse(tr.is_failed("food", "gather", ban_until))

    def test_pending_expectation_rebuilt(self):
        tr = rebuild_outcome([LIVE_EXPECTED])
        (exp,) = tr.pending()
        self.assertEqual((exp.need, exp.route, exp.metric,
                          exp.baseline, exp.deadline),
                         ("food", "gather", "eat_now", 7, 423581727))
        self.assertEqual(exp.start_tick, 423581727 - 3600)
        # Verified on a post-restart collect inside the window.
        v = tr.observe(_metrics(eat_now=11), 423580000)
        self.assertEqual([x.outcome for x in v], ["verified"])

    def test_rebuilt_window_elapsed_unobserved_drops(self):
        # Downtime covered the whole window: peak may have risen
        # and been eaten unseen — unverifiable, never failed.
        tr = rebuild_outcome([LIVE_EXPECTED])
        v = tr.observe(_metrics(eat_now=5), 423581727 + 500)
        self.assertEqual([x.outcome for x in v], ["dropped"])
        self.assertFalse(tr.is_failed("food", "gather",
                                      423581727 + 500))

    def test_verified_and_cleared_lift_ban(self):
        verified = {"id": 6000, "kind": "outcome_verified",
                    "abs_tick": 423586000,
                    "detail": "food:gather via designate_gather: "
                              "eat_now 7 -> peak 12 within window "
                              "(deadline 423581727)"}
        tr = rebuild_outcome([LIVE_EXPECTED, LIVE_FAILED, verified])
        self.assertFalse(tr.is_failed("food", "gather", 423586000))
        cleared = {"id": 6001, "kind": "outcome_cleared",
                   "abs_tick": 423586000,
                   "detail": "food:gather cleared: need recovered "
                             "(eat_now 40 recovered)"}
        tr = rebuild_outcome([LIVE_EXPECTED, LIVE_FAILED, cleared])
        self.assertFalse(tr.is_failed("food", "gather", 423586000))

    def test_rewind_prune_drops_void_ban_only(self):
        tr = rebuild_outcome([LIVE_EXPECTED, LIVE_FAILED])
        # Clock before the verdict: the failure never happened
        # in this timeline.
        dropped = tr.prune_rewound(423580000)
        self.assertEqual([d["route"] for d in dropped], ["gather"])
        self.assertFalse(tr.is_failed("food", "gather", 423585063))
        # Clock at/after the verdict confirms the ban.
        tr = rebuild_outcome([LIVE_EXPECTED, LIVE_FAILED])
        self.assertEqual(tr.prune_rewound(423585063), [])
        self.assertTrue(tr.is_failed("food", "gather", 423585063))
        # Malformed clock prunes nothing.
        self.assertEqual(tr.prune_rewound(None), [])
        self.assertEqual(tr.prune_rewound(True), [])

    def test_malformed_rows_skipped_never_raised(self):
        rows = [
            None, "junk", 42, {},
            {"id": 1, "kind": "outcome_failed", "detail": None},
            # No abs_tick: cannot date the ban, skipped.
            {"id": 2, "kind": "outcome_failed",
             "detail": LIVE_FAILED["detail"]},
            {"id": 3, "kind": "outcome_failed", "abs_tick": True,
             "detail": LIVE_FAILED["detail"]},
            # Metric disagrees with the route's metric.
            {"id": 4, "kind": "outcome_expected", "abs_tick": 10,
             "detail": "food:gather via designate_gather (g): "
                       "expect drink > 7 by tick 999999"},
            # Unknown route.
            {"id": 5, "kind": "outcome_failed", "abs_tick": 10,
             "detail": "food:teleport via magic: nope"},
            {"id": 6, "kind": "outcome_escalated", "abs_tick": 10,
             "detail": "food: gather failed -> cook"},
            LIVE_EXPECTED, LIVE_FAILED,
        ]
        tr = rebuild_outcome(rows)
        self.assertTrue(tr.is_failed("food", "gather", 423585063))
        self.assertEqual(rebuild_outcome(None).pending(), [])
        self.assertEqual(rebuild_outcome("junk").pending(), [])


class TestLoopDetectorState(unittest.TestCase):
    def _feed(self, det, n, tick0=100):
        verdict = None
        for i in range(n):
            verdict = det.observe(
                "queue_job", {"job": "brew"}, "drink 0, no still",
                ok=False, tick=tick0 + i, goal_key="drink:brew")
        return verdict

    def test_state_roundtrip_preserves_streak_and_severity(self):
        det = LoopDetector()
        self._feed(det, 2)  # below the repeat threshold
        restored = LoopDetector()
        self.assertTrue(restored.import_state(
            json.loads(json.dumps(det.export_state()))))
        # Third repeat after the "restart" completes the loop.
        verdict = self._feed(restored, 1, tick0=200)
        self.assertIsNotNone(verdict)
        self.assertEqual(verdict["severity"], 1)
        # Episode closes, recurrence escalates — across another
        # export/import.
        restored.observe("designate_gather", {}, "food 0",
                         ok=True, tick=300, goal_key="food:gather")
        again = LoopDetector()
        self.assertTrue(again.import_state(restored.export_state()))
        verdict = self._feed(again, 3, tick0=400)
        self.assertEqual(verdict["severity"], 2)

    def test_malformed_state_restores_nothing(self):
        det = LoopDetector()
        self._feed(det, 2)
        for bad in (None, "junk", [], {},
                    {"history": "x", "episodes": [], "open": [],
                     "detections": []},
                    {"history": [{"tick": True, "action": "a",
                                  "goal_key": "", "kwargs": "{}",
                                  "reason": "", "ok": None}],
                     "episodes": [], "open": [], "detections": []},
                    {"history": [], "episodes": [[["a"], 1]],
                     "open": [], "detections": []},
                    {"history": [], "episodes": [[["a", "{}", ""],
                                                  True]],
                     "open": [], "detections": []}):
            fresh = LoopDetector()
            self.assertFalse(fresh.import_state(bad), bad)
            self.assertEqual(len(fresh), 0)


class TestPlannerRestart(unittest.TestCase):
    def _planner(self, tmp):
        journal = Journal(Path(tmp) / "journal.db")
        return journal, Planner(client=object(), journal=journal,
                                backoff_s=0.0)

    def _ok(self, action):
        return ActionResult(ok=True, action=action, reason="ok")

    def _establish_ban(self, tmp):
        """Run the failing-gather shape; return (journal, state)."""
        journal, planner = self._planner(tmp)
        with mock.patch(
                "dfagent_harness.planner.decide",
                return_value=[_gather_decision()]), \
                mock.patch(
                    "dfagent_harness.planner.act",
                    side_effect=lambda c, a, **kw: self._ok(a)):
            planner.tick(_starving_state(), manager=True,
                         gather_box=(10, 10, 42, 20, 20, 42))
            state2 = _starving_state(
                outcome.ROUTE_WINDOWS["gather"] + 10)
            planner.tick(state2, manager=True,
                         gather_box=(10, 10, 42, 20, 20, 42))
        kinds = [e["kind"] for e in journal.recent_events(limit=50)]
        self.assertIn("outcome_failed", kinds)
        return journal, state2

    def test_ban_survives_planner_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal, state2 = self._establish_ban(tmp)
            journal.close()
            # Daemon restart: fresh Planner on the same journal.
            journal, planner = self._planner(tmp)
            with mock.patch(
                    "dfagent_harness.planner.decide",
                    return_value=[_gather_decision()]), \
                    mock.patch(
                        "dfagent_harness.planner.act",
                        side_effect=lambda c, a, **kw: self._ok(a)):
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
            journal.close()

    def test_rewind_restart_clears_ban_and_journals_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal, _state2 = self._establish_ban(tmp)
            journal.close()
            journal, planner = self._planner(tmp)
            # Restart onto a save from before the failure verdict
            # (the establishing tick): the ban must not apply.
            with mock.patch(
                    "dfagent_harness.planner.decide",
                    return_value=[_gather_decision()]), \
                    mock.patch(
                        "dfagent_harness.planner.act",
                        side_effect=lambda c, a, **kw: self._ok(a)):
                records = planner.tick(
                    _starving_state(), manager=True,
                    gather_box=(10, 10, 42, 20, 20, 42))
            self.assertIn(
                ("designate_gather", "food:gather"),
                [(r["action"], r["goal_key"]) for r in records])
            cleared = [e for e in journal.recent_events(limit=50)
                       if e["kind"] == "outcome_cleared"]
            self.assertEqual(len(cleared), 1)
            self.assertIn("rewound past the failure verdict",
                          cleared[0]["detail"])
            journal.close()
            # A further restart must not resurrect the void ban.
            journal, planner = self._planner(tmp)
            self.assertEqual(
                planner._outcome.failed_routes(
                    "food", 10 ** 12), {})
            journal.close()

    def test_recovery_clear_journaled_not_resurrected(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal, state2 = self._establish_ban(tmp)
            journal.close()
            journal, planner = self._planner(tmp)
            recovered = _starving_state(
                outcome.ROUTE_WINDOWS["gather"] + 20)
            recovered["stocks"]["edible_raw_units"] = 500
            with mock.patch(
                    "dfagent_harness.planner.decide",
                    return_value=[]), \
                    mock.patch(
                        "dfagent_harness.planner.act",
                        side_effect=lambda c, a, **kw: self._ok(a)):
                planner.tick(recovered, manager=True,
                             gather_box=(10, 10, 42, 20, 20, 42))
            cleared = [e for e in journal.recent_events(limit=50)
                       if e["kind"] == "outcome_cleared"]
            self.assertTrue(any("need recovered" in e["detail"]
                                for e in cleared), cleared)
            journal.close()
            journal, planner = self._planner(tmp)
            # Still inside the original ban span, but lifted.
            tick = planner._outcome_tick or 0
            self.assertEqual(
                planner._outcome.failed_routes("food", tick), {})
            journal.close()

    def test_loop_detector_memory_survives_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(tmp)
            for i in range(2):
                planner._loop_detector.observe(
                    "queue_job", {"job": "brew"}, "drink 0",
                    ok=False, tick=100 + i, goal_key="drink:brew")
            planner._outcome_tick = 1000
            planner._save_loop_state()
            journal.close()
            journal, planner = self._planner(tmp)
            self.assertEqual(len(planner._loop_detector), 2)
            verdict = planner._loop_detector.observe(
                "queue_job", {"job": "brew"}, "drink 0",
                ok=False, tick=200, goal_key="drink:brew")
            self.assertIsNotNone(verdict)
            journal.close()

    def test_loop_detector_rewind_drops_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal, planner = self._planner(tmp)
            planner._loop_detector.observe(
                "queue_job", {"job": "brew"}, "drink 0",
                ok=False, tick=100, goal_key="drink:brew")
            planner._outcome_tick = 5000
            planner._save_loop_state()
            journal.close()
            journal, planner = self._planner(tmp)
            self.assertEqual(len(planner._loop_detector), 1)
            # First live clock is behind the snapshot: void.
            planner._loop_state_rewind_check(4000, 4000)
            self.assertEqual(len(planner._loop_detector), 0)
            kinds = [e["kind"] for e in
                     journal.recent_events(limit=10)]
            self.assertIn("loop_detector_reset", kinds)
            journal.close()


class TestOutcomeHistoryWindow(unittest.TestCase):
    """RR3-10: a still-open ban/pending older than the
    newest-1000 outcome window survives a restart. Detail
    shapes are the live S2 rows above; filler rows are
    drink:brew verdicts in the same live shape, which carry
    no food:gather state."""

    _BREW_VERIFIED = (
        "drink:brew via task:brew: drink 40 -> peak 45 "
        "within window (deadline 423590000)")

    def _journal_with_old_ban(self, tmp):
        journal = Journal(Path(tmp) / "journal.db")
        journal.log_event(
            "outcome_expected", LIVE_EXPECTED["detail"],
            tick=LIVE_EXPECTED["tick"], year=LIVE_EXPECTED["year"])
        failed_id = journal.log_event(
            "outcome_failed", LIVE_FAILED["detail"],
            tick=LIVE_FAILED["tick"], year=LIVE_FAILED["year"])
        # A superseded ban: failed then cleared, both old.
        journal.log_event(
            "outcome_failed",
            "food:cook via manager_order_create: meals never "
            "rose above 3 in 4800 ticks (peak 3, now 3) — ok "
            "meant jobs spawned, not yield",
            tick=226000, year=1050)
        journal.log_event(
            "outcome_cleared",
            "food:cook cleared: need recovered "
            "(eat_now 40 recovered)",
            tick=226100, year=1050)
        # A still-pending expectation, also old.
        pending_id = journal.log_event(
            "outcome_expected",
            "drink:gather via designate_gather "
            "(drink:gather_plants): expect brewable_units > 2 "
            "by tick 423600000",
            tick=230000, year=1050)
        for i in range(1500):
            journal.log_event(
                "outcome_verified", self._BREW_VERIFIED,
                tick=231000 + i, year=1050)
        return journal, failed_id, pending_id

    def test_open_ban_and_pending_survive_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal, failed_id, pending_id = \
                self._journal_with_old_ban(tmp)
            rows = journal.outcome_history()
            ids = [r["id"] for r in rows]
            self.assertIn(failed_id, ids)
            self.assertIn(pending_id, ids)
            # Bounded: newest 1000 + at most 2/route open rows.
            self.assertLessEqual(len(rows), 1000 + 18)
            self.assertEqual(ids, sorted(ids))
            tr = rebuild_outcome(rows)
            self.assertTrue(tr.is_failed(
                "food", "gather", LIVE_FAILED["abs_tick"]))
            # The cleared cook ban does not resurrect.
            self.assertFalse(tr.is_failed(
                "food", "cook", LIVE_FAILED["abs_tick"]))
            self.assertEqual(
                [(e.need, e.route) for e in tr.pending()],
                [("drink", "gather")])
            journal.close()
            # Restart leg: a fresh Planner on the same journal
            # resumes with the old ban in force.
            journal = Journal(Path(tmp) / "journal.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0)
            self.assertTrue(planner._outcome.is_failed(
                "food", "gather", LIVE_FAILED["abs_tick"]))
            journal.close()

    def test_small_limit_still_keeps_open_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal, failed_id, _ = \
                self._journal_with_old_ban(tmp)
            rows = journal.outcome_history(limit=5)
            self.assertIn(failed_id, [r["id"] for r in rows])
            for bad in (True, "10", 0, -1):
                with self.subTest(bad=bad):
                    with self.assertRaises(ValueError):
                        journal.outcome_history(limit=bad)
            journal.close()

    def test_open_state_ids_malformed_failed_keeps_earlier_ban(
            self):
        # A failed row with no abs_tick closes pending but
        # engages no ban (rebuild reading), so the earlier
        # ban row remains state-determining.
        rows = [dict(LIVE_EXPECTED), dict(LIVE_FAILED),
                {"id": 9000, "kind": "outcome_failed",
                 "abs_tick": None, "detail": LIVE_FAILED["detail"]}]
        self.assertEqual(
            outcome.open_state_row_ids(rows), {LIVE_FAILED["id"]})
        self.assertEqual(outcome.open_state_row_ids(None), set())
        self.assertEqual(
            outcome.open_state_row_ids("junk"), set())
        self.assertEqual(
            outcome.open_state_row_ids([None, 42, {}]), set())


if __name__ == "__main__":
    unittest.main()
