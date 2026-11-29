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


def _ev(type_, tick, key=None, data=None):
    """One converted watcher event, in the shape WatcherDrainer
    returns (dedup_key present exactly when the record carries an
    identity the bus can dedup on)."""
    event = {"type": type_, "tick": tick, "data": data or {}}
    if key is not None:
        event["dedup_key"] = key
    return event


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
                                     events=events, game_tick=120,
                                     now=1000.0)
            self.assertEqual(rep["status"], "ok")
            self.assertEqual(rep["events_new"], 2)
            # A new tracker on the same state file resumes: the same
            # records are duplicates, not new events.
            resumed = w.WatcherContinuity(state_path=path)
            self.assertTrue(resumed.restored)
            self.assertIsNone(resumed.state_error)
            self.assertEqual(resumed.offset, 80)
            self.assertEqual(resumed.last_tick, 120)
            self.assertEqual(resumed.resume_report()["seen_count"], 2)
            rep2 = resumed.note_drain(offset_before=80, offset_after=80,
                                      events=events, game_tick=120,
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
                                 events=[event, event], game_tick=100,
                                 now=1000.0)
        self.assertEqual(rep["events_new"], 1)
        self.assertEqual(rep["duplicates_dropped"], 1)

    def test_same_record_across_drains(self):
        tracker = w.WatcherContinuity()
        event = _ev("report", 100, key="report:306|50|x")
        tracker.note_drain(offset_before=0, offset_after=40,
                           events=[event], game_tick=100, now=1000.0)
        rep = tracker.note_drain(offset_before=40, offset_after=40,
                                 events=[event], game_tick=100, now=1001.0)
        self.assertEqual(rep["events_new"], 0)
        self.assertEqual(rep["duplicates_dropped"], 1)

    def test_different_records_pass(self):
        tracker = w.WatcherContinuity()
        rep = tracker.note_drain(
            offset_before=0, offset_after=80,
            events=[_ev("job_completed", 100, key="job_completed:1"),
                    _ev("job_completed", 101, key="job_completed:2")],
            game_tick=101, now=1000.0)
        self.assertEqual(rep["events_new"], 2)
        self.assertEqual(rep["duplicates_dropped"], 0)


class TestTruncation(unittest.TestCase):
    def test_offset_reset_is_reported_and_replay_deduped(self):
        tracker = w.WatcherContinuity()
        events = [_ev("job_completed", 100, key="job_completed:1"),
                  _ev("unit_death", 120, key="unit_death:9")]
        tracker.note_drain(offset_before=0, offset_after=80,
                           events=events, game_tick=120, now=1000.0)
        # The log file shrank (rotation): the drainer reset to 0 and
        # re-read from the start. The rotated log holds only the
        # first record (40 bytes), so the new offset is below the old.
        rep = tracker.note_drain(offset_before=80, offset_after=40,
                                 events=events[:1], game_tick=120,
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
            game_tick=100, now=1000.0)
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
            game_tick=100, now=1000.0)
        rep = tracker.note_drain(offset_before=40, offset_after=40,
                                 events=[], game_tick=105, now=1001.0)
        self.assertEqual(rep["status"], "ok")  # 1 poll, 5 ticks
        rep = tracker.note_drain(offset_before=40, offset_after=40,
                                 events=[], game_tick=108, now=1002.0)
        self.assertEqual(rep["status"], "ok")  # 2 polls, 8 ticks
        rep = tracker.note_drain(offset_before=40, offset_after=40,
                                 events=[], game_tick=111, now=1003.0)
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
            game_tick=100, now=1000.0)
        for i in range(5):
            rep = tracker.note_drain(
                offset_before=40, offset_after=40, events=[],
                game_tick=100, now=1001.0 + i)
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
            game_tick=100, now=1000.0)
        tracker.note_drain(offset_before=40, offset_after=40,
                           events=[], game_tick=108, now=1001.0)
        tracker.note_drain(offset_before=40, offset_after=40,
                           events=[], game_tick=109, now=1002.0)
        rep = tracker.note_drain(
            offset_before=40, offset_after=80,
            events=[_ev("job_completed", 110, key="job_completed:2")],
            game_tick=110, now=1003.0)
        self.assertEqual(rep["status"], "ok")
        self.assertEqual(rep["polls_since_record"], 0)
        self.assertEqual(rep["ticks_since_record"], 0)

    def test_polls_alone_do_not_stall(self):
        # Many polls but the tick barely advanced: not a stall.
        tracker = self._tracker()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 100, key="job_completed:1")],
            game_tick=100, now=1000.0)
        for i in range(5):
            rep = tracker.note_drain(
                offset_before=40, offset_after=40, events=[],
                game_tick=101, now=1001.0 + i)
        self.assertEqual(rep["status"], "ok")


