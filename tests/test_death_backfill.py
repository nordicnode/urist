"""Offline tests for the LP-9 follow-up death backfill.

No game needed: the journal is a plain JSONL file and the Store is
plain SQLite. Fixtures are synthetic journal lines in the LP-13
shape of the real ``events.jsonl`` lines — including the three
missed citizens (Shorast 5064 @369706, Avuz 5067 @371223, Cog 1778
@373156; evt-9188/9249/9339) and the two already-recorded ones
(Mûthkat 5065 @374306, Sazir 5679 @374983).
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import death_backfill as dbf  # noqa: E402
from dfagent_harness.clock import absolute_tick  # noqa: E402
from dfagent_harness.store import Store  # noqa: E402


def _death(seq, tick, unit_id, **extra):
    """One ``unit_death`` journal line in the real bus shape."""
    data = {"unit_id": unit_id}
    data.update(extra)
    return json.dumps({
        "seq": seq, "id": f"evt-{seq}", "type": "unit_death",
        "severity": "warning", "urgency": "soon", "tick": tick,
        "year": 127, "at": 1795960730, "source": "eventful",
        "data": data, "dedup_key": f"unit_death:{unit_id}"})


# The LP-13 window as the live journal holds it: the three missed
# citizens plus the two the recent-window sweep did record.
LP13_LINES = [
    _death(9188, 369706, 5064, name="Shorast Bomrekishen",
           citizen=True, race="DWARF", pos=[25, 34, 179]),
    _death(9249, 371223, 5067, name="Avuz Nishzunt\u00eer",
           citizen=True, race="DWARF", pos=[23, 99, 178]),
    _death(9339, 373156, 1778, name="Cog Letmossazir",
           citizen=True, race="DWARF", pos=[13, 14, 180]),
    _death(9599, 374306, 5065),
    _death(9640, 374983, 5679),
]


class TestCollectJournalDeaths(unittest.TestCase):
    def _write_journal(self, directory, lines):
        path = Path(directory) / "events.jsonl"
        path.write_text("\n".join(lines) + "\n")
        return path

    def test_collects_the_three_missed_citizens(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._write_journal(d, LP13_LINES)
            self.assertEqual(
                dbf.collect_journal_deaths(path),
                [dbf.JournalDeath(5064, absolute_tick(127, 369706)),
                 dbf.JournalDeath(5067, absolute_tick(127, 371223)),
                 dbf.JournalDeath(1778, absolute_tick(127, 373156)),
                 dbf.JournalDeath(5065, absolute_tick(127, 374306)),
                 dbf.JournalDeath(5679, absolute_tick(127, 374983))])

    def test_duplicates_in_journal_deduped(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._write_journal(d, [
                _death(9188, 369706, 5064),
                _death(9188, 369706, 5064),
                _death(9200, 369706, 5064),
                # Same unit, different tick: a genuinely different
                # death (a unit cannot die twice, but the journal
                # key is the pair, so both survive).
                _death(9300, 380000, 5064),
            ])
            self.assertEqual(
                dbf.collect_journal_deaths(path),
                [dbf.JournalDeath(5064, absolute_tick(127, 369706)),
                 dbf.JournalDeath(5064, absolute_tick(127, 380000))])

    def test_journal_order_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._write_journal(d, [
                _death(3, 300, 30),
                _death(1, 100, 10),
                _death(2, 200, 20),
            ])
            self.assertEqual(
                [x.unit_id for x in dbf.collect_journal_deaths(path)],
                [30, 10, 20])

    def test_missing_journal_is_empty(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(
                dbf.collect_journal_deaths(Path(d) / "events.jsonl"),
                [])

    def test_malformed_lines_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._write_journal(d, [
                "{not json",
                "[1, 2, 3]",
                json.dumps({"seq": 1, "type": "daemon_started",
                            "data": {}}),
                json.dumps({"seq": 2, "type": "unit_death",
                            "tick": 100, "data": "not a dict"}),
                json.dumps({"seq": 3, "type": "unit_death",
                            "tick": 100, "data": {}}),
                json.dumps({"seq": 4, "type": "unit_death",
                            "data": {"unit_id": 42}}),
                json.dumps({"seq": 5, "type": "unit_death",
                            "tick": "100",
                            "data": {"unit_id": 42}}),
                _death(6, 100, 42),
            ])
            self.assertEqual(
                dbf.collect_journal_deaths(path),
                [dbf.JournalDeath(42, absolute_tick(127, 100))])

    def test_non_int_unit_id_rejected(self):
        # Bools are not ints (True is an instance of int, so this
        # must be a strict type check, not isinstance).
        for bad in ('"5064"', "true", "5064.0", "null"):
            with tempfile.TemporaryDirectory() as d:
                path = self._write_journal(d, [
                    json.dumps({"seq": 1, "type": "unit_death",
                                "tick": 369706,
                                "data": {"unit_id": json.loads(bad)}}),
                ])
                with self.subTest(bad=bad):
                    with self.assertRaises(TypeError):
                        dbf.collect_journal_deaths(path)


class TestMissingDeaths(unittest.TestCase):
    def _write_journal(self, directory, lines):
        path = Path(directory) / "events.jsonl"
        path.write_text("\n".join(lines) + "\n")
        return path

    def test_genuinely_new_deaths_returned(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._write_journal(d, LP13_LINES)
            recorded = {(5065, absolute_tick(127, 374306)), (5679, absolute_tick(127, 374983))}
            self.assertEqual(
                dbf.missing_deaths(path, recorded),
                [dbf.JournalDeath(5064, absolute_tick(127, 369706)),
                 dbf.JournalDeath(5067, absolute_tick(127, 371223)),
                 dbf.JournalDeath(1778, absolute_tick(127, 373156))])

    def test_already_recorded_pairs_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._write_journal(d, LP13_LINES)
            recorded = {(5064, absolute_tick(127, 369706)), (5067, absolute_tick(127, 371223)),
                        (1778, absolute_tick(127, 373156)), (5065, absolute_tick(127, 374306)),
                        (5679, absolute_tick(127, 374983))}
            self.assertEqual(dbf.missing_deaths(path, recorded), [])

    def test_same_unit_other_tick_is_new(self):
        # The key is the (unit_id, tick) pair, not the unit alone:
        # a recorded death at another tick does not hide this one.
        with tempfile.TemporaryDirectory() as d:
            path = self._write_journal(d, [_death(1, 100, 42)])
            self.assertEqual(
                dbf.missing_deaths(path, {(42, 999)}),
                [dbf.JournalDeath(42, absolute_tick(127, 100))])

    def test_frozenset_recorded_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._write_journal(d, [_death(1, 100, 42)])
            self.assertEqual(
                dbf.missing_deaths(
                    path, frozenset({(42, absolute_tick(127, 100))})),
                [])

    def test_recorded_must_be_a_set(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._write_journal(d, [_death(1, 100, 42)])
            for bad in ([(42, 100)], None, {(42, 100): True}):
                with self.subTest(bad=bad):
                    with self.assertRaises(TypeError):
                        dbf.missing_deaths(path, bad)

    def test_recorded_must_contain_int_pairs(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._write_journal(d, [_death(1, 100, 42)])
            for bad in ({("42", 100)}, {(42, True)}, {(42,)},
                        {(42, 100, 7)}, {"x"}, {42}):
                with self.subTest(bad=bad):
                    with self.assertRaises(TypeError):
                        dbf.missing_deaths(path, bad)


class TestRecordMissingDeaths(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")
        self.journal = Path(self.tmp.name) / "events.jsonl"
        self.journal.write_text("\n".join(LP13_LINES) + "\n")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_records_missing_with_honest_causes(self):
        # Shorast's last sample has thirst at the drink threshold,
        # so diagnose_death attributes thirst — the same attribution
        # the per-snapshot sweep uses. The others have no history,
        # so they get the honest "no history recorded" cause.
        self.store.record_unit_history(absolute_tick(127, 369000), 5064, thirst=25000)
        recorded = dbf.record_missing_deaths(self.store, self.journal)
        self.assertEqual(
            recorded,
            [dbf.JournalDeath(5064, absolute_tick(127, 369706)),
             dbf.JournalDeath(5067, absolute_tick(127, 371223)),
             dbf.JournalDeath(1778, absolute_tick(127, 373156)),
             dbf.JournalDeath(5065, absolute_tick(127, 374306)),
             dbf.JournalDeath(5679, absolute_tick(127, 374983))])
        deaths = {(d["unit_id"], d["tick"]): d
                  for d in self.store.deaths()}
        self.assertEqual(len(deaths), 5)
        self.assertIn("died of thirst", deaths[(5064, absolute_tick(127, 369706))]["cause"])
        self.assertIn("no history recorded",
                      deaths[(5067, absolute_tick(127, 371223))]["cause"])

    def test_skips_already_recorded_and_keeps_their_cause(self):
        self.store.record_death(absolute_tick(127, 374306), 5065, "custom cause")
        self.store.record_death(absolute_tick(127, 374983), 5679, "custom cause")
        recorded = dbf.record_missing_deaths(self.store, self.journal)
        self.assertEqual(
            recorded,
            [dbf.JournalDeath(5064, absolute_tick(127, 369706)),
             dbf.JournalDeath(5067, absolute_tick(127, 371223)),
             dbf.JournalDeath(1778, absolute_tick(127, 373156))])
        deaths = {(d["unit_id"], d["tick"]): d
                  for d in self.store.deaths()}
        self.assertEqual(len(deaths), 5)
        # Already-recorded rows are not overwritten by the backfill.
        self.assertEqual(deaths[(5065, absolute_tick(127, 374306))]["cause"],
                         "custom cause")

    def test_idempotent_second_call_records_nothing(self):
        first = dbf.record_missing_deaths(self.store, self.journal)
        self.assertEqual(len(first), 5)
        second = dbf.record_missing_deaths(self.store, self.journal)
        self.assertEqual(second, [])
        self.assertEqual(len(self.store.deaths()), 5)

    def test_backfilled_deaths_carry_the_fort(self):
        # Fort attribution (2026-12-04): the backfill records
        # each missing journal death under the fort the daemon
        # was started for; the default is unattributed ('').
        recorded = dbf.record_missing_deaths(
            self.store, self.journal,
            fort="region5-00245-04-20-00245-06-05")
        self.assertEqual(len(recorded), 5)
        forts = {d["fort"] for d in self.store.deaths()}
        self.assertEqual(
            forts, {"region5-00245-04-20-00245-06-05"})

    def test_missing_journal_records_nothing(self):
        missing = Path(self.tmp.name) / "no-such-events.jsonl"
        self.assertEqual(
            dbf.record_missing_deaths(self.store, missing), [])
        self.assertEqual(self.store.deaths(), [])


if __name__ == "__main__":
    unittest.main()
