"""Offline tests for the diary (GOAL.md step 4).

The diary is the narrative rendering of the daily rolling summary:
one entry per in-game day, built ONLY from the State Store + the
planner Journal for that day's tick range, so every claim traces to
a recorded event, decision, or observation. diary.md is the source
of truth; diary.html is the generated DF-themed view.
"""

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import diary  # noqa: E402
from dfagent_harness.clock import absolute_tick  # noqa: E402
from dfagent_harness.planner import Journal  # noqa: E402

#: Sentinel for "no fort key at all" in FakeStore.add_death —
#: a pre-column (unattributed) death row.
_MISSING = object()

# The forts in the attribution tests: the scratch year-245 fort
# (base + dated backup) and a different fort entirely.
_FORT_A = "region5-00245-04-20"
_FORT_A_BACKUP = "region5-00245-04-20-00245-06-05"
_FORT_OTHER = "region2-00125-04-01"


class FakeStore:
    """Minimal Store stand-in: trend samples + deaths."""

    def __init__(self):
        self._trends = {}
        self._deaths = []

    def add_trend(self, metric, tick, value):
        self._trends.setdefault(metric, []).append((tick, value))

    def trend_samples(self, metric):
        return sorted(self._trends.get(metric, []))

    def add_death(self, tick, unit_id, cause, history_ref="",
                  fort=_MISSING):
        # fort=_MISSING omits the key entirely: a pre-column
        # (unattributed) row. Any other value — including '' and
        # None — is stored as-is, so malformed attribution is
        # testable.
        row = {"tick": tick, "unit_id": unit_id,
               "cause": cause, "history_ref": history_ref}
        if fort is not _MISSING:
            row["fort"] = fort
        self._deaths.append(row)

    def deaths(self):
        return list(self._deaths)


class FakeJournal:
    """Minimal Journal stand-in: decisions + daemon events."""

    def __init__(self):
        self._decisions = []
        self._events = []

    def add_decision(self, tick, decision, reason="", action="",
                     domain="needs", ok=None, result=None):
        self._decisions.append({"tick": tick, "decision": decision,
                                "reason": reason, "action": action,
                                "domain": domain, "ok": ok,
                                "result": result})

    def add_event(self, tick, kind, detail="", year=None):
        self._events.append({"tick": tick, "kind": kind,
                             "detail": detail, "year": year})

    def recent_decisions(self, limit=100):
        return list(reversed(self._decisions[-limit:]))

    def recent_events(self, limit=100):
        return list(reversed(self._events[-limit:]))


def _day_summary(store=None, journal=None, day_start=169200,
                 fort_save_dir=""):
    """Day starting at tick 169200 (125-06-02, Galena 2)."""
    store = store or FakeStore()
    journal = journal or FakeJournal()
    return diary.build_daily_summary(store, journal, day_start,
                                     "Erushtathtat", 125,
                                     fort_save_dir=fort_save_dir)


class TestDiaryArrivalsAndYearFilter(unittest.TestCase):
    """GLM Tier 1 diary: arrivals ground truth + year-blind joins."""

    def test_arrivals_counted_from_journal_events(self):
        # The diary used to read arrivals from journal kinds nothing
        # ever wrote, so the ground truth was always 0. Journaled
        # citizen_new / new_arrival rows (with the diary's year)
        # now count.
        journal = FakeJournal()
        journal.add_event(169500, "citizen_new", "X arrived",
                          year=125)
        journal.add_event(169600, "new_arrival", "Y arrived",
                          year=125)
        summary = _day_summary(journal=journal)
        self.assertEqual(summary["arrivals"], 2)

    def test_arrivals_other_year_ignored(self):
        # Same day, other year: a year-local tick range alone would
        # count it. The year column keeps it out.
        journal = FakeJournal()
        journal.add_event(169500, "citizen_new", "X arrived",
                          year=126)
        summary = _day_summary(journal=journal)
        self.assertEqual(summary["arrivals"], 0)

    def test_arrivals_legacy_row_without_year_counted(self):
        # Pre-column rows carry year None: fail open, range-only.
        journal = FakeJournal()
        journal.add_event(169500, "citizen_new", "X arrived")
        summary = _day_summary(journal=journal)
        self.assertEqual(summary["arrivals"], 1)

    def test_stocks_ledger_ignores_other_year(self):
        # Same year_tick, next year: the old modulo-only ledger let
        # the later year's sample win the max-tick ordering.
        store = FakeStore()
        store.add_trend("drink", absolute_tick(125, 169200), 50)
        store.add_trend("drink", absolute_tick(125, 170400), 60)
        store.add_trend("drink", absolute_tick(126, 169200), 999)
        store.add_trend("drink", absolute_tick(126, 170400), 888)
        summary = _day_summary(store=store)
        self.assertEqual(summary["stocks_start"]["drink"], 50)
        self.assertEqual(summary["stocks_end"]["drink"], 60)

    def test_tick_in_year_predicate(self):
        # The year filter behind _feed_samples / the stocks ledger:
        # a later year's sample at the same year_tick is out.
        self.assertTrue(diary._tick_in_year(
            absolute_tick(125, 169200), 125))
        self.assertFalse(diary._tick_in_year(
            absolute_tick(126, 169200), 125))
        # Legacy bare year_ticks fail open.
        self.assertTrue(diary._tick_in_year(169200, 125))
        # Unknown year fails open.
        self.assertTrue(diary._tick_in_year(
            absolute_tick(126, 169200), 0))


