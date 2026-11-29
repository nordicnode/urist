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


class TestTransientOccupancyNormalisation(unittest.TestCase):
    """LP bed loop (2026-11-29): a ``site not free`` failure at
    (97, 100, 175) names every unit standing on the tile — 0, 1 or
    2 "unit at 97,100" clauses depending on who walks past that
    tick — and the "Fix:" hint flips with it ("wait for the unit
    to move" vs "pick a different free 3x3 site"). All three are
    the same failure at the same site, so they must normalise to
    ONE key, and the recurring verdict must fire at 3 failures
    inside the window."""

    def _bed_fail(self, reason):
        return {"action": "build_furniture",
                "kwargs": {"kind": "Bed", "pos": [97, 100, 175]},
                "reason": reason, "goal_key": "production:bed",
                "ok": False}

    def _gap_actions(self):
        gather = {"action": "designate_gather",
                  "kwargs": {"box": [70, 87, 42, 92, 98, 42]},
                  "reason": "drink 0, gather plants",
                  "goal_key": "drink:gather", "ok": True}
        build = {"action": "build_workshop",
                 "kwargs": {"kind": "Still", "x": 90, "y": 90, "z": 42},
                 "reason": "no still", "goal_key": "drink:still",
                 "ok": True}
        return gather, build

    def test_unit_clauses_do_not_fragment_the_key(self):
        # The three live variants of the 97,100 failure: the unit
        # count (and the hint it flips) is the only difference.
        no_unit = ("site not free: tile 97,100 has stale building "
                   "occupancy; building Bed #15 overlaps site. "
                   "Fix: pick a different free 3x3 site on open "
                   "ground. Verified alternative site: (97,99,175) "
                   "— far from any hostile, but in the open.")
        one_unit = ("site not free: tile 97,100 has stale building "
                    "occupancy; unit at 97,100; building Bed #15 "
                    "overlaps site. Fix: wait for the unit to move, "
                    "or pick a different free 3x3 site. Verified "
                    "alternative site: (97,99,175) — far from any "
                    "hostile, but in the open.")
        two_units = ("site not free: tile 97,100 has stale building "
                     "occupancy; unit at 97,100; unit at 97,100; "
                     "building Bed #15 overlaps site. Fix: wait for "
                     "the unit to move, or pick a different free "
                     "3x3 site. Verified alternative site: "
                     "(97,99,175) — far from any hostile, but in "
                     "the open.")
        det = LoopDetector()
        gather, build = self._gap_actions()
        # Fail, gather, fail, build, fail — the backoff shape, and
        # the irregular gaps keep it from looking like a cycle.
        out = _feed(det, [self._bed_fail(no_unit), gather,
                          self._bed_fail(one_unit), build,
                          self._bed_fail(two_units)])
        # One key: all three normalised reasons are identical, and
        # neither the unit clauses nor the advice tail survive.
        reasons = {a["reason"] for a in det.recent(5)
                   if a["action"] == "build_furniture"}
        self.assertEqual(len(reasons), 1)
        reason = reasons.pop()
        self.assertNotIn("unit at", reason)
        self.assertNotIn("fix:", reason)
        self.assertEqual(
            reason, "site not free: tile #,# has stale building "
                    "occupancy; building bed ## overlaps site.")
        # ... so the recurring verdict fires at 3 failures.
        self.assertIsNotNone(out)
        self.assertEqual(out["kind"], "recurring")
        self.assertEqual(out["count"], 3)

    def test_unit_clause_first_in_list_normalises_the_same(self):
        # The unit clause can also lead the problem list (it is
        # emitted in probe order); stripping it must not leave a
        # dangling separator that splits the key.
        det = LoopDetector()
        det.observe("build_furniture",
                    {"kind": "Bed", "pos": [97, 100, 175]},
                    "site not free: unit at 97,100; building Bed #15 "
                    "overlaps site. Fix: wait for the unit to move, "
                    "or pick a different free 3x3 site.",
                    ok=False, tick=100, goal_key="production:bed")
        det.observe("build_furniture",
                    {"kind": "Bed", "pos": [97, 100, 175]},
                    "site not free: building Bed #15 overlaps site. "
                    "Fix: pick a different free 3x3 site on open "
                    "ground.",
                    ok=False, tick=101, goal_key="production:bed")
        reasons = {a["reason"] for a in det.recent(2)}
        self.assertEqual(len(reasons), 1)
        self.assertEqual(
            reasons.pop(),
            "site not free: building bed ## overlaps site.")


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

    def test_bad_site_kwargs_raise(self):
        # A bad site fails loudly, not silently: a set-valued pos
        # is not JSON-serialisable, so the kwargs cannot be
        # compared reliably — the detector must raise rather than
        # stringify two different sites into one key.
        det = LoopDetector()
        with self.assertRaises(ValueError):
            det.observe("build_furniture",
                        {"kind": "Bed", "pos": {97, 100, 175}},
                        "site not free: tile 97,100 has stale "
                        "building occupancy")
        # And a bad reason type raises too (a failure reason is a
        # string or None, never a number).
        with self.assertRaises(TypeError):
            det.observe("build_furniture",
                        {"kind": "Bed", "pos": [97, 100, 175]}, 123)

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
