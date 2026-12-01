"""Unit tests for the R2-4 watcher continuity module (offline).

The module is pure logic over the drain stream — no DFHack/RPC, no
game — so every test here runs against fabricated drain cycles.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import watcher as w  # noqa: E402


def _ev(type_, tick, key=None, data=None, year=129):
    """One converted watcher event, in the shape WatcherDrainer
    returns (dedup_key present exactly when the record carries an
    identity the bus can dedup on). ``year`` defaults to the
    fort's current year; pass ``year=None`` for a year-less
    record (old log lines)."""
    event = {"type": type_, "tick": tick, "data": data or {}}
    if year is not None:
        event["year"] = year
    if key is not None:
        event["dedup_key"] = key
    return event


def _abs(year, tick):
    """Absolute tick, mirroring the tracker's clock."""
    return year * w.TICKS_PER_YEAR + tick


class TestRecordIdentity(unittest.TestCase):
    def test_dedup_key_preferred(self):
        self.assertEqual(
            w.record_identity(_ev("job_completed", 5000,
                                  key="job_completed:7")),
            "job_completed:7")

    def test_fallback_is_type_tick_data(self):
        # invasion carries no dedup_key: same tick + args is one
        # record, different args are not.
        a = w.record_identity(_ev("invasion", 100, data={"args": ["GOBLIN"]}))
        b = w.record_identity(_ev("invasion", 100, data={"args": ["GOBLIN"]}))
        c = w.record_identity(_ev("invasion", 100, data={"args": ["ELF"]}))
        d = w.record_identity(_ev("invasion", 101, data={"args": ["GOBLIN"]}))
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertNotEqual(a, d)

    def test_fallback_includes_year(self):
        # VG-48: the same tick in a different year is a different
        # record — otherwise a genuine new-year record would be
        # dropped as a duplicate of last year's.
        a = w.record_identity(_ev("invasion", 100, data={"args": ["GOBLIN"]},
                                  year=129))
        b = w.record_identity(_ev("invasion", 100, data={"args": ["GOBLIN"]},
                                  year=130))
        self.assertNotEqual(a, b)

    def test_data_key_order_irrelevant(self):
        a = w.record_identity(_ev("report", 9, data={"a": 1, "b": 2}))
        b = w.record_identity(_ev("report", 9, data={"b": 2, "a": 1}))
        self.assertEqual(a, b)

    def test_malformed(self):
        with self.assertRaises(ValueError):
            w.record_identity("not a dict")
        with self.assertRaises(ValueError):
            w.record_identity({"tick": 1})
        with self.assertRaises(ValueError):
            w.record_identity({"type": "", "tick": 1})
        with self.assertRaises(ValueError):
            w.record_identity({"type": "x", "tick": 1, "data": [1, 2]})


