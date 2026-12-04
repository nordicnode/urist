"""Offline tests for the diary GAP corroboration gate (2026-11-30).

Root cause: the LP-9 backfill (``record_missing_deaths``) and the
per-snapshot sweep (``daemon._record_recent_deaths``) recorded a
Store death for every ``unit_death`` bus/journal event with NO
corroboration against the live game. Two FALSE death rows for
Logem (5073) — the fort's only living citizen — landed that way:

* (5073, 52177256) — bus seq 11724, year_tick 164456, year 129:
  a death from a REWOUND timeline, later rewound away.
* (5073, 52243087) — bus seq 13101, year_tick 230287, year 129:
  the LP-25 FALSE death from the 2026-11-30 15:10 UTC DF crash;
  Logem alive, verified live twice.

Logem has Store samples to tick 52285428, past both false death
ticks — both rows are refuted by the Store's own data. A death
row is forever (``diary._dead_uids`` trusts it unconditionally),
so ``build_diary_feed`` skipped Logem entirely for 29 straight
GAP days. The gate: never record a death for a unit with a Store
sample AFTER the death tick, in either path, and journal the
refusal as a ``death_refuted`` event — silent drops are forbidden.

No game needed: the journal is a plain JSONL file, the Store is
plain SQLite, the daemon is constructed in-process with a fake
client (never started).
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import death_backfill as dbf  # noqa: E402
from dfagent_harness import diary  # noqa: E402
from dfagent_harness.clock import absolute_tick  # noqa: E402
from dfagent_harness.daemon import Daemon, DaemonConfig  # noqa: E402
from dfagent_harness.store import Store  # noqa: E402

LOGEM = 5073
# The two real false death ticks (absolute, year 129).
FALSE_TICK_REWIND = absolute_tick(129, 164456)  # 52177256
FALSE_TICK_CRASH = absolute_tick(129, 230287)  # 52243087
# Logem's latest live Store sample tick (absolute).
LOGEM_LATEST_SAMPLE = 52285428


def _death(seq, year_tick, unit_id, year=129, **extra):
    """One ``unit_death`` journal line in the real bus shape."""
    data = {"unit_id": unit_id}
    data.update(extra)
    return json.dumps({
        "seq": seq, "id": f"evt-{seq}", "type": "unit_death",
        "severity": "warning", "urgency": "soon", "tick": year_tick,
        "year": year, "at": 1795960730, "source": "eventful",
        "data": data, "dedup_key": f"unit_death:{unit_id}"})


# The two real Logem false deaths, as the live journal holds them.
LOGEM_FALSE_LINES = [
    _death(11724, 164456, LOGEM, name="Logem", citizen=True),
    _death(13101, 230287, LOGEM, name="Logem", citizen=True),
]


class FakeJournal:
    """Minimal Journal stand-in: records log_event calls."""

    def __init__(self):
        self.events = []

    def log_event(self, kind, detail="", tick=None):
        self.events.append({"kind": kind, "detail": detail,
                            "tick": tick})

    def kinds(self, kind):
        return [e for e in self.events if e["kind"] == kind]


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")
        self.journal_path = Path(self.tmp.name) / "events.jsonl"

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _write_journal(self, lines):
        self.journal_path.write_text("\n".join(lines) + "\n")
        return self.journal_path

    def _sample_logem(self, tick=LOGEM_LATEST_SAMPLE):
        self.store.record_unit_history(
            tick, LOGEM, name="Logem Testdwarf", profession="Miner",
            job="Mine", needs=[], relations=[])


class TestGateHelper(_Base):
    def test_refutes_both_real_logem_deaths(self):
        self._sample_logem()
        self.assertEqual(
            dbf.refuting_sample_tick(
                self.store, LOGEM, FALSE_TICK_REWIND),
            LOGEM_LATEST_SAMPLE)
        self.assertEqual(
            dbf.refuting_sample_tick(
                self.store, LOGEM, FALSE_TICK_CRASH),
            LOGEM_LATEST_SAMPLE)

    def test_no_sample_means_not_refuted(self):
        self.assertIsNone(
            dbf.refuting_sample_tick(self.store, 5064, 100000))

    def test_sample_before_death_tick_means_not_refuted(self):
        # Latest sample strictly before the death tick: a genuine
        # death (the unit was last seen alive before it died).
        self.store.record_unit_history(99999, 5064, name="Shorast")
        self.assertIsNone(
            dbf.refuting_sample_tick(self.store, 5064, 100000))

    def test_sample_at_death_tick_does_not_refute(self):
        # Boundary: sampled that tick, may have died later in it.
        self.store.record_unit_history(100000, 5064, name="Shorast")
        self.assertIsNone(
            dbf.refuting_sample_tick(self.store, 5064, 100000))

    def test_latest_sample_tick_ignores_malformed_ticks(self):
        class FakeStore:
            def unit_history(self, uid):
                return [{"tick": True}, {"tick": "100"},
                        {"tick": None}, {"tick": 100}, "junk"]
        self.assertEqual(dbf.latest_sample_tick(FakeStore(), 1), 100)

    def test_store_without_unit_history_fails_open(self):
        self.assertIsNone(
            dbf.refuting_sample_tick(object(), 1, 100))

    def test_refuted_detail_names_unit_and_both_ticks(self):
        detail = dbf.refuted_death_detail(
            dbf.RefutedDeath(LOGEM, FALSE_TICK_CRASH,
                             LOGEM_LATEST_SAMPLE))
        self.assertIn("5073", detail)
        self.assertIn(str(FALSE_TICK_CRASH), detail)
        self.assertIn(str(LOGEM_LATEST_SAMPLE), detail)

    def test_journal_refuted_death_logs_death_refuted(self):
        journal = FakeJournal()
        dbf.journal_refuted_death(
            journal, dbf.RefutedDeath(LOGEM, FALSE_TICK_CRASH,
                                      LOGEM_LATEST_SAMPLE))
        refuted = journal.kinds("death_refuted")
        self.assertEqual(len(refuted), 1)
        self.assertEqual(refuted[0]["tick"], FALSE_TICK_CRASH)
        self.assertIn("5073", refuted[0]["detail"])

    def test_journal_refuted_death_tolerates_no_journal(self):
        # None, or an object without log_event: a no-op, never a
        # crash — the caller's refuted out-list still holds it.
        dbf.journal_refuted_death(
            None, dbf.RefutedDeath(LOGEM, FALSE_TICK_CRASH,
                                   LOGEM_LATEST_SAMPLE))
        dbf.journal_refuted_death(
            object(), dbf.RefutedDeath(LOGEM, FALSE_TICK_CRASH,
                                       LOGEM_LATEST_SAMPLE))


class TestBackfillGate(_Base):
    def test_both_real_logem_deaths_gated_out(self):
        self._sample_logem()
        path = self._write_journal(LOGEM_FALSE_LINES)
        journal = FakeJournal()
        refuted: list = []
        recorded = dbf.record_missing_deaths(
            self.store, path, journal=journal, refuted=refuted)
        self.assertEqual(recorded, [])
        self.assertEqual(self.store.deaths(), [])
        self.assertEqual(
            refuted,
            [dbf.RefutedDeath(LOGEM, FALSE_TICK_REWIND,
                              LOGEM_LATEST_SAMPLE),
             dbf.RefutedDeath(LOGEM, FALSE_TICK_CRASH,
                              LOGEM_LATEST_SAMPLE)])
        self.assertEqual(len(journal.kinds("death_refuted")), 2)

    def test_genuine_death_with_no_later_sample_still_recorded(self):
        # A death for a unit sampled BEFORE its tick (no later
        # sample to refute it) still records. A death with NO
        # sample at all is now skipped, not recorded — see
        # TestBackfillStaleReplay in test_death_backfill.py.
        self.store.record_unit_history(
            absolute_tick(129, 369000), 5064, name="Shorast")
        path = self._write_journal(
            [_death(9188, 369706, 5064, name="Shorast")])
        recorded = dbf.record_missing_deaths(self.store, path)
        self.assertEqual(
            recorded,
            [dbf.JournalDeath(5064, absolute_tick(129, 369706))])
        self.assertEqual(len(self.store.deaths()), 1)

    def test_death_with_sample_before_its_tick_still_recorded(self):
        self.store.record_unit_history(
            absolute_tick(129, 369000), 5064, name="Shorast")
        path = self._write_journal(
            [_death(9188, 369706, 5064, name="Shorast")])
        recorded = dbf.record_missing_deaths(self.store, path)
        self.assertEqual(len(recorded), 1)
        self.assertEqual(len(self.store.deaths()), 1)

    def test_mixed_journal_records_only_the_genuine_death(self):
        self._sample_logem()
        self.store.record_unit_history(
            absolute_tick(129, 369000), 5064, name="Shorast")
        path = self._write_journal(
            LOGEM_FALSE_LINES
            + [_death(9188, 369706, 5064, name="Shorast")])
        journal = FakeJournal()
        refuted: list = []
        recorded = dbf.record_missing_deaths(
            self.store, path, journal=journal, refuted=refuted)
        self.assertEqual(
            recorded,
            [dbf.JournalDeath(5064, absolute_tick(129, 369706))])
        self.assertEqual(len(self.store.deaths()), 1)
        self.assertEqual(
            self.store.deaths()[0]["unit_id"], 5064)
        self.assertEqual(len(refuted), 2)
        self.assertEqual(len(journal.kinds("death_refuted")), 2)

    def test_refusal_visible_without_a_journal_object(self):
        # journal=None: no crash, and the refuted out-list still
        # holds the refusal — it is never silently dropped.
        self._sample_logem()
        path = self._write_journal(LOGEM_FALSE_LINES)
        refuted: list = []
        recorded = dbf.record_missing_deaths(
            self.store, path, refuted=refuted)
        self.assertEqual(recorded, [])
        self.assertEqual(len(refuted), 2)

    def test_gated_backfill_is_idempotent(self):
        # A second run finds nothing to record AND nothing new to
        # refute-journal: the false deaths are not in the Store,
        # so they are re-seen — but the refuted list is per-call,
        # and the Store stays empty either way.
        self._sample_logem()
        path = self._write_journal(LOGEM_FALSE_LINES)
        dbf.record_missing_deaths(self.store, path)
        second = dbf.record_missing_deaths(self.store, path)
        self.assertEqual(second, [])
        self.assertEqual(self.store.deaths(), [])


class TestSweepGate(unittest.TestCase):
    def _daemon(self, tmp):
        return Daemon(config=DaemonConfig(), state_dir=Path(tmp))

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _logem_event(self, year_tick):
        return {"type": "unit_death", "tick": year_tick, "year": 129,
                "data": {"unit_id": LOGEM}}

    def test_sweep_gates_out_both_real_logem_deaths(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.store.record_unit_history(
                LOGEM_LATEST_SAMPLE, LOGEM, name="Logem Testdwarf",
                profession="Miner", job="Mine", needs=[],
                relations=[])
            daemon._recent_events = [
                self._logem_event(164456),
                self._logem_event(230287),
            ]
            daemon._record_recent_deaths(230287, [], year=129)
            self.assertEqual(daemon.store.deaths(), [])
            refuted = [e for e in daemon.journal.recent_events(100)
                       if e["kind"] == "death_refuted"]
            self.assertEqual(len(refuted), 2)
            self.assertEqual(
                {e["tick"] for e in refuted},
                {FALSE_TICK_REWIND, FALSE_TICK_CRASH})
            self._close(daemon)

    def test_sweep_records_genuine_death(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._recent_events = [
                {"type": "unit_death", "tick": 369706, "year": 129,
                 "data": {"unit_id": 5064}},
            ]
            daemon._record_recent_deaths(369706, [], year=129)
            deaths = daemon.store.deaths()
            self.assertEqual(len(deaths), 1)
            self.assertEqual(deaths[0]["unit_id"], 5064)
            self._close(daemon)

    def test_sweep_records_death_with_sample_before_its_tick(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.store.record_unit_history(
                absolute_tick(129, 369000), 5064, name="Shorast")
            daemon._recent_events = [
                {"type": "unit_death", "tick": 369706, "year": 129,
                 "data": {"unit_id": 5064}},
            ]
            daemon._record_recent_deaths(369706, [], year=129)
            self.assertEqual(len(daemon.store.deaths()), 1)
            self._close(daemon)

    def test_sweep_refusal_journaled_once_per_run(self):
        # The refuted event stays in the 200-event window, so a
        # second snapshot re-sees it — but it is journaled once,
        # not once per snapshot.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.store.record_unit_history(
                LOGEM_LATEST_SAMPLE, LOGEM, name="Logem Testdwarf",
                profession="Miner", job="Mine", needs=[],
                relations=[])
            daemon._recent_events = [self._logem_event(230287)]
            daemon._record_recent_deaths(230287, [], year=129)
            daemon._record_recent_deaths(230287, [], year=129)
            refuted = [e for e in daemon.journal.recent_events(100)
                       if e["kind"] == "death_refuted"]
            self.assertEqual(len(refuted), 1)
            self.assertEqual(daemon.store.deaths(), [])
            self._close(daemon)

    def test_sweep_refuted_unit_can_still_die_genuinely_later(self):
        # The refusal must NOT mark the unit as recorded: a later
        # genuine death for the same unit (different tick, no
        # sample after it) still lands.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.store.record_unit_history(
                LOGEM_LATEST_SAMPLE, LOGEM, name="Logem Testdwarf",
                profession="Miner", job="Mine", needs=[],
                relations=[])
            daemon._recent_events = [self._logem_event(230287)]
            daemon._record_recent_deaths(230287, [], year=129)
            self.assertEqual(daemon.store.deaths(), [])
            # A fresh sample AFTER the refuted death but BEFORE
            # the genuine one (abs 52302800): the unit was seen
            # alive after the false death, then really died. The
            # genuine death tick must be AFTER the latest sample
            # overall (52285428) — otherwise the gate correctly
            # refutes it too.
            daemon.store.record_unit_history(
                52290000, LOGEM, name="Logem Testdwarf")
            daemon._recent_events = [
                {"type": "unit_death", "tick": 290000, "year": 129,
                 "data": {"unit_id": LOGEM}},
            ]
            daemon._record_recent_deaths(290000, [], year=129)
            deaths = daemon.store.deaths()
            self.assertEqual(len(deaths), 1)
            self.assertEqual(
                deaths[0]["tick"], absolute_tick(129, 290000))
            self._close(daemon)


class _FeedJournal:
    """Journal stand-in for build_diary_feed: no decisions/events."""

    def recent_decisions(self, limit=10000):
        return []

    def recent_events(self, limit=10000):
        return []


class TestFeedProof(_Base):
    """Reproduce the offline feed proof (coordinator, 2026-11-30):
    with the two false rows present the feed for a 129-07-16..22
    day is unwritable (dwarves=[], feed_fresh=False); with them
    gated out it is writable with a per-dwarf record for Logem.
    """

    def _logem_day_samples(self, day_starts):
        for day_start in day_starts:
            self.store.record_unit_history(
                absolute_tick(129, day_start + 600), LOGEM,
                name="Logem Testdwarf", profession="Miner",
                job="Mine", needs=[], relations=[])

    def test_feed_unwritable_with_false_rows_writable_without(self):
        # 129-07-16 is year_tick 219600; 07-22 is +6 days.
        days = [219600 + 1200 * i for i in range(7)]
        self._logem_day_samples(days)
        self._sample_logem()  # latest sample past both death ticks
        for day_start in days:
            with self.subTest(day=diary.date_str(day_start, 129)):
                # False rows present: the feed skips Logem, the
                # fort's only citizen — unwritable.
                self.store.record_death(
                    FALSE_TICK_REWIND, LOGEM, "false: rewound")
                self.store.record_death(
                    FALSE_TICK_CRASH, LOGEM, "false: crash")
                feed = diary.build_diary_feed(
                    self.store, _FeedJournal(), day_start,
                    "Erushtathtat", 129)
                self.assertEqual(feed["dwarves"], [])
                self.assertFalse(feed["feed_fresh"])
                self.assertEqual(
                    diary.feed_is_writable(feed)[0], False)
                # Gated out (the rows deleted / never recorded):
                # the same day is writable with Logem's record.
                for row in self.store.deaths():
                    self.store.conn.execute(
                        "DELETE FROM deaths WHERE unit_id=? "
                        "AND tick=?", (row["unit_id"], row["tick"]))
                self.store.conn.commit()
                feed = diary.build_diary_feed(
                    self.store, _FeedJournal(), day_start,
                    "Erushtathtat", 129)
                self.assertTrue(feed["feed_fresh"])
                self.assertEqual(
                    [d["name"] for d in feed["dwarves"]],
                    ["Logem Testdwarf"])
                self.assertEqual(
                    diary.feed_is_writable(feed), (True, ""))


if __name__ == "__main__":
    unittest.main()
