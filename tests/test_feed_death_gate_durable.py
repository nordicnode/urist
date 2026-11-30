"""Offline tests for the VG-41 durable death refutation (2026-11-30).

The defect: VG-40 put a corroboration gate on the diary-feed death
path — ``read_day_events(..., store=...)`` refutes a ``unit_death``
for a unit with a Store sample strictly AFTER the death tick — but
the rewind-clear wipes those samples.

PROVEN LIVE 2026-11-30 ~20:00 UTC: the coordinator ran the live
07-24 feed check on Mikey's machine (build_diary_feed with the live
Store + journal, code 21fbfc4, md5-verified). Result:
``events["deaths"] == [{'name': 'Logem Uzolònul'}]`` — the false
death STILL in the feed; ``deaths_refuted`` None; the prompt still
says Logem died. Cause: unit_history for 5073 has only 4 rows, max
tick 52236608 — the refuting sample at 52257168 (from the crash-4
run, cited by the daemon-start backfill's journal rows 8792/8793)
was wiped by the crash-5 restart's rewind-clear. The death tick is
52243087 > 52236608, so the VG-40 gate correctly (by its rule) does
not refute — its evidence is gone. The daemon-start backfill
refutes correctly because it runs BEFORE the rewind-clear; the feed
gate runs after, when the evidence is gone.

The fix makes the refutation DURABLE: the feed gate consults the
journal's ``death_refuted`` records in addition to the Store. The
journal (journal.db) is append-only and is NOT rewound — the
backfill's refutations are the durable proof, established when the
evidence existed. A ``unit_death`` is refuted if EITHER the Store
has a later sample (VG-40 rule) OR the journal holds a
``death_refuted`` record for the exact (unit_id, death_tick) pair.
``Journal.refuted_deaths()`` reads them back (parsing the detail
lines ``journal_refuted_death`` wrote); ``build_diary_feed``
passes the map to ``read_day_events`` and dedupes the journaling —
a refutation the journal already holds is never written again.

Why the journal, not a Store table the rewind-clear preserves:
the rewind-clear's whole job is to delete Store rows past the
rewind point, so any Store-side record is one clear-rule change
away from being wiped again; the journal is already the durable,
append-only record, already holds the refutations (rows 8792/8793),
and needs no schema or clear-rule change. The Store stays the
source of fresh evidence; the journal is the source of durable
evidence.

No game needed: the bus journal is a plain JSONL file, the Store
is plain SQLite, the Journal is plain SQLite, the feed is built
in-process.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import diary  # noqa: E402
from dfagent_harness.clock import absolute_tick  # noqa: E402
from dfagent_harness.day_events import read_day_events  # noqa: E402
from dfagent_harness.death_backfill import (  # noqa: E402
    RefutedDeath, journal_refuted_death, journal_refuted_deaths,
    parse_refuted_death_detail, refuted_death_detail)
from dfagent_harness.planner import Journal  # noqa: E402
from dfagent_harness.store import Store  # noqa: E402

LOGEM = 5073
SHORAST = 5064
YEAR = 129
# 129-07-24 spans year_ticks 229200..230399; the false death tick.
DAY_07_24 = 229200
FALSE_TICK = 230287  # bus seq 13101, LP-25 crash-day false death
FALSE_TICK_ABS = absolute_tick(YEAR, FALSE_TICK)  # 52243087
# The refuting sample from the crash-4 run, wiped by the crash-5
# rewind-clear — the sample tick the journal rows 8792/8793 cite.
REFUTING_SAMPLE = 52257168
# The live Store's max Logem sample after the crash-5 rewind-clear.
REWOUND_MAX = 52236608
# Logem's latest live Store sample before the clear (VG-40).
LOGEM_LATEST_SAMPLE = 52285428
# 129-09-18 spans 289200..290399; a later genuine Logem death.
DAY_09_18 = 289200
LATER_DEATH_TICK = 290000
LATER_DEATH_TICK_ABS = absolute_tick(YEAR, LATER_DEATH_TICK)


def _bus_event(seq, etype, tick, year=YEAR, **data):
    """One bus journal line in the real events.jsonl shape."""
    return json.dumps({
        "seq": seq, "id": f"evt-{seq}", "type": etype,
        "severity": "warning", "urgency": "soon", "tick": tick,
        "year": year, "at": 1795960730, "source": "eventful",
        "data": data})


def _false_logem_death(seq=13101):
    return _bus_event(seq, "unit_death", FALSE_TICK,
                      unit_id=LOGEM, name="Logem", citizen=True)


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.store = Store(self.dir / "world.db")
        self.events_path = self.dir / "events.jsonl"

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _write_events(self, lines):
        self.events_path.write_text("\n".join(lines) + "\n")
        return self.events_path

    def _sample(self, uid, tick, name):
        self.store.record_unit_history(
            tick, uid, name=name, profession="Miner",
            job="Mine", needs=[], relations=[])

    def _sample_logem(self, tick=LOGEM_LATEST_SAMPLE):
        self._sample(LOGEM, tick, "Logem Testdwarf")

    def _journal(self):
        return Journal(self.dir / "journal.db")

    def _seed_refutation(self, journal, uid=LOGEM,
                         death_tick=FALSE_TICK_ABS,
                         sample_tick=REFUTING_SAMPLE):
        journal_refuted_death(
            journal, RefutedDeath(uid, death_tick, sample_tick))

    def _refuted_row_count(self, journal):
        return journal._db.execute(
            "SELECT COUNT(*) FROM daemon_events "
            "WHERE kind = 'death_refuted'").fetchone()[0]

    def _feed(self, day_start, journal):
        return diary.build_diary_feed(
            self.store, journal, day_start, "Erushtathtat", YEAR,
            state_dir=self.dir)

    def _prompt_text(self, feed):
        return "\n".join(
            m.get("content", "") for m in diary.diary_prompt(feed))


class TestDurableRefutation(_Base):
    """The offline feed proof: a rewound Store + journal rows
    refutes the false death the Store rule alone cannot."""

    def test_rewound_store_plus_journal_refutes_false_death(self):
        # The live post-clear Store: latest Logem sample 52236608
        # (BEFORE the death tick 52243087), plus a full in-day
        # sample before the death tick so Logem is the day's
        # living citizen. No sample after the death tick exists
        # anywhere in the Store — the VG-40 rule cannot refute.
        self._sample(LOGEM, REWOUND_MAX, "Logem Testdwarf")
        self._sample(LOGEM, absolute_tick(YEAR, DAY_07_24 + 600),
                     "Logem Testdwarf")
        journal = self._journal()
        self._seed_refutation(journal)
        self._write_events([_false_logem_death()])
        feed = self._feed(DAY_07_24, journal)
        self.assertEqual(feed["events"]["deaths"], [])
        # The refuted entry carries the JOURNAL's sample tick
        # (52257168) — the wiped evidence, still on record.
        self.assertEqual(feed["deaths_refuted"], [{
            "unit_id": LOGEM, "name": "Logem Testdwarf",
            "death_tick": FALSE_TICK_ABS,
            "sample_tick": REFUTING_SAMPLE}])
        prompt = self._prompt_text(feed)
        self.assertNotIn("died today", prompt)
        self.assertNotIn("Logem Testdwarf died", prompt)
        # Logem is still the day's living citizen.
        self.assertEqual([d["name"] for d in feed["dwarves"]],
                         ["Logem Testdwarf"])
        self.assertEqual(diary.feed_is_writable(feed), (True, ""))
        # No double-journaling: the journal already held the
        # refutation, so the build wrote no new row.
        self.assertEqual(self._refuted_row_count(journal), 1)

    def test_exact_live_rewound_max_tick(self):
        # The exact live numbers: max Store sample 52236608,
        # death tick 52243087, journal refutation citing
        # 52257168. No in-day sample — only the gate is under
        # test here, not the per-dwarf record.
        self._sample(LOGEM, REWOUND_MAX, "Logem Testdwarf")
        journal = self._journal()
        self._seed_refutation(journal)
        self._write_events([_false_logem_death()])
        feed = self._feed(DAY_07_24, journal)
        self.assertEqual(feed["events"]["deaths"], [])
        self.assertEqual(len(feed["deaths_refuted"]), 1)
        self.assertEqual(feed["deaths_refuted"][0]["sample_tick"],
                         REFUTING_SAMPLE)
        self.assertNotIn("died today", self._prompt_text(feed))

    def test_no_double_journaling_on_rebuild(self):
        # One seeded row; two feed builds of the same day add
        # none — a rebuild must not grow journal.db by one row
        # per build (the VG-40 behaviour this fix replaces).
        self._sample(LOGEM, REWOUND_MAX, "Logem Testdwarf")
        journal = self._journal()
        self._seed_refutation(journal)
        self._write_events([_false_logem_death()])
        self._feed(DAY_07_24, journal)
        self.assertEqual(self._refuted_row_count(journal), 1)
        self._feed(DAY_07_24, journal)
        self.assertEqual(self._refuted_row_count(journal), 1)

    def test_store_refutation_journaled_once_then_deduped(self):
        # Store-only refutation (no journal rows yet): the first
        # build journals it once; the second build reads the row
        # back and writes nothing more.
        self._sample_logem()
        journal = self._journal()
        self._write_events([_false_logem_death()])
        feed = self._feed(DAY_07_24, journal)
        self.assertEqual(feed["events"]["deaths"], [])
        self.assertEqual(self._refuted_row_count(journal), 1)
        self._feed(DAY_07_24, journal)
        self.assertEqual(self._refuted_row_count(journal), 1)

    def test_store_only_refutation_still_works(self):
        # No journal rows at all: the VG-40 rule alone still
        # refutes, exactly as before.
        self._sample_logem()
        self._sample(LOGEM, absolute_tick(YEAR, DAY_07_24 + 600),
                     "Logem Testdwarf")
        journal = self._journal()
        self._write_events([_false_logem_death()])
        feed = self._feed(DAY_07_24, journal)
        self.assertEqual(feed["events"]["deaths"], [])
        self.assertEqual(feed["deaths_refuted"], [{
            "unit_id": LOGEM, "name": "Logem Testdwarf",
            "death_tick": FALSE_TICK_ABS,
            "sample_tick": LOGEM_LATEST_SAMPLE}])
        self.assertEqual(self._refuted_row_count(journal), 1)

    def test_genuine_death_still_lands(self):
        # No Store sample after, no journal refutation: the
        # death lands exactly as before either gate.
        self._write_events([
            _bus_event(9188, "citizen_new", DAY_07_24 + 100,
                       unit_id=SHORAST, name="Shorast Testdwarf",
                       profession="Miner"),
            _bus_event(9189, "unit_death", DAY_07_24 + 300,
                       unit_id=SHORAST),
        ])
        feed = self._feed(DAY_07_24, self._journal())
        self.assertEqual(feed["events"]["deaths"],
                         [{"name": "Shorast Testdwarf"}])
        self.assertEqual(feed.get("deaths_refuted", []), [])
        self.assertIn("Died: Shorast Testdwarf died today",
                      self._prompt_text(feed))

    def test_later_genuine_death_for_refuted_unit_still_lands(self):
        # The journal refutation is scoped to (5073, 52243087):
        # a later genuine death at a different tick still lands.
        # Latest sample 52290000 is after the false death tick
        # but before the genuine one (52302800).
        self._sample_logem()
        self.store.record_unit_history(
            52290000, LOGEM, name="Logem Testdwarf")
        journal = self._journal()
        self._seed_refutation(journal)
        self._write_events([
            _false_logem_death(),
            _bus_event(14000, "unit_death", LATER_DEATH_TICK,
                       unit_id=LOGEM),
        ])
        feed_0724 = self._feed(DAY_07_24, journal)
        self.assertEqual(feed_0724["events"]["deaths"], [])
        self.assertEqual(len(feed_0724["deaths_refuted"]), 1)
        feed_0918 = self._feed(DAY_09_18, journal)
        self.assertEqual(feed_0918["events"]["deaths"],
                         [{"name": "Logem Testdwarf"}])
        self.assertEqual(feed_0918.get("deaths_refuted", []), [])
        self.assertIn("Logem Testdwarf died today",
                      self._prompt_text(feed_0918))
        # Only the false death was ever journaled as refuted.
        self.assertEqual(self._refuted_row_count(journal), 1)

    def test_journal_refutation_scoped_to_exact_tick(self):
        # The journal holds (5073, 52243087) but the day's event
        # is a death at a DIFFERENT tick with no later Store
        # sample: it lands — the refutation is not a blanket
        # "this unit never dies".
        self._sample(LOGEM, REWOUND_MAX, "Logem Testdwarf")
        journal = self._journal()
        self._seed_refutation(journal)
        other_tick = FALSE_TICK + 100  # 230387, in-day, abs 52243187
        self._write_events([
            _bus_event(13102, "unit_death", other_tick,
                       unit_id=LOGEM),
        ])
        feed = self._feed(DAY_07_24, journal)
        self.assertEqual(feed["events"]["deaths"],
                         [{"name": "Logem Testdwarf"}])
        self.assertEqual(feed.get("deaths_refuted", []), [])


class TestJournalRefutedDeaths(_Base):
    """The durable record itself: write it, read it back,
    survive garbage."""

    def test_real_journal_round_trip(self):
        journal = self._journal()
        self._seed_refutation(journal)
        self.assertEqual(journal.refuted_deaths(),
                         {(LOGEM, FALSE_TICK_ABS): REFUTING_SAMPLE})
        self.assertEqual(journal_refuted_deaths(journal),
                         {(LOGEM, FALSE_TICK_ABS): REFUTING_SAMPLE})

    def test_duplicate_rows_collapse_first_wins(self):
        # Live journal rows 8792/8793 are the same refutation
        # twice: one map entry, the first sample tick kept.
        journal = self._journal()
        self._seed_refutation(journal, sample_tick=REFUTING_SAMPLE)
        self._seed_refutation(journal, sample_tick=REFUTING_SAMPLE + 2)
        self.assertEqual(journal.refuted_deaths(),
                         {(LOGEM, FALSE_TICK_ABS): REFUTING_SAMPLE})

    def test_malformed_detail_rows_skipped(self):
        journal = self._journal()
        journal.log_event("death_refuted", "garbage, no numbers",
                          tick=FALSE_TICK_ABS)
        journal.log_event("death_refuted",
                          "unit 5073 death at tick",
                          tick=FALSE_TICK_ABS)
        journal.log_event("death_refuted",
                          "unit 5073 death at tick 52243087 refuted "
                          "by Store sample at tick",
                          tick=FALSE_TICK_ABS)
        # Another kind carrying a parseable-looking detail is
        # not a refutation.
        journal.log_event("snapshot",
                          refuted_death_detail(RefutedDeath(
                              SHORAST, 374306, 374500)),
                          tick=374306)
        self._seed_refutation(journal)
        self.assertEqual(journal.refuted_deaths(),
                         {(LOGEM, FALSE_TICK_ABS): REFUTING_SAMPLE})

    def test_parse_refuted_death_detail_table(self):
        good = refuted_death_detail(
            RefutedDeath(LOGEM, FALSE_TICK_ABS, REFUTING_SAMPLE))
        self.assertEqual(parse_refuted_death_detail(good),
                         RefutedDeath(LOGEM, FALSE_TICK_ABS,
                                      REFUTING_SAMPLE))
        for label, bad in [
                ("empty", ""),
                ("truncated", "unit 5073 death at tick 52243087"),
                ("wrong words",
                 "unit 5073 died at tick 52243087, sample 52257168"),
                ("unit id not a number",
                 "unit Logem death at tick 52243087 refuted by "
                 "Store sample at tick 52257168"),
                ("None", None),
                ("int", 42),
                ("dict", {"detail": good}),
        ]:
            with self.subTest(label):
                self.assertIsNone(parse_refuted_death_detail(bad))

    def test_journal_refuted_deaths_fail_open(self):
        self.assertEqual(journal_refuted_deaths(None), {})
        self.assertEqual(journal_refuted_deaths(object()), {})

        class RaisingJournal:
            def refuted_deaths(self):
                raise RuntimeError("db gone")

        self.assertEqual(
            journal_refuted_deaths(RaisingJournal()), {})

        class NonDictJournal:
            def refuted_deaths(self):
                return ["not", "a", "dict"]

        self.assertEqual(
            journal_refuted_deaths(NonDictJournal()), {})

        class BadEntriesJournal:
            def refuted_deaths(self):
                return {
                    (LOGEM, FALSE_TICK_ABS): REFUTING_SAMPLE,
                    (True, FALSE_TICK_ABS): REFUTING_SAMPLE,
                    ("5073", FALSE_TICK_ABS): REFUTING_SAMPLE,
                    (LOGEM, FALSE_TICK_ABS + 1): "52257168",
                    (LOGEM, FALSE_TICK_ABS + 2): True,
                    "5073": REFUTING_SAMPLE,
                    (LOGEM,): REFUTING_SAMPLE,
                }

        self.assertEqual(
            journal_refuted_deaths(BadEntriesJournal()),
            {(LOGEM, FALSE_TICK_ABS): REFUTING_SAMPLE})

    def test_duck_typed_journal_feeds_the_gate(self):
        # A journal object exposing refuted_deaths (no real
        # Journal needed) drives the feed gate end to end.
        class DictJournal:
            def __init__(self):
                self.events = []

            def log_event(self, kind, detail="", tick=None):
                self.events.append({"kind": kind, "detail": detail,
                                    "tick": tick})

            def recent_decisions(self, limit=10000):
                return []

            def recent_events(self, limit=10000):
                return []

            def refuted_deaths(self):
                return {(LOGEM, FALSE_TICK_ABS): REFUTING_SAMPLE}

        self._sample(LOGEM, REWOUND_MAX, "Logem Testdwarf")
        journal = DictJournal()
        self._write_events([_false_logem_death()])
        feed = self._feed(DAY_07_24, journal)
        self.assertEqual(feed["events"]["deaths"], [])
        self.assertEqual(len(feed["deaths_refuted"]), 1)
        # Already held by the journal: nothing re-journaled.
        self.assertEqual(
            [e for e in journal.events
             if e["kind"] == "death_refuted"], [])


class TestReadDayEventsJournalGate(_Base):
    """The gate at the reader level: journal only, journal +
    rewound Store, and malformed mappings."""

    def _out(self, path, journal_refuted=None):
        return read_day_events(path, YEAR, DAY_07_24,
                               names={LOGEM: "Logem"},
                               store=self.store,
                               journal_refuted=journal_refuted)

    def test_journal_refutes_without_store(self):
        # No Store at all: the durable record alone refutes.
        path = self._write_events([_false_logem_death()])
        out = read_day_events(
            path, YEAR, DAY_07_24, names={LOGEM: "Logem"},
            journal_refuted={(LOGEM, FALSE_TICK_ABS):
                             REFUTING_SAMPLE})
        self.assertEqual(out["deaths"], [])
        self.assertEqual(out["deaths_refuted"], [{
            "unit_id": LOGEM, "name": "Logem",
            "death_tick": FALSE_TICK_ABS,
            "sample_tick": REFUTING_SAMPLE}])
        self.assertFalse(out["has_events"])

    def test_journal_refutes_with_rewound_store(self):
        # The live shape: Store max sample before the death
        # tick, journal holds the refutation.
        self._sample(LOGEM, REWOUND_MAX, "Logem Testdwarf")
        out = self._out(self._write_events([_false_logem_death()]),
                        journal_refuted={
                            (LOGEM, FALSE_TICK_ABS): REFUTING_SAMPLE})
        self.assertEqual(out["deaths"], [])
        self.assertEqual(out["deaths_refuted"][0]["sample_tick"],
                         REFUTING_SAMPLE)

    def test_store_sample_tick_wins_when_both_refute(self):
        # Both sources refute: the entry carries the Store's
        # fresher sample tick, not the journal's older one.
        self._sample_logem()
        out = self._out(self._write_events([_false_logem_death()]),
                        journal_refuted={
                            (LOGEM, FALSE_TICK_ABS): REFUTING_SAMPLE})
        self.assertEqual(out["deaths_refuted"][0]["sample_tick"],
                         LOGEM_LATEST_SAMPLE)

    def test_journal_refutation_wrong_tick_does_not_refute(self):
        out = self._out(self._write_events([_false_logem_death()]),
                        journal_refuted={
                            (LOGEM, FALSE_TICK_ABS + 1):
                            REFUTING_SAMPLE})
        self.assertEqual(out["deaths"], [{"name": "Logem"}])
        self.assertEqual(out["deaths_refuted"], [])

    def test_malformed_journal_refuted_mapping(self):
        # Every bad shape fails OPEN: the death lands, the feed
        # survives. The mapping is caller-supplied data.
        rows = [
            ("non-dict (string)", "junk"),
            ("non-dict (list)", [(LOGEM, FALSE_TICK_ABS)]),
            ("sample tick string",
             {(LOGEM, FALSE_TICK_ABS): "52257168"}),
            ("sample tick bool True",
             {(LOGEM, FALSE_TICK_ABS): True}),
            ("sample tick float",
             {(LOGEM, FALSE_TICK_ABS): 52257168.0}),
            ("sample tick None",
             {(LOGEM, FALSE_TICK_ABS): None}),
            ("unit id bool",
             {(True, FALSE_TICK_ABS): REFUTING_SAMPLE}),
            ("unit id string",
             {("5073", FALSE_TICK_ABS): REFUTING_SAMPLE}),
            ("death tick string",
             {(LOGEM, "52243087"): REFUTING_SAMPLE}),
            ("key not a pair",
             {(LOGEM,): REFUTING_SAMPLE}),
            ("key a string",
             {"5073": REFUTING_SAMPLE}),
        ]
        for label, mapping in rows:
            with self.subTest(label):
                out = self._out(
                    self._write_events([_false_logem_death()]),
                    journal_refuted=mapping)
                self.assertEqual(out["deaths"], [{"name": "Logem"}])
                self.assertEqual(out["deaths_refuted"], [])

    def test_mixed_mapping_keeps_good_drops_bad(self):
        out = self._out(self._write_events([_false_logem_death()]),
                        journal_refuted={
                            (LOGEM, FALSE_TICK_ABS): REFUTING_SAMPLE,
                            (True, FALSE_TICK_ABS): REFUTING_SAMPLE,
                            (LOGEM, FALSE_TICK_ABS + 1): "junk",
                        })
        self.assertEqual(out["deaths"], [])
        self.assertEqual(len(out["deaths_refuted"]), 1)


if __name__ == "__main__":
    unittest.main()