class TestResume(unittest.TestCase):
    def test_fresh_start(self):
        tracker = w.WatcherContinuity()
        self.assertFalse(tracker.restored)
        self.assertIsNone(tracker.state_error)
        rep = tracker.resume_report()
        self.assertFalse(rep["restored"])
        self.assertEqual(rep["offset"], 0)
        self.assertIsNone(rep["last_tick"])
        self.assertEqual(rep["seen_count"], 0)

    def test_save_and_resume_drops_replays(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "watcher-continuity.json"
            tracker = w.WatcherContinuity(state_path=path)
            events = [_ev("job_completed", 100, key="job_completed:1"),
                      _ev("unit_death", 120, key="unit_death:9")]
            rep = tracker.note_drain(offset_before=0, offset_after=80,
                                     events=events, game_tick=_abs(129, 120),
                                     now=1000.0)
            self.assertEqual(rep["status"], "ok")
            self.assertEqual(rep["events_new"], 2)
            # A new tracker on the same state file resumes: the same
            # records are duplicates, not new events.
            resumed = w.WatcherContinuity(state_path=path)
            self.assertTrue(resumed.restored)
            self.assertIsNone(resumed.state_error)
            self.assertEqual(resumed.offset, 80)
            self.assertEqual(resumed.last_tick, _abs(129, 120))
            self.assertEqual(resumed.resume_report()["seen_count"], 2)
            rep2 = resumed.note_drain(offset_before=80, offset_after=80,
                                      events=events, game_tick=_abs(129, 120),
                                      now=1001.0)
            self.assertEqual(rep2["events_new"], 0)
            self.assertEqual(rep2["duplicates_dropped"], 2)
            self.assertEqual(rep2["status"], "ok")

    def test_corrupt_state_starts_fresh_and_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "watcher-continuity.json"
            path.write_text("{not json")
            tracker = w.WatcherContinuity(state_path=path)
            self.assertFalse(tracker.restored)
            self.assertIsNotNone(tracker.state_error)
            self.assertEqual(tracker.offset, 0)

    def test_wrong_version_starts_fresh_and_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "watcher-continuity.json"
            path.write_text(json.dumps({"version": 99, "offset": 5}))
            tracker = w.WatcherContinuity(state_path=path)
            self.assertFalse(tracker.restored)
            self.assertIsNotNone(tracker.state_error)
            self.assertEqual(tracker.offset, 0)


class TestDedup(unittest.TestCase):
    def test_same_record_twice_in_one_drain(self):
        tracker = w.WatcherContinuity()
        event = _ev("job_completed", 100, key="job_completed:1")
        rep = tracker.note_drain(offset_before=0, offset_after=40,
                                 events=[event, event], game_tick=_abs(129, 100),
                                 now=1000.0)
        self.assertEqual(rep["events_new"], 1)
        self.assertEqual(rep["duplicates_dropped"], 1)

    def test_same_record_across_drains(self):
        tracker = w.WatcherContinuity()
        event = _ev("report", 100, key="report:306|50|x")
        tracker.note_drain(offset_before=0, offset_after=40,
                           events=[event], game_tick=_abs(129, 100), now=1000.0)
        rep = tracker.note_drain(offset_before=40, offset_after=40,
                                 events=[event], game_tick=_abs(129, 100), now=1001.0)
        self.assertEqual(rep["events_new"], 0)
        self.assertEqual(rep["duplicates_dropped"], 1)

    def test_different_records_pass(self):
        tracker = w.WatcherContinuity()
        rep = tracker.note_drain(
            offset_before=0, offset_after=80,
            events=[_ev("job_completed", 100, key="job_completed:1"),
                    _ev("job_completed", 101, key="job_completed:2")],
            game_tick=_abs(129, 101), now=1000.0)
        self.assertEqual(rep["events_new"], 2)
        self.assertEqual(rep["duplicates_dropped"], 0)


class TestTruncation(unittest.TestCase):
    def test_offset_reset_is_reported_and_replay_deduped(self):
        tracker = w.WatcherContinuity()
        events = [_ev("job_completed", 100, key="job_completed:1"),
                  _ev("unit_death", 120, key="unit_death:9")]
        tracker.note_drain(offset_before=0, offset_after=80,
                           events=events, game_tick=_abs(129, 120), now=1000.0)
        # The log file shrank (rotation): the drainer reset to 0 and
        # re-read from the start. The rotated log holds only the
        # first record (40 bytes), so the new offset is below the old.
        rep = tracker.note_drain(offset_before=80, offset_after=40,
                                 events=events[:1], game_tick=_abs(129, 120),
                                 now=1001.0)
        self.assertEqual(rep["status"], "gap")
        self.assertEqual(rep["kind"], "log_truncated")
        self.assertFalse(rep["needs_reinstall"])
        self.assertEqual(rep["events_new"], 0)
        self.assertEqual(rep["duplicates_dropped"], 1)
        self.assertIn("truncated", rep["detail"])

    def test_no_truncation_when_offset_advances(self):
        tracker = w.WatcherContinuity()
        rep = tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 100, key="job_completed:1")],
            game_tick=_abs(129, 100), now=1000.0)
        self.assertEqual(rep["status"], "ok")
        self.assertIsNone(rep["kind"])


