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


class TestCountJitterNormalisation(unittest.TestCase):
    """R2-1 M1-day scratch (2026-12-14): the model repeated
    task:cook with a jittered batch count — x3 (manager order
    #0), then x2 (order #1), same "did not finish within
    120.0s (FOOD stacks 0 -> 0, order still pending)" cause —
    and live task:cook/task:brew show the same x6/x5/x3 and
    x3/x4/x5 jitter. Keying the loop on count split one loop
    into sub-threshold keys; the block never fired. A failed
    attempt's count is quantity, not identity."""

    def _cook_fail(self, count, order):
        return {"action": "task:cook", "kwargs": {"count": count},
                "reason": (f"manager order #{order} for "
                           f"PrepareMeal x{count} did not finish "
                           f"within 120.0s (FOOD stacks 0 -> 0, "
                           f"order still pending)"),
                "goal_key": "food:cook", "ok": False}

    def test_count_jittered_failures_flag_recurring(self):
        det = LoopDetector()
        gather = {"action": "designate_gather",
                  "kwargs": {"box": [157, 3, 55, 167, 13, 55]},
                  "reason": "food 0, gather plants",
                  "goal_key": "food:gather", "ok": True}
        build = {"action": "build_workshop",
                 "kwargs": {"kind": "Kitchen", "x": 90, "y": 90,
                            "z": 55},
                 "reason": "no kitchen",
                 "goal_key": "food:kitchen", "ok": True}
        out = _feed(det, [self._cook_fail(3, 0), gather,
                          self._cook_fail(2, 1), build,
                          self._cook_fail(6, 2)])
        self.assertIsNotNone(out)
        self.assertEqual(out["kind"], "recurring")
        self.assertEqual(out["count"], 3)
        self.assertEqual(out["severity"], 1)

    def test_count_jittered_recurrence_escalates_to_block(self):
        # After the severity-1 verdict, a different action closes
        # the episode; the next count-jittered failure is a
        # recurrence at severity 2 — the planner's block bar.
        det = LoopDetector()
        gather = {"action": "designate_gather",
                  "kwargs": {"box": [157, 3, 55, 167, 13, 55]},
                  "reason": "food 0, gather plants",
                  "goal_key": "food:gather", "ok": True}
        build = {"action": "build_workshop",
                 "kwargs": {"kind": "Kitchen", "x": 90, "y": 90,
                            "z": 55},
                 "reason": "no kitchen",
                 "goal_key": "food:kitchen", "ok": True}
        out = _feed(det, [self._cook_fail(3, 0), gather,
                          self._cook_fail(2, 1), build,
                          self._cook_fail(6, 2), gather,
                          self._cook_fail(5, 3)])
        self.assertIsNotNone(out)
        self.assertEqual(out["severity"], 2)

    def test_succeeding_batches_keep_count_identity(self):
        # Production batches of different sizes are different
        # work: three succeeding brews at x3/x4/x5 with the same
        # rationale are not a repeat loop.
        det = LoopDetector()
        attempts = [
            {"action": "task:brew", "kwargs": {"count": n},
             "reason": "drink low, brew",
             "goal_key": "drink:brew", "ok": True}
            for n in (3, 4, 5)]
        self.assertIsNone(_feed(det, attempts))

    def test_other_kwargs_still_split_failed_keys(self):
        # Count drops; site/job identity does not. The same
        # failure at two different sites is two keys.
        det = LoopDetector()
        attempts = [
            {"action": "build_furniture",
             "kwargs": {"kind": "Bed", "pos": [94, 101, 175],
                        "count": 1},
             "reason": "site not free",
             "goal_key": "needs:bed", "ok": False},
            {"action": "build_furniture",
             "kwargs": {"kind": "Bed", "pos": [95, 101, 175],
                        "count": 2},
             "reason": "site not free",
             "goal_key": "needs:bed", "ok": False},
            {"action": "build_furniture",
             "kwargs": {"kind": "Bed", "pos": [96, 101, 175],
                        "count": 3},
             "reason": "site not free",
             "goal_key": "needs:bed", "ok": False},
        ]
        self.assertIsNone(_feed(det, attempts))

    def test_malformed_count_still_keys(self):
        # A non-int count from a malformed model reply is dropped
        # like any count on failure; it must not raise, and the
        # remaining kwargs still key the loop. Non-JSON kwargs
        # still raise (the malformed-input rule).
        det = LoopDetector()
        attempts = [
            {"action": "task:cook", "kwargs": {"count": "three"},
             "reason": "cannot cook: no cookable stacks",
             "goal_key": "food:cook", "ok": False},
            {"action": "task:cook", "kwargs": {"count": None},
             "reason": "cannot cook: no cookable stacks",
             "goal_key": "food:cook", "ok": False},
            {"action": "task:cook", "kwargs": {},
             "reason": "cannot cook: no cookable stacks",
             "goal_key": "food:cook", "ok": False},
        ]
        out = _feed(det, attempts)
        self.assertIsNotNone(out)
        # Consecutive attempts: the repeat shape fires first.
        self.assertEqual(out["kind"], "repeat")
        self.assertEqual(out["count"], 3)
        with self.assertRaises(ValueError):
            det.observe("task:cook", {"count": {1, 2}},
                        "cannot cook", ok=True)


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


