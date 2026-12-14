"""Offline tests for RR4-1: deferred-decision ages and loop
memory survive a daemon restart.

THR-B's starved tier needs STARVED_AGE_TICKS (10000) game ticks
of deferral, but ``_deferred_first_seen`` was per daemon run —
every restart reset ages to 0 and re-starved an aged decision
(live journal: needs:craft deferred at age 26544, id 971, then
ages reset on restart and no starved row since). The same
family: ``loop_block_history`` read only the newest 1000 events
(a still-open block older than the window was lost) and
``craft_futility_history`` read the OLDEST 200 (a fresh
engagement past 200 marker rows was never read at all).

Fixtures use live-observed shapes: the needs:craft P4
``queue_job make_craft`` at Craftsdwarfs #10 deferred at age
26544 (live id 971, thr-b-live-obs), the fresh P1 production
``make_barrel`` at Carpenters #3, and the craft-futility block
detail ``_block`` writes (marker + "fell from <a> to <b>").
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.planner import (  # noqa: E402
    STARVED_AGE_TICKS, Decision, Journal, Planner,
    _decision_sort_key, _deferred_ages,
    rebuild_craft_futility, rebuild_deferred_first_seen,
    rebuild_loop_blocks)
from dfagent_harness.store import TICKS_PER_YEAR  # noqa: E402

YEAR = 1050
TICK = 100000
ABS = YEAR * TICKS_PER_YEAR + TICK

CRAFT_REASON = (
    "craft relief is futile: 3 crafts queued while Udib "
    "Kinrigòth's CraftObject focus fell from -80000 to -80600 "
    "— the crafts are made by another dwarf, not the needy "
    "one, so the need never lifts. Enable WOOD_CRAFT on Udib "
    "Kinrigòth and let him make the next craft instead of "
    "re-queueing.")


def _craft():
    return Decision(
        priority=4, domain="needs",
        decision="make a wood craft (craft relief)",
        reason="a citizen's CraftObject need is deeply unmet",
        action="queue_job",
        kwargs={"building_id": 10, "job": "make_craft",
                "count": 1},
        goal_key="needs:craft")


def _fresh():
    return Decision(
        priority=1, domain="production",
        decision="make a barrel", reason="fresh P1 production",
        action="queue_job",
        kwargs={"building_id": 3, "job": "make_barrel",
                "count": 1},
        goal_key="production:fresh-1")


def _log_deferred(journal, decision, age, tick=TICK, year=YEAR):
    return journal.log_decision(
        decision, tick, year, ok=None, status="deferred",
        result="deferred: non-survival budget cap reached "
               "(1 per tick)",
        fallback_reason="decider_rule",
        detail={"age_ticks": age, "effective_priority": 1,
                "budget": "other"})


class TestDeferredAgeRebuild(unittest.TestCase):
    def test_aged_deferral_survives_planner_restart(self):
        # The RR4-1 core: needs:craft deferred at the live age
        # 26544 in the journal's latest batch; a fresh Planner
        # (the restart) resumes with the age intact, so the
        # starved tier still promotes it ahead of fresh P1
        # production on the first post-restart tick.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            _log_deferred(journal, _craft(), 26544)
            journal.log_decision(
                _fresh(), TICK, YEAR, ok=True, status="executed",
                result="queued", fallback_reason="decider_rule")
            planner = Planner(client=None, journal=journal)
            self.assertEqual(
                planner._deferred_first_seen,
                {"needs:craft": ABS - 26544})
            queue = planner.deferred_queue()
            self.assertEqual(len(queue), 1)
            self.assertEqual(queue[0]["goal_key"], "needs:craft")
            self.assertEqual(queue[0]["age_ticks"], 26544)
            ages = _deferred_ages(planner._deferred_first_seen,
                                  ABS)
            self.assertGreaterEqual(ages["needs:craft"],
                                    STARVED_AGE_TICKS)
            order = sorted([_fresh(), _craft()],
                           key=lambda d: _decision_sort_key(d, ages))
            self.assertEqual([d.goal_key for d in order],
                             ["needs:craft", "production:fresh-1"])
            journal.close()

    def test_episode_closed_by_later_batch_not_resurrected(self):
        # tick() prunes first-seen for goals not deferred that
        # tick; replay must match: a later batch without the
        # goal (absent) or with it executed closes the episode.
        for closer in ("absent", "executed"):
            with self.subTest(closer=closer), \
                    tempfile.TemporaryDirectory() as tmp:
                journal = Journal(Path(tmp) / "j.db")
                _log_deferred(journal, _craft(), 26544)
                later = _fresh() if closer == "absent" else _craft()
                journal.log_decision(
                    later, TICK + 3000, YEAR, ok=True,
                    status="executed", result="queued",
                    fallback_reason="decider_rule")
                self.assertEqual(journal.deferred_history(), [])
                planner = Planner(client=None, journal=journal)
                self.assertEqual(planner._deferred_first_seen, {})
                journal.close()

    def test_later_non_deferred_row_same_batch_closes(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            _log_deferred(journal, _craft(), 26544)
            journal.log_decision(
                _craft(), TICK, YEAR, ok=None, status="blocked",
                result="blocked: cause",
                fallback_reason="decider_rule")
            self.assertEqual(journal.deferred_history(), [])
            journal.close()

    def test_rewind_prune_clears_durably(self):
        # Restart onto a save rewound past the last deferral:
        # the age drops before decide() can promote on it, the
        # clear is journalled, and a second restart does not
        # resurrect it.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            _log_deferred(journal, _craft(), 26544)
            planner = Planner(client=None, journal=journal)
            planner._prune_rebuilt_deferred(ABS - 5000, TICK - 5000,
                                            YEAR)
            self.assertEqual(planner._deferred_first_seen, {})
            self.assertEqual(planner.deferred_queue(), [])
            events = journal.recent_events(
                kind="deferred_age_cleared")
            self.assertEqual(len(events), 1)
            planner2 = Planner(client=None, journal=journal)
            self.assertEqual(planner2._deferred_first_seen, {})
            journal.close()

    def test_confirm_at_or_past_last_deferral_keeps_age(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            _log_deferred(journal, _craft(), 26544)
            planner = Planner(client=None, journal=journal)
            planner._prune_rebuilt_deferred(ABS, TICK, YEAR)
            self.assertEqual(
                planner._deferred_first_seen,
                {"needs:craft": ABS - 26544})
            self.assertEqual(planner._deferred_rebuilt, {})
            journal.close()

    def test_malformed_rows_never_raise_or_promote(self):
        rows = [
            None, "junk", {},
            {"goal_key": "", "abs_tick": ABS},
            {"goal_key": "needs:craft", "abs_tick": "soon"},
            {"goal_key": "needs:craft", "abs_tick": True},
            # Age past tick 0: corrupt, skipped outright.
            {"goal_key": "needs:craft", "abs_tick": 100,
             "detail": {"age_ticks": 26544}},
        ]
        state = rebuild_deferred_first_seen(rows)
        self.assertEqual(state["first_seen"], {})
        self.assertEqual(rebuild_deferred_first_seen("junk"),
                         {"first_seen": {}, "rebuilt": {},
                          "records": []})
        # Missing/malformed age reads as 0, never a promotion.
        for detail in (None, {}, {"age_ticks": "old"},
                       {"age_ticks": -5}, {"age_ticks": True}):
            state = rebuild_deferred_first_seen([{
                "id": 1, "goal_key": "needs:craft",
                "abs_tick": ABS, "priority": 4,
                "detail": detail}])
            self.assertEqual(state["first_seen"],
                             {"needs:craft": ABS})


class TestLoopHistoryWindows(unittest.TestCase):
    def _filler_pairs(self, journal, count, start=0):
        for i in range(start, start + count):
            detail = (f"dig_to_completion goal=expansion:dig-{i} "
                      f"at [1, 2, 3] is blocked until its cause "
                      f"clears :: site not free")
            journal.log_event("loop_blocked", detail, tick=1000 + i)
            journal.log_event(
                "loop_unblocked",
                detail.replace(
                    "is blocked until its cause clears",
                    "is back on the table — its cause cleared"),
                tick=1000 + i)

    def test_open_block_older_than_window_survives(self):
        # Still-open block buried under >1000 newer events: the
        # opener is returned however old, and the rebuild
        # resumes with the block in force.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            journal.log_event(
                "loop_blocked",
                "queue_job goal=production:barrels at [10, 20, 55] "
                "is blocked until its cause clears :: no wood",
                tick=500)
            self._filler_pairs(journal, 600)  # 1200 events
            rows = journal.loop_block_history()
            self.assertLessEqual(len(rows), 1001)
            rebuilt = rebuild_loop_blocks(rows)
            key = ("queue_job", "production:barrels",
                   (10, 20, 55))
            self.assertIn(key, rebuilt["failed"])
            planner = Planner(client=None, journal=journal)
            self.assertIn(key, planner._failed)
            journal.close()

    def test_cleared_block_older_than_window_not_resurrected(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            journal.log_event(
                "loop_blocked",
                "queue_job goal=production:barrels at [10, 20, 55] "
                "is blocked until its cause clears :: no wood",
                tick=500)
            journal.log_event(
                "loop_unblocked",
                "queue_job goal=production:barrels at [10, 20, 55] "
                "is back on the table — its cause cleared "
                ":: no wood",
                tick=600)
            self._filler_pairs(journal, 600)
            rebuilt = rebuild_loop_blocks(
                journal.loop_block_history())
            self.assertEqual(rebuilt["failed"], {})
            journal.close()

    def test_craft_engagement_past_oldest_200_is_read(self):
        # The craft read was ORDER BY id ASC LIMIT 200: past 200
        # marker rows a fresh engagement was invisible. Now the
        # newest window plus the open opener are read.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            for i in range(150):  # 300 marker rows, all cleared
                journal.log_event(
                    "loop_blocked",
                    "queue_job goal=needs:craft is blocked until "
                    f"its cause clears :: {CRAFT_REASON}",
                    tick=1000 + i)
                journal.log_event(
                    "loop_unblocked",
                    "queue_job goal=needs:craft is back on the "
                    f"table — its cause cleared :: {CRAFT_REASON}",
                    tick=1000 + i)
            journal.log_event(
                "loop_blocked",
                "queue_job goal=needs:craft is blocked until its "
                f"cause clears :: {CRAFT_REASON}",
                tick=109000)
            rows = journal.craft_futility_history()
            self.assertLessEqual(len(rows), 201)
            rebuilt = rebuild_craft_futility(rows)
            self.assertIsNotNone(rebuilt["failed"])
            self.assertEqual(rebuilt["engaged_tick"], 109000)
            planner = Planner(client=None, journal=journal)
            self.assertIn(("queue_job", "needs:craft", ()),
                          planner._failed)
            journal.close()

    def test_open_craft_block_buried_under_marker_filler(self):
        # Marker rows for other goals (rebuild skips them) must
        # not push the still-open craft opener out of the read.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            journal.log_event(
                "loop_blocked",
                "queue_job goal=needs:craft is blocked until its "
                f"cause clears :: {CRAFT_REASON}",
                tick=109000)
            for i in range(300):
                journal.log_event(
                    "loop_blocked",
                    f"queue_job goal=needs:other-{i} is blocked "
                    f"until its cause clears :: {CRAFT_REASON}",
                    tick=110000 + i)
            rows = journal.craft_futility_history()
            self.assertLessEqual(len(rows), 201)
            rebuilt = rebuild_craft_futility(rows)
            self.assertIsNotNone(rebuilt["failed"])
            self.assertEqual(rebuilt["engaged_tick"], 109000)
            journal.close()

    def test_cleared_craft_block_not_resurrected(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            journal.log_event(
                "loop_blocked",
                "queue_job goal=needs:craft is blocked until its "
                f"cause clears :: {CRAFT_REASON}",
                tick=109000)
            journal.log_event(
                "loop_unblocked",
                "queue_job goal=needs:craft is back on the table "
                f"— its cause cleared :: {CRAFT_REASON}",
                tick=110000)
            for i in range(300):
                journal.log_event(
                    "loop_blocked",
                    f"queue_job goal=needs:other-{i} is blocked "
                    f"until its cause clears :: {CRAFT_REASON}",
                    tick=111000 + i)
            rebuilt = rebuild_craft_futility(
                journal.craft_futility_history())
            self.assertIsNone(rebuilt["failed"])
            journal.close()


if __name__ == "__main__":
    unittest.main()