class TestStall(unittest.TestCase):
    def _tracker(self):
        # Small thresholds so the test runs in a few drains.
        return w.WatcherContinuity(stall_polls=3, stall_ticks=10)

    def test_stall_after_thresholds(self):
        tracker = self._tracker()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 100, key="job_completed:1")],
            game_tick=_abs(129, 100), now=1000.0)
        rep = tracker.note_drain(offset_before=40, offset_after=40,
                                 events=[], game_tick=_abs(129, 105), now=1001.0)
        self.assertEqual(rep["status"], "ok")  # 1 poll, 5 ticks
        rep = tracker.note_drain(offset_before=40, offset_after=40,
                                 events=[], game_tick=_abs(129, 108), now=1002.0)
        self.assertEqual(rep["status"], "ok")  # 2 polls, 8 ticks
        rep = tracker.note_drain(offset_before=40, offset_after=40,
                                 events=[], game_tick=_abs(129, 111), now=1003.0)
        self.assertEqual(rep["status"], "gap")
        self.assertEqual(rep["kind"], "watcher_stalled")
        self.assertTrue(rep["needs_reinstall"])
        self.assertIn("stalled", rep["detail"])

    def test_no_stall_when_game_paused(self):
        # The tick does not advance: a quiet fort is not a dead
        # watcher, however many polls pass.
        tracker = self._tracker()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 100, key="job_completed:1")],
            game_tick=_abs(129, 100), now=1000.0)
        for i in range(5):
            rep = tracker.note_drain(
                offset_before=40, offset_after=40, events=[],
                game_tick=_abs(129, 100), now=1001.0 + i)
        self.assertEqual(rep["status"], "ok")
        self.assertEqual(rep["polls_since_record"], 5)
        self.assertEqual(rep["ticks_since_record"], 0)

    def test_no_stall_when_tick_unknown(self):
        tracker = self._tracker()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 100, key="job_completed:1")],
            game_tick=None, now=1000.0)
        for i in range(5):
            rep = tracker.note_drain(
                offset_before=40, offset_after=40, events=[],
                game_tick=None, now=1001.0 + i)
        self.assertEqual(rep["status"], "ok")

    def test_record_resets_stall_counters(self):
        tracker = self._tracker()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 100, key="job_completed:1")],
            game_tick=_abs(129, 100), now=1000.0)
        tracker.note_drain(offset_before=40, offset_after=40,
                           events=[], game_tick=_abs(129, 108), now=1001.0)
        tracker.note_drain(offset_before=40, offset_after=40,
                           events=[], game_tick=_abs(129, 109), now=1002.0)
        rep = tracker.note_drain(
            offset_before=40, offset_after=80,
            events=[_ev("job_completed", 110, key="job_completed:2")],
            game_tick=_abs(129, 110), now=1003.0)
        self.assertEqual(rep["status"], "ok")
        self.assertEqual(rep["polls_since_record"], 0)
        self.assertEqual(rep["ticks_since_record"], 0)

    def test_polls_alone_do_not_stall(self):
        # Many polls but the tick barely advanced: not a stall.
        tracker = self._tracker()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 100, key="job_completed:1")],
            game_tick=_abs(129, 100), now=1000.0)
        for i in range(5):
            rep = tracker.note_drain(
                offset_before=40, offset_after=40, events=[],
                game_tick=_abs(129, 101), now=1001.0 + i)
        self.assertEqual(rep["status"], "ok")