class TestFailureReasonNormalisation(unittest.TestCase):
    """Audit finding #4: a failure keys on its cause, and the cause
    normalises so the same failure in different words is one key —
    without merging genuinely different failures.

    Live shapes (S2 journal.db): decisions 1005/1368/1369 fail
    resume_job with "unit must be an int or None, got '<name>'"
    naming different dwarves; decisions 758/665 fail build_workshop
    at the same 3x3 site with different plant/unit occupancy listed.
    """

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

    def test_quoted_dwarf_name_does_not_fragment_the_key(self):
        # Live 1005 vs 1368 results, same action+kwargs: the only
        # difference is which dwarf the refusal names. (The live
        # rows also differ in kwargs — different job ids — so this
        # isolates the reason strip, not the live merge.)
        det = LoopDetector()
        gather, build = self._gap_actions()
        aban = {"action": "resume_job",
                "kwargs": {"job_id": 6287, "unit": "Aban Godensat"},
                "reason": "unit must be an int or None, "
                          "got 'Aban Godensat'",
                "goal_key": "needs:resume", "ok": False}
        iden = dict(aban)
        iden["reason"] = ("unit must be an int or None, "
                          "got 'Iden Lisatkikrost'")
        out = _feed(det, [aban, gather, iden, build, aban])
        reasons = {a["reason"] for a in det.recent(5)
                   if a["action"] == "resume_job"}
        self.assertEqual(len(reasons), 1)
        self.assertEqual(reasons.pop(),
                         "unit must be an int or none, got '?'")
        self.assertIsNotNone(out)
        self.assertEqual(out["kind"], "recurring")
        self.assertEqual(out["count"], 3)

    def test_quoted_single_word_category_stays_distinct(self):
        # "read-back section 'units'" vs "'buildings'": both real
        # observe sections, different categories — the name strip
        # must not merge them.
        det = LoopDetector()
        gather, build = self._gap_actions()
        units = {"action": "queue_job",
                 "kwargs": {"reaction": "BREW_DRINK", "workshop": 8},
                 "reason": "read-back section 'units' failed: "
                           "timed out after 30.0s reading 8 bytes",
                 "goal_key": "drink:brew", "ok": False}
        buildings = dict(units)
        buildings["reason"] = (
            "read-back section 'buildings' failed: "
            "timed out after 30.0s reading 8 bytes")
        out = _feed(det, [units, gather, buildings, build, units])
        self.assertIsNone(out)
        reasons = {a["reason"] for a in det.recent(5)
                   if a["action"] == "queue_job"}
        self.assertEqual(len(reasons), 2)
        self.assertTrue(any("'units'" in r for r in reasons))
        self.assertTrue(any("'buildings'" in r for r in reasons))

    def test_plant_clauses_do_not_fragment_the_key(self):
        # Live 758/665 site-not-free strings at the same 3x3 site
        # (95,95,65), plus the same site after the plants were
        # gathered (plant clauses gone). One key, recurring fires.
        stair = ("site not free: tile 95,95 is STAIR_DOWN; tile "
                 "96,95 has stale building occupancy; tile 96,96 "
                 "has stale building occupancy; tile 97,95 has "
                 "stale building occupancy; tile 97,96 has stale "
                 "building occupancy; plant at 97,96; plant at "
                 "97,95; unit at 97,97; unit at 96,96; unit at "
                 "96,95; unit at 97,95; unit at 95,97; building "
                 "Wagon #0 overlaps site. Fix: gather the blocking "
                 "plant(s) first (designate_gather on a small box "
                 "covering (95,95)), wait for the gather to finish "
                 "(advance the clock), then retry the build \u2014 "
                 "or pick a different free 3x3 site. Verified "
                 "alternative site: (98,105,65) \u2014 far from any "
                 "hostile, but off the path dwarves walk.")
        other_units = (
            "site not free: tile 95,95 is STAIR_DOWN; tile 96,95 "
            "has stale building occupancy; tile 96,96 has stale "
            "building occupancy; tile 97,95 has stale building "
            "occupancy; tile 97,96 has stale building occupancy; "
            "plant at 97,96; plant at 97,95; unit at 95,96; unit "
            "at 96,96; unit at 96,97; unit at 96,97; unit at "
            "95,97; unit at 97,96; building Wagon #0 overlaps "
            "site. Fix: gather the blocking plant(s) first "
            "(designate_gather on a small box covering (95,95)), "
            "wait for the gather to finish (advance the clock), "
            "then retry the build \u2014 or pick a different free "
            "3x3 site. Verified alternative site: (97,102,65) "
            "\u2014 far from any hostile, but with the other "
            "workshops.")
        no_plant = stair.replace(
            "; plant at 97,96; plant at 97,95", "")
        self.assertNotIn("plant at", no_plant)
        det = LoopDetector()
        gather, build = self._gap_actions()

        def _mason_fail(reason):
            return {"action": "build_workshop",
                    "kwargs": {"kind": "Mason", "pos": [95, 95, 65]},
                    "reason": reason,
                    "goal_key": "build_workshop:fdbb3f8a",
                    "ok": False}

        out = _feed(det, [_mason_fail(stair), gather,
                          _mason_fail(other_units), build,
                          _mason_fail(no_plant)])
        # (Filter on the goal key, not the action: the gap
        # "build a still" action is also a build_workshop.)
        reasons = {a["reason"] for a in det.recent(5)
                   if a["goal_key"] == "build_workshop:fdbb3f8a"}
        self.assertEqual(len(reasons), 1)
        reason = reasons.pop()
        self.assertNotIn("plant at", reason)
        self.assertNotIn("unit at", reason)
        self.assertNotIn("fix:", reason)
        self.assertIsNotNone(out)
        self.assertEqual(out["kind"], "recurring")
        self.assertEqual(out["count"], 3)

    def test_different_failure_reasons_do_not_merge(self):
        # Same action+kwargs, mason no-stone vs mason site-not-free:
        # genuinely different failures, no verdict at 3.
        det = LoopDetector()
        gather, build = self._gap_actions()
        no_stone = {
            "action": "build_workshop",
            "kwargs": {"kind": "Mason", "pos": [111, 91, 65]},
            "reason": "no accessible material for a mason workshop "
                      "(needs 1 stone (boulder)) \u2014 dig stone "
                      "first (designate_dig \u2014 needs a dwarf "
                      "with the MINER labor and a pick) Fix: chop a "
                      "tree (action chop) for wood, or dig for "
                      "stone. Wood: 515.",
            "goal_key": "build_workshop:fdbb3f8a", "ok": False}
        wall = dict(no_stone)
        wall["reason"] = (
            "site not free: tile 95,95 is WALL; tile 95,96 is WALL; "
            "tile 95,97 is WALL; tile 96,95 is WALL; tile 96,96 is "
            "WALL; tile 96,97 is WALL; tile 97,95 is WALL; tile "
            "97,96 is WALL; tile 97,97 is WALL. Fix: pick a "
            "different free 3x3 site on open ground. No verified "
            "alternative site on hand (reachability cannot be "
            "checked without a from-point) \u2014 query "
            "/v1/sites?kind=workshop&w=3&h=3 for verified sites.")
        out = _feed(det, [no_stone, gather, wall, build, no_stone])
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


