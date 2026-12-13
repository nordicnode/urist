"""Event-replay contamination regression tests.

Live grounding (S2 journal, read 2026-12-12): the watch log
replayed whole four times in one day (10:35, 12:17, 19:47,
21:37 UTC) — identical records republished with fresh seqs in
same-second bursts. Unit 10280's death (year 243, tick 13854,
another fort) landed at seq 10217/50305/105491/160053 and was
read as a current death on Zokunthob (year 1050); the embark
fort's decision 649 cited "three deaths" that never happened
there. Root cause: offset-lost/truncated drains replay from
byte 0 (M7 accounting recovery), ring dedup (1000) cannot hold
a tens-of-thousands burst, and LP-25 voiding only removes
future-dated rows — replayed history is past-dated.

Fix pinned here: durable watcher identity in the bus (journal
lifetime, void-rebuilt) + the snapshot Events recency window.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import events as ev  # noqa: E402
from dfagent_harness.assembler import _events  # noqa: E402

# The live phantom: unit 10280 died year 243 tick 13854 in
# another fort; the record shape is the watcher's UNIT_DEATH.
PHANTOM = {"kind": "UNIT_DEATH", "unit_id": 10280,
           "tick": 13854, "year": 243}


def _death(record=PHANTOM):
    return ev.watcher_record_to_event(dict(record))


def _job(n):
    return ev.watcher_record_to_event(
        {"kind": "JOB_COMPLETED", "job_id": 9000 + n,
         "job_type": "BrewDrink", "worker_id": 7,
         "tick": 20000 + n, "year": 243})


class TestWatcherIdentity(unittest.TestCase):
    def test_live_phantom_identity(self):
        ident = ev.watcher_event_identity(_death())
        self.assertEqual(
            ident, ("unit_death", "unit_death:10280:243:13854",
                    243, 13854))

    def test_malformed_table_no_identity(self):
        for bad in (None, "junk", 42, [], {},
                    {"source": "poll", "type": "unit_death",
                     "tick": 1, "year": 243,
                     "dedup_key": "unit_death:1"},
                    {"source": "eventful", "type": "unit_death",
                     "tick": None, "year": 243},
                    {"source": "eventful", "type": "unit_death",
                     "tick": 403200, "year": 243},
                    {"source": "eventful", "type": "unit_death",
                     "tick": True, "year": 243},
                    {"source": "eventful", "type": "unit_death",
                     "tick": 5, "year": 0}):
            self.assertIsNone(ev.watcher_event_identity(bad), bad)

    def test_old_format_death_key_canonicalizes(self):
        # Live journal rows predate the occurrence-carrying
        # dedup key; identity must still match the replay.
        old = {"type": "unit_death", "source": "eventful",
               "tick": 13854, "year": 243,
               "dedup_key": "unit_death:10280",
               "data": {"unit_id": 10280}}
        self.assertEqual(ev.watcher_event_identity(old),
                         ev.watcher_event_identity(_death()))

    def test_invasion_identity_from_data(self):
        a = ev.watcher_record_to_event(
            {"kind": "INVASION", "args": [1], "tick": 5,
             "year": 243})
        b = ev.watcher_record_to_event(
            {"kind": "INVASION", "args": [1], "tick": 5,
             "year": 243})
        c = ev.watcher_record_to_event(
            {"kind": "INVASION", "args": [1], "tick": 6,
             "year": 243})
        self.assertEqual(ev.watcher_event_identity(a),
                         ev.watcher_event_identity(b))
        self.assertNotEqual(ev.watcher_event_identity(a),
                            ev.watcher_event_identity(c))


class TestReplayDoesNotRepublish(unittest.TestCase):
    def test_burst_beyond_ring_still_dedups(self):
        # Ring of 10, burst of 60: the death's dedup key is
        # evicted long before the replay reaches it again —
        # the exact live shape (ring 1000, burst ~50k).
        with tempfile.TemporaryDirectory() as td:
            bus = ev.EventBus(maxlen=10,
                              journal_path=Path(td) / "events.jsonl")
            self.assertIsNotNone(bus.publish(_death()))
            for n in range(60):
                self.assertIsNotNone(bus.publish(_job(n)))
            # Full-log replay: every record is a duplicate.
            self.assertIsNone(bus.publish(_death()))
            for n in range(60):
                self.assertIsNone(bus.publish(_job(n)))

    def test_restart_replay_dedups_new_tail_publishes(self):
        with tempfile.TemporaryDirectory() as td:
            journal = Path(td) / "events.jsonl"
            bus = ev.EventBus(maxlen=10, journal_path=journal)
            bus.publish(_death())
            for n in range(60):
                bus.publish(_job(n))
            # Daemon restart: identities rebuild from the whole
            # journal, not just the ring tail.
            bus2 = ev.EventBus(maxlen=10, journal_path=journal)
            self.assertIsNone(bus2.publish(_death()))
            self.assertIsNone(bus2.publish(_job(0)))
            # A genuinely new death (never journaled — appended
            # while the daemon was down) still publishes, even
            # for the same unit id at a new tick.
            fresh = _death({"kind": "UNIT_DEATH",
                            "unit_id": 10280, "tick": 125160,
                            "year": 1050})
            stamped = bus2.publish(fresh)
            self.assertIsNotNone(stamped)
            self.assertEqual(stamped["data"]["unit_id"], 10280)

    def test_second_death_same_unit_new_tick_publishes(self):
        bus = ev.EventBus(maxlen=1000)
        self.assertIsNotNone(bus.publish(_death()))
        again = _death({"kind": "UNIT_DEATH", "unit_id": 10280,
                        "tick": 20000, "year": 243})
        self.assertIsNotNone(bus.publish(again))

    def test_voided_occurrence_can_republish(self):
        # Rewind: the death is in the abandoned future; after
        # voiding, the rewound fort re-reaching it must publish.
        with tempfile.TemporaryDirectory() as td:
            journal = Path(td) / "events.jsonl"
            bus = ev.EventBus(maxlen=1000, journal_path=journal)
            death = _death({"kind": "UNIT_DEATH",
                            "unit_id": 10280, "tick": 300000,
                            "year": 1051})
            self.assertIsNotNone(bus.publish(death))
            rewound = 1050 * 403200 + 105999  # embark clock
            removed = bus.void_after(rewound, marker_tick=105999,
                                     marker_year=1050)
            self.assertEqual(removed, 1)
            self.assertIsNotNone(bus.publish(
                _death({"kind": "UNIT_DEATH", "unit_id": 10280,
                        "tick": 300000, "year": 1051})))

    def test_drain_replay_twice_second_all_duplicates(self):
        # The drain itself still returns the records (M7
        # accounting corroboration reads the drained list);
        # only republication is stopped.
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "dfh-events.jsonl"
            records = [PHANTOM] + [
                {"kind": "JOB_COMPLETED", "job_id": 9000 + n,
                 "job_type": "BrewDrink", "worker_id": 7,
                 "tick": 20000 + n, "year": 243}
                for n in range(30)]
            log.write_text("".join(json.dumps(r) + "\n"
                                   for r in records))
            bus = ev.EventBus(maxlen=10,
                              journal_path=Path(td) / "events.jsonl")
            first, offset = ev.drain_watch_log(log, 0)
            self.assertEqual(offset, log.stat().st_size)
            self.assertTrue(all(bus.publish(e) is not None
                                for e in first))
            # Offset lost: replay from byte 0.
            second, _ = ev.drain_watch_log(log, 0)
            self.assertEqual(len(second), len(first))
            self.assertTrue(all(bus.publish(e) is None
                                for e in second))


class TestSnapshotEventsWindow(unittest.TestCase):
    NOW = 1050 * 403200 + 112132  # embark fort, decision 651

    def _row(self, seq, year, tick, uid):
        return {"seq": seq, "type": "unit_death",
                "severity": "warning", "urgency": "soon",
                "tick": tick, "year": year, "source": "eventful",
                "data": {"unit_id": uid}}

    def test_phantom_and_future_deaths_do_not_render(self):
        rows = [
            self._row(1, 243, 13854, 10280),      # phantom
            self._row(2, 1051, 300000, 9999),     # void future
            self._row(3, 1050, 111000, 10151),    # genuine, recent
            {"seq": 4, "type": "daemon_started",
             "severity": "info", "data": {}},     # undated
        ]
        text, _short = _events(rows, None, self.NOW)
        self.assertNotIn("10280", text)
        self.assertNotIn("9999", text)
        self.assertIn("10151", text)
        self.assertIn("daemon_started", text)

    def test_all_phantom_reads_nothing_new(self):
        text, _short = _events(
            [self._row(1, 243, 13854, 10280)], None, self.NOW)
        self.assertEqual(text, "Events: nothing new.")

    def test_no_clock_keeps_legacy_render(self):
        text, _short = _events(
            [self._row(1, 243, 13854, 10280)], None, None)
        self.assertIn("10280", text)


if __name__ == "__main__":
    unittest.main()