class TestTickRegression(unittest.TestCase):
    def test_regression_is_reported_and_needs_reinstall(self):
        tracker = w.WatcherContinuity()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 5000, key="job_completed:1")],
            game_tick=_abs(129, 5000), now=1000.0)
        rep = tracker.note_drain(
            offset_before=40, offset_after=80,
            events=[_ev("job_completed", 100, key="job_completed:2")],
            game_tick=_abs(129, 100), now=1001.0)
        self.assertEqual(rep["status"], "gap")
        self.assertEqual(rep["kind"], "tick_regression")
        self.assertTrue(rep["needs_reinstall"])
        self.assertIn("reloaded", rep["detail"])
        # The tick baseline reset to the new run: later records in
        # the new run pass normally.
        rep2 = tracker.note_drain(
            offset_before=80, offset_after=120,
            events=[_ev("job_completed", 150, key="job_completed:3")],
            game_tick=_abs(129, 150), now=1002.0)
        self.assertEqual(rep2["status"], "ok")

    def test_duplicate_with_old_tick_is_not_a_regression(self):
        # Dedup runs before the tick check: a replayed record with
        # an old tick is a duplicate, not a reload.
        tracker = w.WatcherContinuity()
        event = _ev("job_completed", 5000, key="job_completed:1")
        tracker.note_drain(offset_before=0, offset_after=40,
                           events=[event], game_tick=_abs(129, 5000), now=1000.0)
        rep = tracker.note_drain(offset_before=40, offset_after=40,
                                 events=[event], game_tick=_abs(129, 5000),
                                 now=1001.0)
        self.assertEqual(rep["status"], "ok")
        self.assertIsNone(rep["kind"])
        self.assertEqual(rep["duplicates_dropped"], 1)

    def test_window_cleared_on_regression(self):
        # A reloaded world reuses ids: a record with a pre-reload
        # identity is treated as new after the regression, not
        # dropped as a duplicate.
        tracker = w.WatcherContinuity()
        old = _ev("job_completed", 5000, key="job_completed:1")
        tracker.note_drain(offset_before=0, offset_after=40,
                           events=[old], game_tick=_abs(129, 5000), now=1000.0)
        tracker.note_drain(
            offset_before=40, offset_after=80,
            events=[_ev("job_completed", 100, key="job_completed:2")],
            game_tick=_abs(129, 100), now=1001.0)
        rep = tracker.note_drain(
            offset_before=80, offset_after=120,
            events=[_ev("job_completed", 5000, key="job_completed:1")],
            game_tick=_abs(129, 5000), now=1002.0)
        self.assertEqual(rep["events_new"], 1)
        self.assertEqual(rep["duplicates_dropped"], 0)


class TestMalformedInput(unittest.TestCase):
    def test_bad_events_container(self):
        tracker = w.WatcherContinuity()
        with self.assertRaises(TypeError):
            tracker.note_drain(offset_before=0, offset_after=0,
                               events="not a list", game_tick=_abs(129, 1))

    def test_bad_event_record(self):
        tracker = w.WatcherContinuity()
        with self.assertRaises(ValueError):
            tracker.note_drain(offset_before=0, offset_after=0,
                               events=["not a dict"], game_tick=_abs(129, 1))

    def test_negative_offset(self):
        tracker = w.WatcherContinuity()
        with self.assertRaises(ValueError):
            tracker.note_drain(offset_before=-1, offset_after=0,
                               events=[], game_tick=_abs(129, 1))
        with self.assertRaises(ValueError):
            tracker.note_drain(offset_before=0, offset_after=-5,
                               events=[], game_tick=_abs(129, 1))

    def test_bad_game_tick(self):
        tracker = w.WatcherContinuity()
        with self.assertRaises(TypeError):
            tracker.note_drain(offset_before=0, offset_after=0,
                               events=[], game_tick="100")

    def test_bad_now(self):
        tracker = w.WatcherContinuity()
        with self.assertRaises(TypeError):
            tracker.note_drain(offset_before=0, offset_after=0,
                               events=[], game_tick=_abs(129, 1), now="soon")

    def test_bad_thresholds(self):
        with self.assertRaises(ValueError):
            w.WatcherContinuity(stall_polls=0)
        with self.assertRaises(ValueError):
            w.WatcherContinuity(stall_ticks=0)
        with self.assertRaises(ValueError):
            w.WatcherContinuity(max_seen=0)
        with self.assertRaises(ValueError):
            w.WatcherContinuity(stall_repeat_polls=0)