class TestWithinEpisodeEscalation(unittest.TestCase):
    """Audit finding #5: a loop that never breaks must escalate on
    its own — severity cannot stay 1 forever just because no
    different key intervened to close the episode.

    Live S2 (executed/failed stream): nobles:manager repeated 24
    ticks, kitchen set_kitchen_exclusion 69 executions, drink:brew
    14 — every verdict severity 1. The gaps between those attempts
    were backoff refusals and log rows, neither fed to the detector,
    so the episode never closed. Legitimate streaks top out at 3
    (scratch gather re-marking 3x; every live drink:brew repeat
    event is count=3), so severity 2 lands at the 4th verdict:
    repeat streak 6, recurring window-count 6.
    """

    def _severities(self, attempts):
        """Feed attempts; return [(count, severity, kind,
        suggestion)] for each verdict, in order."""
        det = LoopDetector()
        out = []
        for i, a in enumerate(attempts):
            v = det.observe(a["action"], a["kwargs"], a["reason"],
                            ok=a.get("ok"), tick=a.get("tick", 100 + i),
                            goal_key=a.get("goal_key", ""))
            if v is not None:
                out.append((v["count"], v["severity"], v["kind"],
                            v["suggestion"]))
        return out

    def test_repeat_streak_escalates_within_episode(self):
        # 9 identical brews in a row: verdicts at streaks 3..9.
        seq = self._severities([_brew()] * 9)
        self.assertEqual([c for c, _, _, _ in seq],
                         [3, 4, 5, 6, 7, 8, 9])
        self.assertEqual([s for _, s, _, _ in seq],
                         [1, 1, 1, 2, 2, 2, 3])
        self.assertTrue(all(k == "repeat" for _, _, k, _ in seq))
        # The escalation is persistence, not recurrence: the
        # suggestion must not claim the loop recurred.
        self.assertIn("without a break", seq[3][3])
        self.assertNotIn("recurred", seq[3][3])

    def test_short_legitimate_streak_stays_severity_one(self):
        # 2-3 ticks of the same brew is a retry / a chain being
        # worked through, not a stuck loop: severity 1, and 2 in
        # a row is not a verdict at all.
        self.assertEqual(self._severities([_brew()] * 2), [])
        seq = self._severities([_brew()] * 3)
        self.assertEqual(len(seq), 1)
        self.assertEqual(seq[0][1], 1)

    def test_recurring_failures_escalate_without_a_break(self):
        # The live brew shape: failures with gaps the detector
        # never sees (backoff refusals are not fed), so the fed
        # stream is fail, gather, fail, build, fail, fail, fail.
        # The first verdict is recurring count 3 severity 1; the
        # streak then keeps failing and severity must still rise.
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
        seq = self._severities([fail, gather, fail, build, fail,
                                fail, fail, fail])
        self.assertEqual([(c, s) for c, s, _, _ in seq],
                         [(3, 1), (4, 1), (3, 1), (4, 2)])
        self.assertEqual([k for _, _, k, _ in seq],
                         ["recurring", "recurring",
                          "repeat", "repeat"])
        self.assertIn("without a break", seq[3][3])

    def test_reset_clears_the_episode_count(self):
        # A reset is a fresh run: a loop that already escalated
        # does not carry its within-episode count into the new run.
        det = LoopDetector()
        _feed(det, [_brew()] * 6)
        det.reset()
        out = _feed(det, [_brew()] * 3)
        self.assertIsNotNone(out)
        self.assertEqual(out["severity"], 1)


if __name__ == "__main__":
    unittest.main()
