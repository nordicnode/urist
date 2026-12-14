"""THR-A/E journaling (2026-12-14): verification + workqueue.

The batch/per-action verification split and the rendered Work
queue were unjournaled, so THR-A bars (1)/(2)/(3)/(5) and THR-E
bars (1)/(2) were unprovable from the journal after the fact.
Planner.tick now journals one `verification` event per tick that
executed/failed an act() action; the daemon journals one
`workqueue_render` event per snapshot (summary shape pinned
here). Offline: decide/act/collect mocked, fixture state.
"""

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.assembler import work_queue_summary  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    Decision, Journal, Planner)
from dfagent_harness.postcondition import Verdict  # noqa: E402

FIXTURE = (Path(__file__).resolve().parent / "fixtures"
           / "observe-athelunol.json")


def _state():
    return json.loads(FIXTURE.read_text())


def _planner(tmp, max_actions=2):
    return Planner(client=object(),
                   journal=Journal(Path(tmp) / "j.db"),
                   backoff_s=60.0,
                   max_actions_per_tick=max_actions,
                   lock=threading.RLock())


def _result(ok=True):
    r = mock.Mock()
    r.ok = ok
    r.reason = "done" if ok else "cannot"
    r.fix = None
    r.error_kind = None if ok else "precondition"
    r.detail = None
    return r


def _dec(goal_key, building_id, priority=1, domain="needs"):
    return Decision(priority=priority, domain=domain,
                    decision="queue job", reason="test",
                    action="queue_job",
                    kwargs={"job": "brew",
                            "building_id": building_id},
                    goal_key=goal_key)


def _tick(planner, decisions, act_side_effect, verdicts):
    """Tick with the real _collect_batch_state (counter live):
    only observe.collect / paused_read are stubbed."""
    with mock.patch("dfagent_harness.planner.decide",
                    return_value=list(decisions)), \
            mock.patch("dfagent_harness.planner.act",
                       side_effect=act_side_effect), \
            mock.patch("dfagent_harness.observe.collect",
                       return_value={"stocks": {}}), \
            mock.patch("dfagent_harness.read_safety.paused_read",
                       side_effect=lambda c, fn: fn()), \
            mock.patch.object(Planner, "_verify_against",
                              side_effect=verdicts):
        return planner.tick(_state(), manager=True, sites=None)


def _verification(planner):
    rows = [e for e in planner.journal.recent_events(limit=50)
            if e["kind"] == "verification"]
    assert len(rows) == 1, rows
    return json.loads(rows[0]["detail"])


class TestVerificationJournal(unittest.TestCase):
    def test_two_independent_one_collect_journaled(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp)
            _tick(planner, [_dec("drink:brew", 8),
                            _dec("food:cook", 9, priority=3)],
                  [_result(), _result()],
                  [Verdict("pass", "a"), Verdict("pass", "b")])
            v = _verification(planner)
            self.assertEqual(v["collects"], 1)
            self.assertEqual(
                [(r["goal_key"], r["outcome"])
                 for r in v["batch"]],
                [("drink:brew", "pass"), ("food:cook", "pass")])
            self.assertEqual(v["per_action"], [])
            self.assertEqual(v["failed_not_verified"], 0)
            planner.journal.close()

    def test_interfering_pair_per_action_journaled(self):
        # Same building_id: the pair interferes, verifies
        # per-action, one collect each (THR-A bar 2).
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp)
            _tick(planner, [_dec("drink:brew", 8),
                            _dec("drink:brew-2", 8)],
                  [_result(), _result()],
                  [Verdict("pass", "a"), Verdict("fail", "b")])
            v = _verification(planner)
            self.assertEqual(v["collects"], 2)
            self.assertEqual(v["batch"], [])
            self.assertEqual(
                [r["outcome"] for r in v["per_action"]],
                ["pass", "fail"])
            planner.journal.close()

    def test_failed_action_counted_not_verified(self):
        # THR-A bars (3)/(5): a failed action is counted, never
        # verified, and the survivors still batch-verify.
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp)
            _tick(planner, [_dec("drink:brew", 8),
                            _dec("food:cook", 9, priority=2),
                            _dec("needs:craft", 10, priority=4,
                                 domain="production")],
                  [_result(ok=False), _result(), _result()],
                  [Verdict("pass", "a"), Verdict("pass", "b")])
            v = _verification(planner)
            self.assertEqual(v["failed_not_verified"], 1)
            self.assertEqual(v["collects"], 1)
            self.assertEqual(len(v["batch"]), 2)
            planner.journal.close()

    def test_malformed_verdict_outcome_unverifiable(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp)
            _tick(planner, [_dec("drink:brew", 8)],
                  [_result()], [Verdict("bogus", "?")])
            v = _verification(planner)
            self.assertEqual(v["batch"][0]["outcome"],
                             "unverifiable")
            planner.journal.close()

    def test_no_actions_no_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = _planner(tmp)
            with mock.patch("dfagent_harness.planner.decide",
                            return_value=[]):
                planner.tick(_state(), manager=True, sites=None)
            rows = [e for e in planner.journal.recent_events()
                    if e["kind"] == "verification"]
            self.assertEqual(rows, [])
            planner.journal.close()


class TestWorkQueueSummary(unittest.TestCase):
    def test_none_stays_none_not_zero(self):
        self.assertIsNone(work_queue_summary(None))

    def test_empty_is_zero_pending(self):
        self.assertEqual(
            work_queue_summary([]),
            {"pending": 0, "oldest_age_ticks": 0, "domains": {}})

    def test_counts_and_oldest_per_domain(self):
        rows = [
            {"domain": "needs", "age_ticks": 3215},
            {"domain": "needs", "age_ticks": 26544},
            {"domain": "production", "age_ticks": 0},
        ]
        self.assertEqual(work_queue_summary(rows), {
            "pending": 3, "oldest_age_ticks": 26544,
            "domains": {
                "needs": {"pending": 2, "oldest": 26544},
                "production": {"pending": 1, "oldest": 0}}})

    def test_malformed_rows(self):
        rows = ["junk", {"age_ticks": "old"},
                {"domain": None, "age_ticks": -5},
                {"domain": " needs ", "age_ticks": True}]
        self.assertEqual(work_queue_summary(rows), {
            "pending": 3, "oldest_age_ticks": 0,
            "domains": {"?": {"pending": 2, "oldest": 0},
                        "needs": {"pending": 1, "oldest": 0}}})


if __name__ == "__main__":
    unittest.main()