class TestStateRoundTrip(unittest.TestCase):
    def test_state_persists_counters_and_seen(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "watcher-continuity.json"
            tracker = w.WatcherContinuity(state_path=path)
            tracker.note_drain(
                offset_before=0, offset_after=40,
                events=[_ev("job_completed", 100, key="job_completed:1")],
                game_tick=_abs(129, 100), now=1000.0)
            tracker.note_drain(offset_before=40, offset_after=40,
                               events=[], game_tick=_abs(129, 105), now=1001.0)
            resumed = w.WatcherContinuity(state_path=path)
            self.assertTrue(resumed.restored)
            self.assertEqual(resumed.offset, 40)
            self.assertEqual(resumed.last_tick, _abs(129, 100))
            self.assertEqual(resumed.polls_since_record, 1)
            self.assertEqual(resumed.resume_report()["seen_count"], 1)


class TestYearBoundary(unittest.TestCase):
    """VG-48: the year tick wraps 403199 -> 0 at every New Year.
    The tracker orders on absolute ticks, so a boundary crossing
    is forward motion, never a reload."""

    def test_fall_30_boundary_crossing_is_not_a_regression(self):
        # Journal rows 14155/14158, 2026-12-01 ~04:13 UTC: the
        # event-stream tick dropped ~403k -> ~1428 while the game
        # was never reloaded (no DF death, no reload_fort in the
        # window). The drain straddling the boundary mixes
        # pre-rollover records (up to 129:403197) with new-year
        # records (130:1128-7508); the old message reported the
        # batch max 403197 as the regressing tick.
        tracker = w.WatcherContinuity()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 402475,
                        key="job_completed:1")],
            game_tick=_abs(129, 402475), now=1000.0)
        rep = tracker.note_drain(
            offset_before=40, offset_after=120,
            events=[_ev("job_completed", 403197,
                        key="job_completed:2", year=129),
                    _ev("job_completed", 1428,
                        key="job_completed:3", year=130)],
            game_tick=_abs(130, 1428), now=1001.0)
        self.assertEqual(rep["status"], "ok")
        self.assertIsNone(rep["kind"])
        self.assertFalse(rep["needs_reinstall"])
        self.assertEqual(rep["events_new"], 2)
        # The next drain is all new-year ticks, still forward.
        rep2 = tracker.note_drain(
            offset_before=120, offset_after=200,
            events=[_ev("job_completed", 4414,
                        key="job_completed:4", year=130),
                    _ev("job_completed", 7508,
                        key="job_completed:5", year=130)],
            game_tick=_abs(130, 7508), now=1002.0)
        self.assertEqual(rep2["status"], "ok")
        self.assertIsNone(rep2["kind"])
        self.assertEqual(tracker.last_tick, _abs(130, 7508))

    def test_fall_33_boundary_after_quiet_stretch_is_not_a_regression(self):
        # Journal row 15383: "a new record arrived at tick 215
        # below last-seen tick 397026" right before the fall-33
        # dismissals. The last record was 129:397026; the year
        # rolled over during a quiet stretch, and the first
        # post-rollover record (130:215) tripped the old check.
        tracker = w.WatcherContinuity()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 397026,
                        key="job_completed:1")],
            game_tick=_abs(129, 397026), now=1000.0)
        # Quiet drains while the game tick advances past the
        # boundary (default thresholds: no stall fires in 2 polls).
        tracker.note_drain(offset_before=40, offset_after=40,
                           events=[], game_tick=_abs(129, 403000),
                           now=1001.0)
        tracker.note_drain(offset_before=40, offset_after=40,
                           events=[], game_tick=_abs(130, 100),
                           now=1002.0)
        rep = tracker.note_drain(
            offset_before=40, offset_after=80,
            events=[_ev("job_completed", 215, key="job_completed:2",
                        year=130)],
            game_tick=_abs(130, 215), now=1003.0)
        self.assertEqual(rep["status"], "ok")
        self.assertIsNone(rep["kind"])
        self.assertFalse(rep["needs_reinstall"])

    def test_genuine_regression_same_year_still_flags(self):
        tracker = w.WatcherContinuity()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 5000, key="job_completed:1")],
            game_tick=_abs(129, 5000), now=1000.0)
        rep = tracker.note_drain(
            offset_before=40, offset_after=80,
            events=[_ev("job_completed", 100, key="job_completed:2")],
            game_tick=_abs(129, 100), now=1001.0)
        self.assertEqual(rep["status"], "gap")
        self.assertEqual(rep["kind"], "tick_regression")
        self.assertTrue(rep["needs_reinstall"])
        self.assertIn("reloaded", rep["detail"])

    def test_genuine_regression_earlier_year_still_flags(self):
        tracker = w.WatcherContinuity()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 100, key="job_completed:1",
                        year=130)],
            game_tick=_abs(130, 100), now=1000.0)
        rep = tracker.note_drain(
            offset_before=40, offset_after=80,
            events=[_ev("job_completed", 5000, key="job_completed:2",
                        year=129)],
            game_tick=_abs(129, 5000), now=1001.0)
        self.assertEqual(rep["kind"], "tick_regression")
        self.assertTrue(rep["needs_reinstall"])

    def test_message_names_the_regressing_record_not_the_batch_max(self):
        # VG-48 minimum: the old message printed max_new_tick, so
        # the fall-30 forensics read "a new record arrived at tick
        # 403197" for a drain whose regressing records were
        # new-year ticks. The regressing record here is 129:100;
        # the batch max is 129:4000 (still below last-seen 129:5000).
        tracker = w.WatcherContinuity()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 5000, key="job_completed:1")],
            game_tick=_abs(129, 5000), now=1000.0)
        rep = tracker.note_drain(
            offset_before=40, offset_after=120,
            events=[_ev("job_completed", 100, key="job_completed:2"),
                    _ev("job_completed", 4000, key="job_completed:3")],
            game_tick=_abs(129, 4000), now=1001.0)
        self.assertEqual(rep["kind"], "tick_regression")
        self.assertIn("a new record at year 129 tick 100",
                      rep["detail"])
        self.assertIn("below last-seen year 129 tick 5000",
                      rep["detail"])
        self.assertIn("drain max year 129 tick 4000", rep["detail"])

    def test_yearless_records_fall_back_to_raw_ticks(self):
        # Old log lines carry no year: they compare within the
        # last-seen year, which is the pre-VG-48 behaviour for
        # them (the live stream always carries a year).
        tracker = w.WatcherContinuity()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 5000, key="job_completed:1",
                        year=None)],
            game_tick=5000, now=1000.0)
        rep = tracker.note_drain(
            offset_before=40, offset_after=80,
            events=[_ev("job_completed", 100, key="job_completed:2",
                        year=None)],
            game_tick=100, now=1001.0)
        self.assertEqual(rep["kind"], "tick_regression")
        # ... and a forward year-less record passes.
        tracker2 = w.WatcherContinuity()
        tracker2.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 5000, key="job_completed:1",
                        year=None)],
            game_tick=5000, now=1000.0)
        rep2 = tracker2.note_drain(
            offset_before=40, offset_after=80,
            events=[_ev("job_completed", 6000, key="job_completed:2",
                        year=None)],
            game_tick=6000, now=1001.0)
        self.assertEqual(rep2["status"], "ok")

    def test_unorderable_record_is_new_but_no_verdict(self):
        # A record whose clock halves are not usable ints counts
        # as new and resets the stall counters, but can neither
        # trigger nor clear a regression.
        tracker = w.WatcherContinuity()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 5000, key="job_completed:1")],
            game_tick=_abs(129, 5000), now=1000.0)
        bad = {"type": "job_completed", "tick": "soon", "year": 129,
               "data": {}, "dedup_key": "job_completed:2"}
        rep = tracker.note_drain(offset_before=40, offset_after=80,
                                 events=[bad],
                                 game_tick=_abs(129, 5001),
                                 now=1001.0)
        self.assertEqual(rep["status"], "ok")
        self.assertEqual(rep["events_new"], 1)
        self.assertEqual(tracker.last_tick, _abs(129, 5000))
        # A bool tick is not a tick either (isinstance(True, int)).
        bad_bool = {"type": "job_completed", "tick": True, "year": 129,
                    "data": {}, "dedup_key": "job_completed:3"}
        rep2 = tracker.note_drain(offset_before=80, offset_after=120,
                                  events=[bad_bool],
                                  game_tick=_abs(129, 5002),
                                  now=1002.0)
        self.assertEqual(rep2["status"], "ok")
        self.assertEqual(tracker.last_tick, _abs(129, 5000))
        # And a year < 1 is unorderable.
        bad_year = {"type": "job_completed", "tick": 100, "year": 0,
                    "data": {}, "dedup_key": "job_completed:4"}
        rep3 = tracker.note_drain(offset_before=120, offset_after=160,
                                  events=[bad_year],
                                  game_tick=_abs(129, 5003),
                                  now=1003.0)
        self.assertEqual(rep3["status"], "ok")
        self.assertEqual(tracker.last_tick, _abs(129, 5000))

    def test_ticks_per_year_matches_store(self):
        # watcher.py mirrors store.TICKS_PER_YEAR to avoid an
        # import cycle (store imports watcher); pin them equal.
        from dfagent_harness.store import TICKS_PER_YEAR
        self.assertEqual(w.TICKS_PER_YEAR, TICKS_PER_YEAR)