class TestJournalEventYear(unittest.TestCase):
    """Journal daemon_events carry a year (GLM Tier 1 diary)."""

    def test_log_event_year_round_trips(self):
        with tempfile.TemporaryDirectory() as d:
            journal = Journal(Path(d) / "journal.db")
            journal.log_event("citizen_new", "X arrived (unit 7)",
                              tick=169500, year=125)
            events = journal.recent_events()
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["kind"], "citizen_new")
            self.assertEqual(events[0]["tick"], 169500)
            self.assertEqual(events[0]["year"], 125)

    def test_migration_adds_year_to_old_db(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "journal.db"
            db = sqlite3.connect(str(path))
            db.execute(
                "CREATE TABLE daemon_events ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "at REAL NOT NULL, tick INTEGER, "
                "kind TEXT NOT NULL, detail TEXT)")
            db.execute(
                "INSERT INTO daemon_events (at, tick, kind, detail) "
                "VALUES (1.0, 100, 'daemon_started', 'x')")
            db.commit()
            db.close()
            journal = Journal(path)
            journal.log_event("citizen_new", "Y arrived",
                              tick=200, year=126)
            by_kind = {e["kind"]: e
                       for e in journal.recent_events(limit=10)}
            self.assertIsNone(by_kind["daemon_started"]["year"])
            self.assertEqual(by_kind["citizen_new"]["year"], 126)


class TestDFCalendar(unittest.TestCase):
    def test_date_of_tick(self):
        # Tick 0 is Granite 1 (the first day of the year).
        self.assertEqual(diary.date_of_tick(0, 125), (125, 1, 1))
        # 1,200 ticks = 1 day.
        self.assertEqual(diary.date_of_tick(1200, 125), (125, 1, 2))
        # 33,600 ticks = 1 month (Slate 1).
        self.assertEqual(diary.date_of_tick(33600, 125), (125, 2, 1))
        # The last day of the year: tick 403199 is Obsidian 28.
        self.assertEqual(diary.date_of_tick(403199, 125), (125, 12, 28))

    def test_date_str_and_words(self):
        # 125-06-02 is year_tick 169200 (month 6 starts at 168000).
        tick = 5 * 33600 + 1 * 1200
        self.assertEqual(diary.date_str(tick, 125), "125-06-02")
        self.assertEqual(diary.date_words(tick, 125),
                         "2nd of Galena, 125")
        self.assertEqual(diary.season_of_tick(tick), "Summer")

    def test_day_range(self):
        self.assertEqual(diary.day_range(169200),
                         (169200, 170399))


class TestBuildDailySummary(unittest.TestCase):
    def test_stocks_from_trend_samples(self):
        store = FakeStore()
        store.add_trend("drink", 169200, 9.0)
        store.add_trend("drink", 170400, 8.0)
        store.add_trend("food", 169200, 25.0)
        s = _day_summary(store=store)
        self.assertEqual(s["stocks_start"]["drink"], 9.0)
        self.assertEqual(s["stocks_end"]["drink"], 8.0)
        self.assertEqual(s["stocks_start"]["food"], 25.0)

    def test_deaths_in_range_only(self):
        store = FakeStore()
        # LP-14: the Store's death ticks are absolute, so the
        # test uses absolute_tick like the real Store.
        store.add_death(absolute_tick(125, 169500), 42,
                        "died of thirst")
        store.add_death(absolute_tick(125, 171000), 43,
                        "died of hunger")  # next day
        s = _day_summary(store=store)
        self.assertEqual(len(s["deaths"]), 1)
        self.assertEqual(s["deaths"][0]["unit_id"], 42)
        self.assertEqual(s["deaths"][0]["cause"], "died of thirst")

    def test_deaths_from_other_years_excluded(self):
        # The deaths table is shared across forts and years: a
        # death from year 240 whose year_tick falls in the day
        # must not leak into a year-125 diary (live 334-01-07:
        # 4 deaths, all years 239-243, none from 334).
        store = FakeStore()
        store.add_death(absolute_tick(240, 169500), 42,
                        "died of thirst")
        store.add_death(absolute_tick(125, 169500), 43,
                        "died of hunger")
        s = _day_summary(store=store)
        self.assertEqual(len(s["deaths"]), 1)
        self.assertEqual(s["deaths"][0]["unit_id"], 43)


class TestDeathsFortAttribution(unittest.TestCase):
    """Same-year cross-fort deaths (2026-12-04): the year filter
    cannot separate them — 22 deaths on a scratch fort's day 107
    were another fort's year-245 units. Deaths recorded with the
    fort column carry the save dir they were recorded under; the
    diary keeps only its own fort's, and unattributed or malformed
    rows fail open to the year filter."""

    def _summary(self, store, year=245,
                 fort_save_dir=_FORT_A_BACKUP):
        # Day 107 of the year (year_tick 106 * 1200).
        return diary.build_daily_summary(
            store, FakeJournal(), 106 * 1200, "SomeFort", year,
            fort_save_dir=fort_save_dir)

    def _day_tick(self, year=245):
        return absolute_tick(year, 106 * 1200 + 300)

    def test_other_fort_same_year_excluded(self):
        store = FakeStore()
        store.add_death(self._day_tick(), 42, "died of thirst",
                        fort=_FORT_OTHER)
        store.add_death(self._day_tick(), 43, "died of hunger",
                        fort=_FORT_A_BACKUP)
        s = self._summary(store)
        self.assertEqual([d["unit_id"] for d in s["deaths"]],
                         [43])

    def test_same_fort_dated_backup_included(self):
        # A reload to a dated backup is the same fort (and back
        # again): the row's fort and the diary's save dir differ
        # only by the backup suffix.
        store = FakeStore()
        store.add_death(self._day_tick(), 42, "died of thirst",
                        fort=_FORT_A)
        store.add_death(self._day_tick(), 43, "died of hunger",
                        fort=_FORT_A_BACKUP)
        s = self._summary(store)
        self.assertEqual(
            sorted(d["unit_id"] for d in s["deaths"]), [42, 43])
        s = self._summary(store, fort_save_dir=_FORT_A)
        self.assertEqual(
            sorted(d["unit_id"] for d in s["deaths"]), [42, 43])

    def test_same_day_death_with_no_history_included(self):
        # The rejected alternative (requiring unit_history
        # membership) would drop this: a dwarf who dies the day
        # it is first sampled has no history — this FakeStore
        # has no unit_history at all — and its death must still
        # appear. The fort filter never consults history.
        store = FakeStore()
        store.add_death(self._day_tick(), 42,
                        "unknown — no history recorded for this "
                        "dwarf", fort=_FORT_A_BACKUP)
        s = self._summary(store)
        self.assertEqual([d["unit_id"] for d in s["deaths"]],
                         [42])

    def test_unattributed_rows_fall_back_to_year(self):
        # Pre-column rows (no fort key) and rows recorded with
        # an empty fort keep the old behaviour: the year filter
        # alone decides.
        store = FakeStore()
        store.add_death(self._day_tick(), 42, "died of thirst")
        store.add_death(self._day_tick(), 43, "died of hunger",
                        fort="")
        store.add_death(absolute_tick(240, 106 * 1200 + 300),
                        44, "died of thirst")
        s = self._summary(store)
        self.assertEqual(
            sorted(d["unit_id"] for d in s["deaths"]), [42, 43])

    def test_unknown_current_fort_fails_open(self):
        # When the diary does not know its own save dir, even an
        # attributed other-fort row falls back to the year
        # filter — it is kept, never dropped.
        store = FakeStore()
        store.add_death(self._day_tick(), 42, "died of thirst",
                        fort=_FORT_OTHER)
        s = self._summary(store, fort_save_dir="")
        self.assertEqual([d["unit_id"] for d in s["deaths"]],
                         [42])

    def test_malformed_fort_fails_open(self):
        # A non-string fort value (or a non-string current save
        # dir) carries no attribution — the row falls back to
        # the year filter, never a crash.
        store = FakeStore()
        store.add_death(self._day_tick(), 42, "died of thirst",
                        fort=123)
        store.add_death(self._day_tick(), 43, "died of hunger",
                        fort=None)
        store.add_death(absolute_tick(240, 106 * 1200 + 300),
                        44, "died of thirst", fort=123)
        s = self._summary(store)
        self.assertEqual(
            sorted(d["unit_id"] for d in s["deaths"]), [42, 43])
        store = FakeStore()
        store.add_death(self._day_tick(), 42, "died of thirst",
                        fort=_FORT_OTHER)
        s = self._summary(store, fort_save_dir=123)
        self.assertEqual([d["unit_id"] for d in s["deaths"]],
                         [42])

    def test_decisions_and_events_in_range_only(self):
        journal = FakeJournal()
        journal.add_decision(169300, "brew drink",
                             reason="Drink is low: 9 units left",
                             action="brew", ok=True)
        journal.add_decision(171100, "brew drink")  # next day
        journal.add_event(169400, "citizen_new", "migrant arrived")
        journal.add_event(169500, "snapshot", "tick 169500")
        s = _day_summary(journal=journal)
        self.assertEqual(len(s["decisions"]), 1)
        self.assertEqual(s["decisions"][0]["decision"], "brew drink")
        self.assertTrue(s["decisions"][0]["ok"])
        self.assertEqual(s["arrivals"], 1)
        self.assertEqual(len(s["events"]), 2)

    def test_decisions_filtered_by_year(self):
        # The Journal is shared across forts: a year-306 decision
        # in the same tick range must not leak into a year-125 day.
        journal = FakeJournal()
        journal.add_decision(169300, "brew drink", ok=True)
        # FakeJournal.add_decision does not set a year; simulate a
        # year-306 row by patching it in directly.
        journal._decisions[0]["year"] = 306
        s = _day_summary(journal=journal)
        self.assertEqual(len(s["decisions"]), 0)


class TestThreatEpisodes(unittest.TestCase):
    """threat_hold counts as episodes, not journal rows: the
    daemon journals one row per hold cycle, so one hostile
    holding the fort would otherwise count as dozens of
    threats in a day."""

    def _hold(self, tick, streak=None):
        if streak is None:
            return (tick, "threat_hold",
                    "hostile 3 tiles from a citizen; "
                    "game held paused")
        return (tick, "threat_hold",
                "hostile 3 tiles from a citizen; held paused "
                f"through decide (hold {streak} in a row)")

    def test_legacy_hold_rows_count_once(self):
        # The VM journal holds 3 threat_hold rows, same hostile
        # 3 tiles away, ticks 231611-231622 — one hold, not
        # three threats.
        journal = FakeJournal()
        for tick, kind, detail in (
                self._hold(169300), self._hold(169310),
                self._hold(169310)):
            journal.add_event(tick, kind, detail)
        s = _day_summary(journal=journal)
        self.assertEqual(s["threats"], 1)

    def test_streaked_hold_cycles_count_once(self):
        # Live 2026-12-02: 66 cycles at tick 336780 for a single
        # hostile. Three cycles here stand in for the run.
        journal = FakeJournal()
        for tick, kind, detail in (
                self._hold(169300, 1), self._hold(169301, 2),
                self._hold(169302, 3)):
            journal.add_event(tick, kind, detail)
        s = _day_summary(journal=journal)
        self.assertEqual(s["threats"], 1)

    def test_restarted_hold_counts_again(self):
        # The streak restarting at 1 means the hold ended and a
        # new hold began — a second episode.
        journal = FakeJournal()
        for tick, kind, detail in (
                self._hold(169300, 1), self._hold(169301, 2),
                self._hold(169500, 1), self._hold(169501, 2)):
            journal.add_event(tick, kind, detail)
        s = _day_summary(journal=journal)
        self.assertEqual(s["threats"], 2)

    def test_spawn_then_hold_is_one_episode(self):
        # The hold is the approach of the hostile that just
        # spawned, not a second threat.
        journal = FakeJournal()
        journal.add_event(169300, "hostile_spawn",
                          "hostile appeared")
        journal.add_event(169301, "threat_hold",
                          "hostile 3 tiles from a citizen; held "
                          "paused through decide (hold 1 in a row)")
        s = _day_summary(journal=journal)
        self.assertEqual(s["threats"], 1)

    def test_two_spawns_are_two_threats(self):
        journal = FakeJournal()
        journal.add_event(169300, "hostile_spawn",
                          "hostile appeared")
        journal.add_event(169500, "invasion",
                          "invaders arrived")
        s = _day_summary(journal=journal)
        self.assertEqual(s["threats"], 2)

    def test_malformed_hold_detail_counts_once(self):
        # Malformed-input rule: a hold row with no usable detail
        # still counts as one episode, never crashes the count.
        journal = FakeJournal()
        journal.add_event(169300, "threat_hold", None)
        s = _day_summary(journal=journal)
        self.assertEqual(s["threats"], 1)


class TestRenderEntry(unittest.TestCase):
    def test_merge_driver_record(self):
        # The daemon's planner loop is paused during M1 runs, so the
        # run's decisions are not in the Journal and no trend samples
        # are taken for the run's day. The driver's own record (its
        # decisions + start/end stocks from its snapshots) merges
        # into the summary — without it the entry would say 'a quiet
        # day' for a day the model acted on.
        summary = _day_summary()
        diary.merge_driver_record(
            summary,
            decisions=[{
                "decision": "build a Still at (95, 108, 175)",
                "reason": "No still exists, so brewing is impossible.",
                "action": "build_workshop", "ok": True,
                "result": "still workshop #8 built"}],
            stocks_start={"drink": 39, "food": 32, "wood": 124,
                          "stone": 0, "population": 7},
            stocks_end={"drink": 34, "food": 35, "wood": 124,
                        "stone": 0, "population": 7})
        self.assertEqual(len(summary["decisions"]), 1)
        self.assertEqual(summary["stocks_start"]["drink"], 39)
        self.assertEqual(summary["stocks_end"]["drink"], 34)
        entry = diary.render_entry(summary)
        self.assertIn("build a Still at (95, 108, 175)", entry)
        self.assertIn("Drink: 39 -> 34", entry)
        self.assertNotIn("A quiet day", entry)

    def test_merge_driver_record_replaces_journal_decisions(self):
        # Run #17: the entry invented a manager appointment and
        # credited the brewing to Olon because the Journal still
        # carried earlier reloads' decisions for the same in-game
        # ticks. The Journal is cumulative across playthroughs, so
        # its decisions for the day are from previous playthroughs
        # of the same date — the daemon loop was paused for this
        # run, so the Journal holds nothing from it. The driver's
        # decisions REPLACE the Journal's for the day; they do not
        # append to them.
        journal = FakeJournal()
        journal.add_decision(169300, "appoint a manager",
                             reason="Need a manager noble",
                             action="appoint_manager", ok=False)
        journal.add_decision(169400,
                             "enable BREWER labor on Olon Medtobalod",
                             reason="Need a brewer",
                             action="labor_toggle", ok=True)
        summary = _day_summary(journal=journal)
        self.assertEqual(len(summary["decisions"]), 2)
        diary.merge_driver_record(
            summary,
            decisions=[{
                "decision": "build a Still at (95, 108, 175)",
                "reason": "No still exists, so brewing is impossible.",
                "action": "build_workshop", "ok": True,
                "result": "still workshop #8 built"}])
        self.assertEqual(len(summary["decisions"]), 1)
        self.assertEqual(
            summary["decisions"][0]["decision"],
            "build a Still at (95, 108, 175)")
        entry = diary.render_entry(summary)
        self.assertNotIn("appoint a manager", entry)
        self.assertNotIn("Olon Medtobalod", entry)

    def test_merge_driver_record_empty_changes_nothing(self):
        summary = _day_summary()
        before = dict(summary)
        diary.merge_driver_record(summary)
        self.assertEqual(summary["decisions"], before["decisions"])
        self.assertEqual(summary["stocks_start"],
                         before["stocks_start"])

    def test_entry_states_recorded_facts_only(self):
        store = FakeStore()
        store.add_trend("drink", 169200, 9.0)
        store.add_trend("drink", 170400, 8.0)
        store.add_trend("food", 169200, 25.0)
        journal = FakeJournal()
        journal.add_decision(169300, "brew drink",
                             reason="Drink is low: 9 units left",
                             action="brew", ok=True)
        s = _day_summary(store=store, journal=journal)
        entry = diary.render_entry(s)
        self.assertIn("2nd of Galena, 125", entry)
        self.assertIn("Drink: 9 -> 8", entry)
        self.assertIn("Food: 25", entry)
        self.assertIn("brew drink", entry)
        self.assertIn("It worked.", entry)
        # No invented events: no death, no arrival, no threat.
        self.assertNotIn("died", entry)
        self.assertNotIn("joined", entry)
        self.assertNotIn("hostile", entry)

    def test_death_entry_names_cause(self):
        store = FakeStore()
        store.add_death(absolute_tick(125, 169500), 42,
                        "died of thirst")
        s = _day_summary(store=store)
        entry = diary.render_entry(s)
        self.assertIn("died of thirst", entry)
        # The unit id is harness-internal; the overseer names the
        # death, not the id.
        self.assertNotIn("id 42", entry)

    def test_quiet_day_says_so(self):
        s = _day_summary()
        entry = diary.render_entry(s)
        self.assertIn("quiet day", entry.lower())


class TestDiaryQuality(unittest.TestCase):
    """The 2026-11-27 quality pass: root-cause fixes, not patches.

    Each test pins one of the defects found in the live diary.md:
    a stock hitting zero called "quiet", a distress diagnostic
    rendered as a decision, internal debris in the text, the
    "22th" ordinal, "Souls" for population, and one decision
    repeated 93 times.
    """

    def test_ordinal_22nd(self):
        self.assertEqual(diary.date_words(5 * 33600 + 21 * 1200, 125),
                         "22nd of Galena, 125")
        self.assertEqual(diary.date_words(5 * 33600 + 10 * 1200, 125),
                         "11th of Galena, 125")
        self.assertEqual(diary.date_words(5 * 33600 + 22 * 1200, 125),
                         "23rd of Galena, 125")

    def test_stock_zero_is_not_quiet(self):
        # The 125-06-20 defect: drink 6 -> 0, no events, and the
        # entry called it a quiet day. A stock hitting zero is
        # significant even when no event record fired. The
        # crossing is a ledger interval, not a same-day event:
        # the stock_low event dates the zero to 06-21, so the
        # crisis line states the interval, never "today".
        store = FakeStore()
        store.add_trend("drink", 169200, 6.0)
        store.add_trend("drink", 170400, 0.0)
        s = _day_summary(store=store)
        entry = diary.render_entry(s)
        self.assertNotIn("quiet day", entry.lower())
        self.assertIn("The last of the drink ran out during this "
                      "record (6 at the start, none at the end).",
                      entry)
        self.assertNotIn("ran out today", entry)

    def test_stock_at_zero_stays_significant(self):
        store = FakeStore()
        store.add_trend("drink", 169200, 0.0)
        store.add_trend("drink", 170400, 0.0)
        s = _day_summary(store=store)
        entry = diary.render_entry(s)
        self.assertNotIn("quiet day", entry.lower())
        self.assertIn("There is no drink left in the fort.", entry)

    def test_log_decision_becomes_observation_not_decision(self):
        # The 125-06-28 defect: a distress diagnostic rendered as
        # "I decided to a dwarf is in distress. 1 citizen(s) past
        # a distress line: ... (see PLANNER.md) (logged)".
        journal = FakeJournal()
        journal.add_decision(
            169300, "a dwarf is in distress",
            reason="1 citizen(s) past a distress line: "
                   "Olon Medtobalod (thirsty) — check drink/food "
                   "stocks first (the usual cause); no hospital "
                   "zone exists yet (see PLANNER.md)",
            action="log", ok=True, result="logged")
        s = _day_summary(journal=journal)
        self.assertEqual(len(s["decisions"]), 0)
        entry = diary.render_entry(s)
        self.assertNotIn("I decided to a dwarf", entry)
        self.assertNotIn("PLANNER.md", entry)
        self.assertNotIn("(logged)", entry)
        self.assertNotIn("check drink/food", entry)
        self.assertIn("Olon Medtobalod was in distress, thirsty.",
                      entry)

    def test_distress_plural(self):
        self.assertEqual(
            diary.parse_distress(
                "15 citizen(s) past a distress line: Udil (thirsty), "
                "Zefon (thirsty) — check stocks"),
            "2 dwarves were in distress, all thirsty.")
        self.assertIsNone(diary.parse_distress("brew drink"))

    def test_repeated_decision_collapses_to_one(self):
        # The 125-04-01 defect: one decision repeated 93 times.
        journal = FakeJournal()
        for _ in range(30):
            journal.add_decision(169300, "appoint a manager",
                                 action="ui:appoint_noble", ok=False)
        s = _day_summary(journal=journal)
        self.assertEqual(len(s["decisions"]), 1)
        entry = diary.render_entry(s)
        self.assertEqual(entry.count("appoint a manager"), 1)
        self.assertIn("It did not work.", entry)

    def test_changed_outcome_kept_as_retry(self):
        journal = FakeJournal()
        journal.add_decision(169300, "appoint a manager",
                             action="ui:appoint_noble", ok=False)
        journal.add_decision(169400, "appoint a manager",
                             action="ui:appoint_noble", ok=True)
        s = _day_summary(journal=journal)
        self.assertEqual(len(s["decisions"]), 2)
        entry = diary.render_entry(s)
        self.assertIn("I tried again to appoint a manager.", entry)

    def test_int_ok_normalized_and_unknown_ok_no_retry(self):
        # The Journal stores ok as SQLite ints (0/1); the renderer
        # must see them as outcomes, and an outcome-less repeat
        # must not add a story beat.
        journal = FakeJournal()
        journal.add_decision(169300, "appoint a manager",
                             action="ui:appoint_noble", ok=0)
        journal.add_decision(169400, "appoint a manager",
                             action="ui:appoint_noble", ok=1)
        journal.add_decision(169500, "appoint a manager",
                             action="ui:appoint_noble", ok=None)
        s = _day_summary(journal=journal)
        self.assertEqual(len(s["decisions"]), 2)
        entry = diary.render_entry(s)
        self.assertIn("I decided to appoint a manager. "
                      "It did not work.", entry)
        self.assertIn("I tried again to appoint a manager. "
                      "It worked.", entry)

    def test_oscillating_outcome_told_once_per_outcome(self):
        # The planner re-decides every tick, so one decision's
        # outcome can flip (failed, worked, failed, worked) across
        # the day. The diary tells it once per outcome, not once
        # per flip — the 125-04-01 entry rendered "appoint a
        # manager" five times before this cap.
        journal = FakeJournal()
        for i, ok in enumerate([False, True, False, True, False]):
            journal.add_decision(169300 + i * 100, "appoint a manager",
                                 action="ui:appoint_noble", ok=ok)
        s = _day_summary(journal=journal)
        self.assertEqual(len(s["decisions"]), 2)
        entry = diary.render_entry(s)
        self.assertEqual(entry.count("appoint a manager"), 2)

    def test_population_uses_citizens(self):
        store = FakeStore()
        store.add_trend("population", 169200, 10.0)
        s = _day_summary(store=store)
        entry = diary.render_entry(s)
        self.assertIn("Citizens: 10", entry)
        self.assertNotIn("Souls", entry)

    def test_ledger_stocks_round_trips(self):
        start, end = diary.ledger_stocks(
            "Drink: 39 -> 33 Food: 32 Wood: 124 Stone: 0 Citizens: 7.")
        self.assertEqual(start["drink"], 39)
        self.assertEqual(end["drink"], 33)
        self.assertEqual(end["population"], 7)
        # The old "Souls" label parses too.
        start, end = diary.ledger_stocks("Souls: 10.")
        self.assertEqual(start["population"], 10)
        self.assertEqual(diary.ledger_stocks("A quiet day."), ({}, {}))


class TestWriteEntry(unittest.TestCase):
    def test_append_and_regenerate_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = _day_summary()
            md_path = diary.write_entry(tmp, s)
            self.assertTrue(md_path.exists())
            text = md_path.read_text()
            self.assertIn("## 125-06-02", text)
            self.assertIn("Erushtathtat", text)
            html_path = diary.diary_html_path(tmp)
            self.assertTrue(html_path.exists())
            html_doc = html_path.read_text()
            self.assertIn("125-06-02", html_doc)
            self.assertIn("Diary of Erushtathtat", html_doc)

    def test_header_spells_live_s2_fort_name(self):
        # The live S2 fort's name is "Mörulethad", not "Mörulthad":
        # the game itself renders it so ("The Nobles and
        # Administrators of Mörulethad", read off the nobles
        # screen on a scratch run of the S2 save, 2026-12-03),
        # and DFHack's TranslateName agrees (words "Mörul" +
        # "Ethad"). The "Mörulthad" spelling in the coordinator
        # log / README was a transcription slip with no
        # game-grounded source — the header must carry the
        # game's spelling, dropped-'e' variant included nowhere.
        with tempfile.TemporaryDirectory() as tmp:
            s = diary.build_daily_summary(
                FakeStore(), FakeJournal(), 169200, "Mörulethad", 125
            )
            diary.write_entry(tmp, s)
            text = diary.diary_md_path(tmp).read_text()
            self.assertTrue(text.startswith("# Diary of Mörulethad\n"))
            self.assertNotIn("Mörulthad", text)
            html_doc = diary.diary_html_path(tmp).read_text()
            self.assertIn("Diary of Mörulethad", html_doc)
            self.assertNotIn("Mörulthad", html_doc)

    def test_rewrite_same_date_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = _day_summary()
            diary.write_entry(tmp, s)
            diary.write_entry(tmp, s)
            text = diary.diary_md_path(tmp).read_text()
            self.assertEqual(text.count("## 125-06-02"), 1)

    def test_two_days_both_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            diary.write_entry(tmp, _day_summary(day_start=169200))
            diary.write_entry(tmp, _day_summary(day_start=170400))
            entries = diary.parse_entries(
                diary.diary_md_path(tmp).read_text())
            self.assertEqual(len(entries), 2)
            self.assertEqual(entries[0]["date"], "125-06-02")
            self.assertEqual(entries[1]["date"], "125-06-03")

    def test_concurrent_stores_do_not_clobber(self):
        # GLM Tier 2: _store_entry is read-modify-write; two
        # writers at once (a timed-out diary write finishing late
        # beside the next day's write) must not clobber each
        # other — every store serializes on _STORE_LOCK.
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            errors = []

            def _store(day_start):
                try:
                    diary.write_ai_body(
                        tmp, _day_summary(day_start=day_start),
                        f"body {day_start}")
                except Exception as exc:  # noqa: BLE001 - collected
                    errors.append(exc)

            starts = [169200 + 1200 * i for i in range(20)]
            threads = [threading.Thread(target=_store, args=(s,))
                       for s in starts]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            self.assertEqual(errors, [])
            entries = diary.parse_entries(
                diary.diary_md_path(tmp).read_text())
            self.assertEqual(len(entries), 20)

    def test_backslash_body_rewrite_does_not_crash(self):
        # Table 6 row 4: the same-date replace used
        # pattern.sub(entry_body, text) with the body as the
        # REPLACEMENT string, so a backslash in the prose
        # (e.g. "\d") raised re.error on the rewrite. The body is
        # now substituted through a lambda, inert to escapes.
        with tempfile.TemporaryDirectory() as tmp:
            s = _day_summary()
            body = ("The miner carved \\d into the wall and laughed.")
            diary.write_ai_body(tmp, s, body)
            diary.write_ai_body(tmp, s, body)
            text = diary.diary_md_path(tmp).read_text()
            self.assertEqual(text.count("## 125-06-02"), 1)
            self.assertIn(body, text)

    def test_script_close_tag_is_escaped_in_html(self):
        # Table 6 row 5: a "</script>" in an entry body used to be
        # embedded verbatim in the reader's <script> block, ending
        # it early and breaking the page. The JSON embedding now
        # escapes it, and the parsed data round-trips unchanged.
        with tempfile.TemporaryDirectory() as tmp:
            s = _day_summary()
            diary.write_ai_body(
                tmp, s, "The dwarf shouted </script> at the goblin.")
            html_doc = diary.diary_html_path(tmp).read_text()
            self.assertIn("<\\/script>", html_doc)
            data = json.loads(re.search(
                r"var ENTRIES = (\[.*?\]);", html_doc,
                re.DOTALL).group(1))
            self.assertEqual(len(data), 1)
            self.assertIn("</script>", data[0]["body"])

    def test_out_of_order_writes_are_sorted_chronologically(self):
        # The 04-05/07-07 bug: the file was append-ordered, so a
        # later day written before an earlier one landed out of
        # order — and the HTML reader's "latest" is the last entry
        # in the file, so it showed 04-05 when the latest date
        # was 07-07. Every store sorts the file by date.
        with tempfile.TemporaryDirectory() as tmp:
            diary.write_entry(tmp, _day_summary(day_start=170400))
            diary.write_entry(tmp, _day_summary(day_start=169200))
            entries = diary.parse_entries(
                diary.diary_md_path(tmp).read_text())
            self.assertEqual(
                [e["date"] for e in entries],
                ["125-06-02", "125-06-03"])

    def test_replace_keeps_chronological_order(self):
        # Rewriting an earlier day after a later day was stored
        # must not move it to the end of the file.
        with tempfile.TemporaryDirectory() as tmp:
            diary.write_entry(tmp, _day_summary(day_start=169200))
            diary.write_entry(tmp, _day_summary(day_start=170400))
            diary.write_entry(tmp, _day_summary(day_start=169200))
            entries = diary.parse_entries(
                diary.diary_md_path(tmp).read_text())
            self.assertEqual(
                [e["date"] for e in entries],
                ["125-06-02", "125-06-03"])
            self.assertEqual(len(entries), 2)


class TestRenderHtml(unittest.TestCase):
    def test_html_is_self_contained_and_navigable(self):
        with tempfile.TemporaryDirectory() as tmp:
            diary.write_entry(tmp, _day_summary(day_start=169200))
            diary.write_entry(tmp, _day_summary(day_start=170400))
            html_doc = diary.diary_html_path(tmp).read_text()
            # One file: entries embedded as JSON, no external assets.
            self.assertNotIn("http://", html_doc)
            self.assertNotIn("https://", html_doc)
            self.assertIn("ENTRIES =", html_doc)
            # DF palette + layout markers.
            self.assertIn("#FFFF55", html_doc)  # yellow accent
            self.assertIn("prev day", html_doc)
            self.assertIn("jump to latest", html_doc)
            # Both entries are in the embedded data.
            data = json.loads(re.search(
                r"var ENTRIES = (\[.*?\]);", html_doc,
                re.DOTALL).group(1))
            self.assertEqual(len(data), 2)
            self.assertEqual(data[0]["date"], "125-06-02")

    def test_html_sorts_hand_written_out_of_order_file(self):
        # Defensive: render_html sorts even when the file itself
        # is out of order (hand-edited), so "latest" is the latest
        # date, not the last line in the file.
        with tempfile.TemporaryDirectory() as tmp:
            md = diary.diary_md_path(tmp)
            md.write_text(
                "# Diary of Erushtathtat\n\n"
                "## 125-06-03 — 3rd Galena\n\nLater day.\n\n"
                "## 125-06-02 — 2nd Galena\n\nEarlier day.\n")
            diary.render_html(md, diary.diary_html_path(tmp),
                              "Erushtathtat")
            html_doc = diary.diary_html_path(tmp).read_text()
            data = json.loads(re.search(
                r"var ENTRIES = (\[.*?\]);", html_doc,
                re.DOTALL).group(1))
            self.assertEqual(
                [e["date"] for e in data],
                ["125-06-02", "125-06-03"])


class TestValidateAiEntry(unittest.TestCase):
    """_validate_ai_entry: the featured-dwarf check accepts any
    unique part of a dwarf's name, not just the full name. The AI
    writes \"Mestthos\" as readily as \"Mestthos Zassezuk\", and the
    validator's job is to confirm the AI actually wrote about the
    dwarf — not to enforce a naming convention the prompt never
    required. (2026-11-27: a live run's entry was rejected for
    naming none of the featured dwarves even though the feed
    carried real per-dwarf facts.)"""

    def _feed(self, dwarves):
        return {"dwarves": dwarves}

    def _body(self, text):
        # Prose, long enough to pass the length check.
        return (text + " " + "The fort carried on through the day, "
                "and the dwarves worked, ate, and drank as usual. "
                "Nothing else of note happened worth writing down.")

    def test_quiet_day_two_lines_pass(self):
        # GLM Tier 1 diary: the old 120-char minimum rejected the
        # most compliant entry — the prompt says a quiet day is two
        # or three lines, then stop. Two terse lines pass now.
        body = ("The fort was quiet today. "
                "Nothing stirred but the wind.")
        self.assertEqual(len(body), 55)
        self.assertEqual(
            diary._validate_ai_entry(body, {"dwarves": []}), body)

    def test_empty_entry_still_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            diary._validate_ai_entry("Too short.", {"dwarves": []})
        self.assertIn("too short", str(ctx.exception))

    def test_first_name_counts(self):
        feed = self._feed([
            {"name": "Mestthos Zassezuk", "featured": True},
            {"name": "Olon Medtobalod", "featured": False},
        ])
        body = self._body(
            "Mestthos spent the day at the still, brewing drink "
            "for the fort, and the barrels filled one by one.")
        self.assertEqual(diary._validate_ai_entry(body, feed), body)

    def test_surname_counts(self):
        feed = self._feed([
            {"name": "Mestthos Zassezuk", "featured": True},
        ])
        body = self._body(
            "Zassezuk spent the day at the still, brewing drink "
            "for the fort, and the barrels filled one by one.")
        self.assertEqual(diary._validate_ai_entry(body, feed), body)

    def test_full_name_counts(self):
        feed = self._feed([
            {"name": "Mestthos Zassezuk", "featured": True},
        ])
        body = self._body(
            "Mestthos Zassezuk spent the day at the still, brewing "
            "drink for the fort, and the barrels filled one by one.")
        self.assertEqual(diary._validate_ai_entry(body, feed), body)

    def test_no_featured_dwarf_named_raises(self):
        feed = self._feed([
            {"name": "Mestthos Zassezuk", "featured": True},
            {"name": "Olon Medtobalod", "featured": False},
        ])
        body = self._body(
            "The still stood quiet all day and nobody went near "
            "it, while the fort drank what little it had left.")
        with self.assertRaises(ValueError):
            diary._validate_ai_entry(body, feed)

    def test_shared_first_name_does_not_count(self):
        # Two dwarves share the first name: "Mestthos" alone names
        # no one in particular, so it must not satisfy the check.
        # The unique surname does.
        feed = self._feed([
            {"name": "Mestthos Zassezuk", "featured": True},
            {"name": "Mestthos Ral", "featured": False},
        ])
        body = self._body(
            "Mestthos spent the day at the still, brewing drink "
            "for the fort, and the barrels filled one by one.")
        with self.assertRaises(ValueError):
            diary._validate_ai_entry(body, feed)
        body2 = self._body(
            "Zassezuk spent the day at the still, brewing drink "
            "for the fort, and the barrels filled one by one.")
        self.assertEqual(diary._validate_ai_entry(body2, feed), body2)

    def test_no_featured_dwarves_passes(self):
        feed = self._feed([
            {"name": "Mestthos Zassezuk", "featured": False},
        ])
        body = self._body(
            "A quiet day. The still stood ready and the fort drank "
            "what little it had left, waiting for the next morning.")
        self.assertEqual(diary._validate_ai_entry(body, feed), body)

    def test_ledger_echo_is_rejected(self):
        # The stocks line, echoed into the prose, is rejected: the
        # writer appends the ledger line, so a model that writes
        # it too stores it twice (three times when it echoes it
        # twice, 129-07-18).
        feed = self._feed([
            {"name": "Mestthos Zassezuk", "featured": True},
        ])
        for echo in (
                "Drink: 38 -> 35 Food: 32 Wood: 124 Stone: 0 "
                "Citizens: 7.",
                "Drink: 38 -> 35.",
                "drink: 38.",
                "Souls: 7.",
        ):
            body = self._body(
                "Mestthos spent the day at the still. " + echo)
            with self.subTest(echo=echo):
                with self.assertRaises(ValueError):
                    diary._validate_ai_entry(body, feed)

    def test_prose_stock_sentence_without_ledger_form_passes(self):
        # Numbers as words, or digits without the colon form, are
        # prose, not the ledger line — the number checks own those.
        feed = self._feed([
            {"name": "Mestthos Zassezuk", "featured": True},
        ])
        for prose in (
                "Mestthos spent the day at the still. Drink fell "
                "from thirty-eight to thirty-five.",
                "Mestthos spent the day at the still. Drink 38 "
                "stood in the barrels.",
        ):
            body = self._body(prose)
            with self.subTest(prose=prose):
                self.assertEqual(
                    diary._validate_ai_entry(body, feed), body)

    def test_ledger_echo_malformed_input_table(self):
        # _ledger_echo parses model output (untrusted input): it
        # never raises, whatever it is handed.
        cases = [
            (None, None),
            (123, None),
            (["Drink: 38"], None),
            ("", None),
            ("no stocks here", None),
            ("Drink: 38", "Drink: 38"),
            ("drink: 38", "drink: 38"),
            ("Souls: 7", "Souls: 7"),
            ("Note: drink 38", None),
            ("Drink fell from 38 to 35", None),
        ]
        for raw, want in cases:
            with self.subTest(raw=raw):
                self.assertEqual(diary._ledger_echo(raw), want)


class TestRecheck8Regression(unittest.TestCase):
    """Re-check 8 blind spots (R3-P1-4): the validator passed
    13/13 while re-check 8 failed 2/13. Each test pins one blind
    spot with the re-check 8 entries as fixtures: the broken
    version fails the new check, the fixed version passes. Entry
    texts are verbatim from the re-check 8 verdict
    (hidden_files/diary-recheck-8-prompt-20261127.md) and the
    fixed entries from diary.md as judged in re-check 9; the
    feeds mirror the feed facts the verdicts state (social ties
    with love values, stocks, completions, group counts) -- the
    live store has since been rewound and no longer carries the
    November per-dwarf records, so the fixtures carry them."""

    # 125-06-12, broken (re-check 8): undated 10-day interval.
    BROKEN_0612 = (
        "äs Oslanlumash ate once today, and an unnamed migrant "
        "ate as well. Drink fell from nine to six and food from "
        "twenty-five to eighteen. On the 3rd, Ral Dalzatolin was "
        "the one going without drink, and Lòr Mebzuthkin and "
        "Zulban Rithgemesh each carried a wound first recorded "
        "that day.")
    # 125-06-12, fixed (diary.md, re-check 9 PASS): both
    # endpoints dated.
    FIXED_0612 = (
        "äs Oslanlumash ate once today, and an unnamed migrant "
        "ate as well. Drink fell from nine at the end of the 2nd "
        "to six by the 12th, and food from twenty-five at the end "
        "of the 2nd to eighteen by the 12th. On the 3rd, Ral "
        "Dalzatolin was the one going without drink, and Lòr "
        "Mebzuthkin and Zulban Rithgemesh each carried a wound "
        "first recorded that day.")
    # 125-06-22, broken (re-check 8): mutual "close friends"
    # plus five sentences on a quiet day.
    BROKEN_0622 = (
        "On the 21st, three of the named dwarves carried a "
        "single wound apiece, first recorded that day: äs "
        "Oslanlumash, Lòr Mebzuthkin and Zulban Rithgemesh. Lòr "
        "and Zulban are close friends, which is worth noting now "
        "that both are hurt. The same record has Olon Medtobalod "
        "going without drink. Two of the unnamed migrants had "
        "their stress climb sharply that day. No name for either "
        "of them, only the count.")
    # 125-06-22, fixed (diary.md, re-check 9 PASS): directional
    # friendship, two sentences.
    FIXED_0622 = (
        "On the 21st, three of the named dwarves carried a "
        "single wound apiece, first recorded that day: äs "
        "Oslanlumash, Lòr Mebzuthkin and Zulban Rithgemesh, who "
        "counts Lòr a close friend. Olon Medtobalod was going "
        "without drink, and two of the unnamed migrants had their "
        "stress climb sharply that day.")
    # 125-06-25, fixed (diary.md, re-check 9 PASS): directional
    # "whom Olon counts a close friend".
    FIXED_0625 = (
        "On the 23rd, Olon Medtobalod and Ral Dalzatolin were the "
        "two going without drink, and all ten in the fort had no "
        "work; Rakust Cattenaval, whom Olon counts a close "
        "friend, was not among the thirsty, and neither was Lòr "
        "Mebzuthkin, who counts both of the dry ones among his "
        "friends.")
    # 125-07-07, fixed (diary.md, re-check 9 PASS): three
    # sentences on a quiet day.
    FIXED_0707 = (
        "On the 5th, six of the ten were short of drink: Rakust "
        "Cattenaval, Mestthos Zassezuk, Ral Dalzatolin, Litast "
        "Aknûnònul, Zasit Bistöklòr, and Cog Letmossazir. Olon "
        "Medtobalod's stress rose sharply that day, though he was "
        "not among the thirsty, and neither were äs Oslanlumash, "
        "Lòr Mebzuthkin, or Zulban Rithgemesh. Rakust and "
        "Mestthos had no work in front of them that day either.")
    # 125-04-02, fixed (diary.md, re-check 9 PASS): an undated
    # same-day change, two drinks recorded that day.
    FIXED_0402 = (
        "Lòr Mebzuthkin finished constructing a building today, "
        "and afterwards had a drink with Zulban Rithgemesh. That "
        "is two of the seven at the barrel, on a day when six of "
        "the seven are carrying a wound. Mestthos Zassezuk was "
        "out gathering plants five times over, and Rakust "
        "Cattenaval three. Whatever else is short here, the two "
        "of them kept bringing food in. I queued twenty-two jobs "
        "at the seventh building: seventeen barrels and five "
        "beds. It calls for twenty-two wood and there are a "
        "hundred and twenty-four in the yard. Olon Medtobalod, "
        "Mestthos, Lòr and Zulban are the ones in distress with "
        "their wounds today. Drink went from thirty-five to "
        "thirty-three.")

    def _dwarves(self, featured=()):
        # Social ties as re-check 9 states them: Zulban counts
        # Lor a close friend (love 77), Lor counts Zulban a
        # friend (love 60); Olon counts Rakust a close friend
        # (love 75); Lor counts Olon and Ral friends.
        social = {
            "Lòr Mebzuthkin": [
                {"name": "Zulban Rithgemesh", "label": "friend"},
                {"name": "Olon Medtobalod", "label": "friend"},
                {"name": "Ral Dalzatolin", "label": "friend"},
            ],
            "Zulban Rithgemesh": [
                {"name": "Lòr Mebzuthkin", "label": "close friend"},
            ],
            "Olon Medtobalod": [
                {"name": "Rakust Cattenaval",
                 "label": "close friend"},
            ],
        }
        dwarves = []
        for name in ("äs Oslanlumash", "Lòr Mebzuthkin",
                     "Zulban Rithgemesh", "Olon Medtobalod",
                     "Ral Dalzatolin", "Rakust Cattenaval",
                     "Mestthos Zassezuk", "Litast Aknûnònul",
                     "Zasit Bistöklòr", "Cog Letmossazir"):
            dwarves.append({"name": name,
                            "featured": name in featured,
                            "social": social.get(name, [])})
        return dwarves

    def _feed(self, date, stocks, featured=(), counts=None,
              completions=None, decisions=None, threads=None,
              reports=None, distress=None, feed_fresh=False):
        # feed_fresh False by default: the November days' records
        # are 1-2 days old (06-22's record is from the 21st), so
        # a featured dwarf on them is yesterday's news.
        return {
            "dwarves": self._dwarves(featured),
            "group_counts": counts or [],
            "feed_fresh": feed_fresh,
            "summary": {
                "date": date,
                "stocks_start": stocks[0],
                "stocks_end": stocks[1],
                "decisions": decisions or [],
            },
            "events": {
                "reports": reports or [],
                "completions": completions or [],
                "distress": distress or [],
            },
            "threads": threads or [],
        }

    def _feed_0612(self):
        return self._feed(
            "125-06-12",
            ({"drink": 9, "food": 25, "wood": 211, "stone": 0,
              "population": 10},
             {"drink": 6, "food": 18, "wood": 211, "stone": 0,
              "population": 10}),
            featured=("äs Oslanlumash",),
            counts=[{"key": "wounded", "count": 2, "total": 10},
                    {"key": "thirsty", "count": 1, "total": 10}],
            completions=[
                {"job": "Eat", "count": 2, "routine": True,
                 "name": "äs Oslanlumash",
                 "workers": ["äs Oslanlumash"]},
                {"job": "GatherPlants", "count": 2,
                 "routine": False, "name": ""},
            ])

    def _feed_0622(self):
        return self._feed(
            "125-06-22",
            ({"drink": 0, "food": 23, "wood": 211, "stone": 0,
              "population": 10},
             {"drink": 0, "food": 23, "wood": 211, "stone": 0,
              "population": 10}),
            featured=("äs Oslanlumash",),
            counts=[{"key": "wounded", "count": 3, "total": 10},
                    {"key": "thirsty", "count": 1, "total": 10},
                    {"key": "stressed", "count": 2, "total": 10}],
            completions=[
                {"job": "Drink2", "count": 1, "routine": True,
                 "name": ""},
                {"job": "GatherPlants", "count": 3,
                 "routine": False, "name": ""},
                {"job": "Sleep", "count": 1, "routine": True,
                 "name": ""},
            ],
            threads=[
                {"kind": "wounded", "subject": "äs Oslanlumash",
                 "since": "125-06-21", "first_sighting": True},
                {"kind": "wounded", "subject": "Lòr Mebzuthkin",
                 "since": "125-06-21", "first_sighting": True},
                {"kind": "wounded", "subject": "Zulban Rithgemesh",
                 "since": "125-06-21", "first_sighting": True},
            ])

    def test_0612_broken_fails_stock_interval(self):
        # Drink fell three with no drink recorded that day; the
        # sentence carries no dates, so it presents a 10-day
        # ledger interval as the day's change.
        with self.assertRaises(ValueError) as ctx:
            diary._validate_ai_entry(self.BROKEN_0612,
                                     self._feed_0612())
        self.assertIn("endpoint dates", str(ctx.exception))

    def test_0612_fixed_passes(self):
        self.assertEqual(
            diary._validate_ai_entry(self.FIXED_0612,
                                     self._feed_0612()),
            self.FIXED_0612)

    def test_0622_broken_fails_mutual_close_friends(self):
        # Lor counts Zulban a friend, not a close friend: the
        # mutual claim is false in one direction. The
        # relationship check fires before the shape check (the
        # entry is five sentences too).
        with self.assertRaises(ValueError) as ctx:
            diary._validate_ai_entry(self.BROKEN_0622,
                                     self._feed_0622())
        self.assertIn("close friends", str(ctx.exception))

    def test_0622_fixed_passes(self):
        self.assertEqual(
            diary._validate_ai_entry(self.FIXED_0622,
                                     self._feed_0622()),
            self.FIXED_0622)

    def test_0625_fixed_directional_passes(self):
        feed = self._feed(
            "125-06-25",
            ({"drink": 0, "food": 23, "wood": 211, "stone": 0,
              "population": 10},
             {"drink": 0, "food": 23, "wood": 211, "stone": 0,
              "population": 10}),
            featured=("Olon Medtobalod",),
            counts=[{"key": "thirsty", "count": 2, "total": 10},
                    {"key": "idle", "count": 10, "total": 10}],
            completions=[{"job": "Drink2", "count": 1,
                          "routine": True, "name": ""}],
            threads=[
                {"kind": "wounded", "subject": "äs Oslanlumash",
                 "since": "125-06-23", "first_sighting": False}])
        self.assertEqual(
            diary._validate_ai_entry(self.FIXED_0625, feed),
            self.FIXED_0625)

    def test_0707_fixed_three_sentences_passes(self):
        feed = self._feed(
            "125-07-07",
            ({"drink": 0, "food": 23, "wood": 211, "stone": 0,
              "population": 10},
             {"drink": 0, "food": 23, "wood": 211, "stone": 0,
              "population": 10}),
            featured=("Olon Medtobalod",),
            counts=[{"key": "thirsty", "count": 6, "total": 10},
                    {"key": "idle", "count": 9, "total": 10}],
            completions=[
                {"job": "Drink2", "count": 3, "routine": True,
                 "name": ""},
                {"job": "GatherPlants", "count": 4,
                 "routine": False, "name": ""},
            ],
            threads=[
                {"kind": "stressed", "subject": "Olon Medtobalod",
                 "since": "125-07-05", "first_sighting": False}])
        self.assertEqual(
            diary._validate_ai_entry(self.FIXED_0707, feed),
            self.FIXED_0707)

    def test_0402_same_day_change_passes(self):
        feed = self._feed(
            "125-04-02",
            ({"drink": 35, "food": 32, "wood": 124, "stone": 0,
              "population": 7},
             {"drink": 33, "food": 32, "wood": 124, "stone": 0,
              "population": 7}),
            featured=("Lòr Mebzuthkin",),
            counts=[{"key": "wounded", "count": 6, "total": 7},
                    {"key": "idle", "count": 5, "total": 7}],
            completions=[
                {"job": "ConstructBuilding", "count": 1,
                 "routine": False, "name": "Lòr Mebzuthkin",
                 "workers": ["Lòr Mebzuthkin"]},
                {"job": "Drink2", "count": 2, "routine": True,
                 "name": "Lòr Mebzuthkin",
                 "workers": ["Lòr Mebzuthkin"]},
                {"job": "GatherPlants", "count": 8,
                 "routine": False, "name": ""},
            ],
            decisions=[{"decision": "appoint a manager",
                        "action": "ui:appoint_noble", "ok": False}],
            distress=[{"subject": "Olon Medtobalod"}])
        self.assertEqual(
            diary._validate_ai_entry(self.FIXED_0402, feed),
            self.FIXED_0402)

    def test_directional_close_claim_false_fails(self):
        # "Lor counts Zulban a close friend" states the wrong
        # direction: the feed has Lor counting Zulban a friend.
        body = (
            "Lòr Mebzuthkin counts Zulban Rithgemesh a close "
            "friend, and the two stood together through the day. "
            "Zulban was glad of the company, and Lòr kept watch "
            "beside him all afternoon long.")
        feed = self._feed_0612()
        for r in feed["dwarves"]:
            r["featured"] = r["name"] == "Lòr Mebzuthkin"
        with self.assertRaises(ValueError) as ctx:
            diary._validate_ai_entry(body, feed)
        self.assertIn("close friend", str(ctx.exception))

    def test_directional_close_claim_true_passes(self):
        # The same sentence in the true direction passes.
        body = (
            "Zulban Rithgemesh counts Lòr Mebzuthkin a close "
            "friend, and the two stood together through the day. "
            "Lòr was glad of the company, and Zulban kept watch "
            "beside him all afternoon long.")
        feed = self._feed_0612()
        for r in feed["dwarves"]:
            r["featured"] = r["name"] == "Zulban Rithgemesh"
        self.assertEqual(
            diary._validate_ai_entry(body, feed), body)

    def test_mutual_close_with_kindred_spirit_passes(self):
        # Kindred spirit is closer than a close friend, so a
        # mutual close-friends claim holds when one direction is
        # kindred spirit and the other is close friend.
        body = (
            "Lòr Mebzuthkin and Zulban Rithgemesh are close "
            "friends, and the two of them stood together through "
            "the day. Zulban was glad of the company, and Lòr "
            "kept watch beside him all afternoon long.")
        feed = self._feed_0612()
        for r in feed["dwarves"]:
            r["featured"] = r["name"] == "Lòr Mebzuthkin"
            if r["name"] == "Zulban Rithgemesh":
                r["social"] = [{"name": "Lòr Mebzuthkin",
                                "label": "kindred spirit"}]
            if r["name"] == "Lòr Mebzuthkin":
                r["social"] = [{"name": "Zulban Rithgemesh",
                                "label": "close friend"}]
        self.assertEqual(
            diary._validate_ai_entry(body, feed), body)

    def test_possessive_close_friend_passes(self):
        # "Olon's close friend Rakust": possessive direction,
        # Olon counts Rakust a close friend in the feed.
        body = (
            "On the 26th, Olon Medtobalod and Ral Dalzatolin were "
            "the two without anything to drink. Olon's close "
            "friend Rakust Cattenaval was idle alongside him, and "
            "the fort carried on through the day in silence.")
        feed = self._feed(
            "125-06-27",
            ({"drink": 0, "food": 23, "wood": 211, "stone": 0,
              "population": 10},
             {"drink": 0, "food": 23, "wood": 211, "stone": 0,
              "population": 10}),
            featured=("Olon Medtobalod",),
            counts=[{"key": "thirsty", "count": 2, "total": 10},
                    {"key": "idle", "count": 10, "total": 10}],
            completions=[{"job": "GatherPlants", "count": 3,
                          "routine": False, "name": ""}])
        self.assertEqual(
            diary._validate_ai_entry(body, feed), body)

    def test_no_tie_in_feed_skips_relationship_check(self):
        # A close-friends claim about dwarves the feed carries
        # no tie for is silence, not a contradiction: the feed is
        # lossy, and the check must not invent a refutation.
        body = (
            "Mestthos Zassezuk and Rakust Cattenaval are close "
            "friends, and the two of them stood together through "
            "the day. Rakust was glad of the company, and "
            "Mestthos kept watch beside him all afternoon long.")
        feed = self._feed_0612()
        for r in feed["dwarves"]:
            r["featured"] = r["name"] == "Mestthos Zassezuk"
        self.assertEqual(
            diary._validate_ai_entry(body, feed), body)

    def test_stock_increase_needs_producer(self):
        # Food up five with no gathering recorded and only one
        # endpoint dated ("by the 20th") is the same error as
        # 06-12 in the other direction.
        body = (
            "Olon Medtobalod and Zulban Rithgemesh were eating on "
            "the 13th, the last day the record covers. Food went "
            "from eighteen to twenty-three by the 20th.")
        feed = self._feed(
            "125-06-20",
            ({"drink": 6, "food": 18, "wood": 211, "stone": 0,
              "population": 10},
             {"drink": 0, "food": 23, "wood": 211, "stone": 0,
              "population": 10}),
            featured=("Olon Medtobalod",),
            completions=[])
        with self.assertRaises(ValueError) as ctx:
            diary._validate_ai_entry(body, feed)
        self.assertIn("endpoint dates", str(ctx.exception))
        # The same sentence passes when the day's gathering is
        # in the feed.
        feed["events"]["completions"] = [
            {"job": "GatherPlants", "count": 3, "routine": False,
             "name": ""}]
        self.assertEqual(
            diary._validate_ai_entry(body, feed), body)

    def test_stock_rise_passes_on_next_day_brewing(self):
        # Live 336-05-13 (diary_error 5532/5533): drink rose
        # 93 -> 103 on the ledger while the only brew
        # (CustomReaction, tick 150511) completed the NEXT day.
        # The ledger's end is the last sample at or before the
        # next day's end, so the move belongs to the ledger's
        # window, not only to the day — and the check counts the
        # next day's completions (feed["events"]
        # ["completions_next_day"]) alongside the day's own.
        # The day's own completions hold no brewing at all.
        feed = self._feed(
            "336-05-13",
            ({"drink": 93, "food": 67, "wood": 308, "stone": 0,
              "population": 18},
             {"drink": 103, "food": 67, "wood": 308, "stone": 0,
              "population": 18}),
            featured=("Cog Melbilatöl",),
            completions=[
                {"job": "Drink2", "count": 1, "routine": True,
                 "name": "Tekkud Udilùst",
                 "workers": ["Tekkud Udilùst"]},
                {"job": "Eat", "count": 1, "routine": True,
                 "name": "Cog Kêshshakkilrud",
                 "workers": ["Cog Kêshshakkilrud"]}])
        feed["events"]["completions_next_day"] = [
            {"job": "CustomReaction", "count": 1,
             "routine": False, "name": "Aban Godensat",
             "workers": ["Aban Godensat"]}]
        self.assertIsNone(diary._check_stock_intervals(
            "Drink rose from 93 to 103.", feed))

    def test_stock_rise_still_rejects_without_any_brewing(self):
        # The next-day window is not a free pass: a rise with
        # no brewing recorded on either day still fails, exactly
        # as before.
        feed = self._feed(
            "336-05-13",
            ({"drink": 93, "food": 67, "wood": 308, "stone": 0,
              "population": 18},
             {"drink": 103, "food": 67, "wood": 308, "stone": 0,
              "population": 18}),
            featured=("Cog Melbilatöl",),
            completions=[
                {"job": "Drink2", "count": 1, "routine": True,
                 "name": "Tekkud Udilùst",
                 "workers": ["Tekkud Udilùst"]}])
        with self.assertRaises(ValueError) as ctx:
            diary._check_stock_intervals(
                "Drink rose from 93 to 103.", feed)
        self.assertIn("no brewing", str(ctx.exception))
        # And a next day with no brewing either does not save it.
        feed["events"]["completions_next_day"] = [
            {"job": "Eat", "count": 1, "routine": True,
             "name": "Cog Kêshshakkilrud",
             "workers": ["Cog Kêshshakkilrud"]}]
        with self.assertRaises(ValueError) as ctx:
            diary._check_stock_intervals(
                "Drink rose from 93 to 103.", feed)
        self.assertIn("no brewing", str(ctx.exception))

    def test_stock_fall_passes_on_next_day_drinking(self):
        # The mirror case (diary_error 5527, 336-05-09): drink
        # fell 97 -> 93 on the ledger while the drinking was
        # recorded the next day. A fall counts the next day's
        # consumers the same way a rise counts its producers.
        feed = self._feed(
            "336-05-09",
            ({"drink": 97, "food": 33, "wood": 309, "stone": 0,
              "population": 18},
             {"drink": 93, "food": 33, "wood": 309, "stone": 0,
              "population": 18}),
            featured=("Cog Melbilatöl",),
            completions=[])
        feed["events"]["completions_next_day"] = [
            {"job": "Drink2", "count": 1, "routine": True,
             "name": "Tekkud Udilùst",
             "workers": ["Tekkud Udilùst"]}]
        self.assertIsNone(diary._check_stock_intervals(
            "Drink fell from ninety-seven to ninety-three.", feed))

    def test_next_day_completions_malformed_never_crashes(self):
        # A malformed completions_next_day reads as empty, never
        # a raise — the same contract as completions.
        feed = self._feed(
            "336-05-13",
            ({"drink": 93, "food": 67, "wood": 308, "stone": 0,
              "population": 18},
             {"drink": 103, "food": 67, "wood": 308, "stone": 0,
              "population": 18}),
            featured=("Cog Melbilatöl",),
            completions=[])
        for bad in ("x", [{"job": 5}],
                    [{"job": "Eat", "count": "x"}]):
            with self.subTest(bad=bad):
                feed["events"]["completions_next_day"] = bad
                self.assertIsNone(diary._check_stock_intervals(
                    "Drink stood in the barrels.", feed))

    def test_quiet_day_four_sentences_fails(self):
        # Four sentences, no close-friend claim and no stock
        # sentence: only the shape check can fail this.
        body = (
            "On the 21st, äs Oslanlumash carried a single wound, "
            "first recorded that day. Lòr Mebzuthkin carried one "
            "as well. Olon Medtobalod was going without drink. "
            "Two of the unnamed migrants had their stress climb "
            "sharply that day.")
        with self.assertRaises(ValueError) as ctx:
            diary._validate_ai_entry(body, self._feed_0622())
        self.assertIn("quiet day", str(ctx.exception))

    def test_named_completion_makes_day_not_quiet(self):
        # The same four sentences pass when the day has a named
        # deed in the feed: a named dwarf doing something today
        # is the day's news, so no shape cap applies.
        body = (
            "On the 21st, äs Oslanlumash carried a single wound, "
            "first recorded that day. Lòr Mebzuthkin carried one "
            "as well. Olon Medtobalod was going without drink. "
            "Two of the unnamed migrants had their stress climb "
            "sharply that day.")
        feed = self._feed_0622()
        feed["events"]["completions"] = [
            {"job": "Eat", "count": 1, "routine": True,
             "name": "äs Oslanlumash",
             "workers": ["äs Oslanlumash"]}]
        self.assertEqual(
            diary._validate_ai_entry(body, feed), body)

    def test_same_day_first_sighting_makes_day_not_quiet(self):
        # A thread first recorded on the entry's own date is the
        # day's news (re-check 8, 06-02), so no shape cap applies
        # even with no named completion.
        body = (
            "On the 21st, äs Oslanlumash carried a single wound, "
            "first recorded that day. Lòr Mebzuthkin carried one "
            "as well. Olon Medtobalod was going without drink. "
            "Two of the unnamed migrants had their stress climb "
            "sharply that day.")
        feed = self._feed_0622()
        feed["threads"] = [
            {"kind": "wounded", "subject": "äs Oslanlumash",
             "since": "125-06-22", "first_sighting": True}]
        self.assertEqual(
            diary._validate_ai_entry(body, feed), body)

    def test_fresh_featured_dwarf_makes_day_not_quiet(self):
        # The distinguishing case: the same four sentences pass
        # when the featured dwarf's change falls inside the day
        # (feed_fresh True). A featured dwarf on a stale record
        # is yesterday's news and does not lift the cap -- that
        # is test_quiet_day_four_sentences_fails above, where
        # _feed_0622 carries featured as on a record from the
        # 21st. This is TestAIWriter's GOOD entry: Olon's stress
        # rose and a Drink need appeared inside the day.
        body = (
            "On the 21st, äs Oslanlumash carried a single wound, "
            "first recorded that day. Lòr Mebzuthkin carried one "
            "as well. Olon Medtobalod was going without drink. "
            "Two of the unnamed migrants had their stress climb "
            "sharply that day.")
        feed = self._feed_0622()
        feed["feed_fresh"] = True
        self.assertEqual(
            diary._validate_ai_entry(body, feed), body)

    def test_stock_change_malformed_input_table(self):
        # The stock parser and the three new checks never raise
        # on malformed model output or feed values (only a failed
        # entry raises ValueError, never a crash).
        self.assertEqual(diary._stock_change_pairs(None), [])
        self.assertEqual(diary._stock_change_pairs(123), [])
        self.assertEqual(diary._stock_change_pairs(""), [])
        self.assertEqual(
            diary._stock_change_pairs("drink fell"), [])
        self.assertEqual(
            diary._split_sentences(None), [])
        self.assertEqual(diary._split_sentences(123), [])
        self.assertEqual(diary._split_sentences(""), [])
        self.assertEqual(
            diary._split_sentences("One. Two! Three?"),
            ["One", "Two", "Three"])
        for bad_feed in (
                {"dwarves": "x"},
                {"dwarves": [{"name": 123, "social": "x"}]},
                {"dwarves": [{"name": "Lòr Mebzuthkin",
                              "social": [{"label": 5}]}]},
                {"events": "x"},
                {"events": {"completions": "x"}},
                {"events": {"completions": [{"job": 5}]}},
                {"events": {"completions": [{"job": "Eat",
                                             "count": "x"}]}},
                {"events": {"threads": "x"}},
                {"summary": "x"},
        ):
            with self.subTest(bad_feed=bad_feed):
                diary._check_relationships(
                    "Lòr and Zulban are close friends.", bad_feed)
                # Neutral bodies for the other two checks: the
                # point is no crash on malformed feed values, not
                # a validation verdict (an undated drop with no
                # completions, or four sentences on a quiet day,
                # legitimately raises ValueError).
                diary._check_stock_intervals(
                    "Drink stood in the barrels.", bad_feed)
                diary._check_quiet_day_shape(
                    "One. Two. Three.", bad_feed)


class TestDiaryQualityShape(unittest.TestCase):
    """R3-P1-4 second pass: exact shape bars from docs/DIARY.md
    and the diary prompt that the validator could not see --
    stock/count leads, verbatim sentence repeats (recent entries
    and within the entry), and summary/vow/drink-zero/stock-level
    closes. Fixtures mirror the 125-04-01 Olon feed (drink
    38 -> 35, Olon featured and thirsty) used by TestAIWriter;
    the degraded entries are that entry with one bar broken.
    Narrow on purpose: a stock-change close and a count lead
    naming its dwarves pass, as the re-check 9 fixed entries do.
    """

    GOOD = ("Olon Medtobalod spent the day at the still, "
            "thirsty and snapping at the others by evening. "
            "I watched him from the doorway and said nothing "
            "at all.")

    def _feed(self, **over):
        feed = {
            "dwarves": [{"name": "Olon Medtobalod",
                         "featured": True}],
            "group_counts": [],
            "summary": {
                "date": "125-04-01",
                "stocks_start": {"drink": 38, "population": 7},
                "stocks_end": {"drink": 35, "population": 7},
                "decisions": [],
            },
            "events": {"reports": [{"kind": "report"}],
                       "completions": [{"job": "Drink2",
                                        "count": 3}]},
            "threads": [],
            "recent_entries": [{
                "date": "125-03-28",
                "body": ("Olon Medtobalod watched the empty "
                         "barrels all afternoon and said "
                         "nothing to anyone. "
                         "Drink: 40 -> 38"),
            }],
        }
        feed.update(over)
        return feed

    def test_good_entry_passes(self):
        self.assertEqual(
            diary._validate_ai_entry(self.GOOD, self._feed()),
            self.GOOD)

    def test_stock_level_lead_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            diary._validate_ai_entry(
                "Drink stands at thirty-five. " + self.GOOD,
                self._feed())
        self.assertIn("leads with a stock level",
                      str(ctx.exception))

    def test_bare_count_lead_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            diary._validate_ai_entry(
                "Seven citizens were in the fort. " + self.GOOD,
                self._feed())
        self.assertIn("leads with a bare count",
                      str(ctx.exception))

    def test_count_lead_naming_dwarf_passes(self):
        body = ("One of the citizens, Olon Medtobalod, spent "
                "the day thirsty at the still and snapping by "
                "evening. I watched him from the doorway.")
        self.assertEqual(
            diary._validate_ai_entry(body, self._feed()), body)

    def test_verbatim_recent_sentence_rejected(self):
        body = ("Olon Medtobalod watched the empty barrels all "
                "afternoon and said nothing to anyone. "
                + self.GOOD)
        with self.assertRaises(ValueError) as ctx:
            diary._validate_ai_entry(body, self._feed())
        self.assertIn("from a recent entry", str(ctx.exception))

    def test_verbatim_repeat_within_entry_rejected(self):
        body = self.GOOD + " " + self.GOOD.split(". ")[0] + "."
        with self.assertRaises(ValueError) as ctx:
            diary._validate_ai_entry(body, self._feed())
        self.assertIn("repeats a sentence verbatim",
                      str(ctx.exception))

    def test_short_repeat_is_not_a_refrain(self):
        body = ("Nothing stirred but the wind. " + self.GOOD
                + " Nothing stirred but the wind.")
        self.assertEqual(
            diary._validate_ai_entry(body, self._feed()), body)

    def test_banned_closes_rejected(self):
        for close, what in (
                ("That is the whole of the day.",
                 "a summary of the day"),
                ("Tomorrow I will find him a drink.",
                 "a vow about tomorrow"),
                ("Drink stands at thirty-five.",
                 "closes on a stock level")):
            with self.subTest(close=close):
                with self.assertRaises(ValueError) as ctx:
                    diary._validate_ai_entry(
                        self.GOOD + " " + close, self._feed())
                self.assertIn(what, str(ctx.exception))

    def test_drink_zero_close_rejected(self):
        feed = self._feed()
        feed["summary"]["stocks_start"] = {"drink": 0,
                                           "population": 7}
        feed["summary"]["stocks_end"] = {"drink": 0,
                                         "population": 7}
        with self.assertRaises(ValueError) as ctx:
            diary._validate_ai_entry(
                self.GOOD + " There is no drink in the fort.",
                feed)
        self.assertIn("drink-zero", str(ctx.exception))

    def test_stock_change_close_passes(self):
        # 125-04-02 fixed (re-check 9 PASS) closes on exactly
        # this move: a change is an event trace, not a level.
        body = (self.GOOD
                + " Drink went from thirty-eight to "
                  "thirty-five.")
        self.assertEqual(
            diary._validate_ai_entry(body, self._feed()), body)

    def test_event_leads_pass(self):
        # A material moved by a dwarf and a numbered event are
        # news, not stock levels or bare counts.
        for body in (
                "Wood was hauled in by Olon Medtobalod before "
                "the light went, and he stacked it by the door. "
                "I watched him from the doorway.",
                "Four dwarves were wounded today, Olon "
                "Medtobalod among them, and the still stood "
                "empty. I watched from the doorway."):
            with self.subTest(body=body):
                diary._check_entry_shape(body, self._feed())

    def test_malformed_feed_never_crashes_shape_check(self):
        for bad in ({"recent_entries": "x"},
                    {"recent_entries": [None, {"body": 123},
                                        {"body": None}]},
                    {"dwarves": [{"name": 123}, None, "x"]},
                    {"dwarves": "x"}):
            with self.subTest(bad=bad):
                feed = self._feed()
                feed.update(bad)
                diary._check_entry_shape(self.GOOD, feed)
        for bad_body in (None, 123, [], ""):
            diary._check_entry_shape(bad_body, self._feed())


class TestMalformedDiaryReads(unittest.TestCase):
    """Malformed feed/summary values never raise out of the diary
    read path.

    Pre-fix control (repro /tmp/repro_coercion.py, 2026-12-03):
    a str stocks_start raised AttributeError in _stock_line,
    _ledger_line, _stock_crisis_lines and render_entry; a str
    decisions list raised in _queue_groups_and_phrases and
    _finalize_decisions; a str summary raised in
    feed_is_writable, feed_gap_detail and _check_numbers. The
    diary write is a day-boundary side effect — a malformed
    value degrades the section (or the day), never kills it.
    """

    def test_stock_line_malformed_endpoints(self):
        for bad in ("x", 5, ["drink"], True):
            with self.subTest(bad=bad):
                self.assertEqual(
                    diary._stock_line(bad, {}, "drink", "Drink"), "")
                self.assertEqual(
                    diary._stock_line({}, bad, "drink", "Drink"), "")
        self.assertEqual(
            diary._stock_line({"drink": 9}, {"drink": 8},
                              "drink", "Drink"),
            "Drink: 9 -> 8")

    def test_stock_line_malformed_values(self):
        self.assertEqual(
            diary._stock_line({"drink": "abc"}, {"drink": 8},
                              "drink", "Drink"),
            "Drink: 8")
        self.assertEqual(
            diary._stock_line({"drink": True}, {"drink": 8},
                              "drink", "Drink"),
            "Drink: 8")

    def test_render_entry_malformed_sections(self):
        summary = _day_summary()
        for key, bad in (("deaths", "x"), ("decisions", "x"),
                         ("events", "x"), ("observations", 5),
                         ("stocks_start", "x"), ("stocks_end", "x")):
            with self.subTest(**{key: bad}):
                mutated = dict(summary)
                mutated[key] = bad
                entry = diary.render_entry(mutated)
                self.assertIn("quiet day", entry)

    def test_build_daily_summary_malformed_rows(self):
        store = FakeStore()
        store._trends["drink"] = [("x", 30)]
        store._trends["wood"] = [5]
        store._deaths.append("x")
        store._deaths.append({"tick": "x", "unit_id": 1})
        journal = FakeJournal()
        journal._decisions.append("x")
        journal._decisions.append({"tick": "x"})
        journal._events.append("x")
        journal._events.append({"tick": "x"})
        summary = diary.build_daily_summary(store, journal, 169200,
                                            "Erushtathtat", 125)
        self.assertEqual(summary["deaths"], [])
        self.assertEqual(summary["decisions"], [])
        self.assertEqual(summary["events"], [])

    def test_merge_driver_record_malformed(self):
        summary = _day_summary()
        diary.merge_driver_record(summary, decisions=5,
                                  stocks_start="x", stocks_end="x")
        self.assertEqual(summary["decisions"], [])
        summary = _day_summary()
        diary.merge_driver_record(
            summary, decisions=[{"decision": "brew",
                                 "action": "queue_job", "ok": True}],
            stocks_start="x", stocks_end={"drink": 5})
        self.assertEqual(len(summary["decisions"]), 1)
        self.assertEqual(summary["stocks_end"]["drink"], 5)

    def test_feed_writable_malformed_summary(self):
        self.assertFalse(
            diary.feed_is_writable({"summary": "x"})[0])
        self.assertIn("no fresh per-dwarf record",
                      diary.feed_gap_detail({"summary": "x"}))

    def test_apply_snapshot_counts_malformed(self):
        self.assertFalse(
            diary.apply_snapshot_counts({"group_counts": 5}, 5))
        feed = {"group_counts": ["x"]}
        self.assertTrue(diary.apply_snapshot_counts(
            feed, {"wounded": 1, "idle": 0, "population": 7}))
        self.assertEqual(feed["group_counts"][0]["count"], 1)

    def test_reconcile_stock_alerts_malformed(self):
        kept, dropped = diary._reconcile_stock_alerts(
            {"stocks_end": "x"},
            [{"kind": "drink", "units": 0}])
        self.assertEqual(kept, [{"kind": "drink", "units": 0}])
        self.assertEqual(dropped, [])

    def test_coverage_lines_malformed(self):
        self.assertEqual(
            diary._coverage_lines({"coverage": "x"}, False), [])
        lines = diary._coverage_lines({"coverage": {"bus": "x"}},
                                      False)
        self.assertTrue(any("bus event log is missing" in line
                            for line in lines))

    def test_check_group_claims_malformed(self):
        diary._check_group_claims(
            "every dwarf is wounded",
            {"group_counts": ["x"]})
        diary._check_group_claims(
            "every dwarf is wounded",
            {"group_counts": [{"key": "wounded", "count": "6",
                               "total": 7}]})

    def test_queued_job_totals_malformed(self):
        self.assertEqual(diary._queued_job_totals(["x"]),
                         ({}, {}, 0))
        self.assertEqual(diary._queued_job_totals(5), ({}, {}, 0))

    def test_check_numbers_malformed(self):
        diary._check_numbers("drink 30", {"summary": "x"})
        diary._check_numbers(
            "drink 30", {"summary": {"stocks_start": "x",
                                     "stocks_end": "x"}})


class TestWorkshopDisplay(unittest.TestCase):
    # R3-P1-1: the workshop map's kind is the run-log catalog key
    # ("carpenter"/"still") or the Store history's subtype
    # ("Carpenters"/"Still") — both render the same way.
    def test_subtype_forms_match_catalog_keys(self):
        self.assertEqual(diary._workshop_display("Carpenters"),
                         "the carpenter's workshop")
        self.assertEqual(diary._workshop_display("carpenter"),
                         "the carpenter's workshop")
        self.assertEqual(diary._workshop_display("Still"),
                         "the still")
        self.assertEqual(diary._workshop_display("still"),
                         "the still")

    def test_other_subtypes_read_as_workshops(self):
        self.assertEqual(diary._workshop_display("Kitchen"),
                         "the Kitchen workshop")
        self.assertEqual(diary._workshop_display("Masons"),
                         "the Masons workshop")


if __name__ == "__main__":
    unittest.main()