class TestTickRegression(unittest.TestCase):
    def test_regression_is_reported_and_needs_reinstall(self):
        tracker = w.WatcherContinuity()
        tracker.note_drain(
            offset_before=0, offset_after=40,
            events=[_ev("job_completed", 5000, key="job_completed:1")],
            game_tick=5000, now=1000.0)
        rep = tracker.note_drain(
            offset_before=40, offset_after=80,
            events=[_ev("job_completed", 100, key="job_completed:2")],
            game_tick=100, now=1001.0)
        self.assertEqual(rep["status"], "gap")
        self.assertEqual(rep["kind"], "tick_regression")
        self.assertTrue(rep["needs_reinstall"])
        self.assertIn("reloaded", rep["detail"])
        # The tick baseline reset to the new run: later records in
        # the new run pass normally.
        rep2 = tracker.note_drain(
            offset_before=80, offset_after=120,
            events=[_ev("job_completed", 150, key="job_completed:3")],
            game_tick=150, now=1002.0)
        self.assertEqual(rep2["status"], "ok")

    def test_duplicate_with_old_tick_is_not_a_regression(self):
        # Dedup runs before the tick check: a replayed record with
        # an old tick is a duplicate, not a reload.
        tracker = w.WatcherContinuity()
        event = _ev("job_completed", 5000, key="job_completed:1")
        tracker.note_drain(offset_before=0, offset_after=40,
                           events=[event], game_tick=5000, now=1000.0)
        rep = tracker.note_drain(offset_before=40, offset_after=40,
                                 events=[event], game_tick=5000,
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
                           events=[old], game_tick=5000, now=1000.0)
        tracker.note_drain(
            offset_before=40, offset_after=80,
            events=[_ev("job_completed", 100, key="job_completed:2")],
            game_tick=100, now=1001.0)
        rep = tracker.note_drain(
            offset_before=80, offset_after=120,
            events=[_ev("job_completed", 5000, key="job_completed:1")],
            game_tick=5000, now=1002.0)
        self.assertEqual(rep["events_new"], 1)
        self.assertEqual(rep["duplicates_dropped"], 0)


class TestMalformedInput(unittest.TestCase):
    def test_bad_events_container(self):
        tracker = w.WatcherContinuity()
        with self.assertRaises(TypeError):
            tracker.note_drain(offset_before=0, offset_after=0,
                               events="not a list", game_tick=1)

    def test_bad_event_record(self):
        tracker = w.WatcherContinuity()
        with self.assertRaises(ValueError):
            tracker.note_drain(offset_before=0, offset_after=0,
                               events=["not a dict"], game_tick=1)

    def test_negative_offset(self):
        tracker = w.WatcherContinuity()
        with self.assertRaises(ValueError):
            tracker.note_drain(offset_before=-1, offset_after=0,
                               events=[], game_tick=1)
        with self.assertRaises(ValueError):
            tracker.note_drain(offset_before=0, offset_after=-5,
                               events=[], game_tick=1)

    def test_bad_game_tick(self):
        tracker = w.WatcherContinuity()
        with self.assertRaises(TypeError):
            tracker.note_drain(offset_before=0, offset_after=0,
                               events=[], game_tick="100")

    def test_bad_now(self):
        tracker = w.WatcherContinuity()
        with self.assertRaises(TypeError):
            tracker.note_drain(offset_before=0, offset_after=0,
                               events=[], game_tick=1, now="soon")

    def test_bad_thresholds(self):
        with self.assertRaises(ValueError):
            w.WatcherContinuity(stall_polls=0)
        with self.assertRaises(ValueError):
            w.WatcherContinuity(stall_ticks=0)
        with self.assertRaises(ValueError):
            w.WatcherContinuity(max_seen=0)


class TestStateRoundTrip(unittest.TestCase):
    def test_state_persists_counters_and_seen(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "watcher-continuity.json"
            tracker = w.WatcherContinuity(state_path=path)
            tracker.note_drain(
                offset_before=0, offset_after=40,
                events=[_ev("job_completed", 100, key="job_completed:1")],
                game_tick=100, now=1000.0)
            tracker.note_drain(offset_before=40, offset_after=40,
                               events=[], game_tick=105, now=1001.0)
            resumed = w.WatcherContinuity(state_path=path)
            self.assertTrue(resumed.restored)
            self.assertEqual(resumed.offset, 40)
            self.assertEqual(resumed.last_tick, 100)
            self.assertEqual(resumed.polls_since_record, 1)
            self.assertEqual(resumed.resume_report()["seen_count"], 1)


if __name__ == "__main__":
    unittest.main()