class TestStallLatch(unittest.TestCase):
    """VG-48: a stall verdict asks for a reinstall only on the
    first drain past the thresholds, then every
    ``stall_repeat_polls`` drains. Between verifications the
    report still names the stall, but asks for nothing."""

    def _tracker(self):
        return w.WatcherContinuity(stall_polls=3, stall_ticks=10,
                                   stall_repeat_polls=5)

    def _empty(self, tracker, game_tick, now):
        return tracker.note_drain(offset_before=40, offset_after=40,
                                  events=[], game_tick=game_tick,
                                  now=now)

    def test_first_verdict_then_latch_then_repeat(self):
        tracker = self._tracker()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 100, key="job_completed:1")],
            game_tick=_abs(129, 100), now=1000.0)
        # Polls 1-2: below the poll threshold.
        for i in (1, 2):
            rep = self._empty(tracker, _abs(129, 100 + 4 * i),
                              1000.0 + i)
            self.assertEqual(rep["status"], "ok")
        # Poll 3: first verdict — reinstall asked.
        rep = self._empty(tracker, _abs(129, 112), 1003.0)
        self.assertEqual(rep["status"], "gap")
        self.assertEqual(rep["kind"], "watcher_stalled")
        self.assertTrue(rep["needs_reinstall"])
        self.assertIn("watcher stalled", rep["detail"])
        # Polls 4-7: still stalled, already reported — no ask.
        for i in (4, 5, 6, 7):
            rep = self._empty(tracker, _abs(129, 100 + 4 * i),
                              1000.0 + i)
            self.assertEqual(rep["status"], "gap")
            self.assertEqual(rep["kind"], "watcher_stalled")
            self.assertFalse(rep["needs_reinstall"])
            self.assertIn("still stalled", rep["detail"])
        # Poll 8: (8 - 3) % 5 == 0 — repeat verification.
        rep = self._empty(tracker, _abs(129, 132), 1008.0)
        self.assertEqual(rep["kind"], "watcher_stalled")
        self.assertTrue(rep["needs_reinstall"])

    def test_record_resets_latch(self):
        tracker = self._tracker()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 100, key="job_completed:1")],
            game_tick=_abs(129, 100), now=1000.0)
        for i in (1, 2, 3):
            self._empty(tracker, _abs(129, 100 + 4 * i), 1000.0 + i)
        # A new record arrives: counters reset, so the next quiet
        # stretch must cross the thresholds again before any
        # verdict.
        rep = tracker.note_drain(
            offset_before=40, offset_after=80,
            events=[_ev("job_completed", 140, key="job_completed:2")],
            game_tick=_abs(129, 140), now=1004.0)
        self.assertEqual(rep["status"], "ok")
        self.assertEqual(rep["polls_since_record"], 0)
        rep = self._empty(tracker, _abs(129, 144), 1005.0)
        self.assertEqual(rep["status"], "ok")

    def test_stall_ticks_measured_across_year_boundary(self):
        # The stall check runs on absolute ticks: a boundary
        # crossing mid-quiet-stretch still counts the advance.
        # With raw year_ticks the advance would read negative and
        # the check would go blind.
        tracker = w.WatcherContinuity(stall_polls=2, stall_ticks=150)
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 403100,
                        key="job_completed:1", year=129)],
            game_tick=_abs(129, 403100), now=1000.0)
        rep = self._empty(tracker, _abs(130, 50), 1001.0)
        self.assertEqual(rep["status"], "ok")  # 1 poll < 2
        self.assertEqual(rep["ticks_since_record"], 150)
        rep = self._empty(tracker, _abs(130, 100), 1002.0)
        self.assertEqual(rep["kind"], "watcher_stalled")
        self.assertTrue(rep["needs_reinstall"])
        self.assertEqual(rep["ticks_since_record"], 200)


if __name__ == "__main__":
    unittest.main()
