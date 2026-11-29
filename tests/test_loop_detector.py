"""Offline tests for the R2-1 loop detector (loop_detector.py).

Pure logic over the action stream — no game, no daemon, no RPC.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.loop_detector import LoopDetector  # noqa: E402


def _brew(reason="drink 0, no still"):
    return {"action": "queue_job",
            "kwargs": {"reaction": "BREW_DRINK", "workshop": 8},
            "reason": reason, "goal_key": "drink:brew", "ok": True}


def _feed(det, attempts):
    """Feed attempts, return the last non-None verdict (or None)."""
    verdict = None
    for i, a in enumerate(attempts):
        out = det.observe(a["action"], a["kwargs"], a["reason"],
                          ok=a.get("ok"), tick=a.get("tick", 100 + i),
                          goal_key=a.get("goal_key", ""))
        if out is not None:
            verdict = out
    return verdict


class TestRepeat(unittest.TestCase):
    def test_same_action_three_in_a_row_flags(self):
        det = LoopDetector()
        out = _feed(det, [_brew(), _brew(), _brew()])
        self.assertIsNotNone(out)
        self.assertTrue(out["loop"])
        self.assertEqual(out["kind"], "repeat")
        self.assertEqual(out["count"], 3)
        self.assertEqual(out["action"], "queue_job")
        self.assertEqual(out["severity"], 1)

    def test_two_in_a_row_does_not_flag(self):
        det = LoopDetector()
        out = _feed(det, [_brew(), _brew()])
        self.assertIsNone(out)

    def test_different_actions_do_not_flag(self):
        det = LoopDetector()
        gather = {"action": "designate_gather",
                  "kwargs": {"box": [70, 87, 42, 92, 98, 42]},
                  "reason": "drink 0, gather plants",
                  "goal_key": "drink:gather", "ok": True}
        build = {"action": "build_workshop",
                 "kwargs": {"kind": "Still", "x": 90, "y": 90, "z": 42},
                 "reason": "no still", "goal_key": "drink:still",
                 "ok": True}
        # brew, gather, brew, build: no repeat, no period (the
        # alternation breaks before a full cycle forms).
        out = _feed(det, [_brew(), gather, _brew(), build])
        self.assertIsNone(out)

    def test_reason_numbers_do_not_break_the_match(self):
        # "drink 0, no still" and "drink 2, no still" are the same
        # complaint at a different count — the repeat must fire.
        det = LoopDetector()
        out = _feed(det, [_brew("drink 0, no still"),
                          _brew("drink 1, no still"),
                          _brew("drink 2, no still")])
        self.assertIsNotNone(out)
        self.assertEqual(out["kind"], "repeat")

    def test_different_reason_is_a_different_loop(self):
        det = LoopDetector()
        out = _feed(det, [_brew("drink 0, no still"),
                          _brew("drink 0, no barrels"),
                          _brew("drink 0, no still")])
        self.assertIsNone(out)

    def test_kwargs_key_order_does_not_matter(self):
        det = LoopDetector()
        a = _brew()
        b = dict(a)
        b["kwargs"] = {"workshop": 8, "reaction": "BREW_DRINK"}
        out = _feed(det, [a, b, a])
        self.assertIsNotNone(out)
        self.assertEqual(out["kind"], "repeat")

    def test_different_kwargs_are_different_actions(self):
        det = LoopDetector()
        other = _brew()
        other["kwargs"] = {"reaction": "BREW_DRINK", "workshop": 9}
        out = _feed(det, [_brew(), other, _brew()])
        self.assertIsNone(out)


class TestCycle(unittest.TestCase):
    def test_two_action_cycle_flags(self):
        det = LoopDetector()
        gather = {"action": "designate_gather",
                  "kwargs": {"box": [70, 87, 42, 92, 98, 42]},
                  "reason": "drink 0, gather plants",
                  "goal_key": "drink:gather", "ok": True}
        out = _feed(det, [_brew(), gather, _brew(), gather])
        self.assertIsNotNone(out)
        self.assertEqual(out["kind"], "cycle")
        self.assertEqual(out["count"], 4)

    def test_three_action_cycle_flags(self):
        det = LoopDetector()
        gather = {"action": "designate_gather",
                  "kwargs": {"box": [70, 87, 42, 92, 98, 42]},
                  "reason": "drink 0, gather plants",
                  "goal_key": "drink:gather", "ok": True}
        build = {"action": "build_workshop",
                 "kwargs": {"kind": "Still", "x": 90, "y": 90, "z": 42},
                 "reason": "no still", "goal_key": "drink:still",
                 "ok": True}
        out = _feed(det, [_brew(), gather, build,
                          _brew(), gather, build])
        self.assertIsNotNone(out)
        self.assertEqual(out["kind"], "cycle")

    def test_broken_cycle_does_not_flag(self):
        det = LoopDetector()
        gather = {"action": "designate_gather",
                  "kwargs": {"box": [70, 87, 42, 92, 98, 42]},
                  "reason": "drink 0, gather plants",
                  "goal_key": "drink:gather", "ok": True}
        build = {"action": "build_workshop",
                 "kwargs": {"kind": "Still", "x": 90, "y": 90, "z": 42},
                 "reason": "no still", "goal_key": "drink:still",
                 "ok": True}
        out = _feed(det, [_brew(), gather, build, _brew()])
        self.assertIsNone(out)


class TestRecurringFailure(unittest.TestCase):
    def test_same_failure_three_times_in_window_flags(self):
        # Backoff blocks consecutive failures, so they arrive with
        # gaps — the window check must still catch them. The gaps
        # are irregular (gather, then build) so the pattern is not
        # itself a cycle: fail, gather, fail, build, fail.
        det = LoopDetector()
        fail = _brew("no brewer available")
        fail["ok"] = False
        gather = {"action": "designate_gather",
                  "kwargs": {"box": [70, 87, 42, 92, 98, 42]},
                  "reason": "drink 0, gather plants",
                  "goal_key": "drink:gather", "ok": True}
        build = {"action": "build_workshop",
                 "kwargs": {"kind": "Still", "x": 90, "y": 90, "z": 42},
                 "reason": "no still", "goal_key": "drink:still",
                 "ok": True}
        out = _feed(det, [fail, gather, fail, build, fail])
        self.assertIsNotNone(out)
        self.assertEqual(out["kind"], "recurring")
        self.assertEqual(out["count"], 3)

    def test_recurring_success_is_not_a_loop(self):
        # Brewing every few ticks is the fort working, not stuck.
        # (The pattern must not itself be a cycle: brew, gather,
        # brew, build, brew alternates without repeating a period.)
        det = LoopDetector()
        gather = {"action": "designate_gather",
                  "kwargs": {"box": [70, 87, 42, 92, 98, 42]},
                  "reason": "drink 0, gather plants",
                  "goal_key": "drink:gather", "ok": True}
        build = {"action": "build_workshop",
                 "kwargs": {"kind": "Still", "x": 90, "y": 90, "z": 42},
                 "reason": "no still", "goal_key": "drink:still",
                 "ok": True}
        out = _feed(det, [_brew(), gather, _brew(), build, _brew()])
        self.assertIsNone(out)

    def test_two_failures_in_window_do_not_flag(self):
        det = LoopDetector()
        fail = _brew("no brewer available")
        fail["ok"] = False
        gather = {"action": "designate_gather",
                  "kwargs": {"box": [70, 87, 42, 92, 98, 42]},
                  "reason": "drink 0, gather plants",
                  "goal_key": "drink:gather", "ok": True}
        out = _feed(det, [fail, gather, fail])
        self.assertIsNone(out)


class TestClearAndEscalation(unittest.TestCase):
    def test_different_action_breaks_the_streak(self):
        det = LoopDetector()
        gather = {"action": "designate_gather",
                  "kwargs": {"box": [70, 87, 42, 92, 98, 42]},
                  "reason": "drink 0, gather plants",
                  "goal_key": "drink:gather", "ok": True}
        self.assertIsNone(_feed(det, [_brew(), _brew(), gather]))
        # A fresh streak starts after the break: two more brews
        # are not yet a loop.
        self.assertIsNone(_feed(det, [_brew(), _brew()]))

    def test_recurrence_escalates_severity(self):
        det = LoopDetector()
        gather = {"action": "designate_gather",
                  "kwargs": {"box": [70, 87, 42, 92, 98, 42]},
                  "reason": "drink 0, gather plants",
                  "goal_key": "drink:gather", "ok": True}
        first = _feed(det, [_brew(), _brew(), _brew()])
        self.assertEqual(first["severity"], 1)
        _feed(det, [gather])  # breaks the loop; episode ends
        second = _feed(det, [_brew(), _brew(), _brew()])
        self.assertIsNotNone(second)
        self.assertEqual(second["severity"], 2)
        self.assertIn("recurred", second["suggestion"])

    def test_intervention_escalates_the_next_detection(self):
        det = LoopDetector()
        first = _feed(det, [_brew(), _brew(), _brew()])
        self.assertEqual(first["severity"], 1)
        det.note_intervention("drink:brew")
        gather = {"action": "designate_gather",
                  "kwargs": {"box": [70, 87, 42, 92, 98, 42]},
                  "reason": "drink 0, gather plants",
                  "goal_key": "drink:gather", "ok": True}
        _feed(det, [gather])
        second = _feed(det, [_brew(), _brew(), _brew()])
        self.assertIsNotNone(second)
        self.assertEqual(second["severity"], 2)

    def test_reset_clears_everything(self):
        det = LoopDetector()
        _feed(det, [_brew(), _brew(), _brew()])
        det.reset()
        self.assertEqual(len(det), 0)
        self.assertIsNone(_feed(det, [_brew(), _brew()]))
        # And the severity history is gone too.
        out = _feed(det, [_brew()])
        self.assertIsNotNone(out)
        self.assertEqual(out["severity"], 1)


class TestMalformedInput(unittest.TestCase):
    def test_no_action_name_raises(self):
        det = LoopDetector()
        with self.assertRaises(ValueError):
            det.observe("", {}, "reason")
        with self.assertRaises(TypeError):
            det.observe(None, {}, "reason")
        with self.assertRaises(TypeError):
            det.observe(123, {}, "reason")

    def test_bad_kwargs_raise(self):
        det = LoopDetector()
        with self.assertRaises(TypeError):
            det.observe("queue_job", None, "reason")
        with self.assertRaises(TypeError):
            det.observe("queue_job", [("a", 1)], "reason")
        # A set is not JSON-serialisable: must fail loudly, not
        # silently stringify two different actions into one.
        with self.assertRaises(ValueError):
            det.observe("queue_job", {"ids": {1, 2}}, "reason")

    def test_bad_optional_fields_raise(self):
        det = LoopDetector()
        with self.assertRaises(TypeError):
            det.observe("queue_job", {}, 123)
        with self.assertRaises(TypeError):
            det.observe("queue_job", {}, "reason", ok="yes")
        with self.assertRaises(TypeError):
            det.observe("queue_job", {}, "reason", tick="100")
        with self.assertRaises(TypeError):
            det.observe("queue_job", {}, "reason", goal_key=7)

    def test_none_reason_is_allowed(self):
        det = LoopDetector()
        self.assertIsNone(det.observe("queue_job", {}, None))


class TestVerdictShape(unittest.TestCase):
    def test_verdict_has_every_field(self):
        det = LoopDetector()
        out = _feed(det, [_brew(), _brew(), _brew()])
        self.assertEqual(
            set(out), {"loop", "kind", "action", "goal_key", "reason",
                       "count", "ticks", "severity", "suggestion"})
        self.assertTrue(out["loop"])
        self.assertEqual(out["ticks"], [100, 101, 102])
        self.assertIn("drink #", out["reason"])
        self.assertIn("drink:brew", out["suggestion"])

    def test_recent_returns_plain_dicts(self):
        det = LoopDetector()
        _feed(det, [_brew(), _brew()])
        recent = det.recent(2)
        self.assertEqual(len(recent), 2)
        self.assertEqual(recent[0]["action"], "queue_job")


if __name__ == "__main__":
    unittest.main()
