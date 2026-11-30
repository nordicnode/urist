"""Offline tests for the VG-40 diary-feed death gate (2026-11-30).

The defect: the 41be6cc corroboration gate fixed the Store deaths
table, but the SAME false ``unit_death`` bus event reached the
diary writer through a second path — the feed's per-day events
list. ``build_diary_feed`` reads the daemon's bus journal
(``events.jsonl``) via ``read_day_events`` and hands the day's
``unit_death`` events to the writer as ``feed["events"]["deaths"]``,
with NO corroboration; ``diary_prompt`` then renders each as
"Died: <name> died today (the record does not give the cause)."
The Store-gated summary path skips the false death, so the
dedup ("skip deaths the summary already names") does not save it.

The live case: the 129-07-24 entry (diary.md line 4191) says
"Logem Uzolònul died today. The record does not give the cause."
FALSE — Logem finished constructing a building on 07-25 and felt
ghost fright on 07-26. The false event is bus seq 13101, tick
230287 (year-local, year 129), unit 5073 — the LP-25 false death
from the 2026-11-30 15:10 UTC DF crash. 07-24 spans year_ticks
229200..230399 (07-16 restore point: tick 220636). Logem has
Store samples to tick 52285428 (absolute), past the false death
tick absolute_tick(129, 230287) = 52243087.

The fix applies the same shared helper
(``death_backfill.refuting_sample_tick``) in the feed path:
``read_day_events(..., store=...)`` refutes a ``unit_death`` for
a unit with a Store sample strictly AFTER the death tick; the
refusal lands in ``events["deaths_refuted"]`` (and on the feed
as ``feed["deaths_refuted"]``), is journaled as a
``death_refuted`` event by ``build_diary_feed``, and never
reaches ``deaths`` or the prompt. Fail-open when the Store has
no unit_history for the unit, same as the Store gate. A refuted
unit is marked nowhere, so a LATER genuine death still lands.

No game needed: the bus journal is a plain JSONL file, the Store
is plain SQLite, the feed is built in-process.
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
from dfagent_harness.store import Store  # noqa: E402

LOGEM = 5073
SHORAST = 5064
YEAR = 129
# 129-07-24 spans year_ticks 229200..230399; the false death tick.
DAY_07_24 = 229200
FALSE_TICK = 230287  # bus seq 13101, LP-25 crash-day false death
FALSE_TICK_ABS = absolute_tick(YEAR, FALSE_TICK)  # 52243087
# Logem's latest live Store sample tick (absolute).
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


class FakeJournal:
    """Journal stand-in for build_diary_feed: no decisions/events,
    but records log_event calls (the death_refuted journaling)."""

    def __init__(self):
        self.events = []

    def log_event(self, kind, detail="", tick=None):
        self.events.append({"kind": kind, "detail": detail,
                            "tick": tick})

    def recent_decisions(self, limit=10000):
        return []

    def recent_events(self, limit=10000):
        return []

    def kinds(self, kind):
        return [e for e in self.events if e["kind"] == kind]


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

    def _feed(self, day_start, journal=None):
        return diary.build_diary_feed(
            self.store, journal if journal is not None
            else FakeJournal(),
            day_start, "Erushtathtat", YEAR,
            state_dir=self.dir)

    def _prompt_text(self, feed):
        return "\n".join(
            m.get("content", "") for m in diary.diary_prompt(feed))


class TestFeedGate(_Base):
    """The offline feed proof: with the false event present the
    writer never sees it; a genuine death still lands."""

    def test_false_logem_death_never_reaches_writer(self):
        self._sample_logem()
        # A full sample inside 07-24, so Logem is the day's
        # living citizen as well as the refuted dead one.
        self._sample(LOGEM, DAY_07_24 + 600, "Logem Testdwarf")
        self._write_events([_false_logem_death()])
        journal = FakeJournal()
        feed = self._feed(DAY_07_24, journal)
        self.assertEqual(feed["events"]["deaths"], [])
        self.assertEqual(feed["deaths_refuted"], [{
            "unit_id": LOGEM, "name": "Logem Testdwarf",
            "death_tick": FALSE_TICK_ABS,
            "sample_tick": LOGEM_LATEST_SAMPLE}])
        # The refusal is journaled visibly, never silently
        # dropped — tick is the ABSOLUTE death tick, as the
        # Store gate journals it.
        refuted = journal.kinds("death_refuted")
        self.assertEqual(len(refuted), 1)
        self.assertEqual(refuted[0]["tick"], FALSE_TICK_ABS)
        self.assertIn("5073", refuted[0]["detail"])
        # The writer never sees the death: no "Died:" line, and
        # the false sentence from the live 07-24 entry is absent.
        prompt = self._prompt_text(feed)
        self.assertNotIn("died today", prompt)
        self.assertNotIn("Logem Testdwarf died", prompt)
        # And Logem is still the day's living citizen: the feed
        # is writable with his per-dwarf record.
        self.assertEqual([d["name"] for d in feed["dwarves"]],
                         ["Logem Testdwarf"])
        self.assertEqual(diary.feed_is_writable(feed), (True, ""))

    def test_genuine_death_still_lands_in_feed_and_prompt(self):
        # Shorast, no Store samples at all: fail-open, the death
        # lands exactly as before the gate. The name resolves
        # through the file's own citizen_new (first seen before
        # the death tick).
        self._write_events([
            _bus_event(9188, "citizen_new", DAY_07_24 + 100,
                       unit_id=SHORAST, name="Shorast Testdwarf",
                       profession="Miner"),
            _bus_event(9189, "unit_death", DAY_07_24 + 300,
                       unit_id=SHORAST),
        ])
        feed = self._feed(DAY_07_24)
        self.assertEqual(feed["events"]["deaths"],
                         [{"name": "Shorast Testdwarf"}])
        self.assertEqual(feed.get("deaths_refuted", []), [])
        prompt = self._prompt_text(feed)
        self.assertIn(
            "Died: Shorast Testdwarf died today (the record does "
            "not give the cause).", prompt)

    def test_sample_before_death_tick_does_not_refute(self):
        # Latest sample strictly before the death tick: the unit
        # was last seen alive before it died — a genuine death.
        self._sample(SHORAST, absolute_tick(YEAR, 229000),
                     "Shorast Testdwarf")
        self._write_events([
            _bus_event(9189, "unit_death", DAY_07_24 + 300,
                       unit_id=SHORAST),
        ])
        feed = self._feed(DAY_07_24)
        self.assertEqual(feed["events"]["deaths"],
                         [{"name": "Shorast Testdwarf"}])

    def test_sample_at_death_tick_does_not_refute(self):
        # Boundary (same strictly-after rule as the Store gate):
        # sampled that tick, may have died later in it.
        death_tick = DAY_07_24 + 300
        self._sample(SHORAST, absolute_tick(YEAR, death_tick),
                     "Shorast Testdwarf")
        self._write_events([
            _bus_event(9189, "unit_death", death_tick,
                       unit_id=SHORAST),
        ])
        feed = self._feed(DAY_07_24)
        self.assertEqual(feed["events"]["deaths"],
                         [{"name": "Shorast Testdwarf"}])

    def test_refuted_unit_can_die_genuinely_later(self):
        # The refusal marks nothing: Logem's false 07-24 death
        # is refuted, and a later genuine death (09-18, tick
        # 290000 — after his latest sample 52290000) still lands.
        # The latest sample overall (52290000) is AFTER the
        # false death tick but BEFORE the genuine one.
        self._sample_logem()
        self.store.record_unit_history(
            52290000, LOGEM, name="Logem Testdwarf")
        self._write_events([
            _false_logem_death(),
            _bus_event(14000, "unit_death", LATER_DEATH_TICK,
                       unit_id=LOGEM),
        ])
        journal = FakeJournal()
        feed_0724 = self._feed(DAY_07_24, journal)
        self.assertEqual(feed_0724["events"]["deaths"], [])
        self.assertEqual(len(feed_0724["deaths_refuted"]), 1)
        feed_0918 = self._feed(DAY_09_18, journal)
        self.assertEqual(feed_0918["events"]["deaths"],
                         [{"name": "Logem Testdwarf"}])
        self.assertEqual(feed_0918.get("deaths_refuted", []), [])
        prompt = self._prompt_text(feed_0918)
        self.assertIn("Logem Testdwarf died today", prompt)
        # Only the one refusal was journaled, for the false
        # death — the genuine death is not a refusal.
        self.assertEqual(len(journal.kinds("death_refuted")), 1)

    def test_mixed_day_keeps_genuine_drops_false(self):
        self._sample_logem()
        self._write_events([
            _false_logem_death(),
            _bus_event(9188, "citizen_new", DAY_07_24 + 100,
                       unit_id=SHORAST, name="Shorast Testdwarf",
                       profession="Miner"),
            _bus_event(9189, "unit_death", DAY_07_24 + 300,
                       unit_id=SHORAST),
        ])
        feed = self._feed(DAY_07_24)
        self.assertEqual(feed["events"]["deaths"],
                         [{"name": "Shorast Testdwarf"}])
        self.assertEqual(len(feed["deaths_refuted"]), 1)
        self.assertEqual(feed["deaths_refuted"][0]["unit_id"],
                         LOGEM)


class TestReadDayEventsGate(_Base):
    """The gate at the reader level: store given, store absent,
    and a Store that cannot answer."""

    def _events(self):
        return self._write_events([_false_logem_death()])

    def _out(self, path):
        # The Store names Logem (as build_diary_feed passes them);
        # the death event's own data.name is never used to resolve.
        return read_day_events(path, YEAR, DAY_07_24,
                               names={LOGEM: "Logem"},
                               store=self.store)

    def test_gated_with_store(self):
        self._sample_logem()
        out = self._out(self._events())
        self.assertEqual(out["deaths"], [])
        self.assertEqual(out["deaths_refuted"], [{
            "unit_id": LOGEM, "name": "Logem",
            "death_tick": FALSE_TICK_ABS,
            "sample_tick": LOGEM_LATEST_SAMPLE}])
        # A day whose only event was refuted has no event record
        # for the writer — has_events must not claim otherwise.
        self.assertFalse(out["has_events"])

    def test_ungated_without_store(self):
        # store=None keeps the old behaviour: the death lands
        # (the offline callers without a Store are unchanged).
        out = read_day_events(self._events(), YEAR, DAY_07_24,
                               names={LOGEM: "Logem"})
        self.assertEqual(out["deaths"], [{"name": "Logem"}])
        self.assertEqual(out["deaths_refuted"], [])

    def test_fails_open_when_store_has_no_unit_history(self):
        # A store object without a unit_history method cannot
        # refute — the death lands, same as the Store gate.
        self._sample_logem()
        out = read_day_events(self._events(), YEAR, DAY_07_24,
                               names={LOGEM: "Logem"}, store=object())
        self.assertEqual(out["deaths"], [{"name": "Logem"}])
        self.assertEqual(out["deaths_refuted"], [])

    def test_fails_open_with_no_samples_for_the_unit(self):
        out = self._out(self._events())
        self.assertEqual(out["deaths"], [{"name": "Logem"}])

    def test_duplicate_false_event_refuted_once(self):
        # The same false death published twice (journal replay):
        # one refuted entry, not two.
        self._sample_logem()
        path = self._write_events([_false_logem_death(13101),
                                   _false_logem_death(13101)])
        out = read_day_events(path, YEAR, DAY_07_24,
                               names={LOGEM: "Logem"},
                               store=self.store)
        self.assertEqual(len(out["deaths_refuted"]), 1)
        self.assertEqual(out["deaths"], [])


class TestUnitDeathMalformedInput(_Base):
    """Malformed-input table for the unit_death branch — the
    branch parses untrusted bus-journal input, so every bad shape
    must neither crash the feed nor invent a citizen death. Each
    row is one bad event alone in the day's file (plus the
    well-formed control at the end)."""

    def _out(self, lines):
        path = self._write_events(lines)
        return read_day_events(path, YEAR, DAY_07_24,
                               store=self.store)

    def test_malformed_unit_death_rows(self):
        self._sample_logem()
        rows = [
            ("data missing",
             {"seq": 1, "id": "evt-1", "type": "unit_death",
              "tick": DAY_07_24 + 100, "year": YEAR}),
            ("data not a dict (string)",
             {"seq": 2, "id": "evt-2", "type": "unit_death",
              "tick": DAY_07_24 + 100, "year": YEAR,
              "data": "junk"}),
            ("data not a dict (list)",
             {"seq": 3, "id": "evt-3", "type": "unit_death",
              "tick": DAY_07_24 + 100, "year": YEAR,
              "data": [LOGEM]}),
            ("unit_id missing",
             {"seq": 4, "id": "evt-4", "type": "unit_death",
              "tick": DAY_07_24 + 100, "year": YEAR, "data": {}}),
            ("unit_id bool True (isinstance int, must not be "
             "unit 1)",
             {"seq": 5, "id": "evt-5", "type": "unit_death",
              "tick": DAY_07_24 + 100, "year": YEAR,
              "data": {"unit_id": True}}),
            ("unit_id bool False",
             {"seq": 6, "id": "evt-6", "type": "unit_death",
              "tick": DAY_07_24 + 100, "year": YEAR,
              "data": {"unit_id": False}}),
            ("unit_id string",
             {"seq": 7, "id": "evt-7", "type": "unit_death",
              "tick": DAY_07_24 + 100, "year": YEAR,
              "data": {"unit_id": "5073"}}),
            ("unit_id float",
             {"seq": 8, "id": "evt-8", "type": "unit_death",
              "tick": DAY_07_24 + 100, "year": YEAR,
              "data": {"unit_id": 5073.0}}),
            ("unit_id None",
             {"seq": 9, "id": "evt-9", "type": "unit_death",
              "tick": DAY_07_24 + 100, "year": YEAR,
              "data": {"unit_id": None}}),
            ("tick missing",
             {"seq": 10, "id": "evt-10", "type": "unit_death",
              "year": YEAR, "data": {"unit_id": LOGEM}}),
            ("tick string",
             {"seq": 11, "id": "evt-11", "type": "unit_death",
              "tick": "230287", "year": YEAR,
              "data": {"unit_id": LOGEM}}),
            ("wrong year",
             {"seq": 12, "id": "evt-12", "type": "unit_death",
              "tick": DAY_07_24 + 100, "year": 128,
              "data": {"unit_id": LOGEM}}),
        ]
        for label, row in rows:
            with self.subTest(label):
                out = self._out([json.dumps(row)])
                # No citizen death from a malformed row, ever.
                self.assertEqual(out["deaths"], [])
                self.assertEqual(out["deaths_refuted"], [])
                # A row with an int tick in the day still counts
                # as a (wildlife/unattributed) death observation
                # or is skipped — either way the feed survives.
                self.assertIsInstance(out["wildlife_deaths"], int)

    def test_malformed_lines_around_a_good_death(self):
        # Garbage lines and a non-dict line must not kill the
        # reader, and the well-formed death beside them lands.
        path = self.dir / "mixed.jsonl"
        path.write_text(
            "not json\n"
            "[1, 2, 3]\n"
            + _bus_event(9188, "citizen_new", DAY_07_24 + 100,
                         unit_id=SHORAST, name="Shorast Testdwarf",
                         profession="Miner") + "\n"
            + _bus_event(9189, "unit_death", DAY_07_24 + 300,
                         unit_id=SHORAST) + "\n")
        out = read_day_events(path, YEAR, DAY_07_24,
                              store=self.store)
        self.assertEqual(out["deaths"],
                         [{"name": "Shorast Testdwarf"}])


if __name__ == "__main__":
    unittest.main()
